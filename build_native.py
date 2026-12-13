"""Native-only build. Never edits the original release or disables Gatekeeper."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from release_info import APP_VERSION, MANIFEST_NAME, PROVENANCE_NAME, archive_name

ROOT=Path(__file__).resolve().parent

def run(*args, check=True, env=None):
    print('+', ' '.join(map(str,args)), flush=True)
    return subprocess.run([str(x) for x in args],cwd=ROOT,check=check,env=env)

def py(*args): return run(sys.executable,*args)


def run_self_tests(*args, clean=False):
    """Run an app self-test under a throw-away HOME.

    The app applies its one-time settings migration and writes its own
    preferences when it starts. A build gate must not change the developer's
    real settings, so every self-test gets an isolated home directory. The
    source run keeps the build environment (relinked _tkinter, Tcl/Tk dirs);
    the frozen run uses the cleaned environment on purpose.
    """
    home = tempfile.mkdtemp(prefix='cs-selftest-home-')
    env = clean_frozen_env(os.environ) if clean else dict(os.environ)
    env['HOME'] = home
    try:
        run(*args, env=env)
    finally:
        shutil.rmtree(home, ignore_errors=True)

MACOS_FLOOR = (11, 0)


def stamp_bundle_version(bundle):
    """Make the macOS bundle metadata match the release identity.

    PyInstaller leaves CFBundleShortVersionString at 0.0.0 unless a version
    file is supplied; the About window and the GUI label already say 7.0.0.
    """
    info = Path(bundle) / 'Contents' / 'Info.plist'
    data = plistlib.loads(info.read_bytes())
    data['CFBundleShortVersionString'] = APP_VERSION
    data['CFBundleVersion'] = APP_VERSION
    info.write_bytes(plistlib.dumps(data))
    return APP_VERSION


def minos_tuple(text):
    """Parse one LC_BUILD_VERSION minos value from otool output."""
    match = re.search(r'minos\s+(\d+(?:\.\d+){1,2})', text)
    if not match:
        return None
    return _version_tuple(match.group(1))


def _version_tuple(value):
    parts = [int(part) for part in str(value).split('.')]
    return tuple(parts + [0] * (3 - len(parts)))


MACHO_MAGIC = {b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
               b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xce",
               b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca",
               b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"}


def is_macho(path):
    """True for thin and fat Mach-O; an unreadable file is unverified."""
    with open(path, "rb") as handle:
        return handle.read(4) in MACHO_MAGIC


def macho_architectures(path):
    result = subprocess.run(["lipo", "-info", str(path)], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"cannot determine architectures of {path}: {result.stderr.strip()[:120]}")
    output = result.stdout.strip()
    if re.search(r"Non-fat file:.*is architecture:", output, re.IGNORECASE):
        return 1
    match = re.search(r"Architectures in the fat file: .*? are: (.+)$", output, re.IGNORECASE)
    if not match:
        raise RuntimeError(f"unrecognised lipo output for {path}: {output[:120]}")
    return len([item for item in match.group(1).split() if item])


def macho_versions(path):
    """All minimum macOS versions declared by every architecture."""
    result = subprocess.run(["otool", "-arch", "all", "-l", str(path)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"cannot inspect Mach-O {path}: {result.stderr.strip()[:120]}")
    versions = [_version_tuple(value) for value in
                re.findall(r"minos\s+(\d+(?:\.\d+){1,2})", result.stdout)]
    versions += [_version_tuple(value) for value in
                 re.findall(r"LC_VERSION_MIN_MACOSX[\s\S]{0,200}?version\s+(\d+(?:\.\d+){1,2})",
                            result.stdout)]
    architectures = macho_architectures(path)
    if len(versions) < architectures:
        raise RuntimeError(f"not every architecture declares a minimum macOS in {path}")
    return sorted(set(versions))


def verify_macos_floor(bundle, floor=MACOS_FLOOR):
    """Refuse an app whose Mach-O binaries require a newer macOS than supported."""
    bundle = Path(bundle)
    bad = []
    unverified = []
    for path in bundle.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            macho = is_macho(path)
        except OSError:
            unverified.append(str(path.relative_to(bundle)))
            continue
        if not macho:
            continue
        versions = macho_versions(path)
        if not versions:
            unverified.append(str(path.relative_to(bundle)))
            continue
        for value in versions:
            if value > tuple(floor) + (0,):
                bad.append((str(path.relative_to(bundle)), value))
    if unverified:
        raise RuntimeError("macOS floor unverified (no LC_BUILD_VERSION/LC_VERSION_MIN_MACOSX): "
                           + ", ".join(unverified[:8]))
    if bad:
        raise RuntimeError(
            "macOS floor exceeded (built with a newer minos than the supported floor): "
            + ", ".join(f"{name} {value}" for name, value in bad[:8]))


def test_suite_commands():
    """Both the root suite and the ported v6.5.2 suite must run in the gate."""
    return (("-s", "."), ("-s", "tests"))


def run_test_suites():
    for arguments in test_suite_commands():
        py("-m", "unittest", "discover", "-v", *arguments)


def read_source_manifest(root, name):
    root = Path(root).resolve()
    manifest = root / name
    if not manifest.is_file() or manifest.is_symlink():
        raise RuntimeError(f'{APP_VERSION} source manifest missing; freeze audited sources before native build')
    rows = {}
    for line in manifest.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or not re.fullmatch(r'[0-9a-f]{64}', parts[0]):
            raise RuntimeError('Invalid source manifest row')
        digest, relative = parts
        path = Path(relative)
        if (path.is_absolute() or path.as_posix() != relative or '..' in path.parts
                or relative in rows or relative == name or '\\' in relative):
            raise RuntimeError(f'Unsafe or duplicate manifest path: {relative}')
        target = root / path
        if (any((root / parent).is_symlink() for parent in (path, *path.parents))
                or not target.is_file() or not target.resolve().is_relative_to(root)):
            raise RuntimeError(f'Missing or unsafe source: {relative}')
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f'{APP_VERSION} source/resource differs: {relative}')
        rows[relative] = digest
    if not rows:
        raise RuntimeError('Empty source manifest')
    return rows


def verify_candidate_sources():
    rows = read_source_manifest(ROOT, MANIFEST_NAME)
    required = {'BUILD-macOS.command', 'requirements-build.txt', 'SOURCE-SHA256.txt',
                'SOURCE-SHA256-ORIGINAL.txt', 'RC3-SHA256.txt', 'RC4-PROVENANCE.json',
                'RC4-SHA256.txt', 'RC5-SHA256.txt', 'RC5-PROVENANCE.json',
                PROVENANCE_NAME,
                'ORIGINAL-LICENSE', 'ORIGINAL-THIRD_PARTY_NOTICES.md'}
    required.update(p.relative_to(ROOT).as_posix() for p in ROOT.glob('*.py'))
    for directory in ('carrier_cdn', 'tools', 'legacy_fixtures', 'assets', 'embedded_catalog', 'tests'):
        base = ROOT / directory
        if not base.is_dir() or base.is_symlink():
            raise RuntimeError(f'Missing or unsafe source directory: {directory}')
        for path in base.rglob('*'):
            if path.is_symlink():
                raise RuntimeError(f'Unexpected symlink in build input: {path}')
            if not path.is_file():
                continue
            relative = path.relative_to(ROOT)
            if directory not in ('assets', 'embedded_catalog') and '__pycache__' in relative.parts:
                continue
            required.add(relative.as_posix())
    catalog = ROOT / 'embedded_catalog' / 'catalog.json'
    if not catalog.is_file() or catalog.is_symlink():
        raise RuntimeError('Frozen build catalog is missing; the frozen app would start without packages')
    missing = required - rows.keys()
    if missing:
        raise RuntimeError(f'Unmanifested build inputs: {sorted(missing)}')
    print(f'{APP_VERSION} source/resource manifest: PASS ({len(rows)} files)', flush=True)


def verify_frozen_artwork():
    # Never regenerate assets after the source manifest is frozen.
    from device_art import MODELS
    from PIL import Image
    originals = ROOT / 'assets/devices'
    fronts = ROOT / 'assets/device-fronts'
    data = json.loads((fronts/'manifest.json').read_text())
    if set(data) != set(MODELS):
        raise RuntimeError('Incomplete front artwork manifest')
    for product, model in MODELS.items():
        row = data[product]
        filename = product.replace(',', '_') + '.png'
        if (row.get('model') != model
                or row.get('source_sha256') != hashlib.sha256((originals/filename).read_bytes()).hexdigest()
                or row.get('sha256') != hashlib.sha256((fronts/filename).read_bytes()).hexdigest()):
            raise RuntimeError(f'Front artwork hash/identity mismatch: {product}')
        with Image.open(fronts/filename) as image:
            image.verify()
    print('Frozen front artwork verified', flush=True)


def capture(*args):
    return subprocess.run([str(x) for x in args], cwd=ROOT, capture_output=True, text=True, check=False)


def gatekeeper_gate(bundle, out):
    status = capture('spctl', '--status')
    assessment = capture('spctl', '--assess', '--type', 'execute', '--verbose=4', bundle)
    status_text = status.stdout + status.stderr
    assessment_text = assessment.stdout + assessment.stderr
    accepted = (status.returncode == 0 and 'assessments enabled' in status_text.casefold()
                and assessment.returncode == 0)
    (out/'GATEKEEPER.txt').write_text(
        f'status exit={status.returncode}\n{status_text}\n'
        f'assessment exit={assessment.returncode}\n{assessment_text}\n'
        + ('PASS (this Mac only)\n' if accepted else 'FAIL — release ZIP forbidden. Gatekeeper unchanged.\n'), encoding='utf-8')
    if not accepted:
        raise RuntimeError(f'Gatekeeper did not accept the app or is not enabled. '
                           f'No release ZIP created. Local build: {bundle}; report: {out / "GATEKEEPER.txt"}')


def clear_release_outputs(out, archive):
    for path in (archive, out/'SHA256SUMS.txt', out/'GATEKEEPER.txt', out/'notary-upload.zip', out/'notary-result.json'):
        if path.is_file() or path.is_symlink(): path.unlink()


def publish_archive(bundle, archive, out, *, macos):
    # The final release filename is never exposed with incomplete contents.
    staged=archive.with_name('.'+archive.stem+'.staging.zip')
    checksum=out/'SHA256SUMS.txt'
    staged_sum=out/'.SHA256SUMS.staging.txt'
    try:
        if macos:
            run('ditto','-c','-k','--sequesterRsrc','--keepParent',bundle,staged)
        else:
            shutil.make_archive(str(staged.with_suffix('')),'zip',root_dir=bundle.parent,base_dir=bundle.name)
        with zipfile.ZipFile(staged) as z:
            if z.testzip():raise RuntimeError('Release archive CRC error')
        digest=hashlib.sha256(staged.read_bytes()).hexdigest()
        staged_sum.write_text(f'{digest}  {archive.name}\n', encoding='utf-8')
        staged.replace(archive)
        staged_sum.replace(checksum)
    except Exception:
        archive.unlink(missing_ok=True);checksum.unlink(missing_ok=True)
        raise
    finally:
        staged.unlink(missing_ok=True);staged_sum.unlink(missing_ok=True)


def clean_frozen_env(env):
    excluded = {"TCL_LIBRARY", "TK_LIBRARY", "TCLLIBPATH", "PYTHONPATH", "PYTHONHOME"}
    return {k:v for k,v in env.items() if not k.startswith("DYLD_") and k not in excluded}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--identity',help='Developer ID Application signing identity (macOS only)')
    p.add_argument('--notary-profile',help='Existing notarytool Keychain profile')
    p.add_argument('--skip-image-fetch',action='store_true',help='Reuse complete verified local artwork; never skips verification')
    p.add_argument('--local-only',action='store_true',help='Build and test a local app; never create a release ZIP')
    args=p.parse_args()
    if args.local_only and (args.identity or args.notary_profile): p.error('--local-only cannot sign with Developer ID or notarize')
    if not args.local_only: p.error(f'{APP_VERSION} is a local candidate only; distribution is blocked pending final provenance and device testing')
    if not args.skip_image_fetch: p.error(f'Frozen {APP_VERSION} requires --skip-image-fetch; assets cannot change after hashing')
    if args.notary_profile and not args.identity: p.error('--notary-profile requires --identity')
    if sys.version_info[:2]!=(3,14): p.error('Use native Python 3.14 with working Tcl/Tk, as original release')
    if args.identity and sys.platform!='darwin': p.error('Developer ID only applies on macOS')
    os.chdir(ROOT)
    system=platform.system(); machine=platform.machine().lower()
    target={'arm64':'arm64','aarch64':'arm64','x86_64':'x86_64','amd64':'x86_64'}.get(machine,machine)
    if system not in ('Darwin','Windows','Linux') or target not in ('arm64','x86_64'):
        raise RuntimeError('Unsupported native build platform')
    verify_candidate_sources()
    parent=ROOT/'build-output'
    if parent.is_symlink(): raise RuntimeError('Refusing symlinked build-output')
    parent.mkdir(exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix=f'local-{system}-{target}-', dir=parent))
    print(f'Local output directory: {out}', flush=True)
    print(f'Historical source manifests retained unchanged; local-only {APP_VERSION} manifest is authoritative for this build. No distribution.', flush=True)
    # Dependency and Tk import checks before fetching or packing.
    import tkinter, PIL, pymobiledevice3, cryptography, PyInstaller, pyhpke, pyfsapfs
    if sys.platform!='darwin': import lzfse
    else:
        py("-c", "import tkinter as t; from release_info import verify_macos_tk; "
           "r=t.Tk(); r.update_idletasks(); print(verify_macos_tk(r)); r.destroy()")
    py('fetch_device_art.py','--verify')
    verify_frozen_artwork()
    run_test_suites()
    run_self_tests(sys.executable,'gui_app.py','--self-test')
    if sys.platform=='darwin': run_self_tests(sys.executable,'gui_app.py','--scroll-test')
    verify_candidate_sources()
    # Keep release dependencies traceable, without claiming an unrun build.
    with (out/'pip-freeze.txt').open('w',encoding='utf-8') as f:
        subprocess.run([sys.executable,'-m','pip','freeze','--all'],stdout=f,check=True)
    dest=out/'dist'
    flags=['--noconfirm','--clean','--onedir','--windowed','--name','CarrierSelector',
           '--distpath',str(dest),'--workpath',str(out/'work'),'--specpath',str(out),
           '--paths',str(ROOT),'--collect-all','pymobiledevice3','--collect-all','cryptography',
           '--collect-all','PIL','--collect-all','pyhpke','--hidden-import','pyfsapfs','--hidden-import','carrier_app', '--hidden-import','carrier_cdn.integration',
           '--runtime-hook',str(ROOT/'tools/pyi_rth_no_tk_console.py'),
           '--add-data',f'{ROOT / "embedded_catalog"}:embedded_catalog',
           '--add-data',f'{ROOT / "assets"}:assets',
           '--add-data',f'{ROOT / "ORIGINAL-LICENSE"}:.',
           '--add-data',f'{ROOT / "ORIGINAL-THIRD_PARTY_NOTICES.md"}:.']
    if sys.platform!='darwin':flags+=['--collect-all','lzfse']
    try:
        import tkinter as _tk
        _tcl_root = Path(_tk.Tcl().eval('info library')).parent
        _modules = _tcl_root / 'tcl9'
        if _modules.is_dir():
            flags += ['--add-data', f'{_modules}:tcl9']
        if sys.platform=='win32':
            # PyInstaller collects tcl9.0, tk9.0 and tcl9, but not the
            # Windows-only packages that sit next to them in the runtime.
            for _pkg in ('dde1.4','registry1.3'):
                _dir = _tcl_root / _pkg
                if _dir.is_dir():
                    flags += ['--add-data', f'{_dir}:{_pkg}']
    except Exception:
        pass
    if sys.platform=='darwin':
        if target not in ('arm64','x86_64'):raise RuntimeError('Unsupported Mac architecture')
        flags+=['--icon',str(ROOT/'assets/CarrierSelector.icns'),'--osx-bundle-identifier','com.carrierselector.app','--target-architecture',target]
        import _tkinter
        flags+=['--paths',str(Path(_tkinter.__file__).resolve().parent)]
    py('-m','PyInstaller',*flags,str(ROOT/'gui_app.py'))
    bundle=dest/'CarrierSelector.app' if sys.platform=='darwin' else dest/'CarrierSelector'
    exe=bundle/'Contents/MacOS/CarrierSelector' if sys.platform=='darwin' else bundle/('CarrierSelector.exe' if sys.platform=='win32' else 'CarrierSelector')
    if not exe.is_file():raise RuntimeError('Missing built executable')
    if sys.platform=='win32':
        internal=bundle/'_internal'
        for relative in ('_tcl_data/init.tcl','_tk_data/tk.tcl',
                         'dde1.4/pkgIndex.tcl','registry1.3/pkgIndex.tcl'):
            if not (internal/relative).is_file():
                raise RuntimeError(f'Missing Tcl file in the frozen bundle: {relative}')
    if sys.platform=='darwin':
        stamp_bundle_version(bundle)
        verify_macos_floor(bundle)
        # Info.plist was changed after PyInstaller signed the bundle; re-sign
        # before verifying, otherwise the ad-hoc signature is stale.
        run('codesign','--force','--deep','--sign','-',bundle)
        # Do not let the source toolchain mask a wrongly packaged runtime.
        run_self_tests(exe,'--self-test',clean=True)
        run_self_tests(exe,'--scroll-test',clean=True)
    else:
        run_self_tests(exe,'--self-test',clean=True)
    if sys.platform=='darwin':
        run('codesign','--verify','--deep','--strict','--verbose=2',bundle)
        run('codesign','-dv','--verbose=4',bundle)
        run('lipo','-verify_arch',target,exe)
        try:
            gatekeeper_gate(bundle,out)
        except RuntimeError as exc:
            # Native tests and codesign have already passed; Gatekeeper can
            # reject the ad-hoc app. Preserve that failure in the report.
            print(f'LOCAL ONLY: {exc}', flush=True)
    verify_candidate_sources()
    print(f'LOCAL BUILD AND NATIVE SELF-TESTS PASS: {bundle}', flush=True)
    print('DISTRIBUTION BLOCKED — no release ZIP or notarization', flush=True)

if __name__=='__main__':main()

"""Build Tcl/Tk 9.0.5 from the pinned sources on Windows x64 (temporary)."""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.github' / 'runtime.json'
SRC = ROOT / '.runtime' / 'tcltk905-src'
BUILD = ROOT / '.runtime' / 'tcltk905-build'
PREFIX = ROOT / '.runtime' / 'tcltk905-win'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch(entry):
    SRC.mkdir(parents=True, exist_ok=True)
    target = SRC / entry['file']
    if target.is_file() and digest(target) == entry['sha256']:
        return target
    print('download', entry['url'], flush=True)
    with urllib.request.urlopen(entry['url'], timeout=300) as response:
        target.write_bytes(response.read())
    actual = digest(target)
    if actual != entry['sha256']:
        raise SystemExit(f'checksum mismatch for {target}: {actual}')
    return target


def extract(archive, destination):
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    with tarfile.open(archive) as tar:
        tar.extractall(destination)


def vcvars():
    program_files = os.environ.get('ProgramFiles(x86)',
                                   r'C:\Program Files (x86)')
    vswhere = pathlib.Path(program_files) / 'Microsoft Visual Studio' / 'Installer' / 'vswhere.exe'
    if not vswhere.is_file():
        raise SystemExit('vswhere.exe not found')
    install = subprocess.check_output(
        [str(vswhere), '-latest', '-property', 'installationPath'],
        text=True).strip()
    bat = pathlib.Path(install) / 'VC' / 'Auxiliary' / 'Build' / 'vcvars64.bat'
    if not bat.is_file():
        raise SystemExit(f'vcvars64.bat not found under {install}')
    return bat


def run_build(call, workdir, tcl_dir):
    script = BUILD / 'build-step.bat'
    text = '\n'.join([
        '@echo on',
        f'call "{call}"',
        'if errorlevel 1 goto fail',
        'echo VCVARS_EXIT=0',
        f'cd /d "{workdir}"',
        'if errorlevel 1 goto fail',
        f'nmake /nologo /f makefile.vc OPTS=noembed '
        f'"INSTALLDIR={PREFIX}" "TCLDIR={tcl_dir}" release install',
        'if errorlevel 1 goto fail',
        'exit /b 0',
        ':fail',
        'set "rc=%errorlevel%"',
        'echo FAILED rc=%rc% 1>&2',
        'exit /b %rc%',
        '',
    ])
    script.write_bytes(text.replace('\n', '\r\n').encode('ascii'))
    print('build', workdir, 'script', text, flush=True)
    subprocess.run([os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/c',
                    'call', str(script)], check=True)


def inventory():
    files = []
    for base, dirs, names in os.walk(PREFIX):
        for name in sorted(names):
            low = name.lower()
            if low.endswith(('.dll', '.lib')) or 'tcl' in low or 'tk' in low:
                files.append(str(pathlib.Path(base, name).relative_to(PREFIX)))
    return files


def main():
    if sys.platform != 'win32':
        raise SystemExit('run on Windows x64')
    data = json.loads(RUNTIME.read_text(encoding='utf-8'))['tcltk']['macos']
    tcl_archive = fetch(data['tcl'])
    tk_archive = fetch(data['tk'])
    extract(tcl_archive, BUILD / 'tcl-src')
    extract(tk_archive, BUILD / 'tk-src')
    tcl_src=BUILD / 'tcl-src' / 'tcl9.0.5'
    tk_src=BUILD / 'tk-src' / 'tk9.0.5'
    call = vcvars()
    if PREFIX.exists():
        shutil.rmtree(PREFIX)
    PREFIX.mkdir(parents=True)
    run_build(call, tcl_src / 'win', tcl_src)
    run_build(call, tk_src / 'win', tcl_src)
    lib_count = sum(len(names) for base, dirs, names in os.walk(PREFIX / 'lib'))
    report = {'prefix': str(PREFIX), 'lib_files': lib_count,
              'files': inventory(),
              'sha256': {name: digest(PREFIX / name) for name in [
                  'bin/tcl90.dll', 'bin/tcl9tk90.dll', 'bin/zlib1.dll',
                  'bin/libtommath.dll', 'lib/tcl9.0/init.tcl',
                  'lib/tk9.0/tk.tcl'] if (PREFIX / name).is_file()}}
    print('BUILD_REPORT ' + json.dumps(report, ensure_ascii=False), flush=True)
    expected = ['bin/tcl90.dll', 'bin/tcl9tk90.dll', 'bin/zlib1.dll',
                'bin/libtommath.dll', 'lib/tcl9.0/init.tcl',
                'lib/tk9.0/tk.tcl', 'lib/dde1.4', 'lib/registry1.3']
    missing = [item for item in expected if not (PREFIX / item).exists()]
    print('EXPECTED_MISSING', missing, flush=True)
    if missing:
        raise SystemExit(f'missing runtime artifacts: {missing}')


main()

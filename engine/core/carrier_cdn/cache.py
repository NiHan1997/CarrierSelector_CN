"""Verified, atomic carrier-bundle cache.

Only original Apple-signed bytes are stored.  Every read re-checks the file
hashes and Apple signatures; a hash beside a mutable file is not trusted on its
own.  The layout includes device, build, hardware board, version and bundle name so board or
build variants cannot silently share an entry.
"""

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

from .errors import DynamicError, IntegrityError, OfflineCacheMiss
from .paths import ensure_private_dir
from .util import require, safe_child, sha256_file, board_component, device_component, version_component

MAX_FILE = 8 << 20
MAX_FILES = 4096


def _files(root: Path) -> dict[str, str]:
    root = Path(root)
    require(root.is_dir() and not root.is_symlink(), "Bundle missing")
    result = {}
    for path in sorted(root.rglob("*")):
        require(not path.is_symlink(), "Symlink in bundle")
        if path.is_dir():
            continue
        require(path.is_file(), "Unsupported bundle entry")
        require(path.stat().st_size <= MAX_FILE, "Bundle file too large")
        result[str(path.relative_to(root))] = sha256_file(path)
    require(result, "Empty bundle")
    require(len(result) <= MAX_FILES, "Too many bundle files")
    return result


def validate_bundle(path: Path, identifier: str, version: str) -> dict[str, str]:
    from tools.build_selector_ipcc import read_bundle, verify_apple_signatures

    path = Path(path)
    try:
        files, info = read_bundle(path)
        groups = verify_apple_signatures(files)
    except Exception as exc:
        detail = " ".join(str(exc).split())[:300] or type(exc).__name__
        raise IntegrityError(f"Apple signature validation failed: {detail}") from exc
    require(str(info.get("CFBundleIdentifier")) == identifier, "Bundle identifier mismatch")
    require(str(info.get("CFBundleVersion")) == version, "Bundle version mismatch")
    require(isinstance(groups, dict) and "common" in groups, "Missing common Apple signature")
    return groups


class BundleCache:
    def __init__(self, root: Path):
        self.root = ensure_private_dir(Path(root))

    def entry_dir(self, device: str, build: str, version: str, bundle: str, *, hardware: str) -> Path:
        return safe_child(self.root, device, build, board_component(hardware), version, bundle + ".entry")

    def entry(self, device: str, build: str, version: str, bundle: str, *, hardware: str) -> Path:
        return safe_child(self.entry_dir(device, build, version, bundle, hardware=hardware), bundle)

    def metadata_path(self, device: str, build: str, version: str, bundle: str, *, hardware: str) -> Path:
        return safe_child(self.entry_dir(device, build, version, bundle, hardware=hardware), "metadata.json")

    def invalidate(self, device: str, build: str, version: str, bundle: str, *, hardware: str) -> bool:
        """Remove a damaged entry so an online fetch can repair it."""
        target = self.entry_dir(device, build, version, bundle, hardware=hardware)
        if not target.exists() or target.is_symlink():
            return False
        if not target.is_dir():
            return False
        shutil.rmtree(target)
        return True

    def find_identities(self, identifier: str, version: str, *,
                        device: str | None = None, hardware: str | None = None) -> list[Path]:
        """Return verified carrier identities, optionally within one exact device/board.

        UPDATE must not compare packages from other boards. A damaged matching
        scoped entry is an explicit error, not evidence that the version is absent.
        The unscoped legacy inventory keeps its existing behavior.
        """
        scoped = device is not None or hardware is not None
        if scoped and (not device or not hardware):
            raise IntegrityError("Exact device and board are required for scoped cache lookup")
        board = board_component(hardware) if scoped else None
        entry_name = identifier.removeprefix("com.apple.") + ".bundle.entry"
        if scoped:
            device = device_component(device)
            version = version_component(version)
            base = safe_child(self.root, device)
            if not base.is_dir():
                return []
            # An entry directory for this carrier without a readable metadata
            # file is a damaged package, not an absent one: the glob below
            # would simply not see it and the lookup would fall back to an
            # older release.
            for entry in sorted(base.glob(f"*/{board}/{version}/*.entry")):
                if entry.name != entry_name:
                    continue
                metadata = entry / "metadata.json"
                if entry.is_symlink() or not entry.is_dir() or metadata.is_symlink() or not metadata.is_file():
                    raise IntegrityError("Recovery cache entry is missing usable metadata")
            metadata_paths = base.glob(f"*/{board}/{version}/*.entry/metadata.json")
        else:
            metadata_paths = self.root.rglob("metadata.json")
        matches = []
        for metadata in sorted(metadata_paths):
            # Only an entry for THIS carrier can prove or contradict the
            # package's presence. Another carrier's damaged entry inside the
            # same version scope says nothing about this identity.
            matching_entry = scoped and metadata.parent.name == entry_name
            try:
                if metadata.is_symlink():
                    raise OSError("Cache metadata is a symlink")
                record = json.loads(metadata.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                if matching_entry:
                    raise IntegrityError("Invalid metadata for the matching recovery package") from exc
                continue
            if (not isinstance(record, dict)
                    or record.get("identifier") != identifier
                    or record.get("version") != version):
                # A damaged entry for this exact carrier must fail closed: an
                # empty or mislabelled record is not evidence that the package
                # is absent.
                if matching_entry:
                    raise IntegrityError("Damaged metadata for the matching recovery package")
                continue
            fields = ("device", "build", "hardware", "bundle")
            if not all(isinstance(record.get(field), str) for field in fields):
                if matching_entry:
                    raise IntegrityError("Incomplete metadata for the matching recovery package")
                continue
            if scoped and (record["device"] != device or record["hardware"] != board
                           or metadata != self.metadata_path(device, record["build"], version,
                                                            record["bundle"], hardware=board)):
                raise IntegrityError("Recovery cache identity mismatch")
            try:
                matches.append(self.get(record["device"], record["build"], version,
                                        record["bundle"], identifier,
                                        hardware=record["hardware"]))
            except (DynamicError, OSError):
                if scoped:
                    raise
                continue
        return matches

    def find_identity(self, identifier: str, version: str) -> Path | None:
        """Find exactly one verified package by carrier identity."""
        matches = self.find_identities(identifier, version)
        return matches[0] if len(matches) == 1 else None

    def get(self, device: str, build: str, version: str, bundle: str, identifier: str, *, hardware: str) -> Path:
        target = self.entry(device, build, version, bundle, hardware=hardware)
        metadata = self.metadata_path(device, build, version, bundle, hardware=hardware)
        if not target.is_dir() or not metadata.is_file():
            raise OfflineCacheMiss("Bundle is not cached")
        if metadata.is_symlink():
            raise IntegrityError("Cache metadata is a symlink")
        try:
            record = json.loads(metadata.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise IntegrityError("Invalid cache metadata") from exc
        if not isinstance(record, dict) or not isinstance(record.get("files"), dict):
            raise IntegrityError("Invalid cache metadata")
        expected = {
            "device": device, "build": build, "hardware": board_component(hardware), "version": version,
            "bundle": bundle, "identifier": identifier,
        }
        for key, value in expected.items():
            if record.get(key) != value:
                raise IntegrityError("Cache identity mismatch: " + key)
        try:
            hashes = _files(target)
        except DynamicError as exc:
            raise IntegrityError("Cached file hash mismatch") from exc
        if hashes != record.get("files"):
            raise IntegrityError("Cached file hash mismatch")
        validate_bundle(target, identifier, version)
        return target

    def put(self, source: Path, device: str, build: str, version: str,
            bundle: str, identifier: str, source_url: str, *, hardware: str) -> Path:
        source = Path(source)
        require(not source.is_symlink() and source.is_dir(), "Source bundle missing")
        groups = validate_bundle(source, identifier, version)
        expected = _files(source)
        destination = self.entry_dir(device, build, version, bundle, hardware=hardware)
        if destination.exists():
            try:
                return self.get(device, build, version, bundle, identifier, hardware=hardware)
            except (DynamicError, IntegrityError, OfflineCacheMiss):
                # An interrupted previous put may have left a directory
                # without metadata.  A fresh verified entry repairs it.
                shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=destination.parent) as staging:
            stage = Path(staging) / (bundle + ".entry")
            stage.mkdir(mode=0o700)
            copied = stage / bundle
            shutil.copytree(source, copied, symlinks=False)
            require(_files(copied) == expected, "Copy hash mismatch")
            validate_bundle(copied, identifier, version)
            record = {
                "format": 1,
                "device": device,
                "build": build,
                "hardware": board_component(hardware),
                "version": version,
                "bundle": bundle,
                "identifier": identifier,
                "source_url": source_url,
                "signature_groups": sorted(groups),
                "files": expected,
            }
            (stage / "metadata.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            try:
                # One atomic rename publishes bundle + metadata together.
                stage.rename(destination)
            except OSError as exc:
                raise IntegrityError("Could not commit cache entry") from exc
        return self.get(device, build, version, bundle, identifier, hardware=hardware)

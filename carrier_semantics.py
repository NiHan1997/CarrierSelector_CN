"""Effective carrier-bundle semantics and conservative update comparison.

This module reads already-verified bundles only.  It never touches a phone.
The comparison is deliberately conservative: removal or change of a known
functional setting, or any difference under an unknown top-level key, blocks
an update; additive changes are reported but do not block.
"""
from __future__ import annotations
import base64
import datetime as _datetime
import plistlib
from pathlib import Path

IGNORED_PATHS = {
    "CFBundleIdentifier", "CFBundleVersion", "CFBundleName", "CFBundleDisplayName",
    "CarrierName", "SupportedSIMs", "DerPriFileVersion",
}
KNOWN_ROOTS = {
    "apns", "IMSConfig", "TechSettings", "CarrierSettings", "DataMode", "5G", "NR",
    "VoLTE", "VoWiFi", "WiFiCalling", "IMS", "Tethering", "PersonalHotspot",
    "MMS", "APN",
}
SAFE_ADDITION_PREFIXES = (
    "AllowedServicesTypeMaskOnInternet",
    "CarrierEntitlements.",
    "PhoneAccountTransfer.",
    "PushSettings.",
    "apns[",
    "IMSConfig.VoLTE",
)
CRITICAL_TOKENS = (
    "apn", "mms", "ims", "imsconfig", "volte", "vowifi", "wifi", "calling",
    "5g", "nr", "tether", "hotspot", "datamode", "signal", "carrier",
    "techsettings", "ike", "proposal",
)


def _plain(value):
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, bytes):
        return {"__bytes__": base64.b64encode(value).decode("ascii")}
    if isinstance(value, _datetime.datetime):
        return {"__datetime__": value.isoformat()}
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _merge(base, update):
    if isinstance(base, dict) and isinstance(update, dict):
        result = dict(base)
        for key, value in update.items():
            result[key] = _merge(base.get(key), value) if key in base else value
        return result
    return update


def effective_settings(bundle: Path, hardware: str) -> dict:
    """Read carrier.plist merged with the override for this exact board."""
    bundle = Path(bundle)
    base = plistlib.loads((bundle / "carrier.plist").read_bytes())
    if not isinstance(base, dict):
        raise ValueError("carrier.plist root is not a dictionary")
    board = str(hardware or "").casefold().removesuffix("ap")
    for override in sorted(bundle.glob("overrides_*.plist")):
        name = override.name.removeprefix("overrides_").removesuffix(".plist")
        boards = {part.casefold().removesuffix("ap") for part in name.split("_")}
        if board in boards:
            value = plistlib.loads(override.read_bytes())
            if isinstance(value, dict):
                base = _merge(base, value)
            # Merge every matching override; do not stop at the first file.
    return _plain(base)


def _flatten(value, prefix="") -> dict[str, object]:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if path in IGNORED_PATHS:
                continue
            result.update(_flatten(item, path))
        if not result and prefix:
            # Preserve the distinction between an empty object and an absent key.
            result[prefix] = {"__empty_dict__": True}
        return result
    if isinstance(value, list):
        result = {}
        for index, item in enumerate(value):
            result.update(_flatten(item, f"{prefix}[{index}]"))
        if not result and prefix:
            result[prefix] = {"__empty_list__": True}
        return result
    return {prefix: value}


def _same_value(old, new) -> bool:
    # plist distinguishes booleans, integers and floats even where Python's
    # equality does not (True == 1).  A type change is functional.
    return type(old) is type(new) and old == new


def _additive_mask(path: str, old, new) -> bool:
    # APN type-mask bits are capability flags: adding a bit is not a
    # regression; removing any previously present bit remains blocking.
    return (path.endswith("type-mask") and isinstance(old, int) and isinstance(new, int)
            and not isinstance(old, bool) and not isinstance(new, bool)
            and (new & old) == old)


def _critical(path: str) -> bool:
    lowered = path.casefold()
    return any(token in lowered for token in CRITICAL_TOKENS)


def _known_root(path: str) -> bool:
    root = path.split(".", 1)[0].split("[", 1)[0]
    return root in KNOWN_ROOTS


def compare_effective(current: dict, candidate: dict) -> dict[str, list[str]]:
    """Return concrete changes and blockers.

    A critical/functional value may be added, but its removal or modification
    blocks.  A difference under an unknown top-level key blocks because its
    functional meaning cannot be established.  Non-critical differences are
    reported to the user and do not block.
    """
    left, right = _flatten(_plain(current)), _flatten(_plain(candidate))
    changes: list[str] = []
    blockers: list[str] = []
    for path in sorted(set(left) | set(right)):
        if path in left and path in right and _same_value(left[path], right[path]):
            continue
        if path not in right and isinstance(left.get(path), dict) and (
                "__empty_dict__" in left[path] or "__empty_list__" in left[path]):
            # An empty container may become a populated container of the SAME
            # type only.  [] -> {} or {} -> [] is a structural change and must
            # keep blocking.
            child_prefix = path + ("[" if "__empty_list__" in left[path] else ".")
            if any(other.startswith(child_prefix) for other in right):
                continue
        if path not in left:
            change = f"добавлено: {path} = {right[path]!r}"
            changes.append(change)
            # Only explicitly classified metadata/additive APN entries are
            # safe.  Any other new functional path remains a blocker.
            if any(path.startswith(prefix) for prefix in SAFE_ADDITION_PREFIXES):
                continue
            if not _known_root(path):
                blockers.append(f"неизвестное функциональное изменение: {change}")
            else:
                blockers.append(f"неклассифицированное функциональное добавление: {change}")
            continue
        if path not in right:
            change = f"удалено: {path} (было {left[path]!r})"
        else:
            change = f"изменено: {path}: {left[path]!r} → {right[path]!r}"
        changes.append(change)
        if path in right and _additive_mask(path, left[path], right[path]):
            continue
        if _critical(path) or not _known_root(path):
            blockers.append(("регрессия: " if _critical(path) else "неизвестное функциональное изменение: ") + change)
    return {"changes": changes, "blockers": blockers}


def compare_bundles(current: Path, candidate: Path, hardware: str) -> dict[str, list[str]]:
    """Compare two verified bundle directories with effective board overrides."""
    return compare_effective(effective_settings(current, hardware),
                             effective_settings(candidate, hardware))


def bundle_digest(bundle: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    for path in sorted(Path(bundle).rglob("*")):
        if path.is_file() and not path.is_symlink():
            digest.update(path.relative_to(bundle).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
    return digest.hexdigest()

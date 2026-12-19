"""Metadata-only dynamic carrier index.

This module never reads or downloads a full carrier bundle.  It ranks index
rows from their override groups and optional supported-device metadata, which
is the same distinction the embedded catalog uses: common settings, exact
board overrides, or overrides for another board.
"""

import hashlib
import re
from pathlib import Path
from typing import Iterable

from .errors import IndexError
from .util import board_component, require, safe_child

FORMAT = 1
EXACT = 400
COMMON = 300
ADVISORY_MISS = 150
OTHER_BOARD = 50


def _as_version(value: object) -> tuple[int, ...]:
    text = str(value or "")
    if not re.fullmatch(r"\d+(?:\.\d+)*", text):
        return ()
    return tuple(int(part) for part in text.split("."))


def _groups(row: dict) -> list[tuple[str, ...]]:
    value = row.get("override_groups")
    if not isinstance(value, list):
        return []
    result = []
    for group in value:
        if isinstance(group, (list, tuple)):
            boards = tuple(str(item).casefold().removesuffix("ap") for item in group)
        else:
            boards = tuple(str(group).casefold().removesuffix("ap").split("_"))
        boards = tuple(item for item in boards if item)
        if boards:
            result.append(boards)
    return result


def _supported(row: dict) -> set[str]:
    value = row.get("supported_devices")
    if not isinstance(value, list):
        return set()
    return {str(item).casefold() for item in value if isinstance(item, str)}


def compatibility(row: dict, overview: dict | None) -> tuple[int, str]:
    """Return (score, human-readable reason) without touching a bundle."""
    if not overview:
        return 100, "плата iPhone не определена"
    hardware = str(overview.get("hardware", ""))
    product = str(overview.get("product", ""))
    try:
        board = board_component(hardware)
    except Exception:
        return OTHER_BOARD, "плата iPhone не определена"
    groups = _groups(row)
    supported = {item.removesuffix("ap") for item in _supported(row)}
    if any(board in group for group in groups):
        return EXACT, f"точные настройки {board}"
    if groups:
        return OTHER_BOARD, "общие настройки; override только для других плат"
    if supported and board not in supported and product.casefold() not in {
        item.casefold() for item in _supported(row)
    }:
        return ADVISORY_MISS, "общий профиль; плата не перечислена в справочном списке"
    return COMMON, "универсальные общие настройки"


def _resolved_aliases(data: dict) -> dict[str, str]:
    value = data.get("resolved_aliases")
    if isinstance(value, dict):
        return {str(key): str(target) for key, target in value.items() if isinstance(target, str)}
    aliases = data.get("aliases")
    if not isinstance(aliases, dict):
        return {}
    result = {}
    for name, target in aliases.items():
        text = str(target)
        if "/" in text:
            text = text.rsplit("/", 1)[-1]
        if text.endswith(".bundle"):
            result[str(name)] = text
    return result


def load_index(path: Path) -> dict:
    from .util import read_json

    data = read_json(Path(path), max_bytes=16 << 20)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise IndexError("Unsupported dynamic index format")
    if not (isinstance(data.get("device"), str) and data["device"].startswith("iPhone")):
        raise IndexError("Invalid index device")
    if not (isinstance(data.get("build"), str) and data["build"]):
        raise IndexError("Invalid index build")
    if not isinstance(data.get("ios"), (str, int, float)):
        raise IndexError("Invalid index iOS")
    profiles = data.get("profiles")
    if not (isinstance(profiles, dict) and profiles):
        raise IndexError("Empty dynamic index")
    if len(profiles) > 5000:
        raise IndexError("Dynamic index is too large")
    if "channel" in data and str(data["channel"]) not in ("stable", "beta", "rc"):
        raise IndexError("Invalid dynamic channel")
    usable = 0
    for name, row in profiles.items():
        if not isinstance(name, str) or not isinstance(row, dict):
            raise IndexError("Malformed dynamic index profile")
        bundle = str(row.get("bundle") or name)
        if bundle.startswith("._") or not bundle.endswith(".bundle"):
            continue
        if (not isinstance(row.get("identifier"), str)
                or not row["identifier"].startswith("com.apple.")
                or not re.fullmatch(r"\d+(?:\.\d+)*", str(row.get("version", "")))):
            raise IndexError("Malformed dynamic index profile")
        usable += 1
    if not usable:
        raise IndexError("Empty dynamic index")
    return data


def entries(data: dict) -> Iterable[tuple[str, dict]]:
    profiles = data["profiles"]
    for name in sorted(profiles, key=str.casefold):
        row = profiles[name]
        if not isinstance(row, dict):
            continue
        bundle = str(row.get("bundle") or name)
        if not bundle.endswith(".bundle") or bundle.startswith("._"):
            continue
        if not str(row.get("identifier", "")).startswith("com.apple."):
            continue
        if not re.fullmatch(r"\d+(?:\.\d+)*", str(row.get("version", ""))):
            continue
        yield bundle, row


def _virtual_path(data: dict, bundle: str, version: str) -> str:
    return f"cdn/{data['device']}/{data['build']}/{board_component(data['hardware'])}/{version}/{bundle}"


def make_profile(data: dict, bundle: str, row: dict, overview: dict | None) -> dict:
    version = str(row["version"])
    identifier = str(row["identifier"])
    name = str(row.get("name") or bundle.removesuffix(".bundle"))
    public = row.get("public_name")
    suffix = f" · {public}" if isinstance(public, str) and public and public.casefold() not in name.casefold() else ""
    score, reason = compatibility(row, overview)
    relative = _virtual_path(data, bundle, version)
    key_hash = hashlib.sha256(relative.encode()).hexdigest()[:12]
    files = row.get("files") if isinstance(row.get("files"), list) else []
    return {
        "key": "cdn-" + key_hash,
        "path": relative,
        "identifier": identifier,
        "version": version,
        "label": f"{name} {version}{suffix}",
        "legacy": False,
        "ios": str(data.get("ios", "")),
        "primary_release": True,
        "source_priority": 50,
        "compatibility_score": score,
        "compatibility": reason,
        "has_modem": any(str(item).endswith(".der.pri") for item in files),
        "channel": str(data.get("channel", "stable")),
        "build": str(data.get("build", "")),
        "cdn": {
            "device": data["device"],
            "build": data["build"],
            "version": version,
            "bundle": bundle,
            "index_ios": str(data.get("ios", "")),
            "hardware": board_component(data["hardware"]),
            "source_url": str(data.get("source_url", "") or ""),
        },
    }


def profile_rows(data: dict, overview: dict | None) -> list[dict]:
    return [make_profile(data, bundle, row, overview) for bundle, row in entries(data)]


def native_bundle(data: dict, line: dict) -> str | None:
    mcc = str(line.get("mcc", ""))
    mnc = str(line.get("mnc", ""))
    if not mcc.isdigit() or not mnc.isdigit():
        return None
    codes = list(dict.fromkeys([mcc + mnc, mcc + mnc.zfill(2), mcc + mnc.zfill(3)]))
    resolved = _resolved_aliases(data)
    numeric = data.get("numeric_aliases")
    if isinstance(numeric, dict):
        for code in codes:
            target = numeric.get(code)
            if isinstance(target, str):
                resolved.setdefault(code, target)
    profiles = data["profiles"]
    for code in codes:
        target = resolved.get(code)
        if target in profiles:
            return target
    return None


def native_profile(data: dict, line: dict, overview: dict | None = None) -> dict | None:
    bundle = native_bundle(data, line)
    if bundle is None:
        return None
    row = data["profiles"].get(bundle)
    if not isinstance(row, dict):
        return None
    return make_profile(data, bundle, row, overview or line)


def native_version(data: dict, identifier: str) -> str | None:
    versions = [str(row["version"]) for _, row in entries(data)
                if str(row.get("identifier")) == identifier]
    return max(versions, key=_as_version) if versions else None

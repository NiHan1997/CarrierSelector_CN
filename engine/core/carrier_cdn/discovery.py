"""AppleDB firmware discovery by exact device, iOS version and build.

Third-party services are used only to discover firmware records.  Carrier
bundles themselves are always fetched from an allowlisted Apple HTTPS host.
"""

import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .errors import DynamicError, IntegrityError, NetworkError
from .http import request_json
from .paths import cdn_data_root, ensure_private_dir
from .util import atomic_write_json, read_json, require

APPLE_DB_URL = (
    "https://raw.githubusercontent.com/"
    "littlebyteorg/appledb/gh-pages/ios/iOS/main.json"
)
IPSW_HOST = "updates.cdn-apple.com"
MAX_INDEX = 64 << 20


_IOS_VERSION_RE = re.compile(
    r"^(\d+(?:\.\d+)*)(?: (?:beta(?: \d+)?|RC(?: \d+)?|GM)| \([a-z]\))?$",
    re.IGNORECASE,
)


def canonical_ios_version(value: object) -> str:
    """Numeric iOS version used by Apple manifests and cache indexes."""
    match = re.match(r"^(\d+(?:\.\d+)*)", str(value or "").strip())
    return match.group(1) if match else ""


def valid_ios_version_label(value: object) -> bool:
    """Accept stable versions and AppleDB beta/RC/GM/rapid-security labels."""
    return isinstance(value, str) and _IOS_VERSION_RE.fullmatch(value.strip()) is not None


def _version_tuple(value: object) -> tuple[int, ...]:
    version = canonical_ios_version(value)
    if not version:
        return ()
    return tuple(int(part) for part in version.split("."))


def _channel(item: dict) -> str:
    version = str(item.get("version", "")).casefold()
    if item.get("rc") or re.search(r"\brc\b|release candidate", version):
        return "rc"
    if item.get("beta") or "beta" in version:
        return "beta"
    return "stable"


def _device_map(value: object) -> list[str]:
    """Return an exact list of device identifiers; reject string substring matches."""
    if not isinstance(value, (list, tuple, set, frozenset)):
        return []
    return [item for item in value if isinstance(item, str)]


def valid_ipsw_url(url: str, device: str, build: str) -> bool:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except (TypeError, ValueError):
        return False
    if (parsed.scheme != "https" or parsed.hostname != IPSW_HOST
            or parsed.username or parsed.password or port not in (None, 443)
            or parsed.query or parsed.fragment):
        return False
    path = unquote(parsed.path)
    if ".." in path.split("/") or not all(part for part in path.split("/")[1:]):
        return False
    filename = path.rsplit("/", 1)[-1]
    match = re.fullmatch(r"(.+)_([^_]+)_([^_]+)_Restore\.ipsw", filename)
    if not match:
        return False
    devices, version, found_build = match.groups()
    identifiers = re.findall(r"iPhone\d+,\d+", devices)
    return device in identifiers and found_build == build


def valid_ota_url(url: str) -> bool:
    """Apple OTA asset URLs have no device/build in the filename.

    Their exact device/build association comes from the AppleDB record.  Only
    allow the same Apple CDN host, HTTPS, a .zip path, and no credentials,
    query or fragment; reject traversal-like path segments.
    """
    try:
        parsed = urlsplit(str(url or ""))
        port = parsed.port
    except (TypeError, ValueError):
        return False
    if (parsed.scheme != "https" or parsed.hostname != IPSW_HOST
            or parsed.username or parsed.password or port not in (None, 443)
            or parsed.query or parsed.fragment):
        return False
    path = unquote(parsed.path)
    if not path.lower().endswith(".zip") or ".." in path.split("/"):
        return False
    return all(part for part in path.split("/")[1:])


class Discovery:
    def __init__(self, root: Path | None = None):
        import os
        base = ensure_private_dir(Path(root or os.environ.get(
            "CARRIER_CDN_METADATA_ROOT", cdn_data_root() / "metadata"
        )))
        self.index_path = base / "ios-index.json"
        self.state_path = base / "http-state.json"

    def _cached(self):
        data = read_json(self.index_path, max_bytes=MAX_INDEX)
        require(isinstance(data, list) and data, "Invalid AppleDB cache")
        return data

    def load(self, *, offline: bool = False):
        if offline:
            if not self.index_path.is_file():
                raise DynamicError("AppleDB index is not cached")
            return self._cached()
        headers = {}
        if self.index_path.is_file() and self.state_path.is_file():
            try:
                state = read_json(self.state_path, max_bytes=1 << 20)
            except IntegrityError:
                state = {}
            if isinstance(state, dict) and state.get("url") == APPLE_DB_URL:
                if state.get("etag"):
                    headers["If-None-Match"] = str(state["etag"])
                if state.get("last_modified"):
                    headers["If-Modified-Since"] = str(state["last_modified"])
        try:
            data, response = request_json(
                APPLE_DB_URL, headers=headers, max_bytes=MAX_INDEX, timeout=180
            )
        except Exception as exc:
            import urllib.error
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 304:
                return self._cached()
            # A metadata outage (network failure, rate limit or server error)
            # must not discard a previously verified cache: Apple's own CDN
            # may still be available for package downloads.
            unavailable = (
                isinstance(exc, NetworkError)
                or (isinstance(exc, urllib.error.HTTPError)
                    and (exc.code == 429 or 500 <= exc.code < 600))
            )
            if unavailable and self.index_path.is_file():
                return self._cached()
            raise
        require(isinstance(data, list) and data, "Invalid AppleDB response")
        atomic_write_json(self.index_path, data)
        atomic_write_json(self.state_path, {
            "url": APPLE_DB_URL,
            "etag": response.get("ETag"),
            "last_modified": response.get("Last-Modified"),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        })
        return data

    @staticmethod
    def records(index: list, device: str) -> list[dict]:
        today = datetime.now(timezone.utc).date().isoformat()
        records = []
        for item in index:
            if not isinstance(item, dict) or item.get("osStr") != "iOS":
                continue
            build = str(item.get("build", ""))
            version = str(item.get("version", "")).strip()
            released = str(item.get("released", ""))
            if not build or not _version_tuple(version):
                continue
            if re.search(r"(?i)\b(?:sdk|simulator)\b", version):
                continue
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", released) or released > today:
                continue
            urls = set()
            ota_urls = set()
            for source in item.get("sources", []):
                if not isinstance(source, dict):
                    continue
                source_type = str(source.get("type", "")).casefold()
                if source_type == "ipsw":
                    if device not in _device_map(source.get("deviceMap")):
                        continue
                    for link in source.get("links", []):
                        if not isinstance(link, dict) or link.get("active") is False:
                            continue
                        url = str(link.get("url", ""))
                        if valid_ipsw_url(url, device, build):
                            urls.add(url)
                elif source_type in ("ota", "ota-update"):
                    if "deviceMap" in source:
                        mapped = _device_map(source.get("deviceMap"))
                    else:
                        mapped = _device_map(item.get("deviceMap"))
                    if device not in mapped:
                        continue
                    for link in source.get("links", []):
                        if not isinstance(link, dict) or link.get("active") is False:
                            continue
                        url = str(link.get("url", ""))
                        if valid_ota_url(url):
                            ota_urls.add(url)
            device_links = (item.get("devices") or {}).get(device)
            if isinstance(device_links, str):
                if valid_ota_url(device_links):
                    ota_urls.add(device_links)
            elif isinstance(device_links, dict):
                for key in ("ota", "ota_url"):
                    value = device_links.get(key)
                    values = value if isinstance(value, (list, tuple)) else [value]
                    for candidate in values:
                        text = str(candidate or "")
                        if valid_ota_url(text):
                            ota_urls.add(text)
            if urls or ota_urls:
                records.append({
                    "device": device, "version": version, "base_version": canonical_ios_version(version),
                    "build": build, "released": released, "channel": _channel(item),
                    "urls": sorted(urls),
                    "ota_urls": sorted(ota_urls),
                    "ota": bool(ota_urls),
                })
        return sorted(records, key=lambda row: (
            _version_tuple(row["version"]),
            {"beta": 0, "rc": 1, "stable": 2}[row["channel"]],
            row["released"],
        ), reverse=True)

    def find(self, device: str, build: str, version: str | None = None,
             *, offline: bool = False) -> dict:
        records = self.records(self.load(offline=offline), device)
        matches = [row for row in records if row["build"] == build]
        if version:
            wanted = _version_tuple(version)
            matches = [row for row in matches if _version_tuple(row["version"]) == wanted]
        if len(matches) != 1:
            raise DynamicError("Exact firmware build/version was not found")
        return matches[0]

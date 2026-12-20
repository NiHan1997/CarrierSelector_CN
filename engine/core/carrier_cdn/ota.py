"""Selective reader and extractor for Apple OTA carrier-bundle assets.

Apple publishes some firmware releases only as OTA ZIP assets.  The ZIP holds
PBZX-compressed Apple Archive (YAA) payloads; carrier bundles live in the first
lexicographic payload slice alongside hardlink metadata in ``links.txt``.  This
module reads the ZIP central directory and only the members needed for carrier
bundles, verifies their ZIP CRC, decodes PBZX/YAA, resolves hardlinks, and
makes every extracted file pass the normal Apple carrier-signature checks.
Partial/delta OTA assets that omit unchanged bundle files are rejected
explicitly instead of producing an incomplete package.
"""

from __future__ import annotations

import hashlib
import lzma
import plistlib
import re
import struct
import tempfile
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path

from .discovery import valid_ota_url
from .errors import DynamicError, IntegrityError
from .http import apple_open
from .util import board_component, bundle_component, require, safe_child

BASE_PATH = "/System/Library/Carrier Bundles/iPhone/"
CARRIER_PREFIX = "System/Library/Carrier Bundles/iPhone/"
PAYLOAD_MEMBER = "AssetData/payloadv2/payload.000"
LINKS_MEMBER = "AssetData/payloadv2/links.txt"
INFO_MEMBER = "AssetData/Info.plist"
MAX_OTA_SIZE = 32 << 30
MAX_RANGE = 4 << 20
MAX_TRANSFER = 256 << 20
MAX_MEMBERS = 100000
MAX_CENTRAL = 32 << 20
MAX_PAYLOAD = 128 << 20
MAX_DECODED = 512 << 20
MAX_LINKS = 32 << 20
MAX_BUNDLE_FILES = 4096
MAX_BUNDLE_FILE = 8 << 20
MAX_BUNDLE_TOTAL = 16 << 20


@dataclass(frozen=True)
class ZipMember:
    name: str
    method: int
    crc: int
    compressed_size: int
    file_size: int
    offset: int


class OTARange:
    """Range reader restricted to one exact Apple OTA asset URL."""

    def __init__(self, url: str):
        require(valid_ota_url(url), "Invalid OTA URL")
        self.url = url
        self.requests = 0
        self.transferred = 0
        with apple_open(url, headers={"Range": "bytes=0-0"}, timeout=60) as response:
            require(response.status == 206, "OTA server ignored Range")
            content_range = response.headers.get("Content-Range", "")
            match = re.fullmatch(r"bytes 0-0/(\d+)", content_range)
            require(match is not None, "Invalid Content-Range")
            self.length = int(match.group(1))
            self.etag = response.headers.get("ETag")
        require(0 < self.length <= MAX_OTA_SIZE, "Invalid OTA size")

    def read(self, offset: int, size: int) -> bytes:
        require(0 <= offset <= self.length and 0 <= size <= self.length - offset,
                "OTA range outside file")
        result = bytearray()
        position = offset
        remaining = size
        while remaining:
            chunk = min(remaining, MAX_RANGE)
            require(self.transferred + chunk <= MAX_TRANSFER, "OTA transfer budget exceeded")
            end = position + chunk - 1
            headers = {"Range": f"bytes={position}-{end}"}
            if self.etag and not self.etag.startswith("W/"):
                headers["If-Match"] = self.etag
            with apple_open(self.url, headers=headers, timeout=120) as response:
                require(response.status == 206, "OTA server ignored Range")
                require(response.headers.get("Content-Range") ==
                        f"bytes {position}-{end}/{self.length}", "Invalid Content-Range")
                data = response.read(chunk + 1)
            require(len(data) == chunk, "Short OTA range")
            result.extend(data)
            position += chunk
            remaining -= chunk
            self.requests += 1
            self.transferred += chunk
        return bytes(result)

    def close(self) -> None:
        return None


def _zip64_eocd(remote: OTARange) -> tuple[int, int, int]:
    tail_size = min(remote.length, 1 << 17)
    tail_start = remote.length - tail_size
    tail = remote.read(tail_start, tail_size)
    eocd = tail.rfind(b"PK\x05\x06")
    require(eocd >= 0 and eocd + 22 <= len(tail), "OTA ZIP end record not found")
    fields = struct.unpack_from("<4sHHHHIIH", tail, eocd)
    _, disk, cd_disk, entries_disk, entries_total, cd_size, cd_offset, _ = fields
    if entries_total != 0xFFFF and cd_size != 0xFFFFFFFF and cd_offset != 0xFFFFFFFF:
        require(disk == 0 and cd_disk == 0 and entries_disk == entries_total,
                "Multi-disk ZIP is not supported")
        return entries_total, cd_size, cd_offset
    locator = tail.rfind(b"PK\x06\x07", 0, eocd)
    require(locator >= 0 and locator + 20 <= eocd, "ZIP64 locator not found")
    _, disk_number, record_offset, total_disks = struct.unpack_from("<4sIQI", tail, locator)
    require(disk_number == 0 and total_disks == 1, "Multi-disk ZIP is not supported")
    require(0 < record_offset <= remote.length - 56, "Invalid ZIP64 record offset")
    record = remote.read(record_offset, 56)
    magic, _, _, _, disk, cd_disk, entries_disk, entries_total, cd_size, cd_offset = \
        struct.unpack_from("<4sQHHIIQQQQ", record, 0)
    require(magic == b"PK\x06\x06", "Invalid ZIP64 end record")
    require(disk == 0 and cd_disk == 0 and entries_disk == entries_total,
            "Multi-disk ZIP is not supported")
    require(entries_total <= MAX_MEMBERS and cd_size <= MAX_CENTRAL
            and cd_offset + cd_size <= remote.length, "Invalid ZIP64 directory")
    return entries_total, cd_size, cd_offset


class OTAZip:
    def __init__(self, remote: OTARange):
        self.remote = remote
        self._members: dict[str, ZipMember] | None = None

    def _parse_directory(self) -> dict[str, ZipMember]:
        entries, cd_size, cd_offset = _zip64_eocd(self.remote)
        require(entries <= MAX_MEMBERS and cd_size <= MAX_CENTRAL
                and cd_offset + cd_size <= self.remote.length, "Invalid ZIP directory")
        directory = self.remote.read(cd_offset, cd_size)
        members: dict[str, ZipMember] = {}
        position = 0
        for _ in range(entries):
            require(position + 46 <= len(directory)
                    and directory[position:position + 4] == b"PK\x01\x02",
                    "Invalid ZIP central directory")
            (_, _, _, flags, method, _, _, crc, compressed, size, name_length,
             extra_length, comment_length, disk, _, _, offset) = struct.unpack_from(
                "<IHHHHHHIIIHHHHHII", directory, position)
            name_bytes = directory[position + 46:position + 46 + name_length]
            extra = directory[position + 46 + name_length:
                               position + 46 + name_length + extra_length]
            position += 46 + name_length + extra_length + comment_length
            try:
                name = name_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise IntegrityError("Invalid ZIP member name") from exc
            require(flags & 1 == 0, "Encrypted ZIP member")
            require(name and not name.startswith("/") and "\x00" not in name
                    and "\\" not in name and ":" not in name
                    and ".." not in name.split("/") and "" not in name.split("/")[:-1],
                    "Unsafe ZIP member name")
            if (compressed == 0xFFFFFFFF or size == 0xFFFFFFFF or offset == 0xFFFFFFFF):
                cursor = 0
                while cursor + 4 <= len(extra):
                    header_id, header_size = struct.unpack_from("<HH", extra, cursor)
                    cursor += 4
                    if header_id == 1:
                        values = []
                        if size == 0xFFFFFFFF:
                            values.append(("size", struct.unpack_from("<Q", extra, cursor + len(values) * 8)[0]))
                        if compressed == 0xFFFFFFFF:
                            values.append(("compressed", struct.unpack_from("<Q", extra, cursor + len(values) * 8)[0]))
                        if offset == 0xFFFFFFFF:
                            values.append(("offset", struct.unpack_from("<Q", extra, cursor + len(values) * 8)[0]))
                        for key, value in values:
                            if key == "size":
                                size = value
                            elif key == "compressed":
                                compressed = value
                            else:
                                offset = value
                        break
                    cursor += header_size
            require(disk in (0, 0xFFFF) and method in (0, 8), "Unsupported ZIP member")
            require(0 <= offset < self.remote.length and size <= MAX_OTA_SIZE
                    and compressed <= MAX_OTA_SIZE, "Invalid ZIP member size")
            require(name not in members, "Duplicate ZIP member")
            members[name] = ZipMember(name, method, crc, compressed, size, offset)
        require(position == len(directory), "Trailing ZIP central directory data")
        return members

    @property
    def members(self) -> dict[str, ZipMember]:
        if self._members is None:
            self._members = self._parse_directory()
        return self._members

    def read_member(self, name: str, *, max_size: int) -> bytes:
        member = self.members.get(name)
        require(member is not None, f"OTA member not found: {name}")
        require(member.file_size <= max_size and member.compressed_size <= max_size,
                "OTA member is too large")
        header = self.remote.read(member.offset, 30)
        require(header[:4] == b"PK\x03\x04", "Invalid ZIP local header")
        name_length, extra_length = struct.unpack_from("<HH", header, 26)
        metadata = self.remote.read(member.offset + 30, name_length + extra_length)
        if metadata[:name_length].decode("utf-8", "strict") != member.name:
            raise IntegrityError("ZIP local name mismatch")
        data_offset = member.offset + 30 + name_length + extra_length
        require(data_offset + member.compressed_size <= self.remote.length,
                "ZIP member data outside archive")
        raw = self.remote.read(data_offset, member.compressed_size)
        if member.method == 0:
            data = raw
        else:
            try:
                data = zlib.decompress(raw, -15)
            except zlib.error as exc:
                raise IntegrityError("ZIP member inflate failed") from exc
        if len(data) != member.file_size:
            raise IntegrityError("ZIP member size mismatch")
        if zlib.crc32(data) & 0xFFFFFFFF != member.crc:
            raise IntegrityError("ZIP member CRC mismatch")
        return data


def decode_pbzx(data: bytes) -> bytes:
    require(data[:4] == b"pbzx" and len(data) >= 12, "Invalid PBZX header")
    position = 12
    output = bytearray()
    chunks = 0
    while position < len(data):
        require(position + 16 <= len(data), "Truncated PBZX chunk header")
        inflate_size, deflate_size = struct.unpack_from(">QQ", data, position)
        position += 16
        if inflate_size == 0 and deflate_size == 0:
            require(not any(data[position:]), "Unexpected PBZX data after terminator")
            break
        require(inflate_size <= 64 << 20 and deflate_size <= 64 << 20,
                "PBZX chunk is too large")
        require(len(output) + inflate_size <= MAX_DECODED, "PBZX output is too large")
        require(position + deflate_size <= len(data), "Truncated PBZX chunk")
        raw = data[position:position + deflate_size]
        position += deflate_size
        if inflate_size == deflate_size:
            decoded = raw
        else:
            try:
                decoded = lzma.decompress(raw)
            except lzma.LZMAError as exc:
                raise IntegrityError("PBZX chunk decompression failed") from exc
        require(len(decoded) == inflate_size, "PBZX chunk size mismatch")
        output.extend(decoded)
        chunks += 1
        require(chunks <= 100000, "Too many PBZX chunks")
    require(output, "Empty PBZX stream")
    return bytes(output)


def _tlv_fields(header: bytes) -> dict[str, object]:
    fields: dict[str, object] = {}
    position = 0

    def take(length: int) -> bytes:
        nonlocal position
        require(position + length <= len(header), "Truncated YAA field")
        value = header[position:position + length]
        position += length
        return value

    fixed = {
        "UID1": 1, "UID2": 2, "GID1": 1, "GID2": 2, "MOD1": 1, "MOD2": 2,
        "FLG1": 1, "FLG2": 2, "FLG4": 4, "MTMT": 12, "MTMS": 8, "BTMT": 12,
        "BTMS": 8, "CTMT": 12, "CTMS": 8, "DATB": 4, "DATC": 8, "DATA": 2,
        "XATB": 4, "XATA": 2, "IDX8": 8, "IDX4": 4, "IDX2": 2, "IDX1": 1,
        "IDZ8": 8, "IDZ4": 4, "IDZ2": 2, "IDZ1": 1, "SIZ8": 8, "SIZ4": 4,
        "SIZ2": 2, "SIZ1": 1, "AFR4": 4, "AFR2": 2, "AFR1": 1, "AFT4": 4,
        "AFT2": 2, "AFT1": 1, "HLC4": 4, "HLC2": 2, "HLC1": 1, "HLO4": 4,
        "HLO2": 2, "HLO1": 1, "FLI4": 4, "YECB": 4, "YECA": 2, "SH2H": 32,
    }
    while position < len(header):
        tag = header[position:position + 4]
        require(len(tag) == 4, "Truncated YAA tag")
        position += 4
        text = tag.decode("ascii", "strict")
        if text == "TYP1":
            fields["type"] = take(1).decode("ascii", "strict")
        elif text in ("PATP", "LNKP", "LBLP"):
            length = struct.unpack("<H", take(2))[0]
            value = take(length)
            key = {"PATP": "path", "LNKP": "link", "LBLP": "label"}[text]
            try:
                fields[key] = value.decode("utf-8", "strict")
            except UnicodeDecodeError as exc:
                raise IntegrityError("Invalid YAA text field") from exc
        elif text == "YOP1":
            fields["yop"] = take(1).decode("ascii", "strict")
        elif text in fixed:
            value = take(fixed[text])
            if text.startswith(("SIZ", "DAT")):
                fields["size"] = int.from_bytes(value, "little")
            elif text.startswith("XAT"):
                fields["xat"] = int.from_bytes(value, "little")
            elif text.startswith("YEC"):
                fields["yec"] = int.from_bytes(value, "little")
            elif text == "SH2H":
                fields["sha256"] = value.hex()
        else:
            raise DynamicError(f"Unsupported YAA header field: {text}")
    return fields


def _safe_relative(name: str) -> bool:
    parts = name.split("/")
    return bool(name) and not name.startswith("/") and "\\" not in name \
        and "\x00" not in name and ":" not in name \
        and all(part not in ("", ".", "..") for part in parts)


def parse_yaa(data: bytes, *, depth: int = 0) -> dict[str, dict[str, tuple[bytes, int, int, str | None]]]:
    require(depth <= 4, "Apple archive nesting is too deep")
    bundles: dict[str, dict[str, tuple[bytes, int, int, str | None]]] = {}
    position = 0
    entries = 0
    while position < len(data):
        start = position
        require(position + 6 <= len(data), "Truncated YAA header")
        require(data[position:position + 4] in (b"YAA1", b"AA01"), "Invalid YAA magic")
        header_size = struct.unpack_from("<H", data, position + 4)[0]
        require(header_size >= 6 and position + header_size <= len(data),
                "Invalid YAA header size")
        fields = _tlv_fields(data[position + 6:position + header_size])
        position += header_size
        entries += 1
        require(entries <= 2000000, "Too many YAA entries")
        kind = fields.get("type")
        size = int(fields.get("size", 0))
        yec = int(fields.get("yec", 0))
        xat = int(fields.get("xat", 0))
        require(size <= max(0, len(data) - position), "YAA file data outside archive")
        if kind == "F":
            path = fields.get("path")
            if isinstance(path, str) and path.startswith(CARRIER_PREFIX):
                rest = path[len(CARRIER_PREFIX):]
                bundle, separator, relative = rest.partition("/")
                if separator and relative:
                    require(re.fullmatch(r"[A-Za-z0-9_.+-]+\.bundle", bundle)
                            and not bundle.startswith("._") and _safe_relative(relative),
                            "Unsafe carrier bundle path")
                    bundles.setdefault(bundle, {})[relative] = (
                        data, position, size,
                        fields.get("sha256") if isinstance(fields.get("sha256"), str) else None,
                    )
            position += size + yec
        elif kind == "M":
            payload = data[position:position + size]
            if fields.get("yop") in ("E", "O") and payload:
                nested = decode_pbzx(payload) if payload[:4] == b"pbzx" else payload
                for bundle, files in parse_yaa(nested, depth=depth + 1).items():
                    bundles.setdefault(bundle, {}).update(files)
            position += size
        require(xat <= len(data) - position, "YAA extended attributes outside archive")
        position += xat
        require(position > start, "YAA entry made no progress")
    return bundles


def parse_links(data: bytes) -> dict[tuple[str, str], tuple[str, str]]:
    require(len(data) <= MAX_LINKS, "OTA links manifest is too large")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IntegrityError("Invalid OTA links manifest") from exc
    links: dict[tuple[str, str], tuple[str, str]] = {}
    carrier: str | None = None

    def split_carrier(value: str) -> tuple[str, str] | None:
        require(_safe_relative(value), "Unsafe OTA link path")
        if not value.startswith(CARRIER_PREFIX):
            return None
        rest = value[len(CARRIER_PREFIX):]
        bundle, separator, relative = rest.partition("/")
        if not separator or not relative:
            return None
        require(re.fullmatch(r"[A-Za-z0-9_.+-]+\.bundle", bundle)
                and not bundle.startswith("._") and _safe_relative(relative),
                "Unsafe OTA carrier link path")
        return bundle, relative

    for number, line in enumerate(text.splitlines(), 1):
        require(number <= 500000 and len(line) <= 4096, "OTA links manifest is too large")
        if not line:
            continue
        if line[0] == "=":
            carrier = line[1:]
            require(_safe_relative(carrier), "Unsafe OTA link path")
        elif line[0] == "+":
            require(carrier is not None, "OTA link has no carrier")
            source = split_carrier(carrier)
            target = split_carrier(line[1:])
            if source is not None and target is not None:
                links[target] = source
        else:
            raise IntegrityError("Invalid OTA links manifest line")
    return links


class OTAArchive:
    def __init__(self, url: str, *, device: str, hardware: str, build: str, version: str,
                 remote: OTARange | None = None):
        self.url = url
        self.device = device
        self.hardware = board_component(hardware)
        self.build = build
        self.version = version
        self.remote = remote or OTARange(url)
        self.zip = OTAZip(self.remote)
        self._loaded = False
        self._bundles: dict[str, dict[str, tuple[bytes, int, int, str | None]]] = {}
        self._links: dict[tuple[str, str], tuple[str, str]] = {}
        self._links_by_bundle: dict[str, list[str]] = {}

    def _verify_identity(self) -> None:
        raw = self.zip.read_member(INFO_MEMBER, max_size=64 << 10)
        try:
            info = plistlib.loads(raw)
        except Exception as exc:
            raise IntegrityError("Invalid OTA Info.plist") from exc
        require(isinstance(info, dict), "Invalid OTA Info.plist")
        require(str(info.get("Build", "")) == self.build, "OTA BuildVersion mismatch")
        require(str(info.get("ProductVersion", "")) == self.version,
                "OTA ProductVersion mismatch")
        require(re.fullmatch(r"iPhone\d*", str(info.get("DeviceClass", ""))) is not None,
                "OTA DeviceClass mismatch")
        products = info.get("ProductType")
        if isinstance(products, list):
            require(self.device in products, "OTA ProductType mismatch")
        else:
            require(str(products or "") == self.device, "OTA ProductType mismatch")
        hardware = info.get("HardwareModel")
        require(isinstance(hardware, str) and board_component(hardware) == self.hardware,
                "OTA HardwareModel mismatch")

    def load(self) -> "OTAArchive":
        if self._loaded:
            return self
        self._verify_identity()
        members = self.zip.members
        require(PAYLOAD_MEMBER in members, "OTA carrier payload is missing")
        payload = self.zip.read_member(PAYLOAD_MEMBER, max_size=MAX_PAYLOAD)
        decoded = decode_pbzx(payload)
        bundles = parse_yaa(decoded)
        links = {}
        if LINKS_MEMBER in members:
            links = parse_links(self.zip.read_member(LINKS_MEMBER, max_size=MAX_LINKS))
        grouped: dict[str, list[str]] = {}
        for bundle, relative in links:
            grouped.setdefault(bundle, []).append(relative)
        self._bundles = bundles
        self._links = links
        self._links_by_bundle = grouped
        self._loaded = True
        return self

    def _span_bytes(self, span: tuple[bytes, int, int, str | None]) -> bytes:
        buffer, offset, size, expected = span
        require(0 <= offset <= len(buffer) and 0 <= size <= len(buffer) - offset,
                "Carrier data outside OTA payload")
        data = buffer[offset:offset + size]
        if expected is not None:
            require(hashlib.sha256(data).hexdigest() == expected,
                    "Apple archive file digest mismatch")
        return data

    def _resolve_link(self, target: tuple[str, str]) -> tuple[str, str] | None:
        seen: set[tuple[str, str]] = set()
        current = target
        while current not in seen:
            seen.add(current)
            bundle, relative = current
            if relative in self._bundles.get(bundle, {}):
                return current
            source = self._links.get(current)
            if source is None:
                return None
            current = source
        raise IntegrityError("OTA hardlink cycle")

    def bundle_files(self, bundle: str) -> dict[str, bytes]:
        bundle = bundle_component(bundle)
        files: dict[str, bytes] = {}
        total = 0
        for relative, span in sorted(self._bundles.get(bundle, {}).items()):
            require(_safe_relative(relative), "Unsafe bundle file path")
            size = span[2]
            require(size <= MAX_BUNDLE_FILE and len(files) < MAX_BUNDLE_FILES
                    and total + size <= MAX_BUNDLE_TOTAL, "Bundle is too large")
            files[relative] = self._span_bytes(span)
            total += size
        for relative in self._links_by_bundle.get(bundle, []):
            if relative in files:
                continue
            require(_safe_relative(relative), "Unsafe bundle hardlink path")
            resolved = self._resolve_link((bundle, relative))
            if resolved is None:
                continue
            span = self._bundles[resolved[0]][resolved[1]]
            size = span[2]
            require(size <= MAX_BUNDLE_FILE and len(files) < MAX_BUNDLE_FILES
                    and total + size <= MAX_BUNDLE_TOTAL, "Bundle is too large")
            files[relative] = self._span_bytes(span)
            total += size
        return files

    def extract_bundle(self, bundle: str, destination: Path) -> Path:
        files = self.bundle_files(bundle)
        require(files, "Bundle not found in OTA payload")
        required = {"Info.plist", "carrier.plist", "signatures/common.plist"}
        missing = required - files.keys()
        if missing:
            raise DynamicError(
                f"OTA asset is a partial update and does not contain complete bundle "
                f"{bundle} (missing: {', '.join(sorted(missing))})"
            )
        destination = Path(destination)
        require(not destination.exists(), "Destination exists")
        destination.mkdir(parents=True, mode=0o700)
        seen_names: set[str] = set()
        for relative, data in sorted(files.items()):
            require(_safe_relative(relative) and relative.casefold() not in seen_names,
                    "Unsafe or duplicate bundle file")
            seen_names.add(relative.casefold())
            parts = relative.split("/")
            target_dir = destination
            for part in parts[:-1]:
                candidate = safe_child(target_dir, part)
                candidate.mkdir(mode=0o700, exist_ok=True)
                target_dir = candidate
            target = safe_child(target_dir, parts[-1])
            require(not target.exists() and not target.is_symlink(), "Bundle path collision")
            with target.open("xb") as handle:
                handle.write(data)
        return destination

    def index(self) -> dict:
        self.load()
        from tools.build_selector_ipcc import verify_apple_signatures

        rows: dict[str, dict] = {}
        bundle_names = set(self._bundles) | set(self._links_by_bundle)
        for bundle in sorted(bundle_names):
            if not re.fullmatch(r"[A-Za-z0-9_.+-]+\.bundle", bundle) or bundle.startswith("._"):
                continue
            try:
                files = self.bundle_files(bundle)
                if not {"Info.plist", "carrier.plist", "signatures/common.plist"} <= files.keys():
                    continue
                info = plistlib.loads(files["Info.plist"])
                carrier = plistlib.loads(files["carrier.plist"])
                if not isinstance(info, dict) or not isinstance(carrier, dict):
                    continue
                identifier = info.get("CFBundleIdentifier")
                version = info.get("CFBundleVersion")
                if (not isinstance(identifier, str) or not identifier.startswith("com.apple.")
                        or not isinstance(version, str)
                        or not re.fullmatch(r"\d+(?:\.\d+)*", version)):
                    continue
                verify_apple_signatures(files)
            except Exception:
                continue
            overrides = sorted(
                name for name in files
                if "/" not in name and name.startswith("overrides_") and name.endswith(".plist")
            )
            rows[bundle] = {
                "bundle": bundle,
                "identifier": identifier,
                "version": version,
                "name": str(info.get("CFBundleName") or bundle.removesuffix(".bundle")),
                "public_name": str(carrier.get("CarrierName") or ""),
                "override_groups": [
                    name.removesuffix(".plist").removeprefix("overrides_").split("_")
                    for name in overrides
                ],
                "override_files": overrides,
                "files": sorted(files),
                "metadata_verified": True,
                "apple_signatures_verified": True,
            }
        require(rows, "OTA archive contains no complete Apple-signed carrier bundles")
        return {
            "format": 1,
            "device": self.device,
            "hardware": self.hardware,
            "build": self.build,
            "ios": self.version,
            "source_url": self.url,
            "profiles": rows,
            "excluded": {},
            "aliases": {},
            "resolved_aliases": {},
            "unresolved_aliases": {},
            "numeric_aliases": {},
            "downloaded_bytes": self.remote.transferred,
            "http_requests": self.remote.requests,
        }


_ARCHIVES: dict[tuple[str, str, str, str, str], OTAArchive] = {}
_ARCHIVE_LOCK = threading.Lock()


def get_archive(url: str, *, device: str, hardware: str, build: str, version: str) -> OTAArchive:
    key = (url, device, board_component(hardware), build, version)
    with _ARCHIVE_LOCK:
        archive = _ARCHIVES.get(key)
        if archive is not None:
            return archive
        archive = OTAArchive(url, device=device, hardware=hardware, build=build, version=version)
        archive.load()
        if len(_ARCHIVES) >= 2:
            _ARCHIVES.pop(next(iter(_ARCHIVES)))
        _ARCHIVES[key] = archive
        return archive


def clear_archive_cache() -> None:
    with _ARCHIVE_LOCK:
        _ARCHIVES.clear()


def fetch_index_ota(url: str, *, device: str, hardware: str, build: str, version: str,
                    offline: bool = False) -> dict:
    require(not offline, "Bundle is not cached and network is disabled")
    return get_archive(url, device=device, hardware=hardware,
                       build=build, version=version).index()


def fetch_bundle_ota(url: str, *, device: str, hardware: str, build: str, version: str,
                     bundle: str, identifier: str, offline: bool = False) -> Path:
    require(not offline, "Bundle is not cached and network is disabled")
    from tools.build_selector_ipcc import read_bundle, verify_apple_signatures

    archive = get_archive(url, device=device, hardware=hardware, build=build, version=version)
    directory = Path(tempfile.mkdtemp(prefix="cs-cdn-"))
    try:
        extracted = archive.extract_bundle(bundle, directory / bundle)
        try:
            files, info = read_bundle(extracted)
            verify_apple_signatures(files)
            require(str(info.get("CFBundleIdentifier")) == identifier,
                    "Bundle identifier mismatch")
        except Exception as exc:
            detail = " ".join(str(exc).split())[:300] or type(exc).__name__
            raise DynamicError(
                f"OTA asset does not contain a complete Apple-signed bundle {bundle} "
                f"({identifier}); the OTA asset may be a partial delta update: {detail}"
            ) from exc
        return extracted
    except BaseException:
        import shutil
        shutil.rmtree(directory, ignore_errors=True)
        raise

"""Selective IPSW/AEA/APFS reader for original Apple carrier bundles.

Only ZIP ranges needed for ``BuildManifest.plist`` and one AEA image are read.
The full IPSW is never downloaded.  Every cryptographic check is mandatory:
HPKE/FCS, root and cluster HMAC chains, segment HMAC/SHA256, and Apple's P-384
signature on the extracted bundle.
"""

import base64
import functools
import gzip
import hashlib
import hmac
import io
import json
import plistlib
import re
import stat
import struct
import tempfile
import uuid
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
try:
    from pyhpke import AEADId, CipherSuite, KDFId, KEMId, KEMKey
except ImportError:  # fail closed only when an AEA image is actually opened
    AEADId = CipherSuite = KDFId = KEMId = KEMKey = None

from .discovery import Discovery, canonical_ios_version, valid_ipsw_url, valid_ota_url
from .errors import DynamicError, IntegrityError
from .http import _validate, apple_open, apple_read
from .lzfse import decode as lzfse_decode
from .util import require, safe_child

BASE_PATH = "/System/Library/Carrier Bundles/iPhone"
MAX_RANGE = 4 << 20
MAX_TRANSFER = 128 << 20
MAX_IMAGE = 32 << 30


class RemoteRange(io.RawIOBase):
    def __init__(self, url: str, *, expected_device: str | None = None,
                 expected_build: str | None = None):
        super().__init__()
        _validate(url, {"updates.cdn-apple.com"})
        if expected_device and expected_build:
            require(valid_ipsw_url(url, expected_device, expected_build),
                    "IPSW URL does not match model/build")
        self.url = url
        self.pos = 0
        self.requests = 0
        self.transferred = 0
        with apple_open(url, headers={"Range": "bytes=0-0"}) as response:
            require(response.status in (200, 206), "IPSW range probe failed")
            content_range = response.headers.get("Content-Range", "")
            if response.status == 206:
                match = re.fullmatch(r"bytes 0-0/(\d+)", content_range)
                require(match is not None, "Invalid Content-Range")
                self.length = int(match.group(1))
            else:
                self.length = int(response.headers["Content-Length"])
            self.etag = response.headers.get("ETag")
        require(0 < self.length <= (32 << 30), "Invalid IPSW size")

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = (0, self.pos, self.length)[whence] + offset
        if self.pos < 0:
            raise DynamicError("Negative IPSW offset")
        return self.pos

    def read(self, size=-1):
        size = min(size if size >= 0 else self.length,
                   max(0, self.length - self.pos))
        if not size:
            return b""
        require(size <= MAX_RANGE, "IPSW range too large")
        require(self.transferred + size <= MAX_TRANSFER, "IPSW transfer budget exceeded")
        end = self.pos + size - 1
        headers = {"Range": f"bytes={self.pos}-{end}"}
        if self.etag and not self.etag.startswith("W/"):
            headers["If-Match"] = self.etag
        with apple_open(self.url, headers=headers) as response:
            require(response.status == 206, "IPSW server ignored Range")
            require(response.headers.get("Content-Range") ==
                    f"bytes {self.pos}-{end}/{self.length}", "Invalid Content-Range")
            data = response.read(size + 1)
        require(len(data) == size, "Short IPSW range")
        self.pos += size
        self.requests += 1
        self.transferred += size
        return data


def _identities(manifest: dict) -> list[dict]:
    result = []
    for identity in manifest.get("BuildIdentities", []):
        if not isinstance(identity, dict):
            continue
        info = identity.get("Info", {})
        os_info = identity.get("Manifest", {}).get("OS", {}).get("Info", {})
        if not isinstance(info, dict) or not isinstance(os_info, dict):
            continue
        result.append({
            "board": str(info.get("DeviceClass", "")),
            "variant": str(info.get("Variant", "")),
            "restore_behavior": str(info.get("RestoreBehavior", "")),
            "os_path": str(os_info.get("Path", "")),
        })
    return result


def select_image(manifest: dict, product: str, hardware: str, build: str) -> dict:
    require(manifest.get("ProductBuildVersion") == build, "BuildVersion mismatch")
    require(product in (manifest.get("SupportedProductTypes") or []),
            "ProductType mismatch")
    board = re.sub(r"AP$", "", str(hardware), flags=re.IGNORECASE).casefold()
    require(re.fullmatch(r"[a-z][a-z0-9]{1,31}", board), "Invalid HardwareModel")
    candidates = []
    for item in _identities(manifest):
        if item["board"].casefold().removesuffix("ap") != board:
            continue
        variant = item["variant"].casefold()
        behavior = item["restore_behavior"].casefold()
        path = item["os_path"]
        if not path or "recovery" in variant or "recovery" in behavior:
            continue
        if behavior not in {"erase", "update"} or "install" not in variant:
            continue
        require(not path.startswith("/") and ".." not in path.split("/")
                and "\\" not in path and ":" not in path and "\x00" not in path,
                "Unsafe OS image path")
        require(path.lower().endswith((".dmg", ".dmg.aea")), "Unexpected OS image")
        candidates.append(item)
    paths = sorted({item["os_path"] for item in candidates})
    require(len(paths) == 1, f"Expected one system image, found {len(paths)}")
    return {
        "product": product, "hardware": board, "build": build,
        "version": str(manifest.get("ProductVersion", "")),
        "os_path": paths[0],
    }


def _derive(key: bytes, info: bytes, length: int, salt: bytes | None = None) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(key)


def _mac(key: bytes, data: bytes, salt: bytes = b"") -> bytes:
    return hmac.digest(key, salt + data + struct.pack("<Q", len(salt)), "sha256")


def _decrypt(data: bytes, key: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key[32:64]), modes.CTR(key[64:80])).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def _fcs_key(fields: dict, opener) -> bytes:
    require(CipherSuite is not None, "pyhpke is required for AEA images")
    raw = fields.get("com.apple.wkms.fcs-response")
    require(isinstance(raw, bytes), "Missing FCS response")
    response = json.loads(raw)
    key_url = fields.get("com.apple.wkms.fcs-key-url")
    require(isinstance(key_url, bytes), "Missing FCS key URL")
    url = key_url.decode()
    _validate(url, {"wkms-public.apple.com", "fcs-keys-pub-prod.cdn-apple.com"})
    pem = apple_read(url, max_bytes=65536)
    require(0 < len(pem) <= 65536, "Invalid FCS key")
    suite = CipherSuite.new(KEMId.DHKEM_P256_HKDF_SHA256, KDFId.HKDF_SHA256,
                            AEADId.AES256_GCM)
    recipient = suite.create_recipient_context(
        base64.b64decode(response["enc-request"]), KEMKey.from_pem(pem.decode())
    )
    key = recipient.open(base64.b64decode(response["wrapped-key"]))
    require(len(key) == 32, "Invalid FCS key length")
    return key


class AEAImage:
    def __init__(self, remote: RemoteRange, image: zipfile.ZipInfo, manifest: dict):
        self.remote = remote
        self.image = image
        remote.seek(image.header_offset)
        header = remote.read(30)
        require(header[:4] == b"PK\x03\x04", "Invalid ZIP image header")
        self.base = image.header_offset + 30 + sum(struct.unpack_from("<HH", header, 26))
        self.manifest = manifest
        self._parse()

    def _read_at(self, offset: int, size: int) -> bytes:
        require(0 <= offset <= self.image.file_size, "AEA offset outside image")
        require(0 <= size <= self.image.file_size - offset, "AEA size outside image")
        self.remote.seek(self.base + offset)
        return self.remote.read(size)

    def _parse(self):
        header = self._read_at(0, 12)
        require(header[:4] == b"AEA1", "Not an AEA image")
        profile, auth_size = struct.unpack_from("<II", header, 4)
        require(profile & 0xFFFFFF == 1 and auth_size <= 1 << 20, "Unsupported AEA profile")
        auth = self._read_at(12, auth_size)
        fields = {}
        pos = 0
        while pos < len(auth):
            require(pos + 4 <= len(auth), "Truncated AEA auth")
            size = struct.unpack_from("<I", auth, pos)[0]
            require(5 <= size <= len(auth) - pos, "Invalid AEA auth field")
            name, value = auth[pos + 4:pos + size].split(b"\0", 1)
            fields[name.decode()] = value
            pos += size
        key = _fcs_key(fields, None)
        pos = 12 + auth_size
        salt = self._read_at(pos, 32)
        pos += 32
        main = _derive(key, b"AEA_AMK" + header[4:8], 32, salt)
        root_key = _derive(main, b"AEA_RHEK", 80)
        root = self._read_at(pos, 112)
        pos += 112
        root_mac, encrypted_root, cluster_mac = root[:32], root[32:80], root[80:112]
        require(hmac.compare_digest(root_mac, _mac(root_key[:32], encrypted_root,
                                                  cluster_mac + auth)),
                "AEA root HMAC failed")
        plain = _decrypt(encrypted_root, root_key)
        length, encrypted_size, segment_size, per_cluster, compression, checksum = (
            struct.unpack_from("<QQIIBB", plain)
        )
        require(encrypted_size == self.image.file_size, "AEA image size mismatch")
        require(0 < segment_size <= 4 << 20, "Invalid AEA segment size")
        require(0 < per_cluster <= 4096, "Invalid AEA cluster size")
        require(0 < length <= MAX_IMAGE, "Invalid AEA plaintext size")
        require(compression == ord("e") and checksum == 2, "Unsupported AEA compression")
        checksum_size = {0: 0, 1: 8, 2: 32}[checksum]
        entry_size = 8 + checksum_size
        headers_size = per_cluster * entry_size
        cluster_size = headers_size + 32 + per_cluster * 32
        self.length = length
        self.segment_size = segment_size
        self.segments = []
        decoded = 0
        cluster = 0
        while decoded < length:
            ck = _derive(main, b"AEA_CK" + struct.pack("<I", cluster), 32)
            hk = _derive(ck, b"AEA_CHEK", 80)
            block = self._read_at(pos, cluster_size)
            pos += cluster_size
            enc_headers, macs = block[:headers_size], block[headers_size:]
            require(hmac.compare_digest(cluster_mac, _mac(hk[:32], enc_headers, macs)),
                    f"AEA cluster {cluster} HMAC failed")
            cluster_mac = macs[:32]
            entries = _decrypt(enc_headers, hk)
            for index in range(per_cluster):
                start = index * entry_size
                unpacked, packed = struct.unpack_from("<II", entries, start)
                expected = min(segment_size, length - decoded)
                require(unpacked == expected, "AEA segment size mismatch")
                if not unpacked:
                    require(packed == 0, "Invalid empty AEA segment")
                    continue
                require(0 < packed <= unpacked and pos + packed <= self.image.file_size,
                        "Invalid AEA segment range")
                self.segments.append((
                    pos, packed, unpacked, ck, index,
                    macs[32 + index * 32:64 + index * 32],
                    entries[start + 8:start + entry_size],
                ))
                pos += packed
                decoded += unpacked
            cluster += 1
        self._partitions = self._partition()

    def _partition(self) -> tuple[int, int]:
        first = self.read_plain(0, min(1024, self.length))
        last = self.read_plain(max(0, self.length - 512), min(512, self.length))
        if last[-4:] == b"koly" if len(last) >= 4 else False:
            raise DynamicError("UDIF images are not supported by this reader")
        if len(first) >= 36 and first[32:36] == b"NXSB":
            return 0, self.length
        if len(first) >= 520 and first[512:520] == b"EFI PART":
            gpt = first[512:1024]
            entries_lba, count, entry_size = struct.unpack_from("<QII", gpt, 72)
            require(0 < count <= 4096 and 128 <= entry_size <= 4096
                    and count * entry_size <= 4 << 20, "Invalid GPT")
            table = self.read_plain(entries_lba * 512, count * entry_size)
            apfs = uuid.UUID("7C3457EF-0000-11AA-AA11-00306543ECAC").bytes_le
            partitions = []
            for index in range(count):
                entry = table[index * entry_size:(index + 1) * entry_size]
                if entry[:16] == apfs:
                    start, end = struct.unpack_from("<QQ", entry, 32)
                    partitions.append((start * 512, (end - start + 1) * 512))
            require(len(partitions) == 1, "Expected one APFS partition")
            offset, size = partitions[0]
            require(offset + size <= self.length, "APFS partition outside image")
            require(self.read_plain(offset + 32, 4) == b"NXSB", "Invalid APFS container")
            return offset, size
        raise DynamicError("Unknown disk image format")

    @functools.lru_cache(maxsize=128)
    def _segment(self, index: int) -> bytes:
        offset, packed, unpacked, ck, number, expected_mac, digest = self.segments[index]
        sk = _derive(ck, b"AEA_SK" + struct.pack("<I", number), 80)
        encrypted = self._read_at(offset, packed)
        require(hmac.compare_digest(expected_mac, _mac(sk[:32], encrypted)),
                "AEA segment HMAC failed")
        data = _decrypt(encrypted, sk)
        if packed != unpacked:
            data = lzfse_decode(data, unpacked)
        require(hashlib.sha256(data).digest() == digest, "AEA segment SHA256 failed")
        return data

    def read_plain(self, offset: int, size: int) -> bytes:
        require(0 <= offset <= self.length and 0 <= size <= self.length - offset,
                "Plain read outside image")
        chunks = []
        while size:
            index, inner = divmod(offset, self.segment_size)
            data = self._segment(index)
            count = min(size, len(data) - inner)
            require(count > 0, "Invalid AEA segment")
            chunks.append(data[inner:inner + count])
            offset += count
            size -= count
        return b"".join(chunks)

    def apfs_reader(self):
        offset, size = self._partitions
        outer = self

        class Reader(io.RawIOBase):
            def __init__(self):
                self.pos = 0

            def readable(self): return True
            def seekable(self): return True
            def tell(self): return self.pos

            def seek(self, value, whence=0):
                self.pos = (0, self.pos, size)[whence] + value
                require(self.pos >= 0, "Negative APFS offset")
                return self.pos

            def get_size(self):
                return size

            def read(self, value=-1):
                value = min(value if value >= 0 else size, max(0, size - self.pos))
                require(value <= 16 << 20, "APFS read limit")
                if not value:
                    return b""
                data = outer.read_plain(offset + self.pos, value)
                self.pos += len(data)
                return data

        return Reader()

    def container(self):
        try:
            import pyfsapfs  # type: ignore
        except ImportError as exc:
            raise DynamicError("APFS reader is unavailable on this platform") from exc
        return pyfsapfs.open_file_object(self.apfs_reader())

    def carrier_directory(self):
        container = self.container()
        matches = []
        for index in range(container.get_number_of_volumes()):
            volume = container.get_volume(index)
            entry = volume.get_file_entry_by_path(BASE_PATH)
            if entry is not None:
                matches.append((volume, entry))
        require(len(matches) == 1 and stat.S_ISDIR(matches[0][1].get_file_mode()),
                "Carrier Bundles directory not found")
        self._volume, directory = matches[0]
        return container, directory

    @staticmethod
    def _plist(entry) -> dict:
        require(stat.S_ISREG(entry.get_file_mode()), "Expected regular plist")
        size = entry.get_size()
        require(0 < size <= 1 << 20, "Plist too large")
        data = entry.read_buffer(size)
        require(len(data) == size, "Short plist")
        value = plistlib.loads(data)
        require(isinstance(value, dict), "Invalid plist")
        return value

    def index(self) -> dict:
        container, directory = self.carrier_directory()
        count = directory.get_number_of_sub_file_entries()
        require(0 < count <= 20000, "Unexpected carrier bundle count")
        rows, aliases, physical = {}, {}, set()
        pending = []
        for index in range(count):
            entry = directory.get_sub_file_entry(index)
            name = entry.get_name()
            mode = entry.get_file_mode()
            require(name not in ("", ".", "..") and "/" not in name and "\x00" not in name,
                    "Unsafe carrier entry")
            if stat.S_ISLNK(mode):
                target = entry.get_symbolic_link_target()
                if isinstance(target, bytes):
                    target = target.decode("utf-8")
                if isinstance(target, str) and 0 < len(target) <= 4096:
                    aliases[name] = target
            elif stat.S_ISDIR(mode) and name.endswith(".bundle"):
                physical.add(name)
                pending.append((index, name))
        for number, (index, name) in enumerate(pending):
            entry = directory.get_sub_file_entry(index)
            require(entry.get_name() == name, "Directory enumeration changed")
            if name.startswith("._") or name.removesuffix(".bundle") in {
                "Default", "DefaultBCAM", "OtherKnown"
            }:
                continue
            children = {}
            for child_index in range(entry.get_number_of_sub_file_entries()):
                child = entry.get_sub_file_entry(child_index)
                children[child.get_name()] = child
            if not {"Info.plist", "carrier.plist"} <= set(children):
                continue
            info = self._plist(children["Info.plist"])
            carrier = self._plist(children["carrier.plist"])
            identifier, version = info.get("CFBundleIdentifier"), info.get("CFBundleVersion")
            if not isinstance(identifier, str) or not identifier.startswith("com.apple.") \
                    or not isinstance(version, str):
                continue
            overrides = sorted(name for name in children
                               if name.startswith("overrides_") and name.endswith(".plist")
                               and stat.S_ISREG(children[name].get_file_mode()))
            rows[name] = {
                "bundle": name, "identifier": identifier, "version": version,
                "name": str(info.get("CFBundleName") or name.removesuffix(".bundle")),
                "public_name": str(carrier.get("CarrierName") or ""),
                "override_groups": [name.removesuffix(".plist").removeprefix("overrides_").split("_")
                                    for name in overrides],
                "override_files": overrides, "files": sorted(children),
                "metadata_verified": True, "apple_signatures_verified": False,
            }
        resolved = {}
        for name in aliases:
            current, seen = name, set()
            for _ in range(16):
                if current in seen:
                    break
                seen.add(current)
                if current in physical:
                    resolved[name] = current
                    break
                target = aliases.get(current)
                if target is None:
                    break
                current = target.rsplit("/", 1)[-1]
        numeric = {name: target for name, target in resolved.items()
                   if re.fullmatch(r"\d{5,6}", name)}
        return {
            "format": 1,
            "device": self.manifest.get("device"),
            "hardware": self.manifest.get("hardware"),
            "build": self.manifest.get("build"),
            "ios": self.manifest.get("version"),
            "source_url": self.manifest.get("url"),
            "profiles": rows, "excluded": {},
            "aliases": aliases, "resolved_aliases": resolved,
            "unresolved_aliases": {name: target for name, target in aliases.items()
                                   if name not in resolved},
            "numeric_aliases": numeric,
            "downloaded_bytes": self.remote.transferred,
            "http_requests": self.remote.requests,
        }

    def extract_bundle(self, bundle: str, destination: Path) -> Path:
        require(re.fullmatch(r"[A-Za-z0-9_.+-]+\.bundle", bundle), "Invalid bundle name")
        container, directory = self.carrier_directory()
        entry = self._volume.get_file_entry_by_path(BASE_PATH + "/" + bundle)
        require(entry is not None and stat.S_ISDIR(entry.get_file_mode()),
                "Bundle not found")
        destination = Path(destination)
        require(not destination.exists(), "Destination exists")
        destination.mkdir(parents=True, mode=0o700)
        files = total = 0

        def copy(item, target: Path, depth: int = 0):
            nonlocal files, total
            require(depth <= 16, "Bundle tree too deep")
            mode = item.get_file_mode()
            if stat.S_ISDIR(mode):
                target.mkdir(mode=0o700, exist_ok=True)
                for index in range(item.get_number_of_sub_file_entries()):
                    child = item.get_sub_file_entry(index)
                    name = child.get_name()
                    require(name not in ("", ".", "..") and "/" not in name
                            and "\\" not in name and ":" not in name
                            and "\x00" not in name, "Unsafe bundle entry")
                    copy(child, safe_child(target, name), depth + 1)
            elif stat.S_ISREG(mode):
                size = item.get_size()
                require(0 <= size <= 8 << 20, "Bundle file too large")
                files += 1
                total += size
                require(files <= 4096 and total <= 16 << 20, "Bundle too large")
                data = item.read_buffer(size) if size else b""
                require(len(data) == size, "Short bundle file")
                with target.open("xb") as handle:
                    handle.write(data)
            else:
                raise DynamicError("Unsupported bundle file type")

        copy(entry, destination)
        return destination


def _remote_and_manifest(url: str, device: str, hardware: str, build: str, version: str):
    version = canonical_ios_version(version)
    require(version, "Invalid iOS version")
    remote = RemoteRange(url, expected_device=device, expected_build=build)
    with zipfile.ZipFile(remote) as archive:
        raw = archive.read("BuildManifest.plist")
        manifest = plistlib.loads(raw)
        require(manifest.get("ProductBuildVersion") == build, "BuildVersion mismatch")
        require(manifest.get("ProductVersion") == version, "ProductVersion mismatch")
        require(device in (manifest.get("SupportedProductTypes") or []),
                "ProductType mismatch")
        image_path = select_image(manifest, device, hardware, build)
        info = archive.getinfo(image_path["os_path"])
        require(info.compress_type == zipfile.ZIP_STORED, "Compressed AEA image")
    manifest = dict(manifest, device=device, build=build, version=version, url=url, hardware=image_path["hardware"])
    return remote, manifest, info


def firmware_sources(
    firmware: dict, *, device: str, version: str, build: str,
) -> tuple[list[str], list[str]]:
    """Return full-IPSW URLs and validated OTA asset URLs for a firmware record."""
    urls = [str(url) for url in (firmware.get("urls") or [])
            if isinstance(url, str) and url]
    ota_urls = [str(url) for url in (firmware.get("ota_urls") or [])
                if isinstance(url, str) and valid_ota_url(url)]
    if not urls and not ota_urls:
        raise DynamicError(f"No usable firmware URLs for {version} ({build})")
    return urls, ota_urls


def firmware_urls(firmware: dict, *, device: str, version: str, build: str) -> list[str]:
    """Return full-IPSW URLs; OTA-only records are served by firmware_sources."""
    urls, ota_urls = firmware_sources(firmware, device=device, version=version, build=build)
    if urls:
        return urls
    raise DynamicError(
        f"Firmware {version} ({build}) for {device} is OTA-only; "
        "use the OTA carrier-bundle reader"
    )


def fetch_bundle(*, device: str, build: str, version: str, bundle: str,
                 identifier: str, hardware: str = "", offline: bool = False,
                 metadata_offline: bool | None = None) -> Path:
    if offline:
        raise DynamicError("Bundle is not cached and network is disabled")
    require(hardware, "HardwareModel is required to select the system image")
    discovery = Discovery()
    ios_version = canonical_ios_version(version)
    require(ios_version, "Invalid iOS version")
    firmware = discovery.find(
        device, build, version,
        offline=offline if metadata_offline is None else metadata_offline,
    )
    urls, ota_urls = firmware_sources(firmware, device=device, version=ios_version, build=build)
    errors = []
    for url in urls:
        directory = None
        try:
            remote, manifest, info = _remote_and_manifest(url, device, hardware, build, ios_version)
            image = AEAImage(remote, info, manifest)
            directory = Path(tempfile.mkdtemp(prefix="cs-cdn-"))
            image.extract_bundle(bundle, directory / bundle)
            return directory / bundle
        except Exception as exc:
            if directory is not None:
                import shutil
                shutil.rmtree(directory, ignore_errors=True)
            errors.append(str(exc))
    for url in ota_urls:
        try:
            from .ota import fetch_bundle_ota
            return fetch_bundle_ota(
                url, device=device, hardware=hardware, build=build, version=ios_version,
                bundle=bundle, identifier=identifier, offline=offline,
            )
        except Exception as exc:
            errors.append(str(exc))
    raise DynamicError("All firmware URLs failed: " + " | ".join(errors))


def fetch_index(*, device: str, hardware: str, build: str, version: str,
                offline: bool = False) -> dict:
    require(hardware, "HardwareModel is required to select the system image")
    discovery = Discovery()
    ios_version = canonical_ios_version(version)
    require(ios_version, "Invalid iOS version")
    firmware = discovery.find(device, build, version, offline=offline)
    urls, ota_urls = firmware_sources(firmware, device=device, version=ios_version, build=build)
    errors = []
    for url in urls:
        try:
            remote, manifest, info = _remote_and_manifest(url, device, hardware, build, ios_version)
            image = AEAImage(remote, info, manifest)
            data = image.index()
            data["channel"] = str(firmware.get("channel", "stable"))
            return data
        except Exception as exc:
            errors.append(str(exc))
    for url in ota_urls:
        try:
            from .ota import fetch_index_ota
            data = fetch_index_ota(
                url, device=device, hardware=hardware, build=build, version=ios_version,
                offline=offline,
            )
            data["channel"] = str(firmware.get("channel", "stable"))
            return data
        except Exception as exc:
            errors.append(str(exc))
    raise DynamicError("All firmware URLs failed: " + " | ".join(errors))

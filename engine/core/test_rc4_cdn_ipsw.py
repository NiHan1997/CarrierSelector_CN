"""Targeted tests for the 7.0 IPSW/AEA reader and LZFSE fail-closed behaviour."""
from __future__ import annotations

import io
import plistlib
import zipfile
from unittest import mock

import unittest

from carrier_cdn import ipsw, lzfse
from carrier_cdn.errors import DynamicError, IntegrityError


class Response:
    def __init__(self, status=206, headers=None, body=b""):
        self.status = status
        self.headers = headers or {}
        self._body = body

    def read(self, size=-1):
        return self._body if size < 0 else self._body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class SelectImageTests(unittest.TestCase):
    def manifest(self, **overrides):
        data = {
            "ProductBuildVersion": "24B156",
            "ProductVersion": "27.2.1",
            "SupportedProductTypes": ["iPhone16,1"],
            "BuildIdentities": [{
                "Info": {"DeviceClass": "d83ap", "Variant": "Customer Erase Install (IPSW)",
                         "RestoreBehavior": "Erase"},
                "Manifest": {"OS": {"Info": {"Path": "038-0001.dmg"}}},
            }],
        }
        data.update(overrides)
        return data

    def test_selects_the_exact_board_image(self):
        result = ipsw.select_image(self.manifest(), "iPhone16,1", "D83AP", "24B156")
        self.assertEqual(result["hardware"], "d83")
        self.assertEqual(result["os_path"], "038-0001.dmg")

    def test_rejects_build_product_and_board_mismatch(self):
        with self.assertRaisesRegex(DynamicError, "BuildVersion"):
            ipsw.select_image(self.manifest(), "iPhone16,1", "D83AP", "24B999")
        with self.assertRaisesRegex(DynamicError, "ProductType"):
            ipsw.select_image(self.manifest(), "iPhone17,2", "D83AP", "24B156")
        with self.assertRaisesRegex(DynamicError, "Invalid HardwareModel"):
            ipsw.select_image(self.manifest(), "iPhone16,1", "bad board", "24B156")

    def test_rejects_recovery_and_unsafe_images(self):
        cases = [
            {"Variant": "Customer Erase Install (Recovery)", "RestoreBehavior": "Erase"},
            {"Variant": "Customer Erase Install (IPSW)", "RestoreBehavior": "Recovery"},
            {"Variant": "Customer Update Install (IPSW)", "RestoreBehavior": "Update",
             "Manifest": {"OS": {"Info": {"Path": "../evil.dmg"}}}},
            {"Variant": "Customer Erase Install (IPSW)", "RestoreBehavior": "Erase",
             "Manifest": {"OS": {"Info": {"Path": "image.zip"}}}},
        ]
        for override in cases:
            identity = {"Info": {"DeviceClass": "d83ap", **override},
                        "Manifest": override.get("Manifest", {"OS": {"Info": {"Path": "038-0001.dmg"}}})}
            with self.subTest(override=override), self.assertRaises(DynamicError):
                ipsw.select_image(self.manifest(BuildIdentities=[identity]),
                                  "iPhone16,1", "D83AP", "24B156")

    def test_requires_exactly_one_image(self):
        two = [{
            "Info": {"DeviceClass": "d83ap", "Variant": "Customer Erase Install (IPSW)",
                     "RestoreBehavior": "Erase"},
            "Manifest": {"OS": {"Info": {"Path": path}}},
        } for path in ("038-0001.dmg", "038-0002.dmg")]
        with self.assertRaisesRegex(DynamicError, "Expected one"):
            ipsw.select_image(self.manifest(BuildIdentities=two), "iPhone16,1", "D83AP", "24B156")

    def test_identities_skip_malformed_rows(self):
        self.assertEqual(ipsw._identities({"BuildIdentities": [None, {"Info": 1}]}), [])
        self.assertEqual(ipsw._identities({"BuildIdentities": [{}]}),
                         [{"board": "", "variant": "", "restore_behavior": "", "os_path": ""}])


class RangeTests(unittest.TestCase):
    def open(self, response):
        return mock.patch.object(ipsw, "apple_open", return_value=response)

    def test_probe_and_read_ranges(self):
        probe = Response(206, {"Content-Range": "bytes 0-0/100", "ETag": '"etag"'})
        body = Response(206, {"Content-Range": "bytes 10-19/100"}, b"0123456789")
        with mock.patch.object(ipsw, "apple_open", side_effect=[probe, body]):
            remote = ipsw.RemoteRange("https://updates.cdn-apple.com/x.ipsw")
            remote.seek(10)
            self.assertEqual(remote.read(10), b"0123456789")
            self.assertEqual((remote.requests, remote.transferred), (1, 10))
            self.assertEqual(remote.tell(), 20)

    def test_rejects_bad_probe_and_range(self):
        with self.open(Response(200, {"Content-Length": "0"})):
            with self.assertRaisesRegex(DynamicError, "Invalid IPSW size"):
                ipsw.RemoteRange("https://updates.cdn-apple.com/x.ipsw")
        with self.open(Response(206, {"Content-Range": "garbage"})):
            with self.assertRaisesRegex(DynamicError, "Content-Range"):
                ipsw.RemoteRange("https://updates.cdn-apple.com/x.ipsw")
        probe = Response(206, {"Content-Range": "bytes 0-0/100"})
        bad = Response(200, {"Content-Range": "bytes 0-9/100"}, b"0123456789")
        with mock.patch.object(ipsw, "apple_open", side_effect=[probe, bad]):
            remote = ipsw.RemoteRange("https://updates.cdn-apple.com/x.ipsw")
            with self.assertRaisesRegex(DynamicError, "ignored Range"):
                remote.read(10)

    def test_rejects_short_and_oversized_reads(self):
        probe = Response(206, {"Content-Range": "bytes 0-0/100"})
        short = Response(206, {"Content-Range": "bytes 0-9/100"}, b"short")
        with mock.patch.object(ipsw, "apple_open", side_effect=[probe, short]):
            remote = ipsw.RemoteRange("https://updates.cdn-apple.com/x.ipsw")
            with self.assertRaisesRegex(DynamicError, "Short IPSW range"):
                remote.read(10)
        large = Response(206, {"Content-Range": f"bytes 0-0/{ipsw.MAX_TRANSFER + 1}"})
        with mock.patch.object(ipsw, "apple_open", return_value=large):
            remote = ipsw.RemoteRange("https://updates.cdn-apple.com/x.ipsw")
        with self.assertRaisesRegex(DynamicError, "range too large"):
            remote.read(ipsw.MAX_RANGE + 1)


class CryptoPrimitiveTests(unittest.TestCase):
    def test_derive_mac_and_decrypt_match_known_vectors(self):
        key = bytes(range(80))
        self.assertEqual(ipsw._derive(b"k" * 32, b"info", 32).hex(),
                         "3c7a96e09ce3901ccdadcc44b55fab6b1ee6bf089d678c05d053b6497a51fa5a")
        self.assertEqual(ipsw._mac(b"k" * 32, b"data", b"salt").hex(),
                         "7f4bbc7854f18d14bef2d3d2a87cf0fcb3d4f6ed85718f5d7e9967db17e9bf02")
        plain = b"carrier payload"
        encrypted = ipsw._decrypt(plain, key)
        self.assertNotEqual(encrypted, plain)
        self.assertEqual(ipsw._decrypt(encrypted, key), plain)

    def test_fcs_key_requires_fields_and_pyhpke(self):
        with self.assertRaisesRegex(DynamicError, "Missing FCS response"):
            ipsw._fcs_key({}, lambda *a, **k: b"")
        with mock.patch.object(ipsw, "CipherSuite", None):
            with self.assertRaisesRegex(DynamicError, "pyhpke"):
                ipsw._fcs_key({"com.apple.wkms.fcs-response": b"{}"}, lambda *a, **k: b"")


class RemoteManifestTests(unittest.TestCase):
    def archive(self, stored=True, version="27.2.1", build="24B156"):
        manifest = {
            "ProductBuildVersion": build,
            "ProductVersion": version,
            "SupportedProductTypes": ["iPhone16,1"],
            "BuildIdentities": [{
                "Info": {"DeviceClass": "d83ap", "Variant": "Customer Erase Install (IPSW)",
                         "RestoreBehavior": "Erase"},
                "Manifest": {"OS": {"Info": {"Path": "038-0001.dmg"}}},
            }],
        }
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("BuildManifest.plist", plistlib.dumps(manifest))
            archive.writestr("038-0001.dmg", b"image",
                             compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
        buffer.seek(0)
        return buffer

    def test_reads_manifest_and_selects_the_image(self):
        with mock.patch.object(ipsw, "RemoteRange", return_value=self.archive()):
            remote, manifest, info = ipsw._remote_and_manifest(
                "https://updates.cdn-apple.com/x.ipsw", "iPhone16,1", "D83AP", "24B156", "27.2.1")
        self.assertEqual(manifest["build"], "24B156")
        self.assertEqual(info.filename, "038-0001.dmg")

    def test_rejects_version_and_compression_mismatch(self):
        with mock.patch.object(ipsw, "RemoteRange", return_value=self.archive(version="26.0")):
            with self.assertRaisesRegex(DynamicError, "ProductVersion"):
                ipsw._remote_and_manifest("https://updates.cdn-apple.com/x.ipsw",
                                          "iPhone16,1", "D83AP", "24B156", "27.2.1")
        with mock.patch.object(ipsw, "RemoteRange", return_value=self.archive(stored=False)):
            with self.assertRaisesRegex(DynamicError, "Compressed AEA"):
                ipsw._remote_and_manifest("https://updates.cdn-apple.com/x.ipsw",
                                          "iPhone16,1", "D83AP", "24B156", "27.2.1")


class OtaDiscoveryTests(unittest.TestCase):
    OTA_URL = (
        "https://updates.cdn-apple.com/2026WinterFCS/patches/122-58429/"
        "A3DA749C-65C5-435D-9B16-409F3AE4F800/com_apple_MobileAsset_SoftwareUpdate/"
        "c3de5ef289ba2b2b4cb072a3269e6789043c8ce7.zip"
    )

    def test_iphone14_3_ios_18_7_8_22h352_is_an_ota_only_record(self):
        from carrier_cdn.discovery import Discovery
        index = [{
            "osStr": "iOS", "version": "18.7.8", "build": "22H352",
            "released": "2026-04-22", "beta": False, "rc": False,
            "devices": {"iPhone14,3": {"ota": self.OTA_URL}},
            "sources": [],
        }]
        rows = Discovery.records(index, "iPhone14,3")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["version"], rows[0]["build"]), ("18.7.8", "22H352"))
        self.assertTrue(rows[0]["ota"])
        self.assertEqual(rows[0]["ota_urls"], [self.OTA_URL])
        self.assertEqual(rows[0]["urls"], [])

    def test_beta_version_labels_are_listed_but_sdk_and_simulator_are_not(self):
        from carrier_cdn.discovery import Discovery, canonical_ios_version, valid_ios_version_label
        index = [{
            "osStr": "iOS", "version": "27.4 beta", "build": "24D5036h",
            "released": "2026-12-01", "beta": True,
            "devices": {"iPhone16,1": {"ota": self.OTA_URL}}, "sources": [],
        }, {
            "osStr": "iOS", "version": "27.4 SDK", "build": "24D0000sdk",
            "released": "2026-12-01", "sources": [{
                "type": "ipsw", "deviceMap": ["iPhone16,1"],
                "links": [{"url": "https://updates.cdn-apple.com/iPhone16,1_27.4_24D0000sdk_Restore.ipsw"}],
            }],
        }, {
            "osStr": "iOS", "version": "27.4 Simulator", "build": "24D0000sim",
            "released": "2026-12-01", "devices": {"iPhone16,1": {"ota": self.OTA_URL}}, "sources": [],
        }]
        rows = Discovery.records(index, "iPhone16,1")
        self.assertEqual([(r["version"], r["base_version"], r["channel"]) for r in rows],
                         [("27.4 beta", "27.4", "beta")])
        self.assertEqual(canonical_ios_version("27.4 beta"), "27.4")
        for good in ("27.4", "27.4 beta", "27.4 beta 2", "27.4 RC", "27.4 RC 2", "26.3 (a)"):
            self.assertTrue(valid_ios_version_label(good), good)
        for bad in ("", "27.4 beta garbage", "27.4 SDK", "27.4 Simulator", "../../27.4", "beta"):
            self.assertFalse(valid_ios_version_label(bad), bad)

    def test_beta_fetch_passes_numeric_version_to_manifest_and_index(self):
        from carrier_cdn import ipsw, ota
        firmware = {
            "device": "iPhone16,1", "version": "27.4 beta", "base_version": "27.4",
            "build": "24D5036h", "urls": [],
            "ota_urls": [self.OTA_URL], "ota": True, "channel": "beta",
        }
        result = {"format": 1, "profiles": {}, "ios": "27.4"}
        with mock.patch.object(ipsw.Discovery, "find", return_value=firmware), \
                mock.patch.object(ota, "fetch_index_ota", return_value=result) as fetch:
            data = ipsw.fetch_index(device="iPhone16,1", hardware="D83AP",
                                    build="24D5036h", version="27.4 beta")
        fetch.assert_called_once_with(
            self.OTA_URL, device="iPhone16,1", hardware="D83AP",
            build="24D5036h", version="27.4", offline=False)
        self.assertEqual((data["channel"], data["ios"]), ("beta", "27.4"))
        # IPSW manifest uses ProductVersion "27.4" while AppleDB labels it beta.
        with mock.patch.object(ipsw, "RemoteRange") as remote:
            manifest = {
                "ProductBuildVersion": "24D5036h", "ProductVersion": "27.4",
                "SupportedProductTypes": ["iPhone16,1"],
                "BuildIdentities": [{
                    "Info": {"DeviceClass": "d83ap", "Variant": "Customer Erase Install (IPSW)",
                             "RestoreBehavior": "Erase"},
                    "Manifest": {"OS": {"Info": {"Path": "038-0001.dmg"}}},
                }],
            }
            import io
            import zipfile
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("BuildManifest.plist", __import__("plistlib").dumps(manifest))
                archive.writestr("038-0001.dmg", b"image", compress_type=zipfile.ZIP_STORED)
            buffer.seek(0)
            remote.return_value = buffer
            _, parsed, info = ipsw._remote_and_manifest(
                "https://updates.cdn-apple.com/x.ipsw", "iPhone16,1", "D83AP",
                "24D5036h", "27.4 beta")
        self.assertEqual((parsed["version"], info.filename), ("27.4", "038-0001.dmg"))

    def test_ota_links_are_strictly_validated(self):
        from carrier_cdn.discovery import valid_ota_url
        self.assertTrue(valid_ota_url(self.OTA_URL))
        for bad in (
            self.OTA_URL.replace("https://", "http://", 1),
            self.OTA_URL + "?x=1",
            self.OTA_URL.replace("updates.cdn-apple.com", "example.com"),
            self.OTA_URL.replace("/patches/", "/../patches/"),
            "https://updates.cdn-apple.com/file.ipa",
            "https://updates.cdn-apple.com:99999/file.zip",
            "https://[::1/file.zip",
        ):
            with self.subTest(url=bad):
                self.assertFalse(valid_ota_url(bad))

    def test_ota_source_without_a_device_binding_is_not_offered_to_any_device(self):
        from carrier_cdn.discovery import Discovery
        index = [{
            "osStr": "iOS", "version": "18.7.8", "build": "22H352",
            "released": "2026-04-22",
            "sources": [{
                "type": "ota", "links": [{"url": self.OTA_URL}],
            }],
        }]
        self.assertEqual(Discovery.records(index, "iPhone99,99"), [])
        self.assertEqual(Discovery.records(index, "iPhone14,3"), [])
        string_map = [{
            "osStr": "iOS", "version": "18.7.8", "build": "22H352",
            "released": "2026-04-22",
            "deviceMap": ["iPhone14,3", "iPhone14,30"],
            "sources": [{
                "type": "ota", "deviceMap": "iPhone14,30",
                "links": [{"url": self.OTA_URL}],
            }],
        }]
        self.assertEqual(Discovery.records(string_map, "iPhone14,3"), [])
        self.assertEqual(len(Discovery.records(string_map, "iPhone14,30")), 0)
        explicit_null = [{
            "osStr": "iOS", "version": "18.7.8", "build": "22H352",
            "released": "2026-04-22",
            "deviceMap": ["iPhone14,3"],
            "sources": [{
                "type": "ota", "deviceMap": None,
                "links": [{"url": self.OTA_URL}],
            }],
        }]
        self.assertEqual(Discovery.records(explicit_null, "iPhone14,3"), [])

    def test_fetching_index_from_ota_only_build_uses_the_ota_reader(self):
        from carrier_cdn import ipsw, ota
        firmware = {
            "device": "iPhone14,3", "version": "18.7.8", "build": "22H352",
            "urls": [], "ota_urls": [self.OTA_URL], "ota": True,
        }
        result = {"format": 1, "profiles": {"x.bundle": {}}, "source_url": self.OTA_URL}
        with mock.patch.object(ipsw.Discovery, "find", return_value=firmware), \
                mock.patch.object(ota, "fetch_index_ota", return_value=result) as fetch:
            data = ipsw.fetch_index(device="iPhone14,3", hardware="D64AP",
                                    build="22H352", version="18.7.8")
        fetch.assert_called_once_with(
            self.OTA_URL, device="iPhone14,3", hardware="D64AP",
            build="22H352", version="18.7.8", offline=False)
        self.assertEqual(data["channel"], "stable")

    def test_fetching_bundle_from_ota_only_build_uses_the_ota_reader(self):
        from carrier_cdn import ipsw, ota
        from pathlib import Path
        firmware = {
            "device": "iPhone14,3", "version": "18.7.8", "build": "22H352",
            "urls": [], "ota_urls": [self.OTA_URL], "ota": True,
        }
        with mock.patch.object(ipsw.Discovery, "find", return_value=firmware), \
                mock.patch.object(ota, "fetch_bundle_ota",
                                  return_value=Path("/tmp/example.bundle")) as fetch:
            path = ipsw.fetch_bundle(device="iPhone14,3", build="22H352", version="18.7.8",
                                     bundle="Telia_dk.bundle", identifier="com.apple.Telia_dk",
                                     hardware="D64AP")
        self.assertEqual(path, Path("/tmp/example.bundle"))
        fetch.assert_called_once_with(
            self.OTA_URL, device="iPhone14,3", hardware="D64AP", build="22H352",
            version="18.7.8", bundle="Telia_dk.bundle",
            identifier="com.apple.Telia_dk", offline=False)


class OtaArchiveTests(unittest.TestCase):
    OTA_URL = OtaDiscoveryTests.OTA_URL

    @staticmethod
    def _entry(path: str, data: bytes) -> bytes:
        import struct
        encoded = path.encode("utf-8")
        header = (b"TYP1F" + b"PATP" + struct.pack("<H", len(encoded)) + encoded
                  + b"DATC" + struct.pack("<Q", len(data)))
        return b"YAA1" + struct.pack("<H", 6 + len(header)) + header + data

    @staticmethod
    def _pbzx(data: bytes) -> bytes:
        import struct
        return (b"pbzx" + struct.pack(">Q", 0x800000)
                + struct.pack(">QQ", len(data), len(data)) + data)

    def _archive(self, *, build="22H352", product="iPhone14,3", hardware="D64AP",
                 version="18.7.8", device_class="iPhone"):
        import io
        import plistlib
        import struct
        import zipfile
        from pathlib import Path
        root = Path(__file__).resolve().parent / "embedded_catalog" / "telia62-d83" / "Telia_dk.bundle"
        files = {path.name: path.read_bytes() for path in root.iterdir() if path.is_file()}
        signatures = {path.name: path.read_bytes() for path in (root / "signatures").iterdir() if path.is_file()}
        override = "overrides_D83_D84_D37_D38.plist"
        stream = bytearray()
        prefix = "System/Library/Carrier Bundles/iPhone/"
        for name in ("Info.plist", "carrier.plist",
                     "overrides_D83_D84_D37_D38.der.pri", "signatures/common.plist",
                     "signatures/overrides_D83_D84_D37_D38.plist"):
            data = signatures[name.split("/", 1)[1]] if name.startswith("signatures/") else files[name]
            stream += self._entry(prefix + "Telia_dk.bundle/" + name, data)
        stream += self._entry(prefix + "Other.bundle/" + override, files[override])
        stream += self._entry(prefix + "Broken.bundle/Info.plist", files["Info.plist"])
        stream += self._entry(prefix + "Broken.bundle/signatures/common.plist",
                              signatures["common.plist"])
        links = (
            f"={prefix}Other.bundle/{override}\n"
            f"+{prefix}Telia_dk.bundle/{override}\n"
        ).encode()
        info = plistlib.dumps({
            "Build": build, "ProductVersion": version, "DeviceClass": device_class,
            "ProductType": product, "HardwareModel": hardware,
        })
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("AssetData/Info.plist", info)
            archive.writestr("AssetData/payloadv2/links.txt", links)
            archive.writestr("AssetData/payloadv2/payload.000",
                             self._pbzx(bytes(stream)), compress_type=zipfile.ZIP_STORED)
        return buffer.getvalue()

    class LocalRange:
        def __init__(self, data):
            self.data = data
            self.length = len(data)
            self.transferred = 0
            self.requests = 0
            self.etag = None

        def read(self, offset, size):
            if offset < 0 or size < 0 or offset + size > self.length:
                raise DynamicError("OTA range outside file")
            self.requests += 1
            self.transferred += size
            return self.data[offset:offset + size]

    def test_index_extract_and_hardlink_resolution(self):
        from carrier_cdn import ota
        from carrier_cdn.cache import validate_bundle
        from pathlib import Path
        import tempfile
        archive = ota.OTAArchive(
            self.OTA_URL, device="iPhone14,3", hardware="D64AP",
            build="22H352", version="18.7.8",
            remote=self.LocalRange(self._archive()))
        data = archive.index()
        self.assertEqual(data["hardware"], "d64")
        self.assertEqual(data["source_url"], self.OTA_URL)
        self.assertEqual(set(data["profiles"]), {"Telia_dk.bundle"})
        row = data["profiles"]["Telia_dk.bundle"]
        self.assertEqual((row["identifier"], row["version"]), ("com.apple.Telia_dk", "62.0"))
        self.assertTrue(row["apple_signatures_verified"])
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "Telia_dk.bundle"
            archive.extract_bundle("Telia_dk.bundle", target)
            validate_bundle(target, "com.apple.Telia_dk", "62.0")
            self.assertTrue((target / "overrides_D83_D84_D37_D38.plist").is_file())
            with self.assertRaisesRegex(DynamicError, "partial update"):
                archive.extract_bundle("Broken.bundle", Path(temporary) / "Broken.bundle")

    def test_index_includes_bundle_available_only_through_hardlinks(self):
        import io
        from pathlib import Path
        import plistlib
        import zipfile
        from carrier_cdn import ota
        from carrier_cdn.cache import validate_bundle
        root = Path(__file__).resolve().parent / "embedded_catalog" / "telia62-d83" / "Telia_dk.bundle"
        files = {path.relative_to(root).as_posix(): path.read_bytes()
                 for path in root.rglob("*") if path.is_file()}
        prefix = "System/Library/Carrier Bundles/iPhone/"
        stream = bytearray()
        for name, data in sorted(files.items()):
            stream += self._entry(prefix + "Storage.bundle/" + name, data)
        # The storage bundle itself is not complete/signed (extra unmodeled file),
        # so only the hardlink-only target can be indexed.
        stream += self._entry(prefix + "Storage.bundle/unmodeled.extra", b"x")
        link_lines = []
        for name in sorted(files):
            link_lines.append("=" + prefix + "Storage.bundle/" + name + "\n")
            link_lines.append("+" + prefix + "Telia_dk.bundle/" + name + "\n")
        info = plistlib.dumps({
            "Build": "22H352", "ProductVersion": "18.7.8", "DeviceClass": "iPhone",
            "ProductType": "iPhone14,3", "HardwareModel": "D64AP",
        })
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("AssetData/Info.plist", info)
            archive.writestr("AssetData/payloadv2/links.txt", "".join(link_lines).encode())
            archive.writestr("AssetData/payloadv2/payload.000",
                             self._pbzx(bytes(stream)), compress_type=zipfile.ZIP_STORED)
        loaded = ota.OTAArchive(
            self.OTA_URL, device="iPhone14,3", hardware="D64AP",
            build="22H352", version="18.7.8",
            remote=self.LocalRange(buffer.getvalue()))
        data = loaded.index()
        self.assertEqual(set(data["profiles"]), {"Telia_dk.bundle"})
        self.assertEqual(data["profiles"]["Telia_dk.bundle"]["version"], "62.0")
        import tempfile
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "Telia_dk.bundle"
            loaded.extract_bundle("Telia_dk.bundle", target)
            validate_bundle(target, "com.apple.Telia_dk", "62.0")

    def test_nested_yaa_offsets_reference_nested_buffer(self):
        from carrier_cdn import ota
        from carrier_cdn.cache import validate_bundle
        from pathlib import Path
        import struct
        import tempfile
        root = Path(__file__).resolve().parent / "embedded_catalog" / "telia62-d83" / "Telia_dk.bundle"
        files = {path.relative_to(root).as_posix(): path.read_bytes()
                 for path in root.rglob("*") if path.is_file()}
        prefix = "System/Library/Carrier Bundles/iPhone/Telia_dk.bundle/"
        nested = b"".join(self._entry(prefix + name, data) for name, data in sorted(files.items()))
        header = b"TYP1M" + b"YOP1E" + b"DATC" + struct.pack("<Q", len(nested))
        outer = b"YAA1" + struct.pack("<H", 6 + len(header)) + header + nested
        import io
        import plistlib
        import zipfile
        info = plistlib.dumps({
            "Build": "22H352", "ProductVersion": "18.7.8", "DeviceClass": "iPhone",
            "ProductType": "iPhone14,3", "HardwareModel": "D64AP",
        })
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("AssetData/Info.plist", info)
            archive.writestr("AssetData/payloadv2/links.txt", b"")
            archive.writestr("AssetData/payloadv2/payload.000",
                             self._pbzx(outer), compress_type=zipfile.ZIP_STORED)
        loaded = ota.OTAArchive(
            self.OTA_URL, device="iPhone14,3", hardware="D64AP",
            build="22H352", version="18.7.8", remote=self.LocalRange(buffer.getvalue()))
        data = loaded.index()
        self.assertIn("Telia_dk.bundle", data["profiles"])
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "Telia_dk.bundle"
            loaded.extract_bundle("Telia_dk.bundle", target)
            validate_bundle(target, "com.apple.Telia_dk", "62.0")

    def test_identity_and_zip_integrity_are_verified(self):
        from carrier_cdn import ota
        from carrier_cdn.errors import IntegrityError
        bad = ota.OTAArchive(
            self.OTA_URL, device="iPhone14,3", hardware="D64AP",
            build="22H351", version="18.7.8", remote=self.LocalRange(self._archive()))
        with self.assertRaisesRegex(DynamicError, "BuildVersion"):
            bad.load()
        # iOS 17.0 (21A331) uses DeviceClass "iPhone1"; it is still iPhone
        # hardware and exact model/board/build/version checks remain mandatory.
        numbered = ota.OTAArchive(
            self.OTA_URL, device="iPhone14,3", hardware="D64AP",
            build="22H352", version="18.7.8",
            remote=self.LocalRange(self._archive(device_class="iPhone1")))
        self.assertIn("Telia_dk.bundle", numbered.index()["profiles"])
        wrong_class = ota.OTAArchive(
            self.OTA_URL, device="iPhone14,3", hardware="D64AP",
            build="22H352", version="18.7.8",
            remote=self.LocalRange(self._archive(device_class="iPad")))
        with self.assertRaisesRegex(DynamicError, "DeviceClass"):
            wrong_class.load()
        corrupted = bytearray(self._archive())
        # Flip a byte inside the stored payload member data.
        position = corrupted.find(b"pbzx") + 1
        corrupted[position] ^= 0xFF
        archive = ota.OTAArchive(
            self.OTA_URL, device="iPhone14,3", hardware="D64AP",
            build="22H352", version="18.7.8", remote=self.LocalRange(bytes(corrupted)))
        with self.assertRaisesRegex(IntegrityError, "CRC"):
            archive.load()

    def test_large_links_manifest_is_accepted_like_real_ios17_ota(self):
        from carrier_cdn import ota
        carrier = "System/Library/Carrier Bundles/iPhone/Telia_dk.bundle/"
        line = "+" + carrier + "shared/FileWithLongPaddingName.plist\n"
        data = ("=" + carrier + "carrier.plist\n" + line * 95000).encode("utf-8")
        self.assertGreater(len(data), 8 << 20)
        self.assertLess(len(data), ota.MAX_LINKS)
        links = ota.parse_links(data)
        self.assertEqual(len(links), 1)

    def test_real_network_ios17_iphone1_ota_when_enabled(self):
        import os
        if os.environ.get("CARRIER_CDN_NETWORK_TESTS") != "1":
            self.skipTest("set CARRIER_CDN_NETWORK_TESTS=1 for real Apple OTA test")
        from carrier_cdn import ipsw
        url = (
            "https://updates.cdn-apple.com/2023FallFCS/patches/042-53582/"
            "C2FFB89A-C17C-4F47-9801-1D94D9E2699A/com_apple_MobileAsset_SoftwareUpdate/"
            "e5daa4b8a74b69cfbea11c5bbe192f5fe3c36d25.zip"
        )
        firmware = {
            "device": "iPhone16,1", "version": "17.0", "build": "21A331",
            "urls": [], "ota_urls": [url], "ota": True, "channel": "stable",
        }
        with mock.patch.object(ipsw.Discovery, "find", return_value=firmware):
            data = ipsw.fetch_index(device="iPhone16,1", hardware="D83AP",
                                    build="21A331", version="17.0")
        self.assertEqual((data["device"], data["hardware"], data["ios"]),
                         ("iPhone16,1", "d83", "17.0"))
        self.assertGreater(len(data["profiles"]), 150)

    def test_fetch_bundle_ota_uses_archive_cache_and_rejects_partial(self):
        from carrier_cdn import ota
        from pathlib import Path
        import tempfile
        payload = self._archive()
        with mock.patch.object(ota, "OTARange", side_effect=lambda url: self.LocalRange(payload)):
            ota.clear_archive_cache()
            try:
                result = ota.fetch_bundle_ota(
                    self.OTA_URL, device="iPhone14,3", hardware="D64AP",
                    build="22H352", version="18.7.8", bundle="Telia_dk.bundle",
                    identifier="com.apple.Telia_dk")
                try:
                    self.assertTrue(Path(result).is_dir())
                    self.assertEqual(Path(result).parent.name[:7], "cs-cdn-")
                finally:
                    import shutil
                    shutil.rmtree(Path(result).parent, ignore_errors=True)
                with self.assertRaisesRegex(DynamicError, "partial.*update"):
                    ota.fetch_bundle_ota(
                        self.OTA_URL, device="iPhone14,3", hardware="D64AP",
                        build="22H352", version="18.7.8", bundle="Broken.bundle",
                        identifier="com.apple.Telia_dk")
            finally:
                ota.clear_archive_cache()

    def test_real_network_ota_index_and_bundle_when_enabled(self):
        import os
        if os.environ.get("CARRIER_CDN_NETWORK_TESTS") != "1":
            self.skipTest("set CARRIER_CDN_NETWORK_TESTS=1 for real Apple OTA test")
        from pathlib import Path
        from carrier_cdn import ipsw
        from carrier_cdn.cache import validate_bundle
        firmware = {
            "device": "iPhone14,3", "version": "18.7.8", "build": "22H352",
            "urls": [], "ota_urls": [self.OTA_URL], "ota": True, "channel": "stable",
        }
        with mock.patch.object(ipsw.Discovery, "find", return_value=firmware):
            data = ipsw.fetch_index(device="iPhone14,3", hardware="D64AP",
                                    build="22H352", version="18.7.8")
            self.assertEqual(data["device"], "iPhone14,3")
            self.assertEqual(data["hardware"], "d64")
            self.assertEqual(data["source_url"], self.OTA_URL)
            self.assertIn("BhartiAirtel_ga.bundle", data["profiles"])
            self.assertNotIn("Telia_dk.bundle", data["profiles"])
            path = ipsw.fetch_bundle(
                device="iPhone14,3", build="22H352", version="18.7.8",
                bundle="BhartiAirtel_ga.bundle", identifier="com.apple.BhartiAirtel_ga",
                hardware="D64AP")
        try:
            groups = validate_bundle(path, "com.apple.BhartiAirtel_ga", "64.0")
            self.assertIn("common", groups)
            self.assertTrue((path / "supported_devices.plist").is_file())
        finally:
            import shutil
            shutil.rmtree(Path(path).parent, ignore_errors=True)
        import json
        import tempfile
        from carrier_cdn.index import make_profile
        from carrier_cdn.provider import DynamicProvider
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            provider = DynamicProvider(index_root=root / "indexes", cache_root=root / "cache")
            row = make_profile(
                data, "BhartiAirtel_ga.bundle", data["profiles"]["BhartiAirtel_ga.bundle"],
                {"product": "iPhone14,3", "hardware": "D64AP"})
            self.assertEqual(row["cdn"]["source_url"], self.OTA_URL)
            cached = provider.materialize(row)
            metadata = json.loads(provider.cache.metadata_path(
                "iPhone14,3", "22H352", "64.0", "BhartiAirtel_ga.bundle",
                hardware="D64AP").read_text(encoding="utf-8"))
            self.assertEqual(metadata["source_url"], self.OTA_URL)
            validate_bundle(cached, "com.apple.BhartiAirtel_ga", "64.0")
            offline = DynamicProvider(
                index_root=root / "indexes", cache_root=root / "cache", offline=True)
            validate_bundle(offline.materialize(row), "com.apple.BhartiAirtel_ga", "64.0")


class DynamicIndexAndDiscoveryFailureTests(unittest.TestCase):
    OTA_URL = OtaDiscoveryTests.OTA_URL

    def test_empty_or_malformed_dynamic_index_is_fatal_not_static_fallback(self):
        import json
        import tempfile
        from pathlib import Path
        from carrier_cdn import integration
        from carrier_cdn.errors import IndexError as CDNIndexError
        from carrier_cdn.provider import DynamicProvider
        overview = {"product": "iPhone16,1", "hardware": "D83AP",
                    "version": "27.2.1", "build": "24B156"}
        cases = [
            {"format": 1, "device": "iPhone16,1", "build": "24B156",
             "ios": "27.2.1", "hardware": "d83", "profiles": {}},
            {"format": 1, "device": "iPhone16,1", "build": "24B156",
             "ios": "27.2.1", "hardware": "d83", "profiles": {"x.bundle": {}},
             "channel": "unknown"},
            {"format": 1, "device": "iPhone16,1", "build": "", "ios": "27.2.1",
             "hardware": "d83", "profiles": {"x.bundle": {}}},
            {"format": 1, "device": "iPhone16,1", "build": "24B156",
             "ios": "27.2.1", "hardware": "d83", "profiles": {"x.bundle": None}},
            {"format": 1, "device": "iPhone16,1", "build": "24B156",
             "ios": "27.2.1", "hardware": "d83",
             "profiles": {"x.bundle": {"identifier": "com.apple.x", "version": "bad"}}},
            {"format": 1, "device": "iPhone16,1", "build": "24B156",
             "ios": "27.2.1", "hardware": "d83",
             "profiles": {"._hidden.bundle": {"identifier": "com.apple.x", "version": "1.0"}}},
        ]
        for index in cases:
            with self.subTest(index=index), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                indexes = root / "indexes"; indexes.mkdir()
                (indexes / "iPhone16,1_24B156_d83.json").write_text(
                    json.dumps(index), encoding="utf-8")
                provider = DynamicProvider(index_root=indexes, cache_root=root / "cache", offline=True)
                with mock.patch.object(integration, "provider", return_value=provider):
                    with self.assertRaises(CDNIndexError):
                        integration.dynamic_profiles({}, overview)

    def test_oversized_dynamic_index_is_fatal_integrity_error(self):
        import tempfile
        from pathlib import Path
        from carrier_cdn import integration
        from carrier_cdn.errors import IntegrityError
        from carrier_cdn.provider import DynamicProvider
        overview = {"product": "iPhone16,1", "hardware": "D83AP",
                    "version": "27.2.1", "build": "24B156"}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            indexes = root / "indexes"; indexes.mkdir()
            path = indexes / "iPhone16,1_24B156_d83.json"
            with path.open("wb") as handle:
                handle.truncate((16 << 20) + 1)
            provider = DynamicProvider(index_root=indexes, cache_root=root / "cache", offline=True)
            with mock.patch.object(integration, "provider", return_value=provider):
                with self.assertRaises(IntegrityError):
                    integration.dynamic_profiles({}, overview)

    def test_http_429_and_5xx_use_previous_verified_appledb_cache(self):
        import json
        import tempfile
        import urllib.error
        from pathlib import Path
        from carrier_cdn.discovery import Discovery, APPLE_DB_URL
        cached = [{"osStr": "iOS", "version": "27.4", "build": "24D5036h"}]
        for code in (429, 500, 502, 503, 504):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temp:
                discovery = Discovery(Path(temp) / "metadata")
                discovery.index_path.write_text(json.dumps(cached), encoding="utf-8")
                error = urllib.error.HTTPError(APPLE_DB_URL, code, "busy", {}, None)
                try:
                    with mock.patch("carrier_cdn.discovery.request_json", side_effect=error):
                        self.assertEqual(discovery.load(), cached)
                finally:
                    error.close()

    def test_http_404_is_not_hidden_by_cache(self):
        import json
        import tempfile
        import urllib.error
        from pathlib import Path
        from carrier_cdn.discovery import Discovery, APPLE_DB_URL
        with tempfile.TemporaryDirectory() as temp:
            discovery = Discovery(Path(temp) / "metadata")
            discovery.index_path.write_text(json.dumps([{"osStr": "iOS"}]), encoding="utf-8")
            error = urllib.error.HTTPError(APPLE_DB_URL, 404, "missing", {}, None)
            try:
                with mock.patch("carrier_cdn.discovery.request_json", side_effect=error):
                    with self.assertRaises(urllib.error.HTTPError):
                        discovery.load()
            finally:
                error.close()


class FetchFailureTests(unittest.TestCase):
    def test_offline_and_missing_hardware_fail_closed(self):
        with self.assertRaisesRegex(DynamicError, "network is disabled"):
            ipsw.fetch_bundle(device="iPhone16,1", build="24B156", version="27.2.1",
                              bundle="x.bundle", identifier="com.apple.x", offline=True)
        with self.assertRaisesRegex(DynamicError, "HardwareModel"):
            ipsw.fetch_index(device="iPhone16,1", hardware="", build="24B156", version="27.2.1")

    def test_every_url_failure_is_reported(self):
        firmware = {"urls": ["https://a", "https://b"], "channel": "stable"}
        with mock.patch.object(ipsw.Discovery, "find", return_value=firmware), \
                mock.patch.object(ipsw, "_remote_and_manifest", side_effect=IntegrityError("bad")):
            with self.assertRaises(DynamicError) as ctx:
                ipsw.fetch_index(device="iPhone16,1", hardware="D83AP",
                                 build="24B156", version="27.2.1")
            self.assertEqual(str(ctx.exception).count("bad"), 2, str(ctx.exception))


class LzfseTests(unittest.TestCase):
    def test_rejects_invalid_expected_size(self):
        with self.assertRaisesRegex(DynamicError, "Invalid LZFSE size"):
            lzfse.decode(b"x", 0)

    def test_uses_the_python_decoder_and_rejects_size_mismatch(self):
        module = mock.Mock()
        module.decompress.return_value = b"payload"
        with mock.patch.dict("sys.modules", {"lzfse": module}), \
                mock.patch.object(lzfse.sys, "platform", "linux"):
            self.assertEqual(lzfse.decode(b"x", 7), b"payload")
            with self.assertRaisesRegex(DynamicError, "size mismatch"):
                lzfse.decode(b"x", 8)

    def test_unavailable_decoder_fails_closed(self):
        with mock.patch.dict("sys.modules", {"lzfse": None}), \
                mock.patch.object(lzfse.sys, "platform", "linux"):
            with self.assertRaises(DynamicError):
                lzfse.decode(b"x", 1)


class ExpertPolicyTests(unittest.TestCase):
    def test_ios_version_gate_is_stock_by_default_and_warns_in_expert(self):
        import carrier_app
        phone = {"version": "17.5.1", "build": "21F90",
                 "product": "iPhone15,2", "hardware": "D73AP"}
        with mock.patch.object(carrier_app, "_cdn_integration", return_value=None):
            with self.assertRaisesRegex(carrier_app.BuildError, "18.0"):
                carrier_app.require_supported_ios(phone)
            with mock.patch("builtins.print") as printed:
                carrier_app.require_supported_ios(phone, expert=True)
            text = " ".join(str(a) for call in printed.call_args_list for a in call.args)
            self.assertIn("ВНИМАНИЕ", text)
            self.assertIn("экспертном режиме", text)

    def test_downgrade_guard_blocks_stock_and_warns_in_expert(self):
        import carrier_app
        state = {"slot": "kOne", "imsi": "250010000000001", "iccid": "8970100000000000001",
                 "bundle_identifier": "com.apple.Vodafone_ro", "bundle_version": "73.0"}
        info = {"status": "bound",
                "identity": {"bundle_identifier": "com.apple.Vodafone_ro", "bundle_version": "73.0"},
                "live": {"bundle_identifier": "com.apple.Vodafone_ro", "bundle_version": "73.0"},
                "versions": ["73.0"], "matches_live": True}
        with mock.patch.object(carrier_app, "binding_verdict", return_value=("guard", info)):
            with self.assertRaisesRegex(carrier_app.BuildError, "более старая версия"):
                carrier_app.refuse_downgrade_over_own_package(state, "com.apple.Telia_dk", "68.0", "Telia_dk 68.0")
            with mock.patch("builtins.print") as printed:
                carrier_app.refuse_downgrade_over_own_package(
                    state, "com.apple.Telia_dk", "68.0", "Telia_dk 68.0", expert=True)
            text = " ".join(str(a) for call in printed.call_args_list for a in call.args)
            self.assertIn("ВНИМАНИЕ", text)
            self.assertIn("экспертном режиме", text)

    def test_install_compatibility_stock_rejects_other_board_and_expert_warns(self):
        import carrier_app
        profile = {"label": "Vodafone_ro 73.0",
                   "path": "vodafone-d83/Vodafone_ro.bundle"}
        phone = {"slot": "kOne", "product": "iPhone14,3", "hardware": "D64AP",
                 "version": "18.7.8", "build": "22H352"}
        with self.assertRaisesRegex(carrier_app.BuildError, "не содержит настроек для платы"):
            carrier_app.install_compatibility(profile, phone)
        with mock.patch("builtins.print") as printed:
            carrier_app.install_compatibility(profile, phone, expert=True)
        text = " ".join(str(a) for call in printed.call_args_list for a in call.args)
        self.assertIn("ВНИМАНИЕ", text)
        self.assertIn("несовместим", text)
        with self.assertRaisesRegex(carrier_app.BuildError, "модель и плату"):
            carrier_app.install_compatibility(profile, {"slot": "kOne"}, expert=True)

    def test_expert_can_install_an_older_package_over_a_newer_active_version(self):
        import carrier_app
        from pathlib import Path
        state = {"slot": "kOne", "imsi": "250010000000001", "iccid": "8970100000000000001",
                 "bundle_identifier": "com.apple.Vodafone_ro", "bundle_version": "73.0",
                 "product": "iPhone14,3", "hardware": "D64AP"}
        profile = {"identifier": "com.apple.Vodafone_ro", "version": "68.0",
                   "path": "cached-old", "label": "Vodafone_ro 68.0"}
        original = {"bundle_identifier": "com.apple.MTS_ru", "bundle_version": "64.0"}
        with mock.patch.object(carrier_app, "install_compatibility") as compat, \
                mock.patch.object(carrier_app, "refuse_unresolved_attempt"), \
                mock.patch.object(carrier_app, "refuse_downgrade_over_own_package") as downgrade, \
                mock.patch.object(carrier_app, "audit_entry"), \
                mock.patch.object(carrier_app, "prepare_package", return_value=Path("/tmp/pkg")) as prepare, \
                mock.patch.object(carrier_app, "choice_warnings"), \
                mock.patch.object(carrier_app, "remember_baseline", return_value=original), \
                mock.patch.object(carrier_app, "exact_profile", return_value=profile), \
                mock.patch.object(carrier_app, "save_rollback_package"), \
                mock.patch("builtins.print"):
            stock_plan = carrier_app.build_plan(
                [profile], [state], {"kOne": profile}, allow_legacy_prompt=False)
            self.assertEqual(stock_plan, [])
            prepare.assert_not_called()
            expert_plan = carrier_app.build_plan(
                [profile], [state], {"kOne": profile}, allow_legacy_prompt=False, expert=True)
        self.assertIsNotNone(expert_plan)
        self.assertEqual(len(expert_plan), 1)
        self.assertEqual(expert_plan[0][1], profile)
        compat.assert_called_once_with(profile, state, expert=True)
        downgrade.assert_called_once_with(
            state, profile["identifier"], profile["version"], profile["label"], expert=True)

    def test_expert_can_replace_an_active_package_with_another_variant_of_same_version(self):
        import carrier_app
        from pathlib import Path
        state = {"slot": "kOne", "imsi": "250010000000001", "iccid": "8970100000000000001",
                 "bundle_identifier": "com.apple.Vodafone_ro", "bundle_version": "73.0",
                 "product": "iPhone14,3", "hardware": "D64AP"}
        profile = {"identifier": "com.apple.Vodafone_ro", "version": "73.0",
                   "path": "cache/iPhone14,3/22H352/d64/73.0/Vodafone_ro.bundle",
                   "label": "Vodafone_ro 73.0"}
        original = {"bundle_identifier": "com.apple.MTS_ru", "bundle_version": "64.0"}
        with mock.patch.object(carrier_app, "install_compatibility"), \
                mock.patch.object(carrier_app, "refuse_unresolved_attempt"), \
                mock.patch.object(carrier_app, "refuse_downgrade_over_own_package"), \
                mock.patch.object(carrier_app, "audit_entry"), \
                mock.patch.object(carrier_app, "prepare_package", return_value=Path("/tmp/pkg")), \
                mock.patch.object(carrier_app, "choice_warnings"), \
                mock.patch.object(carrier_app, "remember_baseline", return_value=original), \
                mock.patch.object(carrier_app, "exact_profile", return_value=profile), \
                mock.patch.object(carrier_app, "save_rollback_package"), \
                mock.patch("builtins.print"):
            stock_plan = carrier_app.build_plan(
                [profile], [state], {"kOne": profile}, allow_legacy_prompt=False)
            self.assertEqual(stock_plan, [])
            expert_plan = carrier_app.build_plan(
                [profile], [state], {"kOne": profile}, allow_legacy_prompt=False, expert=True)
        self.assertIsNotNone(expert_plan)
        self.assertEqual(len(expert_plan), 1)
        self.assertEqual(expert_plan[0][1], profile)

    def test_reset_expert_gate_passes_expert_flag_only_in_expert_mode(self):
        from gui_backend import Engine
        from test_gui_backend import FakeCore
        calls = []
        async def execute_reset(items, **kwargs):
            calls.append(("execute", kwargs))
            return 0
        core = FakeCore()
        core.require_supported_ios = lambda overview, **kwargs: calls.append(("gate", kwargs))
        core.execute_reset = execute_reset
        try:
            engine = Engine(core)
            engine.refresh()
            with engine.callbacks(lambda text: None, lambda prompt, transcript: True):
                calls.clear()
                self.assertEqual(engine.reset(["kOne"]), 0)
                self.assertEqual(calls, [("gate", {}), ("execute", {})])
                engine.set_expert_mode(True)
                calls.clear()
                self.assertEqual(engine.reset(["kOne"]), 0)
                self.assertEqual(calls, [("gate", {"expert": True}),
                                         ("execute", {"expert": True})])
        finally:
            core.tmp.cleanup()


    def test_manifest_target_mismatch_warns_only_in_expert(self):
        import carrier_app
        state = {"slot": "kOne", "udid": "00008110-000000000000001E",
                 "product": "iPhone16,1", "hardware": "D83AP",
                 "version": "27.2.1", "build": "24B156"}
        old = {"product": "iPhone14,5", "hardware": "D63AP",
               "version": "18.3", "build": "21E236"}
        manifest = {"target": old, "prepared_from": old}
        with self.assertRaisesRegex(carrier_app.BuildError, "product=iPhone14,5"):
            carrier_app._require_manifest_target(manifest, state, required=True)
        with mock.patch("builtins.print") as printed:
            carrier_app._require_manifest_target(manifest, state, required=True, expert=True)
        text = " ".join(str(a) for call in printed.call_args_list for a in call.args)
        self.assertIn("ВНИМАНИЕ", text)
        self.assertIn("18.3", text)
        self.assertIn("экспертном режиме", text)
        with self.assertRaisesRegex(carrier_app.BuildError, "target и prepared_from"):
            carrier_app._require_manifest_target({}, state, required=True, expert=True)

    def test_catalog_source_ios_warning_in_expert(self):
        import carrier_app
        profile = {"label": "Telia_dk 62.0", "path": "telia62-d83/Telia_dk.bundle",
                   "identifier": "com.apple.Telia_dk", "version": "62.0", "ios": "18.3"}
        phone = {"slot": "kOne", "product": "iPhone16,1", "hardware": "D83AP",
                 "version": "27.2.1", "build": "24B156"}
        with mock.patch("builtins.print") as printed:
            carrier_app.install_compatibility(profile, phone, expert=True)
        text = " ".join(str(a) for call in printed.call_args_list for a in call.args)
        self.assertIn("iOS 18.3", text)
        self.assertIn("27.2.1", text)
        self.assertIn("возможна несовместимость", text)

    def test_expert_profiles_include_all_embedded_variants(self):
        import carrier_app
        catalog = carrier_app.load_catalog()
        overview = {"product": "iPhone16,1", "hardware": "D83AP",
                    "version": "27.2.1", "build": "24B156"}
        family = carrier_app.matching_family(catalog, overview)
        stock = carrier_app.profiles_for(catalog, family, overview)
        expert = carrier_app.profiles_for(catalog, family, overview, all_variants=True)
        stock_paths = {str(row["path"]) for row in stock}
        expert_paths = [str(row["path"]) for row in expert]
        self.assertIn("telia62-d83/Telia_dk.bundle", stock_paths)
        self.assertNotIn("telia62-d63/Telia_dk.bundle", stock_paths)
        self.assertIn("telia62-d63/Telia_dk.bundle", expert_paths)
        self.assertEqual(len(expert_paths), len(set(expert_paths)))

    def test_gui_bind_uses_retry_confirmation_only_for_unresolved_attempt(self):
        from pathlib import Path
        from gui_backend import Engine, identity
        from test_gui_backend import FakeCore, P1
        class RetryCore(FakeCore):
            def __init__(self):
                super().__init__()
                self.unresolved = False
                self.plan_kwargs = None
                self.confirm_args = None
            def has_unresolved_attempt(self, line):
                return self.unresolved
            def build_plan(self, profiles, chosen, selected, **kwargs):
                self.plan_kwargs = dict(kwargs)
                return [(line, selected[line['slot']], Path('test')) for line in chosen]
            def confirm_plan(self, plan, word, **kwargs):
                self.confirm_args = (word, dict(kwargs))
                return 0 if self.input('Подтвердите ' + word) == word else 2
        core = RetryCore()
        try:
            engine = Engine(core)
            engine.refresh()
            with engine.callbacks(lambda text: None, lambda prompt, transcript: True):
                self.assertEqual(engine.bind({'kOne': identity(P1)}), 0)
                self.assertEqual(core.confirm_args[0], 'INSTALL')
                self.assertNotIn('allow_unresolved', core.plan_kwargs)
                self.assertNotIn('allow_unresolved', core.confirm_args[1])
                core.unresolved = True
                self.assertEqual(engine.bind({'kOne': identity(P1)}), 0)
                self.assertEqual(core.confirm_args[0], 'RETRY')
                self.assertTrue(core.plan_kwargs['allow_unresolved'])
                self.assertTrue(core.confirm_args[1]['allow_unresolved'])
        finally:
            core.tmp.cleanup()

    def test_standalone_installer_accepts_expert_flag(self):
        from tools import install_prepared_pair as pair
        args = pair.parser().parse_args(
            ["--pair", "/tmp/pair", "install", "forward", "--execute", "--expert"])
        self.assertTrue(args.expert)
        args = pair.parser().parse_args(["--pair", "/tmp/pair", "preflight", "forward"])
        self.assertFalse(args.expert)

    def test_standalone_installer_expert_downgrade_is_not_skipped(self):
        from tools import install_prepared_pair as pair
        state = {"bundle_identifier": "com.apple.Telia_dk", "bundle_version": "68.0"}
        self.assertTrue(pair.already_active_state(state, "com.apple.Telia_dk", "68.0"))
        self.assertTrue(pair.already_active_state(state, "com.apple.Telia_dk", "62.0"))
        self.assertFalse(pair.already_active_state(
            state, "com.apple.Telia_dk", "62.0", expert=True))
        self.assertFalse(pair.already_active_state(
            state, "com.apple.Telia_dk", "68.0", expert=True))
        self.assertFalse(pair.already_active_state(
            state, "com.apple.Vodafone_ro", "62.0", expert=True))

    def test_ios_tuple_keeps_minor_version_for_beta_and_rapid_security_labels(self):
        import carrier_app
        self.assertEqual(carrier_app._ios_tuple("27.4 beta"), (27, 4))
        self.assertEqual(carrier_app._ios_tuple("26.3 (a)"), (26, 3))
        self.assertEqual(carrier_app._ios_tuple("27.2.1"), (27, 2))
        catalog = carrier_app.load_catalog()
        self.assertEqual(
            carrier_app.catalog_release_for(catalog, carrier_app._ios_tuple("27.4 beta")),
            (27, 2))

    def test_unresolved_attempt_is_not_hidden_by_active_shortcut(self):
        import carrier_app
        from pathlib import Path
        state = {"slot": "kOne", "imsi": "250010000000001", "iccid": "8970100000000000001",
                 "bundle_identifier": "com.apple.Vodafone_ro", "bundle_version": "73.0",
                 "product": "iPhone14,3", "hardware": "D64AP"}
        profile = {"identifier": "com.apple.Vodafone_ro", "version": "73.0",
                   "path": "vodafone-d64/Vodafone_ro.bundle", "label": "Vodafone_ro 73.0"}
        original = {"bundle_identifier": "com.apple.MTS_ru", "bundle_version": "64.0"}
        with mock.patch.object(carrier_app, "has_unresolved_attempt", return_value=True), \
                mock.patch.object(carrier_app, "refuse_unresolved_attempt") as refuse, \
                mock.patch.object(carrier_app, "install_compatibility"), \
                mock.patch.object(carrier_app, "refuse_downgrade_over_own_package"), \
                mock.patch.object(carrier_app, "audit_entry"), \
                mock.patch.object(carrier_app, "prepare_package", return_value=Path("/tmp/pkg")), \
                mock.patch.object(carrier_app, "choice_warnings"), \
                mock.patch.object(carrier_app, "remember_baseline", return_value=original), \
                mock.patch.object(carrier_app, "exact_profile", return_value=profile), \
                mock.patch.object(carrier_app, "save_rollback_package"), \
                mock.patch("builtins.print"):
            plan = carrier_app.build_plan(
                [profile], [state], {"kOne": profile}, allow_legacy_prompt=False,
                allow_unresolved=True)
            self.assertEqual(len(plan), 1)
            refuse.assert_called_once_with(state, profile["label"], allow=True)
            refuse.reset_mock()
            refuse.side_effect = carrier_app.BuildError("незавершённая установка")
            with self.assertRaisesRegex(carrier_app.BuildError, "незавершённая установка"):
                carrier_app.build_plan(
                    [profile], [state], {"kOne": profile}, allow_legacy_prompt=False)
            refuse.assert_called_once_with(state, profile["label"])

    def test_expert_restore_is_not_skipped_as_already_active_and_warns(self):
        import carrier_app
        from pathlib import Path
        state = {"slot": "kOne", "imsi": "250010000000001", "iccid": "8970100000000000001",
                 "bundle_identifier": "com.apple.Telia_dk", "bundle_version": "73.0",
                 "product": "iPhone16,1", "hardware": "D83AP"}
        profile = {"identifier": "com.apple.Telia_dk", "version": "62.0",
                   "path": "telia62-d83/Telia_dk.bundle", "label": "Telia_dk 62.0"}
        original = {"bundle_identifier": "com.apple.Telia_dk", "bundle_version": "62.0"}
        with mock.patch.object(carrier_app, "remember_baseline", return_value=original), \
                mock.patch.object(carrier_app, "cached_rollback_package", return_value=None), \
                mock.patch.object(carrier_app, "exact_profile", return_value=profile), \
                mock.patch.object(carrier_app, "refuse_unresolved_attempt"), \
                mock.patch.object(carrier_app, "audit_entry"), \
                mock.patch.object(carrier_app, "prepare_package", return_value=Path("/tmp/pkg")), \
                mock.patch.object(carrier_app, "save_rollback_package"), \
                mock.patch.object(carrier_app, "install_compatibility") as compat, \
                mock.patch("builtins.print"):
            stock_plan, _notes = carrier_app.build_restore_plan(
                [profile], [state], allow_legacy_prompt=False)
            self.assertEqual(stock_plan, [])
            expert_plan, _notes = carrier_app.build_restore_plan(
                [profile], [state], allow_legacy_prompt=False, expert=True)
            self.assertEqual(len(expert_plan), 1)
            compat.assert_called_once_with(profile, state, expert=True)

    def test_engine_restore_passes_expert_flag_to_plan_builder(self):
        from pathlib import Path
        from gui_backend import Engine
        from test_gui_backend import FakeCore, P1
        class RestoreCore(FakeCore):
            restore_expert = None
            def build_restore_plan(self, profiles, chosen, *, allow_legacy_prompt, expert=False):
                self.restore_expert = expert
                return [(chosen[0], P1, Path("test"))], []
        core = RestoreCore()
        try:
            engine = Engine(core)
            engine.refresh()
            engine.set_expert_mode(True)
            with engine.callbacks(lambda text: None, lambda prompt, transcript: True):
                self.assertEqual(engine.restore(["kOne"]), 0)
                self.assertTrue(core.restore_expert)
                core.restore_expert = None
                engine.set_expert_mode(False)
                self.assertEqual(engine.restore(["kOne"]), 0)
                self.assertFalse(core.restore_expert)
        finally:
            core.tmp.cleanup()

    def test_batch_bundle_fetcher_uses_the_ota_reader(self):
        from pathlib import Path
        from gui_backend import BatchBundleFetcher
        from carrier_cdn import ipsw, ota
        firmware = {
            "device": "iPhone14,3", "version": "18.7.8", "build": "22H352",
            "urls": [], "ota_urls": [OtaDiscoveryTests.OTA_URL], "ota": True,
        }
        batch = BatchBundleFetcher({
            "product": "iPhone14,3", "build": "22H352",
            "version": "18.7.8", "hardware": "D64AP",
        })
        try:
            with mock.patch.object(ipsw.Discovery, "find", return_value=firmware), \
                    mock.patch.object(ota, "fetch_bundle_ota",
                                      return_value=Path("/tmp/example.bundle")) as fetch:
                result = batch(
                    device="iPhone14,3", build="22H352", version="18.7.8",
                    bundle="BhartiAirtel_ga.bundle",
                    identifier="com.apple.BhartiAirtel_ga",
                    hardware="D64AP", offline=False)
            self.assertEqual(result, Path("/tmp/example.bundle"))
            fetch.assert_called_once_with(
                OtaDiscoveryTests.OTA_URL, device="iPhone14,3", hardware="D64AP",
                build="22H352", version="18.7.8", bundle="BhartiAirtel_ga.bundle",
                identifier="com.apple.BhartiAirtel_ga", offline=False)
        finally:
            batch.close()


if __name__ == "__main__":
    unittest.main()

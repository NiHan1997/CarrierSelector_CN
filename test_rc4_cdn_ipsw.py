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


if __name__ == "__main__":
    unittest.main()

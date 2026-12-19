"""Exercise D5 with real ECDSA; only the production public point is replaced."""
import hashlib
import importlib.util
import plistlib
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from tools import build_selector_ipcc as builder
from tools import install_prepared_pair as installer

FIXTURES = Path(__file__).resolve().parent / 'legacy_fixtures' / 'd5'
ROTATED_KEY_BUNDLE = (Path(__file__).resolve().parent / 'tests' / 'fixtures'
                      / 'apple-key-2026' / '1and1_de.bundle')
SELECTOR = 'test-selector.bundle'


def manifest(filename):
    payload = (FIXTURES / filename).read_bytes()
    return {'selector_sha256': hashlib.sha256(SELECTOR.encode()).hexdigest(),
            'packages': [{'role': 'forward', 'file': filename,
                          'bundle_identifier': 'com.apple.testfixture', 'bundle_version': '1.0',
                          'sha256': hashlib.sha256(payload).hexdigest()}]}


@unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is not installed')
class TestSignatureFixtures(unittest.TestCase):
    def test_valid_ipcc_signature_accepted(self):
        with mock.patch.object(builder, 'APPLE_PRODUCTION_P384', (FIXTURES / 'test-public-point.bin').read_bytes()):
            self.assertEqual(installer.inspect_package(FIXTURES, 'forward', manifest('valid.ipcc')),
                             (FIXTURES / 'valid.ipcc').read_bytes())

    def test_tampered_ipcc_signature_rejected(self):
        # The manifest digest is recomputed for the modified archive so rejection
        # must come from ECDSA verification rather than the outer hash gate.
        with mock.patch.object(builder, 'APPLE_PRODUCTION_P384', (FIXTURES / 'test-public-point.bin').read_bytes()):
            with self.assertRaisesRegex(builder.BuildError, 'invalid Apple signature group'):
                installer.inspect_package(FIXTURES, 'forward', manifest('tampered.ipcc'))

    def test_fixture_not_accepted_with_production_key(self):
        with self.assertRaisesRegex(builder.BuildError, 'invalid Apple signature group'):
            installer.inspect_package(FIXTURES, 'forward', manifest('valid.ipcc'))


@unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is not installed')
class TestRotatedAppleKey2026(unittest.TestCase):
    """Real 27.4 beta bundle (1and1_de 74.5.1, D83) signed by Apple's rotated P-384 key."""
    def test_real_27_4_beta_bundle_verifies_with_pinned_new_key(self):
        files, info = builder.read_bundle(ROTATED_KEY_BUNDLE)
        self.assertEqual((info['CFBundleIdentifier'], info['CFBundleVersion']),
                         ('com.apple.1and1_de', '74.5.1'))
        groups = builder.verify_apple_signatures(files)
        self.assertEqual(set(groups), {'common', 'D83_D84_D37_D38'})

    def test_tampered_common_and_override_are_rejected(self):
        files, _info = builder.read_bundle(ROTATED_KEY_BUNDLE)
        common = dict(files)
        carrier = plistlib.loads(common['carrier.plist'])
        carrier['CarrierName'] = 'tampered'
        common['carrier.plist'] = plistlib.dumps(carrier, fmt=plistlib.FMT_BINARY, sort_keys=True)
        with self.assertRaisesRegex(builder.BuildError, 'invalid Apple signature group: common'):
            builder.verify_apple_signatures(common)
        override = dict(files)
        override['overrides_D83_D84_D37_D38.der.pri'] = (
            override['overrides_D83_D84_D37_D38.der.pri'] + b'\0')
        with self.assertRaisesRegex(builder.BuildError, 'invalid Apple signature group: D83_D84_D37_D38'):
            builder.verify_apple_signatures(override)

    def test_cache_error_reports_underlying_signature_cause(self):
        from carrier_cdn.cache import validate_bundle
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / '1and1_de.bundle'
            shutil.copytree(ROTATED_KEY_BUNDLE, path)
            carrier = plistlib.loads((path / 'carrier.plist').read_bytes())
            carrier['CarrierName'] = 'tampered'
            (path / 'carrier.plist').write_bytes(
                plistlib.dumps(carrier, fmt=plistlib.FMT_BINARY, sort_keys=True))
            with self.assertRaisesRegex(
                    Exception, r'Apple signature validation failed: invalid Apple signature group: common') as caught:
                validate_bundle(path, 'com.apple.1and1_de', '74.5.1')
            from carrier_cdn.errors import IntegrityError
            self.assertIsInstance(caught.exception, IntegrityError)

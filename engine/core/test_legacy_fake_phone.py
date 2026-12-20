import unittest
from legacy_fixtures.fake_phone import FakePhone, Sim

class LegacyFakePhoneSmoke(unittest.TestCase):
    def test_fixture_preserves_rows_and_selector(self):
        phone = FakePhone(sims=[Sim('kOne', '250010000000001', '8900000000000000001',
                                    '250', '01', 'com.apple.Test', '1.0')])
        values = phone.values()
        self.assertEqual(values['ProductType'], phone.product)
        rows = phone.rows()
        self.assertEqual(rows[0]['Slot'], 'kOne')
        self.assertTrue(phone.sims[0].selector.endswith('.bundle'))

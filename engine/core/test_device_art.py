import json
import tempfile
import unittest
from pathlib import Path
from device_art import MODELS, model_name, image_path

class DeviceArtTests(unittest.TestCase):
    def test_exact_catalog_coverage(self):
        catalog=json.loads((Path(__file__).parent/'embedded_catalog/catalog.json').read_text())
        ids={p for f in catalog['families'] for p in f['products']}
        self.assertEqual(ids,set(MODELS));self.assertEqual(len(ids),31);self.assertEqual(len(set(MODELS.values())),30)
    def test_same_model_two_variants(self):
        self.assertEqual(model_name('iPhone19,3'), model_name('iPhone19,7'))
        self.assertEqual(model_name('iPhone19,4'),'iPhone Duo')
    def test_unknown_no_image(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(image_path(d,'../bad'));self.assertIsNone(image_path(d,None));self.assertIsNone(image_path(d,'iPhone16,1'))
    def test_exact_path(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'assets/devices/iPhone16_1.png';p.parent.mkdir(parents=True);p.touch()
            self.assertEqual(image_path(d,'iPhone16,1'),p);self.assertIsNone(image_path(d,'iPhone16,2'))
if __name__=='__main__':unittest.main()

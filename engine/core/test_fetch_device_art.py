import unittest
from fetch_device_art import Models, valid
from device_art import MODELS

class FetchArtTests(unittest.TestCase):
    def test_exact_model_heading_mapping(self):
        p=Models();p.feed('<h2>iPhone 12</h2><img src="/iphone-12.png"><h2>iPhone 12 Pro</h2><img src="/iphone-12-pro.png"><h2>iPhone 12 Pro Max</h2><img data-src="/iphone-12-pro-max.png" src="data:image/png;base64,AB">')
        self.assertEqual(p.images,{'iPhone 12':'/iphone-12.png','iPhone 12 Pro':'/iphone-12-pro.png','iPhone 12 Pro Max':'/iphone-12-pro-max.png'})
    def test_all_30_names(self):
        p=Models();names=sorted(set(MODELS.values()));p.feed(''.join(f'<h2>{name}</h2><img alt="{name}" src="/images/{i}.png">' for i,name in enumerate(names)))
        self.assertEqual(set(p.images),set(names));self.assertEqual(len(set(p.images.values())),30)
    def test_host_allowlist(self):
        self.assertTrue(valid('https://cdsassets.apple.com/images/iphone.png'))
        for url in ('http://cdsassets.apple.com/a','https://cdsassets.apple.com.evil.example/a','https://bad@support.apple.com/a','https://support.apple.com:444/a','file:///tmp/x'):
            self.assertFalse(valid(url))
if __name__=='__main__':unittest.main()

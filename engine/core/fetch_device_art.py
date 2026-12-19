"""Fetch only exact named models from official Apple Support; fail if incomplete."""
import hashlib
import io
import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from PIL import Image, ImageOps
from device_art import MODELS, image_path

ROOT = Path(__file__).resolve().parent
PAGES = ('https://support.apple.com/en-mide/108044', 'https://support.apple.com/en-us/108044')
HOSTS = {'support.apple.com', 'cdsassets.apple.com', 'help.apple.com', 'images.apple.com', 'www.apple.com'}
MAX_BYTES = 16 * 1024 * 1024

def valid(u):
    p = urlsplit(u)
    return p.scheme == 'https' and p.hostname in HOSTS and p.port in (None, 443) and not p.username and not p.password

class AppleRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not valid(newurl):
            raise ValueError(f'Unexpected redirect: {newurl}')
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def get(url):
    if not valid(url):
        raise ValueError(f'Unexpected image host: {url}')
    with build_opener(AppleRedirect()).open(Request(url, headers={'User-Agent':'Mozilla/5.0 CarrierSelector-build'}), timeout=45) as r:
        if not valid(r.geturl()):
            raise ValueError('Unexpected redirect')
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('Apple resource exceeds limit')
    return data

class Models(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.heading = None
        self.current = ''
        self.images = {}
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ('h2', 'h3'):
            self.heading = []
        if tag == 'img' and self.current in set(MODELS.values()) and self.current not in self.images:
            for k in ('data-src', 'src'):
                url = a.get(k, '')
                if url and not url.startswith('data:') and ('iphone' in url.lower() or 'iphone' in a.get('alt','').lower()):
                    self.images[self.current] = url
                    break
    def handle_data(self, data):
        if self.heading is not None:
            self.heading.append(data)
    def handle_endtag(self, tag):
        if tag in ('h2', 'h3') and self.heading is not None:
            self.current = ' '.join(''.join(self.heading).split()).replace('\u2011', '-').replace('\u2013', '-')
            self.heading = None

def main():
    catalog = json.loads((ROOT/'embedded_catalog/catalog.json').read_text())
    ids = {p for f in catalog['families'] for p in f['products']}
    if ids != set(MODELS):
        raise RuntimeError(f'Model mapping mismatch: {ids ^ set(MODELS)}')
    found = {}
    errors = []
    for page in PAGES:
        try:
            parser = Models(); parser.feed(get(page).decode('utf-8'))
        except (OSError, ValueError) as exc:
            errors.append(f'{page}: {exc}'); continue
        for name, url in parser.images.items():
            found.setdefault(name, (page, urljoin(page, url)))
        if set(MODELS.values()) <= found.keys():
            break
    missing = set(MODELS.values()) - found.keys()
    if missing:
        raise RuntimeError(f'Apple headings/images unavailable: {sorted(missing)}; no substitutes allowed. Page errors: {errors}')
    dest = ROOT/'assets/devices'; dest.mkdir(parents=True, exist_ok=True)
    manifest = {}; processed = {}
    for product, name in MODELS.items():
        page, url = found[name]
        if name not in processed:
            data = get(url)
            with Image.open(io.BytesIO(data)) as original:
                original.verify()
            with Image.open(io.BytesIO(data)) as original:
                im = ImageOps.exif_transpose(original).convert('RGBA')
                if min(im.size) < 100:
                    raise ValueError(f'Image too small for {name}')
                im.thumbnail((400, 400), Image.Resampling.LANCZOS)
                out = io.BytesIO(); im.save(out, format='PNG', optimize=True)
            processed[name] = (out.getvalue(), hashlib.sha256(data).hexdigest())
        png, raw_hash = processed[name]
        filename = product.replace(',', '_') + '.png'
        tmp = dest / (filename + '.tmp'); tmp.write_bytes(png); tmp.replace(dest/filename)
        manifest[product] = {'model': name, 'source_page': page, 'source_url': url, 'original_sha256': raw_hash, 'file': filename, 'sha256': hashlib.sha256(png).hexdigest()}
        print(f'{product:12} {name}: OK', flush=True)
    if len({v['sha256'] for v in manifest.values()}) != len(set(MODELS.values())):
        raise RuntimeError('Unexpected duplicate artwork across distinct models')
    (dest/'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False)+'\n')
    verify()

def verify():
    dest = ROOT/'assets/devices'
    manifest = json.loads((dest/'manifest.json').read_text())
    if set(manifest) != set(MODELS):
        raise RuntimeError('Incomplete device artwork manifest')
    for p, name in MODELS.items():
        row = manifest[p]; path = image_path(ROOT,p)
        if path is None or row['model'] != name or path.name != row['file'] or hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
            raise RuntimeError(f'Invalid artwork: {p}')
        with Image.open(path) as im: im.verify()
    if len({v['sha256'] for v in manifest.values()}) != len(set(MODELS.values())):
        raise RuntimeError('Unexpected duplicate artwork')
    print('Artwork verified: 31 ProductTypes / 30 models')

if __name__ == '__main__':
    import sys
    verify() if '--verify' in sys.argv else main()

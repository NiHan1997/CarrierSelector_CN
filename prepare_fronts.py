"""Create candidate single-front crops from downloaded Apple images, preserving originals.
The contact sheet is a visual review aid, not proof of correct front views.
"""
import argparse
import hashlib
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps
from device_art import MODELS
from fetch_device_art import verify
ROOT=Path(__file__).resolve().parent

def candidate(image):
    im=image.convert('RGBA')
    # Remove connected nearly-white background only, preserving white within the phone.
    alpha=im.getchannel('A'); pix=im.load()
    if alpha.getextrema()==(255,255):
        mask=Image.new('L',im.size,0);m=mask.load()
        for y in range(im.height):
            for x in range(im.width):
                red,green,blue,_=pix[x,y]
                if min(red,green,blue)>=245:m[x,y]=255
        for x,y in [(0,0),(im.width-1,0),(0,im.height-1),(im.width-1,im.height-1)]:
            if m[x,y]==255:ImageDraw.floodfill(mask,(x,y),128)
        im.putalpha(mask.point(lambda z:0 if z==128 else 255))
    bbox=im.getbbox()
    if bbox:im=im.crop(bbox)
    # Apple Support often supplies lineup photos. Rightmost phone is a candidate,
    # not a verified front; do not allow it to replace a manually approved crop.
    w,h=im.size
    if w/h>0.67:
        cw=max(1,round(h*0.49));im=im.crop((max(0,w-cw),0,w,h))
    im.thumbnail((180,320),Image.Resampling.LANCZOS)
    out=Image.new('RGBA',(180,320));out.alpha_composite(im,((180-im.width)//2,(320-im.height)//2));return out

def main():
    verify();src=ROOT/'assets/devices';dest=ROOT/'assets/device-fronts';dest.mkdir(exist_ok=True)
    try:previous=json.loads((dest/'manifest.json').read_text())
    except (OSError,ValueError):previous={}
    records={};rendered={};sheet=Image.new('RGB',(960,((len(set(MODELS.values()))+5)//6)*240),'#132335');d=ImageDraw.Draw(sheet)
    font=ImageFont.load_default(size=13)
    for product,name in MODELS.items():
        stem=product.replace(',','_');original=src/(stem+'.png');output=dest/(stem+'.png')
        source_hash=hashlib.sha256(original.read_bytes()).hexdigest()
        old=previous.get(product,{})
        if old.get('reviewed') is True and old.get('source_sha256')==source_hash and output.is_file() and old.get('sha256')==hashlib.sha256(output.read_bytes()).hexdigest():
            with Image.open(output) as im:front=im.convert('RGBA')
            records[product]=old
        else:
            with Image.open(original) as im:front=candidate(im)
            front.save(output,optimize=True)
            records[product]={'source_sha256':source_hash,'sha256':hashlib.sha256(output.read_bytes()).hexdigest(),'model':name,'reviewed':False}
        if name in rendered:continue
        i=len(rendered);rendered[name]=True;x=(i%6)*160;y=(i//6)*240
        front.thumbnail((100,183),Image.Resampling.LANCZOS);sheet.paste(front,(x+(160-front.width)//2,y+5),front)
        d.text((x+4,y+194),name,font=font,fill='white');d.text((x+4,y+211),product,font=font,fill='#a9bacb')
    (dest/'manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n')
    sheet.save(ROOT/'device-fronts-review.png');print('31 candidate crops generated. Visual review required: device-fronts-review.png')
if __name__=='__main__':main()

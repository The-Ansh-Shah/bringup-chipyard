#!/usr/bin/env python3
"""Draw coordinates returned by the chip; no model inference on the host."""
import argparse,json
from pathlib import Path
from PIL import Image,ImageDraw
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--image',type=Path,required=True);p.add_argument('--result',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
r=json.loads(a.result.read_text());im=Image.open(a.image).convert('RGB');draw=ImageDraw.Draw(im)
labels=(Path(__file__).resolve().parent/'build/model/labels.txt').read_text().splitlines()
size=r['image_size']
for box in r['boxes']:
 coords=[max(0,min(im.width if i%2==0 else im.height,v*(im.width if i%2==0 else im.height)/size)) for i,v in enumerate(box['xyxy_model_pixels'])]
 label=labels[box['class_id']];draw.rectangle(coords,outline='lime',width=3);draw.text(tuple(coords[:2]),f'{label} {box["score"]:.2f}',fill='lime')
a.output.parent.mkdir(parents=True,exist_ok=True);im.save(a.output);print(a.output)

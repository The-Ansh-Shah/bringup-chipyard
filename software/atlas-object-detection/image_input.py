#!/usr/bin/env python3
"""Resize/reorder image pixels only; performs NO neural-network computation."""
import argparse,hashlib,json
from pathlib import Path
import ncnn,numpy as np
from PIL import Image
p=argparse.ArgumentParser(description=__doc__);p.add_argument('image',type=Path);p.add_argument('--size',type=int,default=352);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
im=Image.open(a.image).convert('RGB');bgr=np.ascontiguousarray(np.asarray(im)[:,:,::-1])
mat=ncnn.Mat.from_pixels_resize(bgr,ncnn.Mat.PixelType.PIXEL_BGR,im.width,im.height,a.size,a.size)
raw=np.asarray(mat).astype(np.uint8).tobytes();a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_bytes(raw)
a.output.with_suffix('.json').write_text(json.dumps({'source_image':str(a.image.resolve()),'original_size':list(im.size),'model_size':a.size,'format':'uint8 BGR CHW','sha256':hashlib.sha256(raw).hexdigest()},indent=2)+'\n')
print(a.output,len(raw))

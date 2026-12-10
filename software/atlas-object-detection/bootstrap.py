#!/usr/bin/env python3
"""Import the two supplied ZIPs and pinned YOLO artifacts; excludes caches/venvs."""
import argparse,hashlib,json,stat,urllib.request,zipfile
from pathlib import Path,PurePosixPath
HERE=Path(__file__).resolve().parent
ZIP_SHA={'atlas-chip-jtag.zip':'b7aaf5a932829b3d7741d2fb8f3ee3023f550f60bdb30371ea18ee4aa9f9b4f5',
         'atlas-split-detector.zip':'fb1ce2ce47ab556869aeda53c471bd609da9c43c414a7e814c60f25802626a5f'}
COMMIT='ac2a5e3060bff76dd1e45f9b921dd77bfbeb194d'
ASSETS={'model.param':('sample/ncnn/model/yolo-fastestv2-opt.param','0df715439a18a674d3544d51955699186f3d1aecf6c442ce89348c4563fb1de0'),
 'model.bin':('sample/ncnn/model/yolo-fastestv2-opt.bin','e68b38692cf4e42e6a9d1b88d86b959c0c6e6fb64dd5713111c46b00ff8d5c12'),
 'sample.jpg':('sample/ncnn/test.jpg','535e7b50b7074ce32c2a01f5beb3fb4b051087f4bfc95a82a997040fced3ea83'),
 'labels.txt':('data/coco.names','634a1132eb33f8091d60f2c346ababe8b905ae08387037aed883953b7329af84')}
def bootstrap(downloads):
 for name,sha in ZIP_SHA.items():
    path=downloads/name
    if hashlib.sha256(path.read_bytes()).hexdigest()!=sha:raise ValueError('Input ZIP changed; review before importing: '+name)
    with zipfile.ZipFile(path) as z:
     for entry in z.infolist():
      parts=PurePosixPath(entry.filename)
      if parts.is_absolute() or '..' in parts.parts:raise ValueError('Unsafe archive path')
      if any(x in {'__MACOSX','.venv','__pycache__','.pytest_cache','.DS_Store'} or x.startswith('._') for x in parts.parts):continue
      if stat.S_ISLNK(entry.external_attr>>16):continue
      dest=HERE/'inputs'/str(parts)
      if entry.is_dir():dest.mkdir(parents=True,exist_ok=True);continue
      dest.parent.mkdir(parents=True,exist_ok=True)
      if not dest.exists():dest.write_bytes(z.read(entry))
 kit=HERE/'inputs/atlas-chip-jtag'
 for file in ['start_openocd.sh','openocd/bin/openocd']: (kit/file).chmod(0o755)
 model=HERE/'build/model';model.mkdir(parents=True,exist_ok=True)
 for name,(remote,sha) in ASSETS.items():
    dest=model/name
    if not dest.exists() or hashlib.sha256(dest.read_bytes()).hexdigest()!=sha:
      data=urllib.request.urlopen(f'https://raw.githubusercontent.com/dog-qiuqiu/Yolo-FastestV2/{COMMIT}/{remote}',timeout=60).read()
      if hashlib.sha256(data).hexdigest()!=sha:raise ValueError('YOLO checksum mismatch')
      dest.write_bytes(data)
 print('Inputs imported; model checksums verified. No hardware accessed.')
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--downloads',type=Path,default=Path('/bwrcq/home/ansh_shah/Downloads'));a=p.parse_args();bootstrap(a.downloads)

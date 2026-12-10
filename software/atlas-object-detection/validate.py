#!/usr/bin/env python3
"""Validate the actual full C implementation against NCNN; not chip performance."""
import argparse,hashlib,json,os,subprocess
from pathlib import Path
import numpy as np,ncnn
from PIL import Image
HERE=Path(__file__).resolve().parent

def decode(heads,size):
    anchors=np.array([[12.64,19.39],[37.88,51.48],[55.71,138.31],[126.91,78.23],[131.57,214.55],[279.92,258.87]],np.float32).reshape(2,3,2)
    boxes=[]
    for level,a in enumerate(heads):
        for y,x in np.ndindex(a.shape[:2]):
            row=a[y,x];label=int(row[15:].argmax())
            for k in range(3):
                score=float(row[12+k]*row[15+label])
                if score<.3:continue
                t=row[4*k:4*k+4].astype(np.float64);cx,cy=(t[:2]*2-.5+np.array([x,y]))*(size/a.shape[0]);w,h=(t[2:]*2)**2*anchors[level,k]
                boxes.append({'class_id':label,'score':score,'xyxy':[cx-w/2,cy-h/2,cx+w/2,cy+h/2]})
    picked=[]
    for b in sorted(boxes,key=lambda b:b['score'],reverse=True):
        if not any(b['class_id']==p['class_id'] and iou(b['xyxy'],p['xyxy'])>.25 for p in picked):picked.append(b)
    return picked

def iou(a,b):
    a,b=np.asarray(a),np.asarray(b);lo=np.maximum(a[:2],b[:2]);hi=np.minimum(a[2:],b[2:]);inter=np.maximum(hi-lo,0).prod();union=np.maximum(a[2:]-a[:2],0).prod()+np.maximum(b[2:]-b[:2],0).prod()-inter
    return float(inter/union) if union>0 else 0.

def validate(folder):
    plan=json.loads((folder/'plan.json').read_text());size=plan['input_size'];model=folder.parent
    rgb=np.asarray(Image.open(model/'sample.jpg').convert('RGB'));bgr=np.ascontiguousarray(rgb[:,:,::-1])
    resized=ncnn.Mat.from_pixels_resize(bgr,ncnn.Mat.PixelType.PIXEL_BGR,rgb.shape[1],rgb.shape[0],size,size)
    image=np.array(resized,dtype=np.uint8,copy=True)
    tests={'sample':image,'shifted':np.roll(image,24,axis=2),'black':np.zeros_like(image)};results=[]
    with ncnn.Net() as net:
        net.opt.num_threads=1;net.opt.use_packing_layout=False;net.opt.use_vulkan_compute=False
        assert net.load_param(str(model/'model.param'))==0;assert net.load_model(str(model/'model.bin'))==0
        for name,pixels in tests.items():
            path=folder/(name+'-input.bin');path.write_bytes(pixels.tobytes());prefix=folder/name
            run=subprocess.run([str(folder/'native'),str(model/'model.bin'),str(path),str(prefix)],capture_output=True,text=True,check=True)
            actual=json.loads(run.stdout);(folder/(name+'-native.json')).write_text(run.stdout)
            input_array=pixels.astype(np.float32)/np.float32(255);input_mat=ncnn.Mat(input_array)
            expected=[];got=[];errors=[]
            with net.create_extractor() as ex:
                assert ex.input('input.1',input_mat)==0
                for k,blob in enumerate(['794','796']):
                    code,a=ex.extract(blob);assert code==0;a=np.array(a,copy=True);expected.append(a)
                    bits=np.fromfile(str(prefix)+f'-head{k}.bin',dtype='<u2');b=(bits.astype(np.uint32)<<16).view(np.float32).reshape(a.shape);got.append(b)
                    err=float(np.max(np.abs(a-b)));errors.append(err)
                    if not np.all(np.isfinite(b)) or err>.04:raise AssertionError(f'{name}/{blob}: max absolute head error {err} > .04')
            wanted=decode(expected,size);decoded=decode(got,size)
            # C postprocess must agree with independently decoded C heads.
            assert len(decoded)==len(actual['boxes'])
            for a,b in zip(decoded,actual['boxes']):assert a['class_id']==b['class_id'] and iou(a['xyxy'],b['xyxy'])>.9999
            match=[]
            if name=='sample':
                assert len(wanted)==len(actual['boxes'])==2
                for a in wanted:
                    best=max((iou(a['xyxy'],b['xyxy']) for b in actual['boxes'] if b['class_id']==a['class_id']),default=0)
                    assert best>.95,(a,best);match.append(best)
            results.append({'case':name,'head_max_absolute_error':errors,'float_reference_boxes':wanted,'native_boxes':actual['boxes'],'sample_box_iou':match})
    report={'validation':'Native execution of the same full-network C code cross-compiled for Penguin; CPU reference comparison only',
       'all_neural_layers_in_firmware':True,'atlas_npu_acceleration_enabled':False,'physical_hardware_validated':False,
       'max_head_absolute_error_threshold':.04,'sample_min_box_iou_threshold':.95,'cases':results,
       'vmem_plan':plan,'runtime_sha256':hashlib.sha256((HERE/'runtime.c').read_bytes()).hexdigest()}
    (folder/'validation.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({k:v for k,v in report.items() if k not in ['cases','vmem_plan']},indent=2));print([(r['case'],r['head_max_absolute_error'],r['sample_box_iou']) for r in results])
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--build',type=Path,default=HERE/'build/model/full-352');a=p.parse_args();validate(a.build.resolve())

#!/usr/bin/env python3
"""Prepare full YOLO-FastestV2 graph, packed weights and static on-chip memory plan."""
import argparse,collections,hashlib,json,math,struct
from pathlib import Path
import numpy as np
import ncnn
HERE=Path(__file__).resolve().parent
TYPES={'Input':0,'Convolution':1,'ConvolutionDepthWise':2,'Pooling':3,'Split':4,'Concat':5,'ShuffleChannel':6,'Slice':7,'Interp':8,'Permute':9,'Softmax':10}
def align(n):return (n+63)&~63

def prepare(folder,size):
    blob=(folder/'model.bin').read_bytes();layers=[];tensors={};names=[];offset=0
    for line in (folder/'model.param').read_text().splitlines()[2:]:
        t=line.split();ni,no=map(int,t[2:4]);ins=t[4:4+ni];outs=t[4+ni:4+ni+no];params=dict(x.split('=',1) for x in t[4+ni+no:])
        if t[0] not in TYPES:raise ValueError('Unsupported op '+t[0])
        if ni>3 or no>4:raise ValueError('Too many inputs/outputs')
        for n in outs:
            if n in tensors:raise ValueError('Duplicate blob')
            tensors[n]=len(names);names.append(n)
        p=lambda key,default=0:int(float(params.get(str(key),default)))
        layer={'name':t[1],'type':TYPES[t[0]],'inputs':[tensors[n] for n in ins],'outputs':[tensors[n] for n in outs],
               'kw':p(1,1),'kh':p(11,p(1,1)),'sw':p(3,1),'sh':p(13,p(3,1)),'pl':p(4),'pt':p(14,p(4)),
               'group':p(7,1),'activation':p(9),'weight':0,'bias':0,'format':0,'aux':p(0),'reverse':p(1)}
        if t[0] in ['Convolution','ConvolutionDepthWise']:
            tag=struct.unpack_from('<I',blob,offset)[0];offset+=4;layer['weight']=offset
            count=p(6)
            if tag==0x01306b47:layer['format']=1;offset+=(count*2+3)//4*4
            elif tag==0:offset+=count*4
            else:raise ValueError(f'Unsupported weight tag {tag:x}')
            layer['bias']=offset if p(5) else -1
            if p(5):offset+=p(0)*4
            if layer['activation'] not in [0,1,4]:raise ValueError('Unsupported activation')
        elif t[0]=='Pooling':
            layer.update(kw=p(1,1),kh=p(11,p(1,1)),sw=p(2,1),sh=p(12,p(2,1)),pl=p(3),pt=p(13,p(3)))
            if p(0)!=0:raise ValueError('Only max pooling implemented')
        elif t[0]=='Concat' and p(0)!=0:raise ValueError('Only channel concat')
        elif t[0]=='Slice' and (p(1)!=0 or no!=2):raise ValueError('Only two channel slices')
        elif t[0]=='Interp' and p(0)!=1:raise ValueError('Only nearest resize')
        layers.append(layer)
    if offset!=len(blob):raise ValueError(f'Weight parser stopped at {offset}, file length {len(blob)}')
    shapes={}
    with ncnn.Net() as net:
        net.opt.num_threads=1;net.opt.use_packing_layout=False;net.opt.use_vulkan_compute=False
        if net.load_param(str(folder/'model.param')) or net.load_model(str(folder/'model.bin')):raise ValueError('Model load')
        with net.create_extractor() as ex:
            ex.set_light_mode(False)
            input_array=np.zeros((3,size,size),np.float32)
            input_mat=ncnn.Mat(input_array)
            ex.input('input.1',input_mat)
            for n in names:
                code,v=ex.extract(n)
                if code:raise ValueError('Cannot infer '+n)
                shape=list(np.asarray(v).shape)
                if len(shape)!=3:raise ValueError('Expected 3D tensor '+n+str(shape))
                shapes[tensors[n]]=shape
    # Split and Slice are views: parent buffers remain live until every alias is consumed.
    descriptors=[]
    for i in range(len(names)):
        c,h,w=shapes[i];descriptors.append({'c':c,'h':h,'w':w,'root':i,'delta':0,'format':0 if i==0 else 1})
    for l in layers:
        if l['type'] in [4,7]:
            source=descriptors[l['inputs'][0]];skip=0
            for idx in l['outputs']:
                dest=descriptors[idx];dest['root']=source['root'];dest['delta']=source['delta']+skip
                if l['type']==7:skip+=dest['c']*dest['h']*dest['w']*2
    if layers[1]['type']!=1 or layers[2]['type']!=3:raise ValueError('Expected first Conv+Pool')
    fused_out=layers[1]['outputs'][0]
    descriptors[fused_out]['root']=-1
    layers[1]['type']=11 # skip: next layer computes Conv+Pool fused through a row ring
    layers[2]['type']=12;layers[2]['inputs']=[0]
    last={}
    for i,l in enumerate(layers):
        if l['type']==11:continue
        for b in l['inputs']:
            root=descriptors[b]['root']
            if root>=0:last[root]=i
    for n in ['794','796']:last[descriptors[tensors[n]]['root']]=len(layers)
    # Static compacting arena. Weights and 64 KiB scratch never overlap activations.
    start=align(len(blob))+65536;capacity=0x180000-start
    live={};commands=[];cursor=0;peak=0;move_bytes=0
    for i,l in enumerate(layers):
        if l['type'] in [11,4,7]:continue
        for b in l['outputs']:
            d=descriptors[b];n=align(d['c']*d['h']*d['w']*(1 if d['format']==0 else 2))
            if sum(v[1] for v in live.values())+n>capacity:raise ValueError(f'VMEM overflow at {l["name"]}: live={sum(v[1] for v in live.values())} output={n} available={capacity}')
            # Pack downward in original address order; forward memmove preserves live data.
            cursor=0
            for root,(old,length) in sorted(live.items(),key=lambda x:x[1][0]):
                if old!=cursor:
                    commands.append((i,1,root,start+old,start+cursor,length));move_bytes+=length
                live[root]=(cursor,length);cursor+=length
            live[b]=(cursor,n);commands.append((i,0,b,0,start+cursor,n));cursor+=n;peak=max(peak,cursor)
        # Alias-only layers between allocations also have last uses: free by global index.
        for root in list(live):
            if last.get(root,-1)<=i:del live[root]
    if start+peak>0x180000:raise ValueError('VMEM plan overflow')
    out=folder/f'full-{size}';out.mkdir(exist_ok=True)
    fields=['type','kw','kh','sw','sh','pl','pt','group','activation','weight','bias','format','aux','reverse']
    header=['/* Generated from checksum-pinned YOLO-FastestV2. */',f'#define MODEL_SIZE {size}',f'#define NUM_TENSORS {len(names)}',f'#define NUM_LAYERS {len(layers)}',f'#define NUM_COMMANDS {len(commands)}',f'#define WEIGHTS_BYTES {len(blob)}',f'#define SCRATCH_OFFSET {align(len(blob))}',f'#define HEAD0 {tensors["794"]}',f'#define HEAD1 {tensors["796"]}',
      'typedef struct {int c,h,w,root,delta,format;} Tensor;',
      'typedef struct {int type,kw,kh,sw,sh,pl,pt,group,activation,weight,bias,format,aux,reverse;int ni,no,in[3],out[4];} Layer;',
      'typedef struct {int at,type,root,src,dst,bytes;} Command;',
      'static const Tensor tensors[NUM_TENSORS]={']
    header += ['{'+','.join(str(d[k]) for k in ['c','h','w','root','delta','format'])+'},' for d in descriptors]
    header += ['};','static const Layer layers[NUM_LAYERS]={']
    for l in layers:
        ins=(l['inputs']+[-1]*3)[:3];outs=(l['outputs']+[-1]*4)[:4]
        header.append('{'+','.join(str(l[k]) for k in fields)+f',{len(l["inputs"])},{len(l["outputs"])},'+'{'+','.join(map(str,ins))+'},{'+','.join(map(str,outs))+'}},')
    header += ['};','static const Command commands[NUM_COMMANDS]={']+['{'+','.join(map(str,c))+'},' for c in commands]+['};']
    (out/'model_generated.h').write_text('\n'.join(header)+'\n')
    (out/'tensor-names.json').write_text(json.dumps(names))
    report={'input_size':size,'all_neural_layers_on_chip':True,'backend':'CPU firmware baseline; Atlas MXU acceleration not yet enabled',
       'input_vmem_offset':commands[0][4],'weights_bytes':len(blob),'scratch_bytes':65536,'activation_peak_bytes':peak,'vmem_total_bytes':start+peak,'vmem_capacity_bytes':0x180000,
       'compaction_copy_bytes_per_inference':move_bytes,'layers':len(layers),'fused_first_conv_pool':True,'alias_split_slice':True,
       'weight_sha256':hashlib.sha256(blob).hexdigest(),'param_sha256':hashlib.sha256((folder/'model.param').read_bytes()).hexdigest(),
       'physical_hardware_validated':False,'activation_storage':'BF16 (except uint8 normalized image input)','weight_storage':'original NCNN packed FP16 with FP32 biases'}
    (out/'plan.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2));return out
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--model',type=Path,default=HERE/'build/model');p.add_argument('--size',type=int,default=352);a=p.parse_args();prepare(a.model,a.size)

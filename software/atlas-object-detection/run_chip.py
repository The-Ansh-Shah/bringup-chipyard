#!/usr/bin/env python3
"""Load full YOLO CPU firmware + weights/input into Penguin's ON-CHIP memories.
Default is dry-run. --execute resets/loads/boots the specified target via the
supplied kit's OpenOCD SBA client. Does not program the SophiaLake FPGA.
"""
import argparse,hashlib,importlib.util,json,struct,time
from pathlib import Path
HERE=Path(__file__).resolve().parent

def artifacts(build,image):
    plan=json.loads((build/'plan.json').read_text());weights=build.parent/'model.bin';elf=build/'yolo-onchip.elf'
    raw=weights.read_bytes();pixels=image.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=plan['weight_sha256']:raise ValueError('Model weight checksum mismatch')
    if len(pixels)!=3*plan['input_size']**2:raise ValueError('Input must be planar CHW uint8 BGR at the model resolution')
    if plan['vmem_total_bytes']>0x180000:raise ValueError('VMEM overflow')
    return plan,weights,elf,pixels

def load_kit():
    path=HERE/'inputs/atlas-chip-jtag/atlas_jtag_run.py'
    spec=importlib.util.spec_from_file_location('atlas_jtag_kit',path);kit=importlib.util.module_from_spec(spec);spec.loader.exec_module(kit);return kit

def execute(build,image,host,port,timeout,clock_hz,uart_hz,output):
    plan,weights,elf,pixels=artifacts(build,image);kit=load_kit();segs,syms=kit.parse_elf(str(elf))
    image_offset=plan['input_vmem_offset']
    report={'model':'YOLO-FastestV2','backend':'Penguin CPU, all neural layers on chip; Atlas NPU offload disabled',
            'clock_hz_assumed':clock_hz,'weights_sha256':plan['weight_sha256'],'elf_sha256':hashlib.sha256(elf.read_bytes()).hexdigest(),
            'image_sha256':hashlib.sha256(pixels).hexdigest(),'image_size':plan['input_size'],'physical_hardware_validated':False}
    oc=kit.OpenOCD(host,port,timeout=30)
    try:
        # Read-only identity gate before changing/resetting the target.
        expected=(HERE/'inputs/atlas-chip-jtag/bootrom.rv64.img').read_bytes()
        if oc.rdbytes(kit.BOOTROM_BASE,len(expected))!=expected:raise ValueError('Boot ROM differs from supplied chip kit; refusing reset/load')
        oc.checked('reset run');time.sleep(.2)
        if uart_hz:oc.wr32(kit.UART_DIV,[round(uart_hz/115200)-1])
        kit.load(oc,segs,verify=True)
        def write_verified(address,blob):
            blob+=bytes(-len(blob)%4);words=list(struct.unpack('<'+'I'*(len(blob)//4),blob))
            for i in range(0,len(words),256):
                chunk=words[i:i+256];a=address+4*i;oc.wr32(a,chunk)
                if oc.rd32(a,len(chunk))!=chunk:raise ValueError(f'Verify failed at {a:#x}')
        write_verified(0x20000000,weights.read_bytes())
        write_verified(0x20000000+image_offset,pixels)
        oc.wr64(syms['tohost'],0);oc.wr64(kit.BOOTADDR_REG,kit.SPAD_BASE)
        started=time.monotonic();oc.wr32(kit.CLINT_MSIP0,[1]);last=-1
        while time.monotonic()-started<timeout:
            value=oc.rd64(syms['tohost'])
            layer=oc.rd32(syms['detector_layer'])[0]
            if layer!=last:print(f'chip layer {layer}/142',flush=True);last=layer
            if value&1:
                code=(value>>1)&0x7fffffff
                if code:raise RuntimeError(f'Chip exit code {code} at layer {layer}')
                break
            time.sleep(1)
        else:raise TimeoutError(f'Chip inference timeout after {timeout}s, last layer {last}')
        if oc.rd32(syms['detector_done'])[0]!=0x594f4c4f:raise ValueError('Missing YOLO completion signature')
        count=oc.rd32(syms['detector_box_count'])[0]
        if count>64:raise ValueError('Corrupt box count')
        boxes=[]
        for i in range(count):
            x1,y1,x2,y2,score,label=struct.unpack('<5fi',oc.rdbytes(syms['detector_boxes']+24*i,24))
            boxes.append({'class_id':label,'score':score,'xyxy_model_pixels':[x1,y1,x2,y2]})
        report.update(physical_hardware_validated=True,cycles=oc.rd64(syms['detector_cycles']),boxes=boxes,
                      host_boot_to_observed_completion_seconds=time.monotonic()-started)
        report['inference_seconds_from_assumed_clock']=report['cycles']/clock_hz
    finally:oc.sock.close()
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2));return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--build',type=Path,default=HERE/'build/model/full-352')
    p.add_argument('--image',type=Path);p.add_argument('--host',default='localhost');p.add_argument('--port',type=int,default=6666)
    p.add_argument('--clock-hz',type=int,default=100000000);p.add_argument('--uart-clock-hz',type=int,default=100000000)
    p.add_argument('--timeout',type=float,default=1800);p.add_argument('--output',type=Path,default=HERE/'build/board-result.json')
    p.add_argument('--execute',action='store_true',help='Actually reset/load/run the identified Penguin target')
    a=p.parse_args();a.build=a.build.resolve();image=a.image or a.build/'sample-input.bin';plan,weights,elf,pixels=artifacts(a.build,image)
    if a.clock_hz<=0:raise ValueError('Clock frequency must be positive')
    if not a.execute:
        print(json.dumps({'action':'DRY RUN; no target accessed','elf':str(elf),'weights':str(weights),'image':str(image),
              'vmem_weights_address':'0x20000000','vmem_image_address':hex(0x20000000+plan['input_vmem_offset']),
              'scratchpad_entry':'0x08000000','vmem_used':plan['vmem_total_bytes'],'backend':plan['backend']},indent=2))
    else:execute(a.build,image,a.host,a.port,a.timeout,a.clock_hz,a.uart_clock_hz,a.output)

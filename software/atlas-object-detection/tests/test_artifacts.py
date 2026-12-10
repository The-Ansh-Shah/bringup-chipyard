import importlib.util,json,struct,sys
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from run_chip import artifacts,load_kit
from prepare import align
BUILD=ROOT/'build/model/full-352'

def test_full_model_fits_on_chip():
 p=json.loads((BUILD/'plan.json').read_text())
 assert p['layers']==143 and p['vmem_total_bytes']==1402688 and p['vmem_total_bytes']<=0x180000
 assert p['fused_first_conv_pool'] and p['alias_split_slice']
 assert p['backend'].startswith('CPU firmware')

def test_riscv_elf_memory_not_external_dram():
 segs,syms=load_kit().parse_elf(str(BUILD/'yolo-onchip.elf'))
 assert segs and all(0x08000000<=a and a+len(b)<=0x08010000 for a,b in segs)
 data=(BUILD/'yolo-onchip.elf').read_bytes();phoff=struct.unpack_from('<Q',data,32)[0];entsize,num=struct.unpack_from('<HH',data,54)
 for i in range(num):
  kind,flags,offset,vaddr,paddr,filesz,memsz,al=struct.unpack_from('<IIQQQQQQ',data,phoff+i*entsize)
  if kind==1:assert 0x08000000<=paddr and paddr+memsz<=0x08010000
 assert syms['detector_boxes'] and syms['detector_done']

def test_loader_artifacts_and_input_range():
 p,w,e,b=artifacts(BUILD,BUILD/'sample-input.bin')
 assert len(b)==3*352*352 and p['input_vmem_offset']+len(b)<=0x180000
 assert p['input_vmem_offset']>=align(p['weights_bytes'])+65536

def test_complete_native_reference_validation():
 r=json.loads((BUILD/'validation.json').read_text())
 assert len(r['cases'])==3 and not r['physical_hardware_validated']
 for case in r['cases']:assert max(case['head_max_absolute_error'])<.04
 sample=r['cases'][0];assert {b['class_id'] for b in sample['native_boxes']}=={0,1}
 assert min(sample['sample_box_iou'])>.95

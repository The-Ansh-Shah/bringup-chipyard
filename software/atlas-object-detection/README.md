# Penguin full-network object detection

This builds YOLO-FastestV2 for Penguin's on-chip CPU and SRAM. The host resizes
an image, loads bytes, and displays returned boxes. All neural layers, decoding,
and NMS execute in the firmware. **This is a CPU baseline, not an Atlas NPU
port. No physical inference or FPGA programming has been performed.**

## What the supplied ZIPs provide

`atlas-chip-jtag.zip` supplies the chip-specific startup, linker, UART runtime,
OpenOCD binary/configuration and verified-memory loading protocol. The supplied
`atlas-split-detector.zip` is a different application: its ResNet trunk runs on
the laptop and only its fully connected head runs on Atlas. That split does not
meet the full-on-chip requirement. We import it for reference but do not use its
weights or claim its acceleration for this application.

`inputs.json` records both ZIP hashes. `bootstrap.py` checks them and imports
without Mac metadata, virtual environments, caches or archive symlinks. Model
assets come from dog-qiuqiu/Yolo-FastestV2 commit
`ac2a5e3060bff76dd1e45f9b921dd77bfbeb194d`; bootstrap checks each SHA256.
Review upstream licenses before redistributing model/kit artifacts.

## Rebuild without hardware

From this directory, with Python 3.10+ and the RV64 bare-metal compiler:

```bash
python3 -m venv /tmp/penguin-yolo-env
/tmp/penguin-yolo-env/bin/pip install -r requirements.txt
export PYTHON=/tmp/penguin-yolo-env/bin/python
$PYTHON bootstrap.py --downloads /bwrcq/home/ansh_shah/Downloads
make prepare native firmware validate PYTHON="$PYTHON" CROSS=/bwrcq/C/ansh_shah/ee194-lab1/.conda-env/riscv-tools/bin/riscv64-unknown-elf-
$PYTHON -m pytest -q tests
$PYTHON run_chip.py
```

The last command is a dry run and never connects to OpenOCD. Supply a different
`CROSS` prefix on another machine. No shared submodule modifications are needed.
The currently tested host environment and checks are recorded in
`build/rebuild.log`, `build/sanitizer.log`, and `build/validation-summary.json`.

The ELF is `build/model/full-352/yolo-onchip.elf`; its map is alongside it.
Weights remain a separate loadable `build/model/model.bin`. An ELF alone is
insufficient: `run_chip.py` loads and verifies both weights and input before boot.

## Memory and numerical behavior

The supplied chip kit defines executable SPAD at `0x08000000`, size 64 KiB,
and VMEM at `0x20000000`, size 1.5 MiB. Firmware is RV64IMAFD/LP64D, using
the kit's FPU initialization and 8 KiB stack. No off-chip DRAM is used.

| Allocation, 352 x 352 model | Bytes |
| --- | ---: |
| ELF code/data/BSS/stack | 42,868 / 65,536 |
| Weights, FP16 with FP32 biases | 500,756 |
| Scratch | 65,536 |
| Peak activation arena | 836,352 |
| Total VMEM, including alignment | 1,402,688 / 1,572,864 |

The image is uint8 BGR CHW at `0x2008a440`, 371,712 bytes. Firmware normalizes
by 255. Activations use BF16 and accumulation uses CPU FP32. A three-row fused
initial convolution/pool avoids a large intermediate tensor. Split/Slice are
views; a lifetime allocator compacts live tensors. It copies 8,252,608 bytes per
inference: **performance is unmeasured and CPU execution may be slow**.

The native build executes the same `runtime.c` as the ELF. Three test images
(sample, shifted sample, black) agree with the original NCNN CPU reference within
0.04 maximum head absolute error. The sample's person and bicycle boxes have
0.99069 and 0.99786 IoU against that reference. Decode/NMS is independently
checked against the firmware's raw heads. This is a smoke/numerical comparison,
not COCO accuracy evaluation or silicon validation. Exact results are in
`build/model/full-352/validation.json`. Class confidence threshold is 0.3,
class-aware NMS IoU threshold 0.25, maximum 64 returned boxes.

## Connect and identify hardware first

Initial USB inspection on `bwrc-lab02` found no adapter. A later inspection
found an FT2232H and an existing OpenOCD owned by another user, reporting an
unknown target and zero cached IDCODE. No reset or memory writes were issued.
These observations do not identify the setup on your laptop. Connect the
Penguin/Puffin/SophiaLake setup and establish
that the JTAG TAP is **Penguin silicon**, not the FPGA's JTAG TAP or a soft CPU.
Confirm the chip's clock, power, reset and SODIMM/JTAG routing with the board
owner. A boot-ROM match checks software compatibility; it cannot identify a
physical board or distinguish a soft target with the same ROM.

The supplied chip kit uses FT2232H 0403:6010, channel A for JTAG and B for UART.
Use the configuration already validated for your physical adapter and wiring.
For the documented FT-LINK channel-A setup, `ft-link-atlas.cfg` contains the
corrected active-high reset pin handling. The kit also includes a channel-B
configuration; do not switch channels or reuse a different board configuration
without verifying the wiring. Do not start a second OpenOCD against a busy probe.
The bench assumption is a 100 MHz CPU/peripheral clock and 115200 UART baud
(divisor 867), not the BoraLake UART-TSI baud. Confirm clocks before execution.

The Downloads folder contains two existing FPGA images with conflicting
package metadata: `SophiaLakeHarness.bit` says `7a100tfgg484`, while `top.bit`
says `7a100tcsg324`. Both headers name Vivado 2025.2. The checked-out SophiaLake
DDR shell names `xc7a100t-fgg484/-1`. This does **not** prove either image has
the correct chip routing/clock logic. Do not program either based on its name.
This work supplies chip firmware, not a newly validated SophiaLake bitstream.

## Load and run on the identified, idle Penguin target

These commands reset/overwrite chip memories. Run only after connecting and
identifying the idle target. They do not program the FPGA.

Terminal 1, from this project:

```bash
cd inputs/atlas-chip-jtag
./start_openocd.sh -f ft-link-atlas.cfg
```

Terminal 2, from this project, first check the kit's baseline:

```bash
export PYTHON=/tmp/penguin-yolo-env/bin/python
$PYTHON inputs/atlas-chip-jtag/atlas_jtag_run.py --host localhost --uart-clk-hz 100000000 smoke
$PYTHON inputs/atlas-chip-jtag/atlas_jtag_run.py --host localhost --uart-clk-hz 100000000 run inputs/atlas-chip-jtag/bin/atlas_mem_scalar.riscv
```

Add `--tty /dev/ttyUSB_REPLACE_ME` before `smoke` to test the SoC UART as well.
Without it, UART reception is not verified. If OpenOCD runs on another machine,
replace `localhost` consistently and provide a tunnel rather than exposing it.

Prepare and run an image:

```bash
$PYTHON image_input.py build/model/sample.jpg --output build/input.bin
$PYTHON run_chip.py --image build/input.bin
$PYTHON run_chip.py --image build/input.bin --host localhost --clock-hz 100000000 --uart-clock-hz 100000000 --timeout 1800 --execute --output build/board-result.json
$PYTHON draw_result.py --image build/model/sample.jpg --result build/board-result.json --output build/board-result.png
```

Use your image instead of `sample.jpg` for another frame. A webcam application
can capture a still and repeat this process; this baseline is not a video-rate
pipeline. Host preprocessing performs no neural inference.

The loader checks the boot ROM, resets, loads/verifies SPAD, loads/verifies
weights and input into VMEM, sets boot address at `0x1000` to `0x08000000`,
then raises CLINT MSIP0 at `0x02000000` to release the boot-ROM wait. It polls
`tohost`, reports graph progress, checks the `YOLO` completion signature and
reads boxes/cycles from ELF symbols. `board-result.json` is written only after
successful completion. Cycle-derived seconds assume the clock explicitly
supplied; the polling wall time includes host observation latency. Do not
label either as measured performance until this has actually run on silicon.

If loading fails, check adapter/permissions, target identity, reset release,
clock and the kit's memory smoke tests before inference. If inference stalls,
save the last layer, exception/UART output and full OpenOCD log; do not present
a host-native result as a chip result. Future Atlas acceleration needs a
validated mapping of the convolution/depthwise graph, quantization and scratch
allocations to the actual packaged ISA before claiming NPU execution.

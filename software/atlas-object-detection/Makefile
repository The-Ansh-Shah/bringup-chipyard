PYTHON ?= python3
CC_NATIVE ?= gcc
CROSS ?= riscv64-unknown-elf-
SIZE ?= 352
MODEL := build/model
OUT := $(MODEL)/full-$(SIZE)
KIT := inputs/atlas-chip-jtag
CFLAGS := -std=gnu99 -O2 -Wall -fno-common -ffp-contract=off -I$(OUT)
.PHONY: prepare native firmware validate dry-run
prepare:
	$(PYTHON) prepare.py --size $(SIZE)
native: $(OUT)/model_generated.h
	$(CC_NATIVE) $(CFLAGS) -DNATIVE runtime.c -o $(OUT)/native
firmware: $(OUT)/model_generated.h
	$(CROSS)gcc $(CFLAGS) -march=rv64imafd -mabi=lp64d -mcmodel=medany -fno-builtin -fno-tree-loop-distribute-patterns -nostdlib -nostartfiles -static -T $(KIT)/rt/uart.ld $(KIT)/rt/crt.S $(KIT)/rt/uart_rt.c runtime.c -lgcc -Wl,-Map,$(OUT)/yolo-onchip.map -o $(OUT)/yolo-onchip.elf
	$(CROSS)size $(OUT)/yolo-onchip.elf
validate: native
	$(PYTHON) validate.py --build $(OUT)
dry-run:
	$(PYTHON) run_chip.py --build $(OUT)
$(OUT)/model_generated.h: prepare.py $(MODEL)/model.param $(MODEL)/model.bin
	$(PYTHON) prepare.py --size $(SIZE)

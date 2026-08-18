# ─────────────────────────────────────────────────────────────
# NETRA-3 field controller — STM32L476RGT3
#
#   make            build ELF, HEX and BIN
#   make flash      flash via st-flash
#   make openocd    flash via OpenOCD (ST-LINK)
#   make size       section sizes
#   make clean
#
# Toolchain: arm-none-eabi-gcc 13 or newer.
# ─────────────────────────────────────────────────────────────

TARGET  = netra-mcu
BUILD   = build

# Point these at your local copies.
CUBE     ?= ../vendor/STM32CubeL4
FREERTOS ?= ../vendor/FreeRTOS-Kernel
CMSIS_NN ?= ../vendor/CMSIS-NN
CMSIS_DSP?= ../vendor/CMSIS-DSP

PREFIX  = arm-none-eabi-
CC      = $(PREFIX)gcc
AS      = $(PREFIX)gcc -x assembler-with-cpp
OBJCOPY = $(PREFIX)objcopy
SIZE    = $(PREFIX)size

# Cortex-M4F: hard float, single-precision FPU. The DSP work depends on it —
# a soft-float build misses the 32 ms audio deadline by a wide margin.
CPU     = -mcpu=cortex-m4
FPU     = -mfpu=fpv4-sp-d16
FLOAT   = -mfloat-abi=hard
MCU     = $(CPU) -mthumb $(FPU) $(FLOAT)

# __FPU_PRESENT is intentionally NOT defined here: stm32l476xx.h already sets
# it to 1U, and defining it on the command line as well produces a "redefined"
# warning from every translation unit that pulls in the device header.
DEFS = \
  -DUSE_HAL_DRIVER \
  -DSTM32L476xx \
  -DARM_MATH_CM4

INCLUDES = \
  -IInc \
  -I$(CUBE)/Drivers/STM32L4xx_HAL_Driver/Inc \
  -I$(CUBE)/Drivers/CMSIS/Device/ST/STM32L4xx/Include \
  -I$(CUBE)/Drivers/CMSIS/Include \
  -I$(FREERTOS)/include \
  -I$(FREERTOS)/portable/GCC/ARM_CM4F \
  -I$(CMSIS_DSP)/Include \
  -I$(CMSIS_DSP)/PrivateInclude \
  -I$(CMSIS_NN)/Include

# -Og keeps the DSP fast enough while staying debuggable; -O2 is the release
# setting. -ffunction-sections plus --gc-sections trims the unused HAL.
OPT      ?= -Og
CFLAGS    = $(MCU) $(DEFS) $(INCLUDES) $(OPT) -Wall -Wextra -Wshadow \
            -fdata-sections -ffunction-sections -g3 -gdwarf-2 \
            -std=gnu11 -MMD -MP -MF"$(@:%.o=%.d)"

LDSCRIPT  = STM32L476RGTx_FLASH.ld
LDFLAGS   = $(MCU) -specs=nano.specs -T$(LDSCRIPT) \
            -Wl,-Map=$(BUILD)/$(TARGET).map,--cref \
            -Wl,--gc-sections -lc -lm -lnosys

C_SOURCES = \
  Src/main.c \
  Src/netra_audio.c \
  Src/netra_lms.c \
  Src/netra_gate.c \
  Src/netra_modbus.c \
  Src/netra_hal.c \
  Src/netra_cnn.c \
  Src/stm32l4xx_it.c \
  Src/system_stm32l4xx.c

# HAL modules actually used. Adding the whole driver set costs ~40 KB of
# flash for code that never runs.
HAL_SRC = $(CUBE)/Drivers/STM32L4xx_HAL_Driver/Src
C_SOURCES += \
  $(HAL_SRC)/stm32l4xx_hal.c \
  $(HAL_SRC)/stm32l4xx_hal_rcc.c \
  $(HAL_SRC)/stm32l4xx_hal_rcc_ex.c \
  $(HAL_SRC)/stm32l4xx_hal_gpio.c \
  $(HAL_SRC)/stm32l4xx_hal_dma.c \
  $(HAL_SRC)/stm32l4xx_hal_cortex.c \
  $(HAL_SRC)/stm32l4xx_hal_pwr_ex.c \
  $(HAL_SRC)/stm32l4xx_hal_flash.c \
  $(HAL_SRC)/stm32l4xx_hal_flash_ex.c \
  $(HAL_SRC)/stm32l4xx_hal_tim.c \
  $(HAL_SRC)/stm32l4xx_hal_tim_ex.c \
  $(HAL_SRC)/stm32l4xx_hal_uart.c \
  $(HAL_SRC)/stm32l4xx_hal_adc.c \
  $(HAL_SRC)/stm32l4xx_hal_adc_ex.c \
  $(HAL_SRC)/stm32l4xx_hal_dfsdm.c \
  $(HAL_SRC)/stm32l4xx_hal_iwdg.c \
  $(HAL_SRC)/stm32l4xx_hal_i2c.c

C_SOURCES += \
  $(FREERTOS)/tasks.c \
  $(FREERTOS)/list.c \
  $(FREERTOS)/queue.c \
  $(FREERTOS)/timers.c \
  $(FREERTOS)/portable/GCC/ARM_CM4F/port.c \
  $(FREERTOS)/portable/MemMang/heap_4.c

# CMSIS-DSP. netra_audio.c calls arm_rfft_fast_f32/_init_f32 (FFT),
# arm_mult_f32 (window application) and arm_rms_f32 (level estimate); without
# these translation units the link fails on all four. The per-directory
# aggregator files each #include every kernel in their group, so one object
# per group replaces dozens of individual sources — and --gc-sections drops
# whatever goes unreferenced.
#
# CommonTables is required by the FFT, not optional: arm_rfft_fast_init_f32()
# resolves its twiddle and bit-reversal tables from there.
#
# CMSIS-NN is deliberately absent. netra_cnn.c guards both its
# arm_nnfunctions.h include and every arm_*_s8() call behind
# NETRA_CNN_WEIGHTS_TRAINED, which is 0 until tools/train_acoustic.py emits
# real weights. Add $(CMSIS_NN)/Source/... here at the same time you flip it.
DSP_SRC = $(CMSIS_DSP)/Source
C_SOURCES += \
  $(DSP_SRC)/TransformFunctions/TransformFunctions.c \
  $(DSP_SRC)/CommonTables/CommonTables.c \
  $(DSP_SRC)/BasicMathFunctions/BasicMathFunctions.c \
  $(DSP_SRC)/StatisticsFunctions/StatisticsFunctions.c

ASM_SOURCES = startup_stm32l476xx.s

OBJECTS  = $(addprefix $(BUILD)/,$(notdir $(C_SOURCES:.c=.o)))
vpath %.c $(sort $(dir $(C_SOURCES)))
OBJECTS += $(addprefix $(BUILD)/,$(notdir $(ASM_SOURCES:.s=.o)))
vpath %.s $(sort $(dir $(ASM_SOURCES)))

all: $(BUILD)/$(TARGET).elf $(BUILD)/$(TARGET).hex $(BUILD)/$(TARGET).bin size

$(BUILD)/%.o: %.c Makefile | $(BUILD)
	$(CC) -c $(CFLAGS) $< -o $@

$(BUILD)/%.o: %.s Makefile | $(BUILD)
	$(AS) -c $(CFLAGS) $< -o $@

$(BUILD)/$(TARGET).elf: $(OBJECTS) Makefile
	$(CC) $(OBJECTS) $(LDFLAGS) -o $@

$(BUILD)/%.hex: $(BUILD)/%.elf
	$(OBJCOPY) -O ihex $< $@

$(BUILD)/%.bin: $(BUILD)/%.elf
	$(OBJCOPY) -O binary -S $< $@

$(BUILD):
	mkdir -p $@

size: $(BUILD)/$(TARGET).elf
	$(SIZE) $<

# Slot A starts at 0x08008000 — the bootloader owns the first 32 KB.
flash: $(BUILD)/$(TARGET).bin
	st-flash --reset write $< 0x08008000

openocd: $(BUILD)/$(TARGET).elf
	openocd -f interface/stlink.cfg -f target/stm32l4x.cfg \
	  -c "program $< verify reset exit"

clean:
	rm -rf $(BUILD)

.PHONY: all clean flash openocd size

-include $(wildcard $(BUILD)/*.d)

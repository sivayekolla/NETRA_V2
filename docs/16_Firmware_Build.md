# NETRA-3 — Firmware Build Guide

Version 1.0 — STM32L476RGT3 field controller

---

## 1. Purpose

`10_Firmware_Guide.md` covers the pin map, clock tree and peripheral
configuration. This document covers **producing a binary**: toolchain, vendor
dependencies, the files that are not in source control, and what the resulting
image looks like.

---

## 2. Toolchain

| Tool | Version | Install |
|---|---|---|
| arm-none-eabi-gcc | 14.2.1 | `winget install Arm.GnuArmEmbeddedToolchain` |
| GNU Make | 4.4.1 | `choco install make` |
| OpenOCD | 0.12.0 | `choco install openocd` |
| st-flash | 1.8.0 | github.com/stlink-org/stlink releases |

`firmware/Makefile:10` requires **GCC 13 or newer**. Chocolatey's
`gcc-arm-embedded` package is 10.3.1 — use winget instead.

---

## 3. Vendor dependencies

The Makefile expects four SDKs beside the repository:

```
CUBE      ?= ../vendor/STM32CubeL4
FREERTOS  ?= ../vendor/FreeRTOS-Kernel
CMSIS_NN  ?= ../vendor/CMSIS-NN
CMSIS_DSP ?= ../vendor/CMSIS-DSP
```

```bash
mkdir -p vendor && cd vendor
git clone --depth 1 https://github.com/FreeRTOS/FreeRTOS-Kernel.git
git clone --depth 1 https://github.com/ARM-software/CMSIS-DSP.git
git clone --depth 1 https://github.com/ARM-software/CMSIS-NN.git
git clone --depth 1 https://github.com/STMicroelectronics/STM32CubeL4.git

# STM32CubeL4 splits the HAL and CMSIS device headers into submodules.
# --depth 1 alone leaves Drivers/STM32L4xx_HAL_Driver EMPTY.
cd STM32CubeL4
git submodule update --init --depth 1 \
  Drivers/STM32L4xx_HAL_Driver \
  Drivers/CMSIS/Device/ST/STM32L4xx
```

Only those two submodules are needed. The other ~40 are board support
packages for Discovery and IoT kits this design does not use.

`Drivers/CMSIS/Include` (the Cortex-M core headers) is committed directly, not
a submodule, so it needs no extra step.

Verify before building:

```
vendor/STM32CubeL4/Drivers/STM32L4xx_HAL_Driver/Src/   105 files
vendor/STM32CubeL4/Drivers/CMSIS/Device/ST/STM32L4xx/Include/stm32l476xx.h
vendor/FreeRTOS-Kernel/portable/GCC/ARM_CM4F/port.c
vendor/CMSIS-DSP/Source/TransformFunctions/TransformFunctions.c
```

---

## 4. Files not in source control

Six build inputs must be supplied. Four are named by the Makefile; the other
two are required transitively — `stm32l4xx_hal.h` includes
`stm32l4xx_hal_conf.h`, and `FreeRTOS.h` includes `FreeRTOSConfig.h`.

| File | Origin | Edited? |
|---|---|---|
| `startup_stm32l476xx.s` | `Drivers/CMSIS/Device/ST/STM32L4xx/Source/Templates/gcc/` | no |
| `Src/system_stm32l4xx.c` | `Drivers/CMSIS/Device/ST/STM32L4xx/Source/Templates/` | **yes** |
| `STM32L476RGTx_FLASH.ld` | `Projects/NUCLEO-L476RG/.../STM32CubeIDE/STM32L476RGTX_FLASH.ld` | **yes** |
| `Inc/stm32l4xx_hal_conf.h` | `Drivers/STM32L4xx_HAL_Driver/Inc/stm32l4xx_hal_conf_template.h` | no |
| `Inc/FreeRTOSConfig.h` | written | — |
| `Src/stm32l4xx_it.c` | written | — |

> **Take the startup file from the `gcc/` template directory.** Copies exist
> under `Projects/*/EWARM/` with the identical filename, but they are IAR
> assembler syntax and will not assemble with `arm-none-eabi-gcc`.

`stm32l4xx_hal_conf.h` needs no edits: the template already enables all twelve
modules this firmware uses — RCC, GPIO, DMA, CORTEX, PWR, FLASH, TIM, UART,
ADC, **DFSDM**, IWDG, I2C — and already sets `HSE_VALUE` to 8 MHz, matching
`NETRA_HSE_HZ` in `netra_config.h:60`.

### 4.1 Linker script — flash offset

The stock script places `ROM` at `0x08000000`. This image must link at
`0x08008000`, because a bootloader owns the first 32 KB — which is why the
Makefile's `flash` target writes to that address:

```make
flash: $(BUILD)/$(TARGET).bin
	st-flash --reset write $< 0x08008000
```

```ld
ROM (rx) : ORIGIN = 0x08008000, LENGTH = 992K
```

Linking at `0x08000000` and programming at `0x08008000` produces an image whose
absolute addresses disagree with where it resides — it faults the moment it
dereferences a literal pool entry.

### 4.2 `system_stm32l4xx.c` — vector table relocation

The same offset means `SCB->VTOR` must move. The CMSIS template leaves the
relocation disabled, so:

```c
#define USER_VECT_TAB_ADDRESS
#define VECT_TAB_OFFSET  0x00008000U
```

Left at the default, the core keeps fetching vectors from the bootloader's
table at `0x08000000` and every interrupt lands in bootloader code. `0x8000`
satisfies the CMSIS requirement that the offset be a multiple of `0x200`.

### 4.3 `FreeRTOSConfig.h` — the values that matter

Most settings follow from `netra_config.h`. Three deserve attention.

**`configLIBRARY_MAX_SYSCALL_INTERRUPT_PRIORITY` must be 5.** `netra_hal.c`
installs its interrupts at priorities 5 and 6:

| Interrupt | Priority | Site |
|---|---|---|
| `TIM7` | 5 | `netra_hal.c:221` |
| `USART1` | 5 | `netra_hal.c:262` |
| `DMA1_Channel4` | 5 | `netra_hal.c:497` |
| `DMA1_Channel1` | 6 | `netra_hal.c:392` |
| `EXTI15_10` | 6 | `netra_hal.c:134` |

An ISR may call a `...FromISR()` API only at a numerically greater-or-equal
priority than this ceiling. Tightening it to 4 would make the three
priority-5 handlers illegal and trip `configASSERT` inside the kernel.

**`configMAX_PRIORITIES` must be at least 4.** `netra_config.h:283-292` uses
`configMAX_PRIORITIES-1` down to `-3`, plus `tskIDLE_PRIORITY+1`. Set to 7.

**`configTOTAL_HEAP_SIZE` is 16 KB.** The five tasks in `main.c` need 3,968
bytes of stack in total; the remainder covers TCBs, the idle task and
fragmentation headroom. The audio DMA buffers are statically allocated in
`netra_audio.c` and do not come from the FreeRTOS heap.

The hooks are enabled deliberately: `main.c:96` and `:102` implement
`vApplicationStackOverflowHook` and `vApplicationMallocFailedHook`, both
routing into `netra_hal_error()`. Leaving `configCHECK_FOR_STACK_OVERFLOW` and
`configUSE_MALLOC_FAILED_HOOK` at 0 would let those failures pass silently.

`configUSE_TIMERS` is 0. `timers.c` is in the source list but compiles to
nothing, which avoids paying for a timer task and its stack; the firmware uses
no software timers.

### 4.4 `stm32l4xx_it.c` — what must *not* be in it

Three groups of vectors are owned elsewhere. Defining them here fails the link
on duplicate symbols:

| Vector | Owner |
|---|---|
| `SVC_Handler`, `PendSV_Handler`, `SysTick_Handler` | FreeRTOS `port.c`, via the name mappings at the end of `FreeRTOSConfig.h` |
| `TIM7_IRQHandler`, `USART1_IRQHandler`, `DMA1_Channel1_IRQHandler`, `DMA1_Channel4_IRQHandler` | `netra_hal.c` |
| everything else | left as the startup file's weak `Default_Handler` |

What it does contain: the six processor fault vectors, routed into
`netra_hal_error()`, and `EXTI15_10_IRQHandler`, which demultiplexes the three
gate inputs that share that vector. `HAL_GPIO_EXTI_IRQHandler()` checks each
line's pending bit itself, so calling it once per configured pin is correct.

`GATE_STRIKE_Pin` is not handled — it is a push-pull output driving the lock,
not an interrupt source.

---

## 5. Building

```bash
cd firmware
make            # ELF, HEX, BIN, then prints section sizes
make size
make clean
```

Expected output:

```
   text	   data	    bss	    dec	    hex	filename
 117480	    100	  69252	 186832	  2d9d0	build/netra-mcu.elf
```

| | Used | Available | |
|---|---|---|---|
| Flash | 117,580 B | 1,015,808 B (slot A) | 11.6 % |
| RAM | 69,352 B | 98,304 B (SRAM1) | 70.5 % |

The RAM figure already includes the 16 KB FreeRTOS heap, leaving roughly
29 KB for the main stack. SRAM2 (32 KB at `0x10000000`) is unused.

### 5.1 Verifying the image

Four checks are worth running before trusting a build:

```bash
# 1. Sections start at the slot A base
arm-none-eabi-objdump -h build/netra-mcu.elf | grep isr_vector
#    0 .isr_vector   00000188  08008000  08008000 ...

# 2. First word is a sane initial SP (top of 96 KB SRAM1), second is the
#    reset vector with the Thumb bit set
od -A none -t x4 -N 8 build/netra-mcu.bin
#    20018000 0800f149

# 3. That reset vector matches the ELF entry point
arm-none-eabi-readelf -h build/netra-mcu.elf | grep -i "entry point"

# 4. The kernel handlers came from port.c, not the startup weak stubs.
#    Three DISTINCT addresses, none equal to Default_Handler — the startup
#    file aliases all its unused vectors to one address, so if the mapping in
#    FreeRTOSConfig.h had failed, all three would collide there.
arm-none-eabi-nm build/netra-mcu.elf | grep -wE "SVC_Handler|PendSV_Handler|SysTick_Handler|Default_Handler"
```

### 5.2 Expected warnings

Two `-Wtype-limits` warnings from `netra_modbus.c:60` and `:80` are known and
tracked as D-10 in `15_Defects_and_Fixes.md`. The `_close`/`_lseek`/`_read`/
`_write is not implemented` messages from the linker are benign — newlib-nano
stubs reachable only through `printf`, discarded by `--gc-sections`.

---

## 6. Flashing

```bash
make flash      # st-flash --reset write build/netra-mcu.bin 0x08008000
make openocd    # OpenOCD + ST-LINK, program/verify/reset
```

STM32CubeProgrammer also works and is the more forgiving option on Windows,
but requires an ST account to download.

A **NUCLEO-L476RG** is the reference board — `10_Firmware_Guide.md:109`
already places the status LED at the Nucleo LD2 position — and its on-board
ST-LINK removes the need for a separate programmer. Add a USB-to-RS485 adapter
to exercise the Modbus uplink from a PC.

> **Check the HSE source before first power-on.** `netra_config.h:60` expects
> an 8 MHz HSE crystal feeding the PLL to 80 MHz. Nucleo-64 boards frequently
> ship without the crystal fitted, relying on solder bridges to route 8 MHz
> from the ST-LINK MCO instead. If HSE never becomes ready, clock init hangs
> rather than returning an error — see D-09 in `15_Defects_and_Fixes.md`.

---

## 7. Simulation

**Renode 1.16.1 cannot run this image as shipped.** Its platform library
covers `stm32f0 f042 f072 f103 f4 f412 f429 f746 g0 h743 h753 l071 l072 l151
l552 w108 wba52` — there is no STM32L4 description. The near neighbours are
each wrong in a disqualifying way: `stm32l151` is Cortex-M3 with no FPU while
this build is `-mfloat-abi=hard`; `stm32l552` is Cortex-M33; `stm32f4` has the
right core but a different peripheral memory map. Running it means authoring an
`stm32l476.repl` from the L4 reference manual.

**QEMU is not an option** — its STM32 support is limited to STM32F405
(`netduinoplus2`) and STM32F100. There is no STM32L4 machine model.

Either way, three things stay unverifiable in emulation:

- `netra_audio.c` reads PDM microphones through the **DFSDM** peripheral. No
  emulator models DFSDM with real audio.
- `netra_cnn.c` classifies those samples; with no input there is no output to
  check. It returns ambient with zero confidence regardless until
  `tools/train_acoustic.py` generates weights and
  `NETRA_CNN_WEIGHTS_TRAINED` is set to 1.
- Relay drive, RS-485 line levels and gate strike current are electrical.

What emulation *is* good for: boot ordering, FreeRTOS scheduling and stack
sizing, the Modbus framing state machine in `netra_modbus.c`, and the GPIO
logic in `netra_gate.c` and `netra_lms.c`.

---

## 8. Enabling the acoustic CNN

When `tools/train_acoustic.py` produces weights:

1. Write `firmware/Inc/netra_cnn_weights.h` with the tensor definitions
   `netra_cnn.c:92-120` expects — `conv1_weights`/`conv1_bias`,
   `conv2_*`, `fc1_*`, `fc2_*`, plus the matching `*_dims` and `*_quant`
   structures.
2. Set `NETRA_CNN_WEIGHTS_TRAINED` to 1 at `netra_cnn.c:41`.
3. Add CMSIS-NN sources to the Makefile beside the CMSIS-DSP block —
   `arm_convolve_1d_s8`, `arm_max_pool_s8` and `arm_fully_connected_s8` become
   live calls and will otherwise be undefined at link.
4. Re-check the flash and RAM budget. The model is ~14k parameters, roughly
   12 KB of flash for weights and a 4 KB arena; RAM is already at 70.5 %.

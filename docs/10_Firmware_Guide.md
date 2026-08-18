# NETRA-3 — Field Controller Firmware Guide

**Target:** STM32L476RGT3
**Board:** NETRA field controller rev B
**Firmware:** v1.0.0

---

## 1. Why this part

| Requirement | What the L476RGT3 gives us |
|---|---|
| 4-channel PDM microphone capture | DFSDM with 4 filters and 8 channels — no external codec needed |
| Real-time FFT and correlation | Cortex-M4F with single-precision FPU + DSP instruction set |
| 4 dimmable lighting channels | TIM3 with 4 independent PWM compare channels |
| 5 analogue metering inputs | 3× 12-bit ADC, 16 external channels, hardware oversampling |
| Industrial temperature range | RGT3 suffix = −40 °C to +85 °C |
| Long unattended runtime | Low-power core, independent watchdog, brown-out reset |
| Firmware headroom | 1 MB flash allows A/B OTA slots with room to spare |

The DFSDM peripheral is the deciding factor. MEMS microphones output a 1-bit
PDM stream that has to be decimated and filtered before it becomes usable
PCM. On a part without DFSDM that costs either an external codec (more BOM,
more failure points, another I²C device to configure) or a software decimator
that would consume most of the CPU budget. The L476 does it in hardware for
all four microphones simultaneously.

### Part number decoded

```
STM32 L4 76 R G T 3
  │   │  │  │ │ │ └── Temperature: 3 = −40..85 °C (industrial)
  │   │  │  │ │ └──── Package: T = LQFP
  │   │  │  │ └────── Flash: G = 1 MB
  │   │  │  └──────── Pins: R = 64
  │   │  └─────────── Sub-family: 76 (with DFSDM, LCD, USB OTG)
  │   └────────────── Series: L4 = ultra-low-power Cortex-M4F
  └────────────────── STM32 family
```

### Reference documents

| Doc | ST reference | What you need it for |
|---|---|---|
| Datasheet | DS10198 | Pinout, absolute maxima, electrical characteristics |
| Reference manual | RM0351 | Every peripheral register — DFSDM in §26, ADC §18, TIM §31 |
| Programming manual | PM0214 | Cortex-M4 instruction set, NVIC, MPU |
| Errata | ES0290 | **Read this.** DFSDM and ADC both have documented silicon issues |
| App note AN4990 | Getting started with DFSDM | Worked PDM microphone examples |
| App note AN2867 | Oscillator design | HSE crystal load capacitor selection |

---

## 2. Clock tree

```
  HSE 8 MHz crystal
        │
        ├── /PLLM (1) ──> 8 MHz  (VCO input, spec 4–16 MHz)
        │       │
        │       ├── ×PLLN (20) ──> 160 MHz  (VCO out, spec 64–344 MHz)
        │               │
        │               ├── /PLLR (2) ──> 80 MHz  SYSCLK  ← maximum for L4
        │               └── /PLLQ (2) ──> 80 MHz  PLL48M1CLK (unused)
        │
  SYSCLK 80 MHz
        ├── AHB  /1 ──> 80 MHz   HCLK
        ├── APB1 /1 ──> 80 MHz   TIM2–7, USART2/3, I2C, DAC
        └── APB2 /1 ──> 80 MHz   TIM1/8/15–17, USART1, SPI1, DFSDM
```

**Flash wait states.** At 80 MHz on a 3.3 V (Range 1) supply the flash needs
**4 wait states** — RM0351 Table 11. Set `FLASH_ACR_LATENCY_4WS` *before*
switching SYSCLK to the PLL, and enable the ART accelerator and prefetch or
you lose roughly a third of the throughput to flash stalls.

**Voltage scaling.** Range 1 (`PWR_REGULATOR_VOLTAGE_SCALE1`) is required
above 26 MHz. Select it before raising the clock.

**Crystal.** 8 MHz, load capacitance 8 pF, ESR ≤ 80 Ω. Load caps are
`C = 2 × (CL − Cstray)`; with CL = 8 pF and ~3 pF stray on this layout that
is 10 pF each. See AN2867.

---

## 3. Pin map (LQFP64)

| Function | Pin | Peripheral | AF | Notes |
|---|---|---|---|---|
| PDM clock out | PC2 | DFSDM1_CKOUT | AF6 | 2.048 MHz to all four mics |
| Mic 0 + 1 data | PC1 | DFSDM1_DATIN1 | AF6 | Two mics share a line, opposite clock edges |
| Mic 2 + 3 data | PC7 | DFSDM1_DATIN3 | AF6 | Same trick |
| RS-485 TX | PA9 | USART1_TX | AF7 | To MAX3485 DI |
| RS-485 RX | PA10 | USART1_RX | AF7 | From MAX3485 RO |
| RS-485 DE | PA12 | GPIO out | — | High = transmit |
| Lighting ch1 | PA6 | TIM3_CH1 | AF2 | PWM dimming |
| Lighting ch2 | PA7 | TIM3_CH2 | AF2 | PWM dimming |
| Lighting ch3 | PB0 | TIM3_CH3 | AF2 | PWM dimming |
| Lighting ch4 | PB1 | GPIO out | — | Plain relay |
| CT sense 1 | PA0 | ADC1_IN5 | — | Current transformer |
| CT sense 2 | PA1 | ADC1_IN6 | — | |
| CT sense 3 | PA2 | ADC1_IN7 | — | |
| CT sense 4 | PA3 | ADC1_IN8 | — | |
| Mains sense | PA4 | ADC1_IN9 | — | Scaled 230 V tap |
| Gate strike | PB10 | GPIO out | — | Active high, drives relay |
| Door contact | PB11 | GPIO in, EXTI11 | — | Reed switch, pull-up |
| Request to exit | PB12 | GPIO in, EXTI12 | — | Button, pull-up |
| Tamper switch | PB13 | GPIO in, EXTI13 | — | Enclosure lid, pull-up |
| Status LED | PA5 | GPIO out | — | Nucleo LD2 position |
| I²C SCL / SDA | PB6 / PB7 | I2C1 | AF4 | Optional RTC + temp sensor |
| SWCLK / SWDIO | PA14 / PA13 | SWD | — | **Never reassign** |

> Leaving SWD on PA13/PA14 is not negotiable. This board lives in a locked
> enclosure four metres up a wall; losing debug access is not something you
> recover from with a screwdriver.

### Pins deliberately left free

PC0, PC3, PC4–PC6, PC8–PC12, PD2, PB3–PB5, PB8–PB9 — kept for rev C
expansion (a second gate lane, DALI lighting, or an RS-485 sensor bus).

---

## 4. Peripheral configuration

### 4.1 DFSDM — microphone capture

```
Clock source     : APB2 (80 MHz)
Output divider   : 39  →  80 MHz / 39 ≈ 2.051 MHz PDM clock
Filter order     : Sinc³
Oversampling     : 128
Integrator OSR   : 1
Resulting rate   : 2.051 MHz / 128 ≈ 16.02 kHz   (target 16 kHz)
Right bit shift  : 2  (keeps the sinc³ result inside 24 bits)
Channel mode     : SPI with internal clock, rising/falling edge pairs
DMA              : circular, double-buffered, half-transfer interrupt
```

**Why sinc³ at OSR 128.** Sinc³ gives ~60 dB of stopband rejection for the
quantisation noise a PDM modulator pushes up to high frequency. Sinc² is
cheaper but leaves audible noise in the 4–8 kHz band, which is exactly where
glass-break energy lives. OSR 128 lands on 16 kHz from a 2.048 MHz clock,
which is the standard rate the acoustic model was trained at.

**Data format.** DFSDM returns a left-aligned 24-bit signed result in a
32-bit register with the channel number in the low byte. Shift right by 8
before use — `netra_audio.c: load_channel()`.

**Two mics per data line.** IMP34DT05 microphones have an L/R select pin.
Tie one high and one low and they drive the shared data line on opposite
clock edges, so one DFSDM DATIN captures both. Halves the pin count.

**Errata.** ES0290 §2.9: the first conversion after enabling a DFSDM filter
can be corrupt. Discard the first frame after start-up.

### 4.2 TIM3 — lighting PWM

```
Prescaler : 79    →  80 MHz / 80 = 1 MHz timer clock
Period    : 999   →  1 MHz / 1000 = 1 kHz PWM
Mode      : PWM mode 1, preload enabled
Channels  : CH1 (PA6), CH2 (PA7), CH3 (PB0)
Duty      : compare = level × 999 / 100
```

1 kHz is deliberate. Below ~200 Hz LED flicker is visible and shows as
banding on the camera feeds — which would corrupt the very analytics this
system runs. Above ~3 kHz cheap LED drivers start whining audibly from
magnetostriction in the inductor. 1 kHz sits in the clear gap.

### 4.3 ADC1 — energy metering

```
Resolution      : 12-bit
Sampling time   : 92.5 cycles  (CT source impedance needs the long window)
Scan            : IN5, IN6, IN7, IN8, IN9  (4 CT + mains)
Trigger         : TIM6 TRGO at 8 kHz
Oversampling    : 8x with 3-bit right shift → effective ~13.5 bits
DMA             : circular into adc_dma[]
```

8 kHz across 5 channels is 1.6 kSa/s per channel — 32 samples per 50 Hz
cycle, ample for true RMS. The RMS window is 20 cycles (400 ms) so PWM
dimming at 1 kHz averages out completely.

**Calibration.** Run `HAL_ADCEx_Calibration_Start()` after every reset and
after leaving Stop mode. Skipping this costs 1–2 % accuracy, which is enough
to trip the lamp-fault threshold on a lightly loaded channel.

**Errata.** ES0290 §2.6: with sampling time below 12.5 cycles the ADC can
sample the wrong channel in scan mode. 92.5 cycles is well clear.

### 4.4 USART1 — RS-485 Modbus RTU

```
Baud       : 115200, 8N1
Direction  : DE on PA12, asserted before the first byte,
             released on the transmission-complete (TC) interrupt
Framing    : end-of-frame detected by 3.5-character silence via TIM7
T3.5 at 115200 : 11 bits/char × 3.5 / 115200 ≈ 334 µs (we arm 304 µs)
```

**Release DE on TC, not TXE.** TXE fires when the shift register accepts the
last byte, not when it has finished shifting it out. Dropping DE on TXE
truncates the final byte and every reply fails CRC — a classic RS-485 bug
that only shows up on the wire, never in a loopback test.

### 4.5 IWDG — independent watchdog

```
Clock     : LSI ~32 kHz
Prescaler : 32
Reload    : 4000  →  ~4 s timeout
Refreshed : from the Modbus task
```

The Modbus task refreshes the watchdog because it is the task that must keep
running for the site to stay controllable. If audio processing wedges, the
watchdog should *not* mask it by continuing to pet from a lower-priority
loop — but if Modbus service dies, a reset is genuinely the right outcome.

IWDG cannot be stopped once started, which is what makes it trustworthy.

---

## 5. Memory layout

### Flash (1 MB from 0x08000000)

| Region | Start | Size | Contents |
|---|---|---|---|
| Bootloader | 0x08000000 | 32 KB | A/B selector, health-flag check, recovery |
| Slot A | 0x08008000 | 480 KB | Active application |
| Slot B | 0x08080000 | 480 KB | OTA staging |
| Config | 0x080F8000 | 32 KB | Emulated EEPROM: relay state, calibration |

**A/B rollback.** The bootloader jumps to the slot marked active. The
application must set its health flag within 30 s of boot. If it doesn't, the
next reset falls back to the other slot. This is what makes an OTA to a
device four metres up a wall a survivable operation.

### SRAM (128 KB: 96 KB SRAM1 + 32 KB SRAM2)

| Consumer | Size | Notes |
|---|---|---|
| DFSDM DMA buffers | 16 KB | 4 mics × 1024 samples × 4 bytes |
| FFT working set | 8 KB | frame, windowed, fft_out, power |
| GCC-PHAT buffers | 8 KB | 4 static float arrays |
| Hann window | 2 KB | Precomputed at init |
| CNN weights + arena | 12 KB | int8 quantised |
| ADC DMA | 6.4 KB | 640 × 5 × 2 bytes |
| FreeRTOS heap | 32 KB | heap_4 |
| Stacks + statics | ~12 KB | |
| **Total** | **~96 KB** | ~32 KB headroom |

`.noinit` holds the retained relay levels so a watchdog reset does not darken
the site. It must be excluded from the startup zero-fill — see the linker
script.

---

## 6. Task schedule

| Task | Priority | Period | Deadline | Typical load |
|---|---|---|---|---|
| audio | highest | 32 ms | **hard** — DMA overruns if missed | ~18 % |
| modbus | high | 1 ms poll | soft, master retries | ~2 % |
| gate | high | 100 ms | soft | <1 % |
| meter | medium | 500 ms | soft | ~3 % |
| housekeeping | lowest | 1 s | none | <1 % |

Priorities follow deadlines, not importance. The gate matters more than the
microphones in any human sense, but it tolerates 100 ms of jitter and the
DFSDM DMA does not.

Measured worst-case CPU at 80 MHz: **~26 %**, leaving substantial headroom
for a larger acoustic model in a later revision.

---

## 7. Modbus register map

### Holding registers — FC 03 read, FC 06 / FC 16 write

| Address | Name | Range | Notes |
|---|---|---|---|
| 0x0000–0x0003 | Relay 1–4 level | 0–100 | Non-dimmable channels snap to 0/100 |
| 0x0010 | Gate command | 0/1/2 | lock / unlock / hold open |
| 0x0011 | Gate unlock ms | 500–30000 | Staged; applied on the next unlock |
| 0x0020 | Watchdog kick | any | Any valid frame counts |

### Input registers — FC 04, read only

| Address | Name | Units |
|---|---|---|
| 0x0100 | Firmware version | (major<<8) \| minor |
| 0x0101–0x0102 | Uptime | seconds, hi/lo |
| 0x0103 | MCU temperature | deci-°C |
| 0x0110–0x0113 | Channel 1–4 power | deci-watts |
| 0x0114 | Mains voltage | deci-volts |
| 0x0115 | Fault bitmap | bit n = channel n+1 faulted |
| 0x0120 | Gate state | 0 lock, 1 unlock, 2 forced, 3 held |
| 0x0121 | Tamper | 0 closed, 1 tripped |
| 0x0130 | Acoustic class | 0 ambient, 1 scream, 2 glass, 3 impact |
| 0x0131 | Acoustic confidence | percent |
| 0x0132 | Acoustic SPL | deci-dB |
| 0x0133 | Acoustic bearing | degrees, 0xFFFF = unresolvable |
| 0x0134 | Acoustic sequence | increments per event |

Poll 0x0134 to detect a new acoustic event: if the sequence has advanced,
read 0x0130–0x0133 as a set.

---

## 8. Acoustic signal chain

```
PDM ─▶ DFSDM sinc³ ÷128 ─▶ 16 kHz Q15 ─▶ DC block ─▶ Hann ─▶ 512-pt RFFT
   ─▶ power spectrum ─▶ 32-band log-mel ─▶ int8 quantise
   ─▶ 1D-CNN (CMSIS-NN) ─▶ softmax ─▶ 3-frame confirmation ─▶ event
                                                    │
                                                    └─▶ GCC-PHAT ─▶ bearing
```

### Why GCC-PHAT and not plain cross-correlation

Plain correlation is dominated by whichever frequencies carry the most
energy. In a concourse that is HVAC rumble and footfall — neither of which
tells you where the scream came from. PHAT weighting divides out magnitude
and keeps only phase, so every frequency contributes equally to locating the
peak. That is what makes it work in a reverberant indoor space.

### Array geometry and resolution

```
   mic0 ────── mic1     spacing 60 mm
     │           │      x axis: 0→1
     │           │      y axis: 0→2
   mic2 ────── mic3
```

Maximum inter-mic delay at broadside: 60 mm / 343 m/s = **175 µs**, which at
16 kHz is only **2.8 samples**. Integer peak-picking would quantise the
bearing to ~20° steps — too coarse to slew a PTZ usefully. Parabolic
interpolation of the correlation peak recovers roughly **±8°**, which is
enough to point a camera.

Widening the array to 150 mm would improve this to ~±3°, at the cost of a
larger pod and spatial aliasing above 1.1 kHz. 60 mm was chosen so the pod
fits a standard 100 mm junction box.

### Confirmation and holdoff

A class must win **3 consecutive frames** (~100 ms) before it is reported.
One frame is far too twitchy — a dropped coin or a slammed door produces a
single convincing frame of "glass break". 100 ms still fits inside the 400 ms
acoustic-to-alarm budget.

After reporting, that class is held off for 5 s so a genuinely long scream
becomes one alarm rather than thirty.

---

## 9. Fail-safe behaviour

If no valid Modbus frame arrives for 30 s the controller assumes the edge
node is gone and acts on its own:

| Subsystem | Behaviour | Why |
|---|---|---|
| Lighting | Hold the last commanded level | Going dark is worse than a stale schedule; a stuck-on lamp is only a cost |
| Gate | Revert to `GATE_FAIL_MODE` | Fail-safe unlocks for fire egress; fail-secure locks |
| Acoustic | Keep classifying, buffer the last event | So the first poll after recovery still gets the event |
| Watchdog | Unaffected | Independent of the link by design |

`GATE_FAIL_MODE` is a **compile-time** constant, not a runtime setting. It
follows from the fire strategy for that specific door, which is a decision
for the building's fire engineer — not something software should be able to
change in the field.

---

## 10. Build and flash

```bash
cd firmware

# Vendor dependencies (once)
mkdir -p ../vendor && cd ../vendor
git clone --depth 1 https://github.com/STMicroelectronics/STM32CubeL4
git clone --depth 1 https://github.com/FreeRTOS/FreeRTOS-Kernel
git clone --depth 1 https://github.com/ARM-software/CMSIS-DSP
git clone --depth 1 https://github.com/ARM-software/CMSIS-NN
cd ../firmware

make                 # debug build (-Og)
make OPT=-O2         # release
make size            # section sizes
make flash           # st-flash to slot A at 0x08008000
make openocd         # or via OpenOCD / ST-LINK
```

Toolchain: `arm-none-eabi-gcc` 13 or newer, `st-flash` or `openocd`.

### Expected footprint

| Section | Size | Of budget |
|---|---|---|
| .text | ~172 KB | 36 % of slot A |
| .rodata | ~24 KB | |
| .data | ~2 KB | |
| .bss | ~92 KB | 72 % of SRAM |

---

## 11. Bring-up checklist

Work down this list in order. Each step depends on the one before it.

1. **Power** — 3V3 within 3.20–3.40 V, ripple under 50 mV p-p.
2. **Clock** — MCO out on PA8 divided by 16, expect 5.00 MHz ±0.5 %.
   Wrong here means every timing downstream is wrong.
3. **SWD** — `st-info --probe` identifies the part.
4. **LED** — blinks at 5 Hz; proves the scheduler is running.
5. **Modbus** — `mbpoll -a 1 -b 115200 -t 4 -r 0x0100 /dev/ttyUSB0`
   returns the firmware version. If garbage, scope DE timing first.
6. **Relays** — write 0x0000 = 100, hear the click, confirm the load.
7. **Metering** — with a known 60 W load, register 0x0110 should read
   580–620 (58.0–62.0 W). Outside that, check `CT_AMPS_PER_VOLT` against the CT
   actually fitted, then `MAINS_SENSE_RATIO` against the divider actually fitted.
   With the shipped SCT-013-005 (5 A : 1 V) and `CT_AMPS_PER_VOLT = 5.0`, a 60 W
   load is 0.26 A → 65 ADC counts RMS → exactly 600.
8. **Tamper** — open the lid, register 0x0121 goes to 1.
9. **Gate** — write 0x0010 = 1, strike energises for 3 s and releases.
10. **Audio** — clap near the pod; register 0x0134 increments and 0x0133
    gives a bearing that roughly matches where you stood.

If step 10 gives a plausible bearing, the whole chain from PDM through FFT
to correlation is working.

---

## 12. Known limitations

- **Bearing is 2-D only.** The planar array cannot resolve elevation, and a
  source directly overhead gives an unstable bearing. Acceptable for a
  corridor; not for an atrium.
- **The classifier is small.** Four classes, 32 mel bands. It will miss
  quiet or unusual events and it will occasionally call a slammed shutter an
  impact. It is a *cueing* device that points a camera, not evidence.
- **Metering assumes unity power factor.** Fine for LED lighting; it would
  over-read a motor load by 20–30 %.
- **No hardware secure element.** Modbus over RS-485 is unauthenticated. The
  cable must be treated as a trusted physical path — inside conduit, inside
  the secure perimeter. Rev C should add an ATECC608 and sign commands.
- **PDM clock is 2.051 MHz, not exactly 2.048.** The resulting 16.02 kHz
  sample rate is 0.1 % fast. Irrelevant for classification; it would matter
  if you ever needed sample-accurate correlation against an external source.

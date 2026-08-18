# NETRA — Parts List

Component names and series only. No pricing anywhere in this file; for costed
versions see `04_BOM.csv` (production) and `04a_BOM_Minimal.csv` (bench).

Two builds. **Build A** is the one to order if the goal is a working system on a
desk — every subsystem runs, the firmware and the whole codebase run unmodified
apart from two constants. **Build B** is the production 3-camera site.

---

## Build A — bench build

Runs at 12 V DC throughout. No mains wiring, no electrician, no hardware beyond
this list.

### A1 · Controller

| Component | Series / part | Qty | Wires to |
|---|---|---|---|
| STM32 dev board | **ST NUCLEO-L476RG** (STM32L476RGT3) | 1 | USB to PC; signals on morpho CN7/CN10 |
| Project enclosure | ABS box, 150 × 100 × 70 mm | 1 | Houses board; lid carries the tamper switch |

Same silicon the firmware already targets, and it has ST-LINK/V2-1 on board, so
no separate programmer.

### A2 · Vision

| Component | Series / part | Qty | Role |
|---|---|---|---|
| Camera module | **ESP32-CAM** (OV2640, 2 MP) | 2 | CAM-01 flow, CAM-02 density |
| Programmer shield | **ESP32-CAM-MB** (CH340) | 1 | One-time flashing of the MJPEG sketch |
| USB webcam | 1080p30 autofocus, Logitech **C270** class | 1 | CAM-03 gate + face recognition |

The ESP32-CAMs serve MJPEG over HTTP and `cv2.VideoCapture` accepts that URL
directly — no code change. Do not use an ESP32-CAM for CAM-03: face recognition
needs the resolution and the shutter behaviour of a real webcam.

### A3 · Acoustic

| Component | Series / part | Qty | Role |
|---|---|---|---|
| PDM MEMS mic breakout | **MP34DT05** or **MP34DT01** | 4 | MIC-01 array, scream / glass-break + bearing |

**Must be PDM.** The firmware clocks these through the STM32's DFSDM
peripheral; an analog or I²S microphone will not work without rewriting
`netra_audio.c`. Four mics keep GCC-PHAT bearing on both axes.

### A4 · Fieldbus

| Component | Series / part | Qty | Wires to |
|---|---|---|---|
| RS-485 transceiver | **MAX485** module with DE/RE breakout | 1 | MCU side of the Modbus link |
| USB–RS-485 adapter | CH340 or FTDI USB-RS485 dongle | 1 | PC side — this is what `netra_edge/fieldbus.py` opens |

### A5 · Lighting

| Component | Series / part | Qty | Wires to |
|---|---|---|---|
| MOSFET | **IRLB8721** or **IRLZ44N** logic-level N-channel (or AOD4184/D4184 module) | 3 | Lighting ch1–3, gates on PA6 / PA7 / PB0 |
| Relay module | 4-channel SPDT, 10 A, opto-isolated, 5 V coil, with flyback diodes | 1 | Lighting ch4 on IN1, gate strike on IN2 |
| LED strip | 5050 warm white, 12 V | 1 | Cut into 4 × 0.5 m segments = LT-01…LT-04 |
| Current sensor | **ACS712-05B** (hall effect, 5 A, bidirectional) | 1 | ADC1 (PA0), **through a 2:1 divider** |
| Gate resistors | 220 Ω | 3 | In series with each MOSFET gate |
| Gate pull-downs | 10 kΩ | 3 | Each MOSFET gate to ground |

**Channels 1–3 must be MOSFETs, not relay contacts.** `RELAY_PWM_HZ` is 1000, and
a mechanical relay cannot switch at 1 kHz — it buzzes, passes a meaningless
average, and wears out in minutes. The production build drives 0–10 V dimmable
ballasts from those pins, which is why relays are correct there and wrong here.
Channel 4 is plain on/off (`PB1`, GPIO) so a relay is right for it.

This also fixes an arithmetic problem: four lighting channels plus a gate strike
is **five** switched outputs, and a 4-channel relay module cannot cover them.

Avoid IRF520 modules — Vgs(th) is too high for a 3.3 V gate and the device runs
hot half-on.

A split-core current transformer cannot work on DC, which is why the sensor is a
hall device and not the production SCT-013-000.

### A6 · Gate and access

| Component | Series / part | Qty | Wires to |
|---|---|---|---|
| Solenoid door lock | 12 V DC fail-safe electric strike, ~0.6 A | 1 | Relay/MOSFET from PB10 |
| Reed switch + magnet | NO/NC surface-mount door contact | 1 | PB11 to GND |
| Push button | Momentary NO tactile | 1 | PB12 to GND — request-to-exit |
| Microswitch | SPDT lever | 1 | PB13 — enclosure tamper |

### A7 · Power

| Component | Series / part | Qty | Role |
|---|---|---|---|
| Power supply | 12 V 3 A regulated adapter, barrel jack | 1 | Strip lighting and solenoid |
| Buck converter | **LM2596** adjustable module | 1 | 12 V → 5 V for relay coils and ESP32-CAMs |
| Diodes | **1N4007** | 5 | Flyback across the solenoid and each relay load |

### A8 · Assembly

| Component | Series / part | Qty |
|---|---|---|
| Breadboard | 830-point solderless | 1 |
| Jumper wires | M-M / M-F / F-F 40-way ribbon set | 1 |
| Screw terminal blocks | 2-way and 3-way, 5 mm pitch | 1 set |
| Passives | Resistors (incl. 2 × equal values for the ADC divider), pin headers, heat shrink | 1 set |
| USB cables | Micro-USB (ST-LINK) and USB-A extension (webcam) | 2 |

### A9 · Compute and network — already owned

| Component | Minimum |
|---|---|
| PC or laptop | 16 GB RAM, 4+ cores, 50 GB free — runs the full stack **and** the edge pipeline on CPU |
| Router | Any WiFi router; the ESP32-CAMs join it, everything else is localhost |

---

## Pin map — Build A

From `firmware/Inc/netra_config.h`. All on the NUCLEO-64 morpho headers.

| Function | MCU pin | Connects to |
|---|---|---|
| Relay ch1 (TIM3_CH1) | PA6 | Relay IN1 |
| Relay ch2 (TIM3_CH2) | PA7 | Relay IN2 |
| Relay ch3 (TIM3_CH3) | PB0 | Relay IN3 |
| Relay ch4 (TIM3_CH4) | PB1 | Relay IN4 |
| Gate strike | PB10 | Relay/MOSFET → solenoid |
| Gate contact | PB11 | Reed switch → GND (internal pull-up) |
| Request to exit | PB12 | Push button → GND (internal pull-up) |
| Tamper | PB13 | Lid microswitch |
| Status LED | PA5 | On-board LD2 — no wiring |
| RS-485 DE/RE | PA12 | MAX485 DE **and** RE tied together |
| RS-485 TX/RX | USART1 — PA9 / PA10 | MAX485 DI / RO |
| Mic PDM clock + data | DFSDM | See `10_Firmware_Guide.md` §4 before wiring |
| Channel-1 current | ADC1 | ACS712 out, via 2:1 divider |

### Three mistakes that destroy the board

1. **Flyback diode across the solenoid.** A de-energising 12 V coil produces a
   large reverse spike. 1N4007 across the coil, cathode to +12 V.
2. **The ACS712 outputs 0–5 V; the STM32L4 ADC is 3.3 V and not 5 V tolerant.**
   The 2:1 divider is mandatory, and it changes the scaling constant.
3. **Common ground** between the 12 V supply, the relay board and the Nucleo, or
   the relay opto-isolators never switch.

---

## Build B — production 3-camera site

### B1 · Field — vision

| Component | Specification | Qty |
|---|---|---|
| Corridor flow camera | 4 MP bullet IP PoE, H.265, 2.8 mm, IR 40 m, IP66, ONVIF-S | 1 |
| Overhead density camera | 4 MP dome IP PoE, H.265, IP66, 4–6 m ceiling, ONVIF-S | 1 |
| Gate / FRS camera | 2 MP IP PoE, 1080p60, WDR 120 dB, fixed 2.8 mm | 1 |
| Camera junction box | IP66 polycarbonate with RJ45 surge arrestor | 3 |
| Mounting bracket | Wall / ceiling pole mount, galvanised | 3 |

WDR on the gate camera is not optional — the doorway is backlit.

### B2 · Field — controller

| Component | Series / part | Qty |
|---|---|---|
| Controller board | Custom 4-layer rev B: MCU + RS-485 + 4-ch relay + 4 × CT + PoE splitter. **≥ 6 mm isolation barrier** | 1 |
| MCU | **STM32L476RGT3** — Cortex-M4F 80 MHz, 1 MB flash, 128 KB SRAM, LQFP64, industrial | 2 (1 spare) |
| RS-485 transceiver | **MAX3485ESA+** half-duplex, 3.3 V, 12 Mbps, ESD protected | 2 (1 spare) |
| Relay module | 4-ch SPDT 10 A 250 VAC, opto-isolated, with flyback | 1 |
| Dim opto-isolators | **6N137** or equivalent, ≥ 5 kV — one per dimmable channel | 3 |
| Current transformer | **SCT-013-005** split core, **5 A : 1 V** (internal burden) | 4 |
| Voltage sense transformer | 230 V : 9 V, 1 VA, PCB mount, isolated | 1 |
| Mains sense divider | **150 kΩ** + **3.9 kΩ** 1 %, and **10 µF** coupling | 1 set |
| Mid-rail bias network | **10 kΩ** + **10 kΩ** 1 %, with **10 µF** decoupling | 1 set |
| Bus termination | **120 Ω** ¼ W — one at each end of the 60 m run | 2 |
| Bus fail-safe bias | **680 Ω** ¼ W — A→3V3 and B→GND, one end only | 2 |
| Enclosure | IP65 ABS 200 × 150 × 100, DIN rail, cable glands, tamper switch | 1 |
| MEMS mic array pod | 4 × **IMP34DT05** PDM, 60 mm square array, IP65 | 1 |
| Mic pod cable | Screened, **≤ 1 m** — carries a 2.048 MHz PDM bus | 1 |

**CT sizing.** Not the 100 A `SCT-013-000`. These channels draw 0.31–0.63 A, so a
100 A CT puts a 144 W channel at ~13 ADC counts — below the CT's specified
accuracy band, and it makes a dead lamp undetectable. The 5 A voltage-output part
gives 78–155 counts, has its burden built in (so an open secondary cannot develop
a dangerous voltage), and does not clip the 3.3 V window even at its full rating.
Set `CT_AMPS_PER_VOLT` to **5.0**.

**Dim signal must be isolated.** The MCU emits a 1 kHz PWM logic signal and the
driver sits on the mains side of the barrier. One opto per dimmable channel.

### B3 · Field — access and lighting

| Component | Specification | Qty |
|---|---|---|
| Turnstile / flap barrier | Single lane bi-directional, 304 SS, 30 persons/min | 1 |
| Electric strike + door contact | 12 V strike, reed contact, RTE button. Fail mode per the fire strategy | 1 |
| LED luminaire | 72 W IP65 linear batten, 4000 K, **PWM-dimmable driver (100 Hz–1 kHz)** | 1 |
| LED highbay | 144 W IP65, 4000 K, **PWM-dimmable driver (100 Hz–1 kHz)** | 2 |
| LED floodlight | 100 W IP66, 5000 K, **non-dimmable** — channel 4 is on/off only | 1 |

**Not 0–10 V.** The firmware emits 1 kHz PWM on channels 1–3 and nothing converts
it. Order drivers that take a PWM dim input. 0–10 V fittings switch correctly and
never dim — which reads as a faulty luminaire, not a specification error. If
0–10 V is unavoidable, add an isolated PWM→0–10 V converter per channel.

Set `RELAY1..4_RATED_WATTS` to the fittings actually installed; the lamp-fault
threshold is scaled from them.

### B4 · Edge, network, compute

| Component | Specification | Qty |
|---|---|---|
| Edge inference node | **Jetson Orin Nano 8 GB** on carrier, 256 GB NVMe, fanless | 1 |
| Edge enclosure | Wall-mount 6U rack, fan and thermostat | 1 |
| PoE+ switch | 8-port GbE 802.3at, 120 W, managed L2, 2 × SFP | 1 |
| Cabling | Cat6 UTP 305 m box, connectors, patch cords | 1 lot |
| RS-485 cable | Shielded twisted pair, 2 core, 24 AWG, 100 m | 1 |
| Command-tier server | Xeon E-2388G or Ryzen 7, 64 GB RAM, 2 TB NVMe, 8 TB HDD | 1 |
| Operator workstation | i5, 16 GB, dual 24″ monitors | 1 |
| Server rack | 12U wall mount, PDU, cable manager | 1 |

### B5 · Power

| Component | Specification | Qty |
|---|---|---|
| UPS | 2 kVA online double conversion, 30 min backup | 1 |
| Distribution and earthing | MCB DB, isolated earth pit, surge protection | 1 lot |

Earth resistance under 1 Ω.

### B6 · Optional

| Component | Specification |
|---|---|
| Wall display | 55″ 4K commercial panel with mount |

---

## Software and toolchain — nothing to buy

| Need | What |
|---|---|
| Containers | Docker Desktop (or Docker Engine + Compose) |
| Backend / edge | Python 3.11+ |
| Console | Node.js 20+ |
| Firmware build | `arm-none-eabi-gcc` 13+, `make`, `st-flash` |
| RTSP replay (optional) | MediaMTX + ffmpeg |
| Platform | This repository |
| Data stack | PostgreSQL + TimescaleDB, Mosquitto, MinIO, Qdrant, Prometheus, Grafana — all open source |

Four vendor SDKs are **not** in the repository and must be cloned into `vendor/`
before the firmware will build:

| SDK | Note |
|---|---|
| FreeRTOS-Kernel | |
| CMSIS-DSP | |
| CMSIS-NN | |
| STM32CubeL4 | **`--recurse-submodules` is mandatory** — the HAL driver and CMSIS device headers are submodules, and a plain shallow clone leaves `Drivers/STM32L4xx_HAL_Driver` empty |

---

## Do not substitute

| Part | Why it is fixed |
|---|---|
| PDM MEMS microphones | Driven by DFSDM. Analog or I²S mics need `netra_audio.c` rewritten |
| NUCLEO-L476RG | Same silicon as the production MCU, so the firmware is a pin-map edit rather than a port |
| ACS712 on the bench build | A current transformer cannot measure DC |
| SCT-013-000 on the production build | Sized for the 230 V AC lighting channels the firmware's scaling assumes |
| ESP32-CAM with OV2640 | Serves MJPEG over HTTP, which `cv2.VideoCapture` opens with no code change |
| A real webcam for CAM-03 | Face recognition needs the resolution and shutter an ESP32-CAM does not have |

---

## Order of assembly

1. Bring the software stack up first, with no hardware at all — `docs/14_Local_Test_Environment.md`. Confirm the console, the API and the simulator before anything is soldered.
2. Flash the MJPEG sketch to both ESP32-CAMs using the ESP32-CAM-MB shield; note their IP addresses.
3. Point `edge/config/edge.yaml` at those URLs and the USB webcam. Confirm detections reach the console.
4. Clone the four vendor SDKs, build the firmware, flash the Nucleo over USB.
5. Wire the fieldbus first — MAX485 to the USB-RS485 adapter — and confirm Modbus registers read before adding loads.
6. Add the relay board and LED strip. **Common ground.**
7. Add the solenoid with its flyback diode, then the reed switch, RTE button and tamper switch.
8. Add the ACS712 last, with its divider, and recompute the two constants in `netra_config.h` — `17_Minimal_Build.md` §6.
9. Wire the four PDM mics per `10_Firmware_Guide.md` §4.
10. Survey the real dimensions and set the capacity topology and its survey flags — `18_Crowd_Capacity_Model.md` §8. Until then the console correctly labels every forecast as coming from unsurveyed dimensions.
11. Run `tools/smoke_test.py --simulate 90` and `tools/calibrate.py` per camera.

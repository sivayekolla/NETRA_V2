# Build A — Wiring

Complete wiring for the bench build. Every pin here is taken from
`firmware/Inc/netra_config.h` and cross-checked against `10_Firmware_Guide.md` §3,
so it matches the firmware as shipped. Parts list in `19_Parts_List.md`.

Nothing in this build touches mains except the 12 V adapter's own plug. All
switching is 12 V DC.

---

## 1. Read this first — two corrections to the parts list

**1.1 · Lighting channels 1–3 need MOSFETs, not relay contacts.**
`RELAY_PWM_HZ` is **1000**. A mechanical relay cannot switch at 1 kHz: it will
buzz, pass a meaningless average, and wear out within minutes. The production
build drives 0–10 V dimmable ballasts from those pins, which is why relays work
there and not here.

| Channel | Firmware pin | Drive with |
|---|---|---|
| Lighting ch1 | PA6 — TIM3_CH1, 1 kHz PWM | **Logic-level N-MOSFET** |
| Lighting ch2 | PA7 — TIM3_CH2, 1 kHz PWM | **Logic-level N-MOSFET** |
| Lighting ch3 | PB0 — TIM3_CH3, 1 kHz PWM | **Logic-level N-MOSFET** |
| Lighting ch4 | PB1 — plain GPIO | Relay channel (on/off only) |
| Gate strike | PB10 — plain GPIO | Relay channel |

Add to the parts list: **3 × IRLB8721** or **IRLZ44N** logic-level N-channel
MOSFETs (or 3 × AOD4184 / D4184 MOSFET modules), 3 × 220 Ω gate resistors,
3 × 10 kΩ gate pull-downs. Avoid IRF520 modules — Vgs(th) is too high for a
3.3 V gate and it will run hot half-on.

This also resolves an arithmetic problem in the original list: four lighting
channels plus a gate strike is **five** switched outputs, and only one 4-channel
relay module was specified. With ch1–3 on MOSFETs, the relay module has ch4 and
the gate strike with two channels spare.

**1.2 · The ACS712 centre voltage in `17_Minimal_Build.md` §6.1 is wrong.**
It says the divided output is "centred on ~1.65 V". It is not. The ACS712 is
ratiometric and outputs VCC/2 at zero current; at VCC = 5 V that is 2.50 V, and a
2:1 divider halves it to **1.25 V**. 1.65 V would be 3.3/2 — right for a 3.3 V
part, but the ACS712 is specified 4.5–5.5 V and must not be run at 3.3 V.

Use **1250 mV** as the zero-current offset and **92.5 mV/A** as the sensitivity.
Using 1.65 V biases every current reading by ~4 A and the lamp-fault logic will
report a fault on a healthy channel.

---

## 2. Power tree

Set the LM2596 to **5.00 V with a multimeter before connecting anything to it.**
These modules ship at arbitrary settings and a 12 V slip destroys both ESP32-CAMs
and the relay board at once.

```
  230 V AC
     │
     └─► 12 V 3 A adapter ─┬──────────────────────────► LED strip  common +12 V
                           │
                           ├──────────────────────────► Solenoid strike  +12 V
                           │
                           ├──► ACS712 in series with segment-1 +12 V feed
                           │
                           └─► LM2596 (set 5.00 V) ─┬─► Relay module  VCC
                                                    ├─► ESP32-CAM #1  5V
                                                    ├─► ESP32-CAM #2  5V
                                                    └─► ACS712        VCC

  PC USB ─► NUCLEO-L476RG   (ST-LINK powers the board; on-board LDO makes 3V3)
                  │
                  ├─► 3V3 ──► MAX3485 module VCC
                  └─► 3V3 ──► 4 × PDM microphone VDD
```

### The single most important wire

```
   12 V adapter GND ═══ LM2596 GND ═══ Nucleo GND ═══ Relay GND ═══ MOSFET sources
                              (one common ground node)
```

Without it the relay opto-isolators never switch, the MOSFETs never turn on, and
the ACS712 reading is meaningless. Nothing in this build works on a floating
ground.

Do **not** back-feed the Nucleo: leave its jumper on U5V/ST-LINK and power it from
USB only. Feeding 5 V into 5V while USB is connected fights the on-board
regulator.

---

## 3. System block diagram

```
   ESP32-CAM #1 ─┐
   (OV2640)      │  WiFi · MJPEG over HTTP
   ESP32-CAM #2 ─┤
                 │
   USB webcam ───┼── USB ──►┌───────────────────────────────┐
                 │          │  PC                           │
                 └── WiFi ─►│  docker compose: backend, DB,  │
                            │  MQTT, MinIO, console          │
                            │  edge pipeline (CPU inference) │
                            └───────────────┬───────────────┘
                                            │ USB
                                            ▼
                                  USB ↔ RS-485 dongle
                                            │  A / B  (twisted pair)
                                            ▼
                                     MAX3485 module
                                        DI  RO  DE
                                            │
                                            ▼
                              ┌──────────────────────────────┐
                              │      NUCLEO-L476RG           │
                              │                              │
   LED strip seg 1 ◄── MOSFET ┤ PA6   TIM3_CH1  1 kHz PWM    │
   LED strip seg 2 ◄── MOSFET ┤ PA7   TIM3_CH2  1 kHz PWM    │
   LED strip seg 3 ◄── MOSFET ┤ PB0   TIM3_CH3  1 kHz PWM    │
   LED strip seg 4 ◄── relay  ┤ PB1   GPIO out               │
   Solenoid strike ◄── relay  ┤ PB10  GPIO out               │
   Reed switch ──────────────►┤ PB11  EXTI11                 │
   RTE button ───────────────►┤ PB12  EXTI12                 │
   Tamper switch ────────────►┤ PB13  EXTI13                 │
   ACS712 ÷2 ───────────────►┤ PA0   ADC1_IN5               │
                              │ PA5   LD2 on board           │
   4 × PDM mics ────────────►┤ PC1 PC2 PC7  DFSDM1          │
                              └──────────────────────────────┘
```

---

## 4. Complete pin table

| # | Nucleo pin | Function | Direction | Connects to |
|---|---|---|---|---|
| 1 | **PA6** | Lighting ch1 PWM | out | MOSFET 1 gate, via 220 Ω |
| 2 | **PA7** | Lighting ch2 PWM | out | MOSFET 2 gate, via 220 Ω |
| 3 | **PB0** | Lighting ch3 PWM | out | MOSFET 3 gate, via 220 Ω |
| 4 | **PB1** | Lighting ch4 on/off | out | Relay module IN1 |
| 5 | **PB10** | Gate strike | out | Relay module IN2 |
| 6 | **PB11** | Door contact | in, pull-up | Reed switch → GND |
| 7 | **PB12** | Request to exit | in, pull-up | Push button → GND |
| 8 | **PB13** | Tamper | in, pull-up | Lid microswitch → GND |
| 9 | **PA0** | Channel-1 current | analog in | ACS712 OUT via 2:1 divider |
| 10 | **PA5** | Status LED | out | On-board LD2 — **no wire** |
| 11 | **PA9** | RS-485 TX | out | MAX3485 **DI** |
| 12 | **PA10** | RS-485 RX | in | MAX3485 **RO** |
| 13 | **PA12** | RS-485 DE | out | MAX3485 **DE and RE tied together** |
| 14 | **PC2** | PDM clock out | out | CLK of all four microphones |
| 15 | **PC1** | Mic 0+1 data | in | Shared DOUT of mics 0 and 1 |
| 16 | **PC7** | Mic 2+3 data | in | Shared DOUT of mics 2 and 3 |
| — | 3V3 | 3.3 V rail | — | MAX3485 VCC, mic VDD |
| — | GND | Ground | — | Common ground node |
| — | PA13/PA14 | SWD | — | **Never reassign** — on-board ST-LINK |

All of these are on the morpho headers **CN7** and **CN10**. Some also appear on
the Arduino headers (PA5=D13, PA6=D12, PA7=D11, PB10=D6, PC7=D9, PA0=A0) — check
against the ST NUCLEO-L476RG pinout card before committing a wire, because the
morpho positions are the authoritative ones.

Pins left free for expansion: PC0, PC3–PC6, PC8–PC12, PD2, PB3–PB5, PB8, PB9.

---

## 5. Lighting — MOSFET channels 1 to 3

Low-side switching. The strip's positive stays connected; the MOSFET makes and
breaks its return path.

```
              +12 V ────────────────────► LED strip segment (+)
                                                    │
                                          segment (−)
                                                    │
                                                    ▼  drain
   PA6 ──[220 Ω]──┬──── gate  ┌───────────────┐
                  │           │  IRLB8721 /   │
               [10 kΩ]        │  IRLZ44N      │
                  │           └───────┬───────┘
                 GND                  ▼  source
                                     GND   (common ground)
```

- **220 Ω** in series with the gate limits the inrush into gate capacitance at
  1 kHz switching.
- **10 kΩ** gate-to-ground pull-down holds the MOSFET off while the STM32 is in
  reset. Without it the strip glows at boot before firmware runs.
- A 0.5 m 5050 strip draws roughly 0.6 A, so no heatsink is needed. Do not scale
  up to a full 5 m reel on a bare TO-220 without one.

Repeat identically for PA7 → segment 2 and PB0 → segment 3.

## 6. Lighting channel 4 and the gate strike — relay channels

```
   Relay module
   ┌─────────────────────────────────┐
   │ VCC ◄── 5 V from LM2596         │
   │ GND ◄── common ground           │
   │ IN1 ◄── PB1   (lighting ch4)    │
   │ IN2 ◄── PB10  (gate strike)     │
   │                                 │
   │ ch1: COM ◄── +12 V              │
   │      NO  ──► LED segment 4 (+)  │
   │                                 │
   │ ch2: COM ◄── +12 V              │
   │      NO  ──► solenoid (+)       │
   └─────────────────────────────────┘

   LED segment 4 (−) ──► GND
   Solenoid (−) ───────► GND
```

**Flyback diode across the solenoid — not optional.**

```
                        1N4007
              ┌─────────►|─────────┐
              │  cathode to +12 V  │
   +12 V ─────┴────────────────────┴───── solenoid coil ───── GND
```

A de-energising 12 V coil produces a reverse spike of hundreds of volts. Without
the diode it will destroy the relay contacts and can reach the Nucleo through the
ground. Cathode to the **positive** side.

If the relay module has a **JD-VCC jumper**, leave it fitted so the coils run from
the same 5 V rail. Removing it without wiring a separate coil supply means the
relays never energise.

Most relay modules are **active-low**. The firmware drives these pins active-high
(`GPIO_PIN_SET` = on). If your module inverts, ch4 and the gate will be on when
the firmware says off — which for a fail-safe strike means an unlocked gate at
boot. Verify with a multimeter before connecting the solenoid, and if it inverts,
use the relay's NC contact instead of NO.

## 7. Inputs — reed switch, button, tamper

All three are dry contacts to ground with the STM32's internal pull-up. No
external resistors.

```
   PB11 ──────┬───── reed switch ─────── GND      door contact
   PB12 ──────┬───── push button ─────── GND      request to exit
   PB13 ──────┬───── microswitch ─────── GND      enclosure lid
              │
        internal pull-up (in firmware)
```

Closed contact = pin low. The door contact is wired so that **closed = door
shut**; a forced door opens the contact and `GATE_FORCED_TIMEOUT_MS` starts.

Keep these leads short or twisted with their ground return. They are edge-triggered
interrupts and a metre of loose wire beside a switching solenoid will produce
phantom triggers.

## 8. Current sense — ACS712 with the mandatory divider

The ACS712 goes **in series with segment 1's +12 V feed**, not in the ground.

```
   +12 V ──► ACS712 IP+          ACS712 IP− ──► LED segment 1 (+)

   ACS712 VCC ◄── 5 V            ACS712 GND ──► common ground

   ACS712 OUT ──┬──[10 kΩ]──┬──[10 kΩ]──┬── GND
                            │           │
                     (tap) ─┴──► PA0    │
                                        GND
```

- The divider is **mandatory**: the ACS712 swings 0–5 V and the STM32L4 ADC input
  is 3.3 V and not 5 V tolerant on an analog pin.
- Use two matched resistors. 10 k/10 k is fine; the ADC's input impedance is
  handled by the 92.5-cycle sampling time already configured.
- Zero-current output after the divider is **1.25 V**, sensitivity **92.5 mV/A**.
  Put those in `netra_config.h` per §1.2 above.
- Channel 1 is dimmed by 1 kHz PWM while the ADC samples at 8 kHz, so the
  instantaneous reading is coarse. The RMS-over-many-cycles figure the LMS uses is
  usable; treat a single sample as noise.

Channels 2–4 have no sensor in this build. Their CT inputs (PA1–PA3) and the mains
sense (PA4) read floating — tie them to GND if the fault logic complains, or accept
that only channel 1 reports real power.

## 9. RS-485 fieldbus

```
   PC ──USB──► USB-RS485 dongle ──A─────────────A── MAX3485 module ──DI──► PA9
                                 ──B─────────────B──                ──RO──► PA10
                                 ──GND ─────────GND─                ──DE──┐
                                                                    ──RE──┤
                                    VCC ◄── 3V3 from Nucleo               │
                                    GND ──► common ground            PA12 ┘
```

- **DE and RE are tied together** and both go to PA12. High = transmit. The
  firmware raises DE, waits for transmission-complete (not TXE — dropping DE on
  TXE truncates the last byte and every reply fails CRC), then lowers it.
- **A to A, B to B.** Swapping them gives a silent bus, not an error.
- Bring the **ground reference** across as well. RS-485 is differential but not
  ground-independent.
- **Use a 3.3 V transceiver** — MAX3485, as the production build does. A 5 V
  MAX485 module drives RO at 5 V into PA10; that pin is 5 V tolerant, but the
  3.3 V part removes the question. If you only have a MAX485, power it at 5 V and
  add 1 kΩ in series with RO.
- On a bench link under a metre, no 120 Ω termination is needed. Most dongles have
  it fitted already; two terminators plus a short cable just loads the driver.

## 10. Microphone array — four mics on two data lines

Two microphones share each data line and are distinguished by clock edge. That is
what the **L/R select pin** is for: tie one low and one high per pair.

```
   PC2 (DFSDM1_CKOUT, 2.048 MHz)
     │
     ├──────────┬──────────┬──────────┐
     │          │          │          │
   ┌─▼──┐    ┌─▼──┐    ┌─▼──┐    ┌─▼──┐
   │MIC0│    │MIC1│    │MIC2│    │MIC3│      MP34DT05 / MP34DT01
   │CLK │    │CLK │    │CLK │    │CLK │
   │    │    │    │    │    │    │    │
   │L/R │    │L/R │    │L/R │    │L/R │
   │ ▼  │    │ ▼  │    │ ▼  │    │ ▼  │
   │GND │    │3V3 │    │GND │    │3V3 │      ◄── the pairing trick
   │    │    │    │    │    │    │    │
   │DOUT│    │DOUT│    │DOUT│    │DOUT│
   └─┬──┘    └─┬──┘    └─┬──┘    └─┬──┘
     └────┬────┘         └────┬────┘
          │                   │
         PC1                 PC7
      (DATIN1)            (DATIN3)

   All four: VDD ◄── 3V3      GND ──► common ground
```

- **VDD is 3.3 V**, from the Nucleo. MP34DT05 runs 1.6–3.6 V; do not put 5 V on it.
- Mic 0 and 2 have **L/R to GND** (rising edge); mic 1 and 3 have **L/R to 3V3**
  (falling edge). Get this wrong and two mics land in the same buffer slot, which
  looks like a working array with nonsense bearing.
- **Geometry matters.** Place them as a 60 mm square, flat, all facing the same
  way. GCC-PHAT derives bearing from inter-mic delay, so the spacing and the
  layout are part of the calibration — an untidy array gives confident, wrong
  directions.
- Keep the CLK line short and away from the solenoid wiring. 2 MHz on a long
  breadboard jumper radiates and couples.
- The acoustic classifier returns *ambient* at zero confidence until
  `tools/train_acoustic.py` has produced weights. Bearing works before that;
  classification does not.

## 11. Cameras

No signal wiring at all — both ESP32-CAMs reach the PC over WiFi.

```
   ESP32-CAM #1:   5V ◄── 5 V rail       GND ──► common ground
   ESP32-CAM #2:   5V ◄── 5 V rail       GND ──► common ground
   USB webcam:     USB ──► PC
```

- Power from the **5V pin**, not 3V3. The OV2640 draws current in bursts during
  capture and the on-board regulator needs the headroom; a 3V3 feed browns out
  mid-frame and looks like a camera fault.
- Flashing is done off-circuit with the **ESP32-CAM-MB** shield over USB. Its
  button handles GPIO0-to-GND, so no jumper is needed.
- Note each module's IP address after it joins WiFi and put the MJPEG URLs in
  `edge/config/edge.yaml`. `cv2.VideoCapture` opens an `http://` MJPEG stream
  directly.

---

## 12. Bring-up order, with what to check at each step

Do not wire it all and then power it on. Each step below has a check that fails
cheaply.

| Step | Do | Verify before continuing |
|---|---|---|
| 1 | Set the LM2596 to 5.00 V with nothing connected | Multimeter reads 5.0 ± 0.1 V |
| 2 | Tie all grounds to one node | Continuity between adapter GND, Nucleo GND, relay GND |
| 3 | Flash the firmware over USB | LD2 on PA5 blinks |
| 4 | Wire MAX3485 only, no loads | `netra_edge/fieldbus.py` reads a register; uptime increments |
| 5 | Add MOSFET channel 1 + segment 1 | Strip dims smoothly at 1 kHz, no buzz |
| 6 | Add MOSFETs 2, 3 and relay ch4 | Each channel independent |
| 7 | Add the relay for the gate, **diode first** | Strike clicks on command; measure before fitting the coil |
| 8 | Add reed switch, RTE button, tamper | Each raises its event within a second |
| 9 | Add ACS712 with its divider, fix the two constants | Channel 1 power tracks the commanded level |
| 10 | Wire the four mics, check L/R pairing | Four distinct channels; bearing swings when you clap off-axis |
| 11 | Flash and place the ESP32-CAMs | Detections appear in the console |
| 12 | Survey real dimensions, set the capacity topology | `/crowd/graph` stops reporting `surveyed: false` |

Step 12 is not optional if you intend to use the gate-release forecast: until the
survey flags are set, the console labels every recommendation *from unsurveyed
dimensions*, which is correct and means the figures are illustrative.

---

## 13. Related

| Document | For |
|---|---|
| `19_Parts_List.md` | What to order |
| `10_Firmware_Guide.md` §3–4 | Full pin map, clock tree, DFSDM configuration |
| `17_Minimal_Build.md` §6 | The two firmware constants this build changes |
| `14_Local_Test_Environment.md` | Bringing the software stack up first, with no hardware |
| `18_Crowd_Capacity_Model.md` §8 | Surveying the site into the capacity graph |

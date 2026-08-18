# NETRA-Nano — the sub-₹10,000 build

Version 1.0 · costed BOM in `04a_BOM_Minimal.csv`

---

## 1. Read this first

**₹10,000 cannot buy the NETRA-3 system in `04_BOM.csv`.** That build is
₹14,09,911. The turnstile alone is ₹1,45,000, the command-tier server
₹2,15,000, the Jetson edge node ₹68,000. There is no sourcing strategy, no
vendor negotiation and no substitution that closes a 140× gap on physical
hardware. Anyone who tells you otherwise is quoting for something else.

So this document is not a cheaper NETRA-3. It is a different and legitimate
thing: **a build that runs the entire NETRA software stack, end to end, on
real hardware, for ₹9,005.**

The distinction that makes this work is between the *system vision* and the
*deployment scale*. The vision is a networked edge-AI platform where camera
analytics, acoustic sensing, access control and lighting management feed one
correlated incident picture, with a field controller on a fieldbus and a
24/7 agent tier watching the whole thing. Every one of those subsystems is
present, wired, and doing real work in this build. What you lose is not
capability — it is **scale, environment and assurance**:

| | NETRA-3 | NETRA-Nano |
|---|---|---|
| Subsystems present | 11 of 11 | **11 of 11** |
| Runs the repo's code | Yes | **Yes, unmodified except config** |
| Crowd scale validated | Yes | No — you cannot calibrate a stampede threshold with four people |
| Rated for outdoor / 24×7 | IP66, UPS, earthed | No — bench only, 12 V, no protection |
| Meets the latency budget | Yes, on Jetson INT8 | Marginal — see §7 |

Read §7 honestly before quoting this to anyone. It is the section that says
what this build cannot do.

---

## 2. What ₹9,005 buys

| Block | ₹ | What it is |
|---|---:|---|
| Field controller | 2,200 | NUCLEO-L476RG — the *same* STM32L476RGT3 the firmware targets |
| Acoustic array | 1,800 | 4× PDM MEMS mics — full GCC-PHAT bearing on both axes |
| Cameras | 1,930 | 2× ESP32-CAM (flow, density) + 1× USB webcam (gate/FRS) |
| Fieldbus | 340 | MAX485 + USB-RS485 — real Modbus RTU on real RS-485 |
| Lighting + power metering | 780 | 4-ch relay, 12 V LED strip, ACS712 current sensor |
| Access control | 475 | 12 V solenoid strike, reed contact, RTE button |
| Power, assembly, enclosure | 1,180 | 12 V SMPS, buck, breadboard, passives, box |
| Compute | 0 | Your existing PC runs command tier *and* edge node |
| Shipping | 300 | |
| **Total** | **9,005** | ₹995 held as spares |

---

## 3. The decisions that made it fit

Five choices do almost all the work. Each is a deliberate engineering
trade, not a corner cut.

**3.1 · Collapse three computers into one.** The server (₹2,15,000), the
Jetson edge node (₹68,000), the operator workstation (₹78,000) and the video
wall (₹68,000) become one PC you already own — ₹4,29,000 removed, 48% of the
whole BOM. This is not a hack: `docs/14_Local_Test_Environment.md` already
documents the compose stack on a single host, `edge/config/edge.local.yaml`
already exists, and `edge/requirements-cpu.txt` now pins CPU wheels. The edge
node was never architecturally required to be separate — it is separate on
site because 48 cameras and a 60 m RS-485 run make it so.

**3.2 · Keep the exact MCU.** The NUCLEO-L476RG carries an STM32L476RGT3 —
the same part number in `04_BOM.csv` line 9. This matters more than any other
single choice: 12 firmware source files, the FreeRTOS port, the DFSDM audio
chain, the Modbus slave and the linker script all stay valid. A cheaper board
with a different MCU would have meant rewriting the firmware, at which point
the "no compromise in vision" claim collapses. ₹2,200 to keep the entire
firmware tier real is the best-value line in the BOM.

**3.3 · Drop lighting from 230 V to 12 V.** The production build has four
mains luminaires, a mains sense transformer, an MCB distribution board and an
earth pit — ₹62,240 and a genuine electrocution risk on a desk. At 12 V the
relay module switches LED strip segments through the *same* four channels,
driven by the *same* TIM3 PWM dimming in `netra_lms.c`. The control logic
under test is byte-for-byte identical. What is lost is mains metering
realism, addressed in 3.4.

**3.4 · Hall sensor instead of current transformers.** `netra_lms.c` reads a
CT through the ADC to detect "commanded on, drawing nothing" — the failed-lamp
path that raises `health_degraded` and that `LmsAgent` re-asserts against. A
CT is an AC-only device and cannot see DC, so at 12 V it would read zero
always and the fault path would be permanently, falsely asserted. An
ACS712 hall sensor (₹150) reads DC current on one channel and preserves the
fault-detection path. **This requires a firmware change** — see §6.

**3.5 · Split the camera tier by what each camera is actually for.** CAM-01
and CAM-02 do crowd flow and density: they need a usable field of view and
frames, not fidelity, so ESP32-CAMs at ₹450 are adequate. CAM-03 does face
recognition against a backlit doorway, where the production BOM specifies
120 dB WDR for good reason — an ESP32-CAM's rolling shutter and 2 MP sensor
cannot carry ArcFace embeddings. Spending ₹850 of the camera budget on one
USB webcam and ₹900 on the other two is where the money does the most good.

---

## 4. The flow

### 4.1 · Topology

```
                    ┌──────────────────────────────────────────────┐
                    │  ONE PC — command tier AND edge tier         │
                    │                                              │
                    │  ┌────────────────────────────────────────┐  │
                    │  │ COMMAND TIER (docker compose)          │  │
                    │  │  FastAPI :8000   Next.js console :3000 │  │
                    │  │  Postgres+Timescale   Mosquitto :8883  │  │
                    │  │  MinIO   Qdrant   Prometheus  Grafana  │  │
                    │  │  agentbase — 5 agents on their own loop│  │
                    │  └───────────────▲────────────────────────┘  │
                    │                  │ MQTT/TLS + REST           │
                    │  ┌───────────────┴────────────────────────┐  │
                    │  │ EDGE TIER (python -m netra_edge.main)  │  │
                    │  │  3× CameraPipeline    Publisher        │  │
                    │  │  FieldController (Modbus RTU master)   │  │
                    │  └──┬────────┬────────┬──────────┬────────┘  │
                    └─────┼────────┼────────┼──────────┼───────────┘
                    HTTP  │  HTTP  │   USB  │   USB-RS485 (Modbus)
                     MJPEG│  MJPEG │  UVC   │        │
                   ┌──────┴─┐ ┌────┴───┐ ┌──┴─────┐  │
                   │ CAM-01 │ │ CAM-02 │ │ CAM-03 │  │
                   │ESP32   │ │ESP32   │ │webcam  │  │
                   │flow    │ │density │ │gate+FRS│  │
                   └────────┘ └────────┘ └────────┘  │
                                                     │ RS-485 A/B
                        ┌────────────────────────────┴──────────┐
                        │  MCU-01 · NUCLEO-L476RG · FreeRTOS    │
                        │                                       │
                        │  4× PDM MEMS mic ──DFSDM──▶ acoustic  │
                        │  4× relay ──TIM3 PWM──▶ 12V LED strip │
                        │  ACS712 ──ADC──▶ channel-1 watts      │
                        │  solenoid strike ◀── gate state m/c   │
                        │  reed contact / RTE / tamper ──▶ EXTI │
                        └───────────────────────────────────────┘
```

The single most important line in that diagram is the RS-485 one. Until this
review it did not exist in code — see `15_Defects_and_Fixes.md` D-19.

### 4.2 · Vision path — camera to operator

```
ESP32-CAM  ──MJPEG/HTTP──▶  cv2.VideoCapture
                                  │
                            pipeline.py  _loop()          ~10 fps CPU
                                  │
                            detect.py  YOLOv8n + ByteTrack
                                  │  Detection(track_id, cls, bbox, conf)
                            geometry.py  homography → ground-plane metres
                                  │
                            analytics.py  CameraAnalytics.update()
                                  │
        ┌─────────────────────────┼──────────────────────────┐
        │ metrics ~1 Hz           │ events (rules)           │
        │ head_count, density,    │ line_crossing            │
        │ flow_in/out, speed,     │ zone_intrusion           │
        │ bearing                 │ loitering                │
        │                         │ fallen_person            │
        │                         │ abandoned_object         │
        │                         │ crowd_density            │
        │                         │ stampede_precursor       │
        │                         │ counter_flow      ← new  │
        │                         │ flow_anomaly      ← new  │
        └─────────────┬───────────┴──────────────────────────┘
                      │
              publisher.py  store-and-forward, QoS 1 on events
                      │  netra/<site>/edge/EDGE-01/{event,metrics,health}
                      ▼
              Mosquitto (TLS 8883)
                      │
              backend services/mqtt.py  _dispatch → _on_edge_event
                      │
              services/incidents.py  ingest_event()
                      │  coalesce per (zone, kind) inside a per-kind window
                      │  escalate severity if a worse event joins
                      ▼
              Postgres (events + incidents)  ─┬─▶  hub.broadcast()
                                              │         │ WebSocket
                                              │         ▼
                                              │    ICCC console
                                              │    IncidentQueue + SOP card
                                              ▼
                                        agentbase IncidentAgent
                                        (storm detection, shift handover)
```

**Why events are coalesced.** One person loitering produces an event per
frame. The console must show one incident, not six hundred. The window is
tuned per kind in `incidents.py:25` — 45 s for a stampede precursor, which
evolves fast and must not merge across a gap; 5 minutes for loitering, which
is inherently slow.

### 4.3 · Acoustic path — the tightest budget in the system

```
4× PDM MEMS mic
      │ PDM bitstream
   DFSDM sinc³ filter, decimation 128
      │ 16 kHz Q15 PCM, DMA double buffer, half-complete IRQ every 32 ms
   netra_audio.c  process_frame()
      │  DC block (R=0.995) → pre-emphasis → Hann → 512-pt RFFT
      │  → power spectrum → 32-band log-mel (50 Hz…8 kHz)
      │  → int8 quantise (scale 0.05, zp −64)
   netra_cnn.c  netra_cnn_infer()          ~2.1 ms with CMSIS-NN
      │  1D-CNN → softmax → {ambient, scream, glass, impact}
      │
      │  confidence ≥ 0.70  AND  same class 3 frames running (~100 ms)
      │  AND outside the 5 s per-class holdoff
      ▼
   estimate_bearing()  GCC-PHAT on mic pairs 0→1 and 0→2
      │  PHAT weighting divides out magnitude and keeps phase, which is
      │  what makes it survive a reverberant indoor space
      │  parabolic peak interpolation → sub-sample delay → bearing°
      ▼
   registers 0x0130…0x0134   (class, conf, SPL, bearing, sequence)
      │
      │  ◀── FieldController polls 0x0134 at 1 Hz; reads the block only
      │      when the sequence advances (ICD §5 polling contract)
      ▼
   fieldbus.py → netra/<site>/mcu/MCU-01/acoustic
      ▼
   backend _on_acoustic → AcousticEvent row
      │  scream / glass_break / impact escalate; ambient does not
      │  severity = high if confidence ≥ 0.80 else medium
      ▼
   ingest_event → incident → console, with bearing on the SOP card
```

Budget check against the SRS's 400 ms acoustic-to-alarm target: 32 ms frame
+ ~100 ms confirmation + up to 1000 ms poll latency + broker + backend. **The
1 Hz poll dominates and blows the budget.** On NETRA-3 this is the same
arithmetic — the ICD's 1 Hz contract and the 400 ms target are in tension,
and it is worth resolving before acceptance. Options: raise the poll rate for
the sequence register only, or have the MCU assert a GPIO line the edge node
watches. Recorded here rather than silently designed around.

### 4.4 · Lighting — the downlink direction

```
  operator sets a level          scheduler tick (60 s)      incident escalation
  in the console                 lms.evaluate_schedules()   zone → emergency
        │                                 │                        │
        └────────────────┬────────────────┴────────────────────────┘
                         ▼
              lms.apply_level(fixture, level, mode)
                         │  precedence: emergency > manual > schedule
                         │  non-dimmable channel: anything > 0 becomes 100
                         ▼
              mqtt.publish_command(controller, "relay", {channel, level})
                         │  netra/<site>/cmd/MCU-01/relay   QoS 1
                         ▼
              fieldbus.py  _command_loop → _apply_command
                         │  write_single(REG_RELAY_BASE + ch − 1, level)
                         ▼
              netra_modbus.c  write_holding → netra_lms_set()
                         │  TIM3 PWM duty ← level
                         ▼
              relay + LED strip segment
                         │
                         │  ACS712 → ADC → netra_lms.c power calc
                         ▼
              registers 0x0110…0x0115 (watts ×4, volts, fault bitmap)
                         │
                         │  ◀── polled at 1 Hz
                         ▼
              netra/<site>/mcu/MCU-01/telemetry
                         ▼
              backend _on_mcu_telemetry
                         │  commanded > 0 AND watts < 1.0  →  lamp failed
                         ▼
              health_degraded incident
                         ▼
              agentbase LmsAgent
                         │  re-assert the level ONCE before calling it
                         │  hardware — a dropped MQTT command and a dead
                         │  lamp look identical from the command tier
                         ▼
              still faulted → maintenance ticket stands
```

### 4.5 · Gate and face recognition

```
  person approaches CAM-03
        │
  pipeline.py  _run_frs()  — only on the camera whose role is "frs",
        │                    and at most once per track per 5 s
  frs.py  FaceWorker.extract()  → 512-d ArcFace embedding + quality
        │
        │  POST /api/v1/frs/identify   (bearer token, cached)
        ▼
  backend frs.identify()
        │  Qdrant 1:N cosine search → distance = 1 − similarity
        │  matched if distance ≤ FRS_MATCH_THRESHOLD
        │  deactivated subject → treated as no match, record kept
        │  EVERY probe recorded, hit or miss — an unlogged biometric
        │  query is an unauditable one (DPDP, doc 11)
        ▼
  match → gates router → mqtt.publish_command(ctrl, "gate", {unlock, ms})
        ▼
  fieldbus.py  stage REG_GATE_UNLOCK_MS, then write REG_GATE_CMD = 1
        │      (dwell before command — a dwell write alone must never open
        │       the gate; the firmware stages it deliberately)
        ▼
  netra_gate.c  strike energised, unlock timer armed
        │
        ├── reed contact opens  → EXTI → netra_gate_on_contact_irq()
        ├── RTE pressed         → EXTI → netra_gate_on_rte_irq()
        └── contact opens with no unlock command  →  state = forced
                        │
                        ▼
              register 0x0120 changes → fieldbus publishes edge-triggered
                        │  (level-reporting here would write one GateEvent
                        │   row per second, forever)
                        ▼
              backend _on_gate → decision "forced" → gate_forced incident
                        │  severity high, SOP-SEC-04
                        ▼
              console + lighting escalation for the zone
```

### 4.6 · Failure behaviour

The thing worth testing at 3 a.m., not the happy path.

| What breaks | What happens |
|---|---|
| Broker down | `publisher.py` buffers — 5000 events, 2000 metrics. Events drain first; metrics are the expendable stream. A density gap is recoverable, a missed alarm is not |
| Edge node stops polling | After 30 s the MCU trips its link timeout: lighting **holds** its last level (going dark is worse than a stale schedule), the gate reverts to its build-time fail mode |
| MCU main loop stalls | IWDG resets it. Relay states are re-applied from the retained config block on boot, so a watchdog reset does not darken the site |
| Camera drops | 30 consecutive read failures tears down and reopens the capture with exponential backoff to 30 s |
| Device goes quiet | Backend watchdog flips it offline after 60 s (four missed reports) and raises one `device_offline` incident |
| Whole zone drops | `HealthAgent` recognises ≥2 devices in one zone and says "suspect the switch or UPS", not three identical device tickets |
| Camera uncalibrated | Density reports exactly 0 with a positive head count. `CalibrationAgent` flags that specifically — every crowd rule for the zone is inert, and silence would look like an empty floor |

---

## 5. Wiring

MCU port/pin from `firmware/Inc/netra_config.h`. All of these are on the
NUCLEO-64 morpho headers (CN7/CN10).

| Function | MCU pin | Connects to |
|---|---|---|
| Lighting ch1 (TIM3_CH1) | PA6 | **MOSFET** gate via 220 Ω — 1 kHz PWM |
| Lighting ch2 (TIM3_CH2) | PA7 | **MOSFET** gate via 220 Ω — 1 kHz PWM |
| Lighting ch3 (TIM3_CH3) | PB0 | **MOSFET** gate via 220 Ω — 1 kHz PWM |
| Lighting ch4 (GPIO) | PB1 | Relay module IN1 — plain on/off |
| Gate strike | PB10 | Relay module IN2 → solenoid (**flyback diode mandatory**) |
| Gate contact | PB11 | Reed switch → GND, internal pull-up |
| Request to exit | PB12 | Push button → GND, internal pull-up |
| Tamper | PB13 | Microswitch in the enclosure lid |
| Status LED | PA5 | On-board LD2 — no wiring needed |
| RS-485 DE/RE | PA12 | MAX485 DE **and** RE tied together |
| RS-485 TX/RX | USART1 (PA9/PA10) | MAX485 DI / RO |
| Mic PDM clock + data | DFSDM | Per `10_Firmware_Guide.md` §4 — check before wiring |
| Channel-1 current | ADC1 | ACS712 analog out (**see §6 — needs a divider**) |

Channels 1–3 are 1 kHz PWM (`RELAY_PWM_HZ`), which a mechanical relay cannot
switch — it buzzes and wears out. Those three need logic-level N-MOSFETs; only
channel 4 and the gate strike belong on relay contacts. Full diagrams in
`20_Build_A_Wiring.md`.

Three things that will cost you a board if skipped:

1. **Flyback diode across the solenoid.** A 12 V coil de-energising produces
   a large reverse spike. 1N4007 across the coil, cathode to +12 V.
2. **ACS712 outputs 0–5 V; the STM32L4 ADC is 3.3 V and not 5 V tolerant.**
   A 2:1 divider is mandatory, and it changes the scaling constant — §6.
3. **Common ground** between the 12 V supply, the relay board and the Nucleo,
   or the relay opto-isolators never switch.

---

## 6. Firmware changes this build requires

The firmware is otherwise unmodified. Two edits, both in
`firmware/Inc/netra_config.h`:

**6.1 · Metering mode and scale.** Three constants, all in `netra_config.h`:

```c
#define METER_MODE          METER_MODE_DC   /* was METER_MODE_AC */
#define CT_AMPS_PER_VOLT    10.81f          /* ACS712-05B after the ÷2 divider */
#define METER_DC_ZERO_MV    1250.0f         /* ratiometric VCC/2, halved */
```

`METER_MODE` is the one that matters. The AC path computes true RMS with the
measured mean removed, which is right for a CT on a mains circuit and wrong on a
12 V rail: here the load current **is** the mean, and the only alternating content
is PWM ripple, so the AC path reports ripple amplitude — a figure that moves when
you dim and says nothing about the load. DC mode takes the mean displacement from
the sensor's zero point, which also averages the PWM duty cycle.

The scale: the ACS712-05B is 185 mV/A, halved by the divider to 92.5 mV/A, so
1 / 0.0925 = **10.81 A per volt**. The zero point is **1.25 V** because the part
is ratiometric — VCC/2 = 2.50 V at a 5 V supply, halved by the divider. An
earlier revision of this section said 1.65 V, which is 3.3/2: right for a 3.3 V
part, but the ACS712 is specified 4.5–5.5 V and must not be run at 3.3 V. Using
1.65 V biases every reading by about 4 A.

The *logic* — commanded level versus measured draw, and the fault bit it sets —
does not change, which is the point.

**6.2 · Mains voltage register.** Register 0x0114 reports deci-volts and the
production build derives it from a 230 V:9 V sense transformer that this build
does not have. `METER_MODE_DC` already returns `METER_DC_RAIL_V` (12.0 V → 120)
so the telemetry is honest rather than absent. Wire a divider from the 12 V rail
to a spare ADC channel if you want it measured rather than asserted.

Not required, but worth doing while you are in there: the acoustic classifier
ships with placeholder weights and returns ambient at zero confidence until
`tools/train_acoustic.py` has run on site recordings — see §7.

---

## 7. What this build genuinely cannot do

The section to read before promising anything.

**7.1 · Crowd analytics are unvalidated at scale.** The rules run, the
homography calibrates, the density arithmetic is correct. But
`stampede.density_threshold` is 3.0 persons/m² with `min_head_count: 15`, and
you cannot put fifteen people in a crush on a desk. The thresholds in
`edge.yaml` are engineering estimates until someone validates them against
real crowd footage with ground truth. **This build demonstrates the mechanism;
it does not tune it.** `edge.local.yaml` lowers the minimums so the rules arm
with three or four walkers — useful for showing the path works, worthless as
evidence the thresholds are right.

**7.2 · The latency budget is at risk.** The SRS targets ≤250 ms camera to
edge decision. On a Jetson with an INT8 TensorRT engine that is comfortable.
On desktop CPU with YOLOv8n, expect 40–80 ms per frame per camera, and three
cameras share one `Detector`. With `stride: 2` it is achievable on a fast
machine and will not be on a laptop. Measure it; do not assume it. The
acoustic path has a separate and larger problem — §4.3.

**7.3 · No acoustic model.** `netra_cnn.c` ships placeholder weights and
`NETRA_CNN_WEIGHTS_TRAINED` is 0, so classification returns ambient at zero
confidence by design. The full chain — DFSDM, FFT, mel, GCC-PHAT, bearing —
runs, so bring-up and bearing tests work. Getting real detections needs site
recordings and `tools/train_acoustic.py`, and the model learns the room as
much as the event: a classifier trained on a public scream dataset and
dropped into an unfamiliar reverberant space is a nuisance-alarm generator.

**7.4 · Nothing is environmentally rated.** No IP66, no surge arrestors, no
earthing, no UPS, no PoE. This is a desk. It must not be left running
unattended, mounted outdoors, or connected to mains lighting.

**7.5 · Assurance is not scale-invariant.** Camera fidelity at night, WDR
against a backlit doorway, IR range, RS-485 integrity over a 60 m run,
thermal behaviour in a sealed enclosure at 45 °C — none of these are
observable at 60 cm on a bench with good lighting.

**7.6 · The fieldbus is untested on hardware.** `fieldbus.py` was written
during this review and its framing is unit-tested against recorded frames,
but no STM32 has been on the other end. Inter-frame timing at 115200 baud and
RS-485 driver-enable turnaround can only be confirmed on the bench. Expect to
debug this first; §8 sequences it accordingly.

---

## 8. Bring-up order

Each phase is independently verifiable. Do not proceed on a phase that is not
green — every one of these depends on the last.

| Phase | Do | Green when |
|---|---|---|
| 0 | `docker compose up -d`, per `14_Local_Test_Environment.md` | Console at :3000, API docs at :8000, you can log in |
| 1 | Run `netra_edge.simulator` | Incidents appear and coalesce in the console. Proves the whole command tier without any hardware |
| 2 | One USB webcam as CAM-03, `fieldbus.enabled: false` | Real head counts on a real zone; `zone_intrusion` fires when you walk into a drawn polygon |
| 3 | Add both ESP32-CAMs | Three zones live. Calibrate each with `edge/tools/calibrate.py` before believing any density number |
| 4 | Flash the Nucleo, wire RS-485 only | `fieldbus` logs a firmware version from register 0x0100. **This is the step that proves D-19's fix** |
| 5 | Add relays + LED strip | Console light panel switches real LEDs; the scheduler drives them at dusk |
| 6 | Add ACS712 (after §6.1) | Unplug a strip segment → `health_degraded` → `LmsAgent` re-asserts once, then leaves the ticket standing |
| 7 | Add solenoid, reed, RTE, tamper | Forcing the contact with no unlock command raises `gate_forced` at high severity |
| 8 | Add the mic array | Bearing tracks a clap around the array. Classification stays silent until §7.3 is addressed |
| 9 | Enable FRS, enrol a face | Match at the gate unlocks the strike, and the probe is logged whether it matched or not |

---

## 9. Config deltas from `edge.local.yaml`

```yaml
detector:
  weights: yolov8n.pt        # not yolov8s — CPU inference

node:
  target_fps: 8              # be honest about what CPU sustains
  rtsp_transport: tcp

fieldbus:
  enabled: true              # false until phase 4
  port: COM5                 # or /dev/ttyUSB0

cameras:
  - id: CAM-01
    source: http://192.168.1.50:81/stream     # ESP32-CAM MJPEG
  - id: CAM-02
    source: http://192.168.1.51:81/stream
  - id: CAM-03
    source: 0                                 # USB webcam index

frs:
  enabled: true              # phase 9, and only on CAM-03
```

`cv2.VideoCapture` takes an integer device index, a file path, an `rtsp://`
URL and an `http://` MJPEG URL equally, which is why the ESP32-CAMs need no
code change. Note that `rtsp_transport` is only applied to `rtsp://` sources,
so it is harmless here.

---

## 10. Where the money went instead

| Removed | ₹ | Replaced by |
|---|---:|---|
| Command server + Jetson + workstation + video wall | 4,29,000 | One PC you own |
| Turnstile flap barrier | 1,45,000 | ₹400 solenoid strike — same state machine |
| Services (survey, install, training, AMC) | 4,21,000 | Self-performed |
| UPS, earthing, distribution | 94,000 | 12 V wall adapter |
| PoE switch, cabling, rack | 49,000 | WiFi and USB |
| Mains luminaires + sense transformer | 20,240 | 12 V LED strip |
| Production cameras | 34,500 | 2× ESP32-CAM + 1 webcam |
| Custom 4-layer controller PCB | 9,200 | NUCLEO-L476RG |
| MEMS array pod | 7,800 | 4 discrete PDM breakouts |
| Everything else | ~2,00,000 | Not applicable at this scale |
| **Total removed** | **14,00,906** | |

The ratio worth remembering: **74% of NETRA-3's cost is hardware that scales
with the site, and 26% is services.** Almost none of it is the software. That
is why the software vision survives a 99.4% cost reduction intact and the
deployment does not.

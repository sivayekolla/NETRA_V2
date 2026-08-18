# NETRA-3

**Networked Edge Threat Recognition & Analytics — 3-Camera Reference Build**

An edge-AI crowd-safety and public-space monitoring platform. This is the
intermediate-scale build: 3 cameras, 1 edge node, 1 STM32 field controller,
and a full ICCC command tier. It is a functionally complete slice of the
NETRA-48 design — every subsystem is present and working, just sized down.

---

## What's in the box

| Subsystem | Tech | Directory |
|---|---|---|
| Edge CV pipeline | Python, OpenCV, YOLOv8, ByteTrack | `edge/` |
| Face Recognition (FRS) | InsightFace / ArcFace embeddings + Qdrant | `edge/frs/` |
| Backend API | FastAPI, SQLAlchemy, asyncpg | `backend/` |
| Capacity forecasting | Pedestrian dynamics — Weidmann, Fruin, Daganzo | `backend/app/services/crowdgraph.py` |
| Database | PostgreSQL 16 + TimescaleDB | `db/` |
| Event bus | Mosquitto (MQTT over TLS) | `infra/mosquitto/` |
| Clip store | MinIO (S3-compatible) | docker-compose |
| ICCC console | Next.js 14, React, Tailwind, MapLibre | `frontend/` |
| Light Mgmt (LMS) | MQTT → STM32 relay driver | `firmware/` + `backend/app/services/lms.py` |
| Field controller | STM32L476RGT3, FreeRTOS, HAL | `firmware/` |
| Agent base (24/7) | LangGraph + omnirout, self-healing ops | `agentbase/` |
| Observability | Prometheus, Grafana, Phoenix | `infra/` |
| Documentation | SRS, HLD, LLD, BOM, ICD, ATP, runbooks | `docs/` |

---

## Reference deployment (NETRA-3)

```
                    ┌──────────────────────────────┐
                    │   ICCC COMMAND TIER          │
                    │  Next.js console │ Grafana   │
                    │  FastAPI │ Postgres/Timescale│
                    │  MinIO │ Mosquitto │ Qdrant  │
                    └──────────────┬───────────────┘
                                   │ MQTT/TLS + REST
                    ┌──────────────┴───────────────┐
                    │   EDGE TIER (1 node)         │
                    │  ingest → detect → track →   │
                    │  analytics → FRS → publish   │
                    └──┬────────┬────────┬─────────┘
                       │        │        │
                  ┌────┴──┐ ┌───┴───┐ ┌──┴────────┐
                  │CAM-01 │ │CAM-02 │ │CAM-03     │
                  │flow   │ │density│ │gate + FRS │
                  └───────┘ └───────┘ └───────────┘
                                   │
                    ┌──────────────┴───────────────┐
                    │  STM32L476RGT3 FIELD NODE    │
                    │  MEMS mic array (acoustic)   │
                    │  4ch lighting relays (LMS)   │
                    │  Turnstile + FRS gate IO     │
                    └──────────────────────────────┘
```

## Detected events

Crowd density per zone, directional flow and counter-flow, stampede precursor
(density rise + flow stall), loitering, line crossing, restricted-zone
intrusion, fallen person, abandoned object, face match / watchlist hit,
acoustic events (scream, glass break) with bearing.

## Latency budget

| Hop | Target |
|---|---|
| Camera → edge decision | ≤ 250 ms |
| Edge → ICCC alarm | ≤ 750 ms |
| Acoustic event → alarm | ≤ 400 ms |
| Gate decision (FRS) | ≤ 1200 ms |

---

## Quick start

```bash
cp .env.example .env          # then edit secrets — every CHANGEME
./infra/scripts/bootstrap.sh  # MQTT TLS material + broker password file
docker compose up -d          # brings up the full command tier
docker compose logs -f backend
```

Two things will bite on a first run:

- **`BOOTSTRAP_ADMIN_EMAIL` must not use a `.local` domain.** The API
  validates it with pydantic's `EmailStr`, which rejects `.local` as a
  reserved TLD, so `admin@netra.local` can never log in.
- **`chown 1883:1883 infra/mosquitto/passwd` after bootstrap.** The broker
  runs as uid 1883 and cannot read the `0600 root:root` file
  `mosquitto_passwd` writes; without this it restarts forever.

On Windows, or for a no-hardware setup, follow
`docs/14_Local_Test_Environment.md` instead — it replaces `bootstrap.sh`
with container-based equivalents and adds `tools/local_test.ps1` to start
everything in one command.

Then:

- ICCC console → http://localhost:3000
- API docs → http://localhost:8000/docs
- Grafana → http://localhost:3001 (admin / see .env)
- MinIO → http://localhost:9001

To run the edge node against real or simulated cameras:

```bash
cd edge
pip install -r requirements.txt        # Jetson / CUDA target
pip install -r requirements-cpu.txt    # workstation, bench and CI
python -m netra_edge.main --config config/edge.yaml
```

`requirements.txt` resolves `torch` from the default index, which is the CUDA
build — several GB of GPU kernels a CPU host will never run. Use the `-cpu`
file anywhere that isn't the deployment target.

## Recorded-video analysis

Upload footage in the console's **Video analysis** section, or from the CLI:

```bash
cd edge
python -m netra_edge.analyze --video crowd.mp4 --area 400
```

Runs the same detector, tracker and rule engine as the live node over a file.

**It detects a stampede *precursor*, not a stampede** — a dense crowd that has
stopped moving and is still getting denser. That is the actionable signal; by
the time a crush is visible, detection is forensics.

**Density in persons/m² needs the scene's real size.** Head count comes free
from the detector; p/m² does not, because 40 people is a quiet concourse or a
lethal crush depending on whether they occupy 400 m² or 20 m². A video off the
web carries no scale, so there are three modes and the report always says which
one ran:

| Mode | Input | Effect |
|---|---|---|
| `calibrated` | `--homography` from `edge/tools/calibrate.py` | every rule active, real units |
| `approximate` | `--area SQM` | uniform scale, assumes a roughly overhead view; density is an estimate |
| `uncalibrated` | neither | density rules **inert** and reported as such; scale-free signals still evaluated |

The scale-free signals — head count, directional coherence, and speed against
the clip's own baseline — are what `flow_anomaly` and `counter_flow` are built
on, so a crowd that stops dead and loses its direction is detectable without
knowing the room size.

The `analyzer` compose service runs queued jobs. Scale it with
`docker compose up -d --scale analyzer=3`; claiming uses `FOR UPDATE SKIP
LOCKED`, so workers need no coordination.

## Simulation

```bash
python tools/simulate.py           # 240 s scenario, needs only numpy + pyyaml
```

Drives the **real** rule engine and the **real** Modbus master through a
scripted 3-zone incident — a concourse filling until it jams, a counter-flow
walker, an unattended bag, a collapse at the gate, a scream on the mic array,
a failed lamp and a forced gate. No broker, no database, no hardware. The
STM32 slave is emulated and incident coalescing is mirrored from the backend;
everything else is the shipping code. Read the module docstring for exactly
what is real and what is not.

## Tests

```bash
cd edge    && python -m pytest    # 97 tests, no hardware required
cd backend && python -m pytest    # 69 tests, no database required
```

The edge suite covers the ground-plane geometry, the full analytics rule
engine, the Modbus RTU framing, and the video-analysis verdict logic — each
rule firing when it should, and staying quiet when it shouldn't. Every rule is
stateful across frames by design, so it is the code least likely to be correct
by inspection.

The backend suite covers the capacity model behind `/crowd/forecast`, which
decides whether a gate may open, and the interpretation of camera metrics that
feeds it. Neither needs infrastructure — both are pure functions over
dataclasses, which is the reason they were written that way. Between them they
pin the fundamental diagram, the direction of back-pressure, the two ceilings,
drain semantics, route allocation, and that nobody is created or destroyed.

The console panel has a browser-driven guard as well:

```bash
python tools/shoot_capacity.py --expect stale   # asserts no all-clear without data
python tools/shoot_capacity.py --expect live    # asserts a verdict and a cohort
```

The rest of the backend, plus the firmware and the other frontend panels, are
still uncovered; see `docs/15_Defects_and_Fixes.md` D-17.

No cameras handy? There are two options.

The simulator publishes finished MQTT payloads — it exercises the backend,
incidents and console on a 240 s scripted scenario, but opens no camera and
runs no CV code:

```bash
python -m netra_edge.simulator \
  --host localhost --port 1883 \
  --username netra_edge --password "$MQTT_PASSWORD"
```

To exercise the **real** pipeline without cameras, serve video files as RTSP
(MediaMTX + ffmpeg) and point `source:` at them — `pipeline.py` hands the
value to `cv2.VideoCapture`, which accepts a file path or an RTSP URL equally.
See `docs/14_Local_Test_Environment.md` §6.2.

## Firmware

The build needs four vendor SDKs in `vendor/`, which are not checked in:

```bash
mkdir -p vendor && cd vendor
git clone --depth 1 https://github.com/FreeRTOS/FreeRTOS-Kernel.git
git clone --depth 1 https://github.com/ARM-software/CMSIS-DSP.git
git clone --depth 1 https://github.com/ARM-software/CMSIS-NN.git
git clone --depth 1 --recurse-submodules \
  https://github.com/STMicroelectronics/STM32CubeL4.git
```

`--recurse-submodules` is not optional for STM32CubeL4: the HAL driver and the
CMSIS device headers are submodules, and a plain shallow clone leaves
`Drivers/STM32L4xx_HAL_Driver` empty.

```bash
cd firmware
make            # arm-none-eabi-gcc 13+ — ELF, HEX, BIN
make flash      # st-flash, writes slot A at 0x08008000
```

See `docs/10_Firmware_Guide.md` for the pin map, clock tree and peripheral
configuration for the STM32L476RGT3, and `docs/16_Firmware_Build.md` for the
toolchain, the six build inputs that are not in source control, and how to
verify the resulting image.

---

## Documentation

The full document set lives in `docs/`. Start with `docs/00_Project_Overview.md`.
`docs/04_BOM.csv` is the costed bill of materials for this 3-camera build.

Engineering references added during first bring-up:

| Document | Use it for |
|---|---|
| `14_Local_Test_Environment.md` | Running the whole stack on one workstation with no hardware; troubleshooting |
| `15_Defects_and_Fixes.md` | Defects found, fixes applied, issues left open |
| `16_Firmware_Build.md` | Firmware toolchain, vendor SDKs, missing build inputs, image verification |
| `17_Minimal_Build.md` | The ₹9,005 bench build — full BOM, wiring, end-to-end flow, and an honest list of what it cannot do |
| `04a_BOM_Minimal.csv` | Costed BOM for that build |
| `18_Crowd_Capacity_Model.md` | The pedestrian dynamics behind `/crowd/*`, how to survey a site into it, and its known simplifications |
| `19_Parts_List.md` | Component names and series with no pricing, for both builds, plus the pin map and assembly order |
| `20_Build_A_Wiring.md` | Full bench-build wiring — power tree, every pin, per-subsystem diagrams, bring-up order |

## Licence

Proprietary — Yekolla Siva. All rights reserved.

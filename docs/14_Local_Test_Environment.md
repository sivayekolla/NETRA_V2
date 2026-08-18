# NETRA-3 — Local Test Environment

Version 1.0 — Windows development host

---

## 1. Purpose

`05_Installation_Manual.md` describes commissioning NETRA-3 on site with real
cameras, a Jetson edge node and an STM32 field controller. This document
describes the opposite case: running the same software on one Windows
workstation with **no hardware at all**, so the command tier, the CV pipeline
and the analytics can be developed and demonstrated before any equipment is
installed.

Everything here runs against the real code paths. Nothing is stubbed except
the physical sensors themselves.

---

## 2. What runs where

```
        ┌──────────────────── Docker (network: netra_default) ─────────────────┐
        │                                                                     │
        │  frontend :3000   backend :8000   postgres :5432   mosquitto :8883  │
        │  minio :9000/9001 qdrant :6333    redis                             │
        │                                                                     │
        │  netra-edge  ── real pipeline: OpenCV → YOLOv8s → ByteTrack →      │
        │                 analytics → MQTT                                    │
        │      or                                                             │
        │  netra-sim   ── MQTT-level simulator (no camera, no CV)             │
        └──────────┬──────────────────────────────────────────────────────────┘
                   │ RTSP over TCP, via host.docker.internal
        ┌──────────┴──────────────────────────────────────────────────────────┐
        │  WINDOWS HOST                                                       │
        │  MediaMTX :8554  ← ffmpeg ×3, looping video files                   │
        └─────────────────────────────────────────────────────────────────────┘
```

Deliberately **not** started: `agentbase` (needs a real `OMNIROUT_API_KEY`),
`prometheus` and `grafana` (not required by the console).

---

## 3. Prerequisites

| Component | Version used | Install |
|---|---|---|
| Docker Desktop | 29.6.2 / Compose v5.3.1 | vendor installer |
| FFmpeg | 8.1.2 | `choco install ffmpeg` |
| MediaMTX | 1.19.3 | GitHub release → `C:\tools\mediamtx` |
| GNU Make | 4.4.1 | `choco install make` |
| arm-none-eabi-gcc | 14.2.1 | `winget install Arm.GnuArmEmbeddedToolchain` |
| OpenOCD | 0.12.0 | `choco install openocd` |
| stlink (st-flash) | 1.8.0 | GitHub release → `C:\tools\stlink` |
| Renode | 1.16.1 | GitHub release → `C:\tools\renode` |

Use **winget**, not Chocolatey, for the ARM toolchain. Chocolatey's
`gcc-arm-embedded` is 10.3.1, and `firmware/Makefile` requires GCC 13 or newer.

MediaMTX, Renode and stlink are not in either package repository and are
installed as portable extractions. They are added to the **user** PATH, so
already-running shells and editors will not see them until restarted.

---

## 4. One-time setup

### 4.1 Environment file

```powershell
Copy-Item .env.example .env
```

Then replace every `CHANGEME`. Two values cannot be left at their template
defaults:

- **`DATABASE_URL`** must embed the same password as `POSTGRES_PASSWORD`, or
  the backend cannot authenticate to Postgres.
- **`BOOTSTRAP_ADMIN_EMAIL`** must not use a `.local` domain. See
  §7.3 — `admin@netra.local`, the value shipped in `.env.example`, makes login
  impossible.

### 4.2 MQTT TLS material and broker credentials

`infra/scripts/bootstrap.sh` generates these, but it requires `bash` and
`openssl`. On a Windows host without them, run the equivalent through
containers:

```powershell
$certs = ".\infra\certs"
New-Item -ItemType Directory -Force $certs

# Site CA
docker run --rm -v "${PWD}\infra\certs:/certs" alpine/openssl req -new -x509 `
  -days 3650 -nodes -newkey rsa:4096 -keyout /certs/ca.key -out /certs/ca.crt `
  -subj "/C=IN/O=NETRA/OU=NETRA-3-DEMO/CN=NETRA Site CA"

# Broker certificate (SANs matter: see infra/scripts/bootstrap.sh)
docker run --rm -v "${PWD}\infra\certs:/certs" alpine/openssl req -new -nodes `
  -newkey rsa:2048 -keyout /certs/server.key -out /certs/server.csr `
  -subj "/C=IN/O=NETRA/OU=NETRA-3-DEMO/CN=mosquitto"

docker run --rm -v "${PWD}\infra\certs:/certs" alpine/openssl x509 -req `
  -in /certs/server.csr -CA /certs/ca.crt -CAkey /certs/ca.key -CAcreateserial `
  -out /certs/server.crt -days 3650 -extfile /certs/server.ext

# Broker password file
docker run --rm -v "${PWD}\infra\mosquitto:/cfg" eclipse-mosquitto:2.0 `
  mosquitto_passwd -c -b /cfg/passwd netra_edge <YOUR_MQTT_PASSWORD>
```

`server.ext` must contain:

```
subjectAltName = DNS:mosquitto, DNS:localhost, IP:127.0.0.1
extendedKeyUsage = serverAuth
```

**Then fix ownership, or the broker will not start:**

```powershell
docker run --rm -v "${PWD}\infra\mosquitto:/cfg" -v "${PWD}\infra\certs:/certs" `
  alpine sh -c "chown 1883:1883 /cfg/passwd /certs/server.key && chmod 0400 /cfg/passwd /certs/server.key && chmod 0444 /certs/ca.crt /certs/server.crt"
```

`mosquitto_passwd` creates the file `0600 root:root`, but the broker drops to
uid 1883 and then cannot read it. The symptom is a container that restarts
forever logging `Error: Unable to open pwfile`. Note that
`infra/scripts/bootstrap.sh` chowns `server.key` but **not** `passwd`, so this
step is required even when the script is used.

### 4.3 Edge node image

`edge/requirements.txt` is written for a Jetson and is wrong for a CPU
workstation in two ways: `torch==2.5.1` resolves to the CUDA build from the
default index, and `insightface`/`onnxruntime` are only needed when FRS is
enabled. Build with the CPU wheel index instead:

```dockerfile
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 YOLO_CONFIG_DIR=/tmp/ultralytics
RUN apt-get update && apt-get install -y --no-install-recommends \
      libgl1 libglib2.0-0 ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /edge
RUN pip install torch==2.5.1 torchvision==0.20.1 \
      --index-url https://download.pytorch.org/whl/cpu
RUN pip install opencv-python-headless==4.10.0.84 numpy==1.26.4 \
      ultralytics==8.3.55 scipy==1.14.1 lap==0.5.12 aiomqtt==2.3.0 \
      orjson==3.10.13 pyyaml==6.0.2 httpx==0.28.1 pydantic==2.10.4 psutil==6.1.1
CMD ["python", "-m", "netra_edge.main", "--config", "config/edge.local.yaml"]
```

```powershell
docker build -f netra-edge.Dockerfile -t netra-edge:cpu .
```

The code is **not** copied into the image; `edge/` is bind-mounted at runtime,
so config changes need no rebuild.

---

## 5. Running

### 5.1 Using the helper script

`tools/local_test.ps1` wraps everything below.

```powershell
.\tools\local_test.ps1 start     # command tier + cameras + edge pipeline
.\tools\local_test.ps1 status    # containers, host processes, live zones
.\tools\local_test.ps1 logs      # follow the edge pipeline
.\tools\local_test.ps1 sim       # swap the pipeline for the MQTT simulator
.\tools\local_test.ps1 stop      # everything down; pgdata survives
```

If PowerShell blocks it: `powershell -ExecutionPolicy Bypass -File .\tools\local_test.ps1 start`

### 5.2 Manually

```powershell
# 1. Command tier
docker compose up -d postgres redis minio mosquitto qdrant backend frontend

# 2. RTSP server
Start-Process C:\tools\mediamtx\mediamtx.exe -WorkingDirectory C:\tools\mediamtx

# 3. One publisher per camera
ffmpeg -re -stream_loop -1 -i <video.mp4> -an -c:v libx264 -preset veryfast `
  -tune zerolatency -pix_fmt yuv420p -g 30 `
  -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:8554/cam1

# 4. Edge pipeline
docker run -d --name netra-edge --network netra_default `
  --add-host host.docker.internal:host-gateway `
  -e "OPENCV_FFMPEG_CAPTURE_OPTIONS=rtsp_transport;tcp" `
  -v "${PWD}\edge:/edge" -v "${PWD}\infra\certs:/certs:ro" `
  netra-edge:cpu
```

**`OPENCV_FFMPEG_CAPTURE_OPTIONS` is mandatory.** See §7.1.

### 5.3 Endpoints

| Service | URL |
|---|---|
| ICCC console | http://localhost:3000 |
| API docs (OpenAPI) | http://localhost:8000/docs |
| MinIO console | http://localhost:9001 |
| Qdrant | http://localhost:6333/dashboard |
| RTSP streams | `rtsp://127.0.0.1:8554/cam1` … `cam3` |

---

## 6. The two test modes

They are mutually exclusive: both publish as device `EDGE-01`, so running
them together interleaves fake and real metrics for the same zones and makes
the console meaningless.

### 6.1 MQTT-level simulator — `netra_edge.simulator`

Publishes finished MQTT payloads for zone metrics, detector events, acoustic
classifications, relay telemetry and gate decisions. It never opens a camera
and never executes a line of CV code. Use it to exercise the backend,
incident pipeline, websocket feed and console.

It runs a **240-second scripted loop**:

| t+ | Event |
|---|---|
| 0 s | Normal footfall in all three zones |
| 45 s | Concourse density builds → `crowd_density` (medium) |
| 60 s | `zone_intrusion` at the plant-room approach (high) |
| 90 s | Flow stalls while density climbs → `stampede_precursor` (**critical**) |
| 120 s | `loitering` at the gate (low) |
| 150 s | Crowd disperses after dispatch |
| 180 s | `abandoned_object` — backpack in the entry corridor (high) |
| 210 s | Acoustic `scream`, bearing 137° |
| 240 s | Loop restarts |

Add `--chaos` for random device dropouts, lamp faults and tamper events.

> The command in `README.md`, `python -m netra_edge.simulator --cameras 3`,
> is wrong — there is no `--cameras` flag and the invocation fails with
> `unrecognized arguments`. The zone/camera count is fixed at 3 in the
> `ZONES` table at `edge/netra_edge/simulator.py:39`. Real flags are
> `--host --port --username --password --tls --ca-cert --chaos`.

### 6.2 Real pipeline — `netra_edge.main`

Runs `CameraPipeline` per camera: OpenCV capture → YOLOv8s detection →
ByteTrack association → `CameraAnalytics` → MQTT. This is the code that ships
to the Jetson. Use it to validate detection, tracking, tripwires,
restricted-zone logic and the metric contract.

Configured by `edge/config/edge.local.yaml`, which differs from the on-site
`edge.yaml` in four ways:

1. `source` points at MediaMTX rather than camera IPs.
2. Real broker credentials instead of `CHANGEME`.
3. `weights: yolov8s.pt` as a bare filename, so ultralytics downloads the
   stock model on first run; no TensorRT engine.
4. **Homographies and tripwire pixel coordinates are rescaled** for the 640px
   test streams. `edge.yaml`'s values assume 2560×1440 and 1920×1080 inputs.
   Left unscaled, CAM-02's restricted polygon starts at x=1980 — off a
   640-wide frame entirely — and could never trigger.

---

## 7. Troubleshooting

### 7.1 Cameras log "30 consecutive read failures" in a loop

**Cause.** OpenCV's FFmpeg backend negotiates RTP over UDP by default. The
RTSP control handshake completes over TCP, so the stream appears to open, but
Docker's NAT will not route the inbound UDP media into the container. Every
`cap.read()` then returns empty until the pipeline gives up and reconnects.

**Confirm it** in the MediaMTX log — the reader session will say `with UDP`:

```
INF [RTSP] [session ...] is reading from path 'cam1', with UDP, 1 track (H264)
```

**Fix.** `pipeline.py:84` calls `cv2.VideoCapture(source, cv2.CAP_FFMPEG)`
with no transport option, so force it through the environment:

```
-e "OPENCV_FFMPEG_CAPTURE_OPTIONS=rtsp_transport;tcp"
```

The same log line should then read `with TCP`, and cameras open in 1–4
seconds instead of timing out after 30.

This applies to any containerised edge node reading RTSP, including against
real cameras — not just to this test rig.

### 7.2 `mosquitto` restarts forever

`Error: Unable to open pwfile "/mosquitto/config/passwd"`. Ownership problem,
not a missing file. See §4.2.

### 7.3 Login always fails with 422

`LoginRequest.email` is a pydantic `EmailStr`, and `email-validator` rejects
`.local` as a reserved special-use TLD. `admin@netra.local` — the
`BOOTSTRAP_ADMIN_EMAIL` in `.env.example` — is therefore unusable, and the
request is rejected before the password is ever checked. Use a routable
domain.

If the admin row already exists with a `.local` address:

```sql
UPDATE users SET email = 'admin@netra.io' WHERE email = 'admin@netra.local';
```

`bootstrap_admin()` only runs when the user table is empty, so changing `.env`
alone will not fix an existing deployment.

The same constraint applies to `POST /api/v1/auth/users`, so no `.local`
service account can be created either — including the `edge@netra.local`
default in `edge.yaml`. That one is harmless while `frs.enabled` is false,
because only `FaceWorker` authenticates to the API.

### 7.4 Login fails with 401, not 422

The email format was accepted and the password comparison failed. Check for a
browser-autofilled saved credential overwriting what you typed — test in a
private window, which has no saved passwords.

### 7.5 A tool "is not recognized" despite being installed

Portable tools are on the **user** PATH. Processes started before the PATH was
modified keep their original environment. Open a new terminal.

### 7.6 Zone cards read "No data" / status `stale`

Correct behaviour when nothing is publishing. `topology.py:30` reports a zone
as `stale` when its newest metric is older than 30 seconds, deliberately so
that an empty concourse and a dead camera do not look identical. The seed data
inserts no `zone_metrics`.

### 7.7 System health reads `degraded` with everything working

Also correct. `health.py:62` reports `degraded` whenever
`devices_online < devices_total`. The seed defines six devices; the simulator
reports health for `EDGE-01` and `MCU-01` only, and the real pipeline reports
for `EDGE-01` alone. The cameras and `MIC-01` have no independent uplink in
either mode.

### 7.8 A change to `01_schema.sql` or `02_seed.sql` has no effect

Expected, and it costs an hour if you do not know it. Postgres runs
`/docker-entrypoint-initdb.d` **only when its data directory is empty**. Once
`netra_pgdata` exists, editing the files in `db/init/` changes nothing —
`docker compose restart postgres` does not re-run them, and neither does
recreating the container.

Two ways out.

**Start clean** — correct, and destroys every event, incident and metric:

```bash
docker compose down
docker volume rm netra_pgdata
docker compose up -d
```

**Apply the section you changed** to the running database. Both files are
written to be idempotent — `ADD COLUMN IF NOT EXISTS`, `CREATE TABLE IF NOT
EXISTS`, and upserts — so a section can be replayed safely. Copy the file in and
pipe the part you want to `psql`:

```bash
docker cp db/init/02_seed.sql netra-postgres-1:/tmp/02_seed.sql
docker exec netra-postgres-1 bash -c \
  'sed -n "/Capacity topology/,\$p" /tmp/02_seed.sql | psql -U netra -d netra -v ON_ERROR_STOP=1'
```

Copying the file in rather than piping from the host is deliberate: it keeps the
bytes intact, and the SQL contains UTF-8 that a PowerShell pipe will mangle.

Do **not** replay `02_seed.sql` whole against an existing database. The zones,
devices, fixtures and gates inserts are guarded with `ON CONFLICT DO NOTHING`,
but `light_schedules` is not, and you will get duplicate schedules.

Two related traps, both recorded in `15_Defects_and_Fixes.md`:

- The ORM does not follow the SQL automatically. Any `ALTER TABLE` needs a
  matching edit to `backend/app/models.py` (D-25).
- An `ON CONFLICT ... DO NOTHING` upsert cannot correct a row that has already
  drifted from the file, which is how the live capacity topology stayed wrong
  through repeated re-seeding (D-28).

And after changing anything under `backend/`, rebuild — the container runs a
baked image, not your working tree:

```bash
docker compose up -d --build backend
```

---

## 8. What this environment does not prove

| Not covered | Why | Where it is covered |
|---|---|---|
| STM32 firmware behaviour | No emulator models the DFSDM peripheral; relay drive and RS-485 levels are electrical | `16_Firmware_Build.md`, `10_Firmware_Guide.md` |
| Acoustic classification | `netra_cnn_infer()` returns ambient with zero confidence until `tools/train_acoustic.py` emits weights | `10_Firmware_Guide.md` |
| Face recognition | `frs.enabled` is false; requires Qdrant collections and a watchlist | `11_Privacy_and_DPDP_Compliance.md` |
| Density accuracy | Homographies are bench placeholders; run `tools/calibrate.py` on site | `05_Installation_Manual.md` |
| Throughput | YOLOv8s on a laptop CPU is not representative of Orin Nano with a TensorRT INT8 engine | `07_Acceptance_Test_Procedure.md` |

Head counts and density are meaningful in this environment. **Speed and flow
are indicative only** — they derive from the placeholder homographies.
Density itself does not: `analytics.py:233` computes
`head_count / zone_area_sqm`, with the area from the `ZONE_AREA_SQM` table at
`pipeline.py:65`. The homography still gates it indirectly, because an
identity homography sets `calibrated` false and forces density to 0
(`analytics.py:167`).

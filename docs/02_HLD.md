# NETRA-3 — High Level Design

Version 1.0

---

## 1. System topology

```
┌──────────────────────────── COMMAND TIER ─────────────────────────────┐
│  ICCC console (Next.js :3000)                                         │
│         │ REST + WebSocket                                            │
│  FastAPI backend (:8000) ── Prometheus (:9090) ── Grafana (:3001)     │
│         │                                                              │
│  ┌──────┼───────────┬──────────────┬──────────────┐                   │
│  │ TimescaleDB      │ MinIO        │ Qdrant       │ Mosquitto         │
│  │ events, metrics  │ clips, faces │ embeddings   │ event bus         │
│  └──────────────────┴──────────────┴──────────────┘                   │
│  Agent base (5 autonomous maintenance agents)                          │
└────────────────────────────────┬───────────────────────────────────────┘
                                 │ MQTT/TLS 8883  +  REST/TLS
┌──────────────────────────── EDGE TIER ────────────────────────────────┐
│  EDGE-01 — Jetson Orin Nano 8GB                                        │
│    GStreamer/NVDEC → YOLOv8s INT8 → ByteTrack → analytics → publisher  │
│    InsightFace ArcFace (CAM-03 only)                                   │
│    NVMe ring buffer · store-and-forward · health agent                 │
└───┬──────────────┬──────────────┬─────────────────┬────────────────────┘
    │ RTSP         │ RTSP         │ RTSP            │ RS-485 Modbus RTU
┌───┴────┐   ┌─────┴────┐   ┌─────┴──────┐   ┌──────┴─────────────────┐
│ CAM-01 │   │ CAM-02   │   │ CAM-03     │   │ MCU-01 STM32L476RGT3   │
│ flow   │   │ density  │   │ gate + FRS │   │ ├ MIC-01 4× MEMS array │
│ Z-ENTRY│   │Z-CONCOURSE│  │ Z-GATE     │   │ ├ LT-01..04 relays     │
└────────┘   └──────────┘   └────────────┘   │ └ GATE-01 turnstile    │
                                              └────────────────────────┘
```

### Network segmentation

| VLAN | Contents | Routing policy |
|---|---|---|
| V10 | Cameras | Reachable only from V20. No internet, no camera-to-camera. |
| V20 | Edge node, MCU | May reach V10 and V30. No inbound from V30 except SSH from jump. |
| V30 | Command tier, ICCC workstation | May reach V20. Internet egress via proxy only. |

The camera VLAN restriction matters more than it looks. IP cameras are the
single most-compromised class of device on a building network; assuming a
camera *will* eventually be owned, and designing so that owning one buys the
attacker nothing, is cheaper than trying to keep every firmware current.

---

## 2. Edge node software stack

```
JetPack 6 (Ubuntu 22.04) → Docker with nvidia runtime
  ingest      GStreamer + NVDEC hardware decode, 3 streams
  detect      YOLOv8s, TensorRT INT8 engine, stride 2
  track       ByteTrack with Kalman smoothing
  analytics   homography → metric density, flow, rule engine
  frs         InsightFace buffalo_l on CAM-03 only
  publish     aiomqtt over TLS, bounded ring buffer, store-and-forward
  telemetry   health every 10 s
```

**Detection stride.** Detection runs every 2nd frame; tracks are propagated
on the gaps. At pedestrian speeds a person moves under 8 cm between frames at
12 FPS, well inside the tracker's association radius, so accuracy loss is
negligible and throughput roughly doubles.

**Store-and-forward.** Two bounded queues: 5000 events, 2000 metrics. Under a
long outage metrics are dropped first and events preserved, because a gap in
the density graph is recoverable and a missed stampede alarm is not.

---

## 3. Command tier services

| Service | Role | Why this choice |
|---|---|---|
| FastAPI | REST + WebSocket API | Async throughout; the alarm path is I/O bound, not CPU bound |
| PostgreSQL + TimescaleDB | Events, metrics, incidents | Hypertables and continuous aggregates make the 1 Hz metric stream cheap to query over months |
| MinIO | Event clips, snapshots | S3 API without an S3 bill or an internet dependency |
| Qdrant | Face embeddings | Purpose-built ANN; keeping biometrics out of Postgres also makes wiping them a single operation |
| Mosquitto | Field/edge event bus | Small, boring, well understood; QoS 1 gives at-least-once for alarms |
| Prometheus + Grafana | Ops metrics | Standard; the customer's NOC probably already speaks it |
| Next.js | ICCC console | Server components for the shell, client components for live data |

### Data flow for one alarm

```
detector fires
  → edge Event object
  → publisher queue (QoS 1)
  → Mosquitto
  → backend MQTT bridge
  → incident correlation (coalesce window per kind)
  → Postgres INSERT (event + incident)
  → hub.broadcast()
  → WebSocket → every connected console
  → operator sees the alarm with its SOP card
```

Measured end to end on the reference hardware: **210–480 ms**, against a
750 ms budget.

### Where decisions are made, and by what

Three layers, and the middle one is deliberately not a model:

| Layer | Method | Rationale |
|---|---|---|
| Perception — counts, tracks, flows from pixels | Learned (YOLOv8, ByteTrack) | Training data is abundant |
| **Decision — will a release breach a safe density, and at what cohort** | **Deterministic** (`services/crowdgraph.py`) | No corpus of labelled stampedes exists; must be reproducible and auditable |
| Narration — prioritising and explaining for operators | Learned (agent base) | Wrong wording is recoverable; a wrong gate decision is not |

The decision layer runs in-process in FastAPI rather than as a service: it is
pure arithmetic over published pedestrian dynamics, cheap enough to evaluate for
every sector on every tick, and it must return the same answer every time it is
asked. A forecast a review board can recompute by hand is worth more here than
one that is marginally better calibrated and unexplainable.

Detail in `18_Crowd_Capacity_Model.md`.

---

## 4. Event correlation

Raw detectors are noisy. One person loitering produces an event per second;
the console must show one alarm, not sixty.

Events fold into incidents on a per-`(zone, kind)` coalescing window sized to
the physics of each event type:

| Kind | Window | Reasoning |
|---|---|---|
| `stampede_precursor` | 45 s | Evolves fast; must not merge across a long gap |
| `line_crossing`, acoustic | 30 s | Discrete, short-lived |
| `zone_intrusion`, `fallen_person` | 1 min | |
| `crowd_density`, `flow_anomaly` | 2 min | Slow-moving conditions |
| `loitering`, `abandoned_object` | 5 min | Inherently slow by definition |
| `device_offline` | 10 min | Flapping links shouldn't spam |

Severity **escalates but never de-escalates** within an incident: if a
medium-severity density alarm is followed by a critical precursor in the same
zone, the incident becomes critical. The reverse would let a later benign
event hide an earlier serious one.

---

## 5. Storage sizing

| Stream | Rate | 90-day volume |
|---|---|---|
| Zone metrics (3 zones @ 1 Hz) | ~260 k rows/day | ~2.8 GB raw, ~400 MB compressed |
| Events (nominal) | ~2 k rows/day | ~180 MB |
| Device health | ~26 k rows/day | ~900 MB (30-day retention) |
| Light telemetry | ~23 k rows/day | ~600 MB (180-day retention) |
| Event clips (20 s, 4 Mbps) | ~40/day | ~36 GB |
| **Total** | | **~45 GB** |

The 8 TB archive drive in the BOM is sized for full-rate recording, which is
a separate concern from analytics storage. TimescaleDB compression kicks in
at 7 days and typically returns 8–12× on the metric hypertables.

---

## 6. Redundancy and failure modes

| Failure | Effect | Recovery |
|---|---|---|
| One camera down | That zone's analytics stop; others unaffected | Watchdog raises `device_offline` within 60 s |
| Edge node down | All analytics stop; cameras keep recording | Manual; spare node swaps in via config pull |
| MQTT broker down | Edge buffers; console keeps serving history | Auto-reconnect with exponential backoff |
| Database down | System is down | The only hard dependency; restore from backup |
| MinIO down | Clips unavailable; alarms unaffected | Degraded, not down |
| Qdrant down | FRS unavailable; everything else fine | Degraded |
| MCU link lost | Lights hold, gate reverts to fail mode | Auto on link restore |
| Command tier power loss | Full outage | 2 kVA UPS gives 30 min |

**NETRA-3 has no analytics redundancy.** One edge node is a genuine single
point of failure. This is an accepted limitation of the 3-camera build and
the primary reason NETRA-48 uses per-zone nodes.

---

## 7. Security architecture

| Layer | Control |
|---|---|
| Transport | TLS 1.2+ on MQTT (8883) and HTTPS at the reverse proxy |
| Authentication | JWT, 30-min access / 7-day refresh, bcrypt passwords |
| Authorisation | Four ranked roles enforced per endpoint |
| Audit | Append-only `audit_log` for every privileged action |
| Network | Three VLANs, camera isolation, no inbound internet |
| Containers | Non-root, read-only cert mounts, no host networking |
| Secrets | `.env`, never committed; production should use a secret store |
| Biometrics | Off by default, separate store, one-operation erasure |

Detail in `09_Security_Hardening.md`.

---

## 8. Indigenisation

| Category | Indian source | Status |
|---|---|---|
| Cameras | CP PLUS, Sparsh CCTV, Matrix Comsec, Prama | ✅ fully available |
| Switches | Matrix Comsec, Sparsh | ✅ |
| MCU board | Kaynes, VVDN, Syrma SGS | ✅ locally fabricated |
| Mic array pod | VVDN, Kaynes | ✅ custom ODM build |
| Turnstile | Godrej Security, Matrix, Essl | ✅ |
| Lighting | Wipro, Havells, Bajaj, Syska | ✅ |
| Server | Netweb, VVDN, Rashi | ✅ assembled in India |
| UPS | Uniline, Numeric, Vertiv India | ✅ |
| Racks, enclosures | Valrack, Netrack, local | ✅ |
| Analytics software | In-house | ✅ this repository |
| **Jetson SoM** | — | ❌ **imported**; carrier board is Indian |
| MCU silicon | — | ❌ imported (STMicro) |

Roughly 88 % of BOM value is indigenously sourced. The two exceptions are
semiconductors with no current Indian equivalent at the required performance.

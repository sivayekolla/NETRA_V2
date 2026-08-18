# NETRA-3 — Low Level Design

Version 1.0

---

## 1. Database schema

Full DDL in `db/init/01_schema.sql`. The SQL file is the source of truth —
hypertables, continuous aggregates and retention policies cannot be expressed
in the ORM, so the ORM mirrors the SQL rather than generating it.

### Core tables

| Table | Type | Key design point |
|---|---|---|
| `zones` | regular | Per-zone `area_sqm` and thresholds; density is meaningless without them. Also carries the capacity model's `usable_area_sqm`, `is_queuing`, `max_density`, `is_egress` |
| `zone_links` | regular | Directed routes between zones, `width_m` = **clear** width at the narrowest point. The capacity topology, separate from the camera layout. `surveyed` defaults to false, because an unmeasured width produces a confident forecast from a guess |
| `devices` | regular | One row per camera, edge node, MCU, mic array |
| `camera_calibration` | regular | 9-element homography array, tripwires, restricted polygons |
| `events` | **hypertable**, 1-day chunks | Composite PK `(id, at)` matching the partition key |
| `incidents` | regular | Operator-facing correlation of events |
| `zone_metrics` | **hypertable**, 1-day chunks | 1 Hz stream; rolled up by a continuous aggregate |
| `zone_metrics_1m` | **continuous aggregate** | What dashboards read beyond a few hours |
| `face_subjects` / `face_templates` / `face_matches` | regular | Identity and provenance; vectors live in Qdrant |
| `light_fixtures` / `light_schedules` / `light_telemetry` | mixed | Telemetry is a hypertable, 7-day chunks |
| `gates` / `gate_events` | regular | Every decision logged |
| `acoustic_events` | regular | Low volume; no partitioning needed |
| `device_health` | **hypertable** | 30-day retention |
| `audit_log` | regular, append-only | |
| `agent_runs` | regular | Agent base audit trail |

### Retention and compression

```sql
add_retention_policy('device_health',   INTERVAL '30 days');
add_retention_policy('zone_metrics',    INTERVAL '90 days');
add_retention_policy('light_telemetry', INTERVAL '180 days');
add_compression_policy('events',        INTERVAL '7 days');
```

`events` is compressed with `segmentby = zone_id`, which is the column almost
every historical query filters on.

### Indexes

```sql
events_kind_at_idx      (kind, at DESC)
events_zone_at_idx      (zone_id, at DESC)
events_severity_at_idx  (severity, at DESC) WHERE severity IN ('high','critical')
events_payload_gin      GIN (payload)
incidents_state_idx     (state, opened_at DESC)
```

The partial index on severity is the one that matters at runtime: the console
polls open high/critical incidents constantly, and a partial index keeps that
query reading a few pages instead of scanning a growing table.

---

## 2. Backend module map

```
backend/app/
├── main.py           lifespan, router mounting, three background tasks
├── config.py         pydantic-settings, single source of runtime config
├── db.py             async engine, session dependency
├── models.py         SQLAlchemy ORM mirroring the SQL schema
├── schemas.py        Pydantic request/response contracts
├── auth.py           JWT, bcrypt, role ranking, audit helper
├── routers/
│   ├── health.py         liveness + full subsystem health
│   ├── auth_router.py    login, refresh, user admin
│   ├── topology.py       zones, devices, live metrics
│   ├── events.py         event ingest, incident lifecycle
│   ├── frs_router.py     enrolment, identify, erasure
│   ├── lms_router.py     fixtures, schedules, faults
│   ├── gates.py          gate command and history
│   ├── analysis.py       recorded-video analysis jobs and reports
│   ├── crowd.py          capacity graph, outlook, gate-release forecast
│   └── ws.py             console websocket
└── services/
    ├── hub.py            bounded-queue fan-out to consoles
    ├── incidents.py      event → incident correlation
    ├── mqtt.py           field/edge bridge, uplink and downlink
    ├── lms.py            solar scheduler, level application
    ├── frs.py            Qdrant enrolment and 1:N search
    ├── crowdgraph.py     pedestrian dynamics, capacity simulation
    ├── crowdstate.py     camera metrics → graph inputs; freshness and drain rules
    └── storage.py        MinIO clips and snapshots
```

`crowdgraph.py` and `crowdstate.py` hold no I/O and import nothing from the app —
pure functions over dataclasses, so the code that decides whether to hold a gate
is testable without a database. They are the only backend modules with test
coverage, and `routers/crowd.py` is deliberately left holding queries and nothing
else: the two safety-class defects in this subsystem were both interpretation
errors sitting in a router where nothing could reach them. See
`18_Crowd_Capacity_Model.md`.

### Background tasks

| Task | Cadence | Job |
|---|---|---|
| `mqtt.run_bridge` | continuous | Subscribe, dispatch, reconnect with backoff to 30 s |
| `lms.run_scheduler` | 60 s | Evaluate schedules, command drifted fixtures |
| `watchdog` | 20 s | Mark silent devices offline, raise one incident each |

### Websocket fan-out

Each console gets a 256-deep queue. On overflow the oldest half is dropped
and a `desync` frame is pushed; the console responds by refetching from REST.

This is the important design decision in `hub.py`. The naive alternative —
awaiting each client's send — lets one suspended browser tab stall the
broadcast path for every operator. Bounding the queue and telling a slow
client to resync is the only arrangement where a slow reader degrades only
itself.

---

## 3. Edge pipeline

```
edge/netra_edge/
├── main.py        task orchestration, signal handling, health
├── pipeline.py    per-camera capture → detect → analyse → publish loop
├── detect.py      YOLO + ByteTrack wrapper, stride handling
├── analytics.py   rule engine (the core intelligence)
├── geometry.py    homography, ground projection, polygon tests
├── frs.py         InsightFace embedding extraction and gating
├── publisher.py   MQTT store-and-forward
└── simulator.py   full-site simulator, no hardware needed
```

### Geometry: why the foot point

Every metric measurement projects the **bottom-centre** of a person's
bounding box, not the centroid. The centroid sits at chest height and
projects to a point behind where the person is actually standing — the error
grows with distance from the camera and would systematically inflate density
at the far end of a corridor.

```python
def foot_point(bbox):
    x1, _y1, x2, y2 = bbox
    return ((x1 + x2) / 2.0, y2)
```

The projective divide is guarded: points on or behind the horizon give
w ≈ 0 and would otherwise produce infinities that propagate into every
downstream statistic.

### Track state

Each track keeps a 150-sample deque of `(timestamp, ground_x, ground_y)`.
From that:

| Derived value | How |
|---|---|
| Speed | Path length ÷ elapsed, over a 2 s trailing window |
| Displacement | Net vector over a 5 s window (used for flow bearing) |
| Wander radius | Max distance from the mean position over the dwell window |

Wander radius is what separates loitering from slow walking. A long dwell
alone catches anyone in a queue; a long dwell **within a 3 m radius** is
someone who is not going anywhere.

### Rule firing discipline

Two rules, applied to every detector:

1. **No single frame fires an event.** Every rule requires persistence.
2. **Each rule fires at most once per track** until its condition clears,
   tracked in `TrackState.fired`.

Tracks survive 3 s past their last detection so a brief occlusion behind a
pillar doesn't reset a dwell timer and re-fire loitering.

### The stampede precursor, precisely

```python
dense   = density >= 3.0
stalled = mean_speed < 0.25
enough  = head_count >= 15
rising  = least_squares_slope(density over 20 s) > 0.01

if dense and stalled and enough and rising:
    fire critical
elif dense:
    fire medium crowd_density
```

The trend test is a least-squares fit over the density samples in the window,
not a two-point comparison — a two-point test is dominated by noise at 1 Hz.

Rate limited to one alarm per 10 s at source, in addition to the 45 s
coalescing window at the backend.

---

## 4. Frontend structure

```
frontend/
├── app/
│   ├── layout.tsx      shell
│   ├── globals.css     design tokens (dark default, light selected)
│   ├── page.tsx        dashboard
│   └── login/page.tsx
├── components/
│   ├── StatTile.tsx        KPI tiles
│   ├── DensityChart.tsx    multi-series SVG line chart
│   ├── IncidentQueue.tsx   severity-ordered alarm list with SOP cards
│   ├── LightPanel.tsx      LMS control
│   ├── CapacityForecast.tsx  capacity outlook + gate-release forecast
│   └── DeviceStrip.tsx     device health + gate control
└── lib/
    ├── api.ts          typed REST client
    ├── types.ts        shared types, fixed zone→colour mapping
    └── useLiveFeed.ts  websocket with exponential reconnect
```

### Refresh strategy

| Data | Mechanism | Rate |
|---|---|---|
| Zone metrics | Poll | 2 s |
| Incidents | WebSocket push + refetch | event-driven |
| Capacity outlook | Poll | 5 s |
| Devices, fixtures, gates, health | Poll | 15 s |
| Everything | Full refetch | on `desync` |

Alarms are pushed because latency matters. Metrics are polled because a
2-second-stale density number is fine and polling is simpler than
reconciling a stream.

The capacity outlook is the slowest poll that is still live: each call
forward-simulates five minutes of pedestrian dynamics for every zone, and a
five-second-old projection of the next five minutes is still a projection of
the next five minutes.

Every panel checks for a token before its first fetch. The shell's redirect to
`/login` is queued rather than immediate, so a panel that fetches unconditionally
on mount fires an unauthenticated request on every cold visit — and the 401 path
clears the tokens on its way out. That is D-24, and it recurred when a later
panel was added without the guard.

### Colour discipline

Zone → series slot is **fixed** in `types.ts`, never derived from array
order. Filtering out a zone must not repaint the survivors.

Three categorical series (blue / orange / aqua), validated all-pairs in both
modes: worst CVD ΔE 9.4, worst normal-vision ΔE 20.9, all ≥ 3:1 contrast on
their surface. Status colours are a reserved set never reused for a series,
and each ships with a glyph and a text label so nothing is conveyed by colour
alone.

---

## 5. Firmware structure

See `10_Firmware_Guide.md` for the full peripheral reference.

```
firmware/
├── Inc/netra_config.h   pin map, clock tree, all tunables
├── Src/main.c           boot order, task creation
├── Src/netra_audio.c    DFSDM → FFT → mel → CNN → GCC-PHAT
├── Src/netra_lms.c      PWM dimming, true-RMS metering, fault detect
├── Src/netra_gate.c     gate FSM, forced detection, link fail-safe
├── Src/netra_modbus.c   Modbus RTU slave
├── Src/netra_hal.c      HAL bring-up (peripheral init)
└── Makefile
```

Boot order is load-bearing: clocks and flash latency first, GPIO with the
strike explicitly de-energised second, lighting restored from the retained
block third, audio (largest DMA buffers) fourth, watchdog **last** — arming
it before init completes would reset the board mid-bring-up on a cold start.

---

## 6. Agent base

```
agentbase/agentbase/
├── main.py     orchestration, API client, backend wait
├── base.py     Agent ABC: observe → decide → act, allowlist, run recording
├── agents.py   the five agents
└── router.py   omnirout client with graceful degradation
```

### The safety model

Two invariants make this safe to leave running unattended:

1. **`ALLOWED_ACTIONS` is a per-agent frozenset.** The runner refuses
   anything outside it. The LLM can rank, explain and prioritise; it cannot
   invent an action.
2. **No agent has a life-safety action.** Unlocking a gate, clearing
   emergency lighting and closing an incident are not in any agent's set.
   Those stay with a human.

| Agent | Interval | Allowed actions |
|---|---|---|
| `health` | 60 s | `notify` |
| `lms` | 300 s | `reassert_level` |
| `incident` | 120 s | *(none — observe only)* |
| `retention` | 3600 s | *(none)* |
| `calibration` | 1800 s | *(none)* |

The LLM is strictly additive. Every finding stands on deterministic rules;
the model only writes the human-readable brief. If omnirout is unreachable
the agents keep working and the summaries are simply absent.

---

## 7. Key algorithms

### 7.1 Homography projection

```
[x']   [h00 h01 h02] [u]
[y'] = [h10 h11 h12] [v]
[w ]   [h20 h21 h22] [1]

ground = (x'/w, y'/w),  guarded for |w| < 1e-9
```

Calibrated from four surveyed floor points per camera.

### 7.2 GCC-PHAT

```
R(f)  = X₁(f) · conj(X₂(f)) / |X₁(f) · conj(X₂(f))|
r(τ)  = IFFT{R(f)}
τ̂     = argmax r(τ),  parabolically interpolated
```

Search restricted to ±4 samples — the physical maximum at 60 mm spacing is
2.8 samples, so a peak beyond that is a reflection and must not be allowed
to win. Full derivation and geometry in the firmware guide.

### 7.3 True RMS with measured DC removal

```
mean = Σx / N
rms  = √(Σ(x − mean)² / N)
```

The mean is measured rather than assumed to be VREF/2. The bias divider has
real tolerance; assuming the ideal midpoint shows up as a phantom ~2 W on an
unloaded channel, which would defeat the whole point of lamp-fault detection.

### 7.4 Solar scheduling

Sunrise and sunset from `astral` at the site's latitude and longitude, with
±30 min offsets. Dusk-to-dawn windows wrap past midnight, which is handled
explicitly:

```python
if on_at <= off_at:
    return on_at <= now < off_at
return now >= on_at or now < off_at    # wraps midnight
```

---

## 8. Error handling policy

| Situation | Response |
|---|---|
| Camera read fails | Retry 30×, then reopen the capture with backoff to 30 s |
| MQTT unreachable | Buffer, reconnect with backoff, drain events before metrics |
| Database unreachable | Return 503; this is the one hard dependency |
| MinIO unreachable | Log, continue; clips unavailable but alarms unaffected |
| Qdrant unreachable | FRS returns 503; everything else unaffected |
| omnirout unreachable | Agents fall back to deterministic rules silently |
| MCU link lost | Lights hold, gate reverts to compiled fail mode |
| Console falls behind | `desync` frame → full REST refetch |
| Task raises | Log with traceback, continue the loop; never let one tick kill a service |

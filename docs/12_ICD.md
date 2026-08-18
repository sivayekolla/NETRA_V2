# NETRA-3 — Interface Control Document

Version 1.0

Defines every interface between subsystems. Anything not specified here is
not a contract and may change.

---

## 1. Interface summary

| ID | From | To | Protocol | Transport |
|---|---|---|---|---|
| I-01 | Camera | Edge node | RTSP / H.265 | TCP 554, V10 |
| I-02 | Edge node | Broker | MQTT 3.1.1 over TLS | TCP 8883 |
| I-03 | Broker | Backend | MQTT 3.1.1 over TLS | TCP 8883 |
| I-04 | Edge node | Backend | REST / JSON | HTTPS 8000 |
| I-05 | Console | Backend | REST / JSON | HTTPS 8000 |
| I-06 | Console | Backend | WebSocket / JSON | WSS 8000 |
| I-07 | Backend | MCU (via edge) | MQTT downlink → Modbus RTU | 8883 → RS-485 |
| I-08 | MCU | Edge node | Modbus RTU | RS-485 115200 8N1 |
| I-09 | Backend | Qdrant | HTTP / JSON | TCP 6333 |
| I-10 | Backend | MinIO | S3 | TCP 9000 |
| I-11 | Agent base | Backend | REST / JSON | HTTP 8000 |

---

## 2. I-02 / I-03 — MQTT topics

Base: `netra/{site_id}/`

### Uplink (edge and MCU → backend)

| Topic | QoS | Rate | Payload |
|---|---|---|---|
| `edge/{device}/event` | 1 | event-driven | Detector event |
| `edge/{device}/metrics` | 0 | 1 Hz per zone | Zone metrics |
| `edge/{device}/health` | 0 | 0.1 Hz | Node telemetry |
| `mcu/{device}/acoustic` | 1 | event-driven | Acoustic classification |
| `mcu/{device}/telemetry` | 0 | 0.067 Hz | Relay states, power, tamper |
| `mcu/{device}/health` | 0 | 0.067 Hz | Controller telemetry |
| `mcu/{device}/gate` | 1 | event-driven | Gate decision |

QoS 1 on events and gate decisions: at-least-once is correct there, and the
backend deduplicates on the event uuid. QoS 0 on metrics and health: losing
one sample of a 1 Hz stream costs nothing and QoS 1 would add needless
round-trips.

### Downlink (backend → field)

| Topic | QoS | Payload |
|---|---|---|
| `cmd/{device}/relay` | 1 | `{channel, level, fixture_id}` |
| `cmd/{device}/gate` | 1 | `{gate_id, action, duration_ms}` |
| `cmd/{device}/config` | 1 | Configuration update |
| `cmd/{device}/ota` | 1 | Firmware update trigger |

Downlink is never retained. A retained gate command would re-fire on every
reconnect.

### Payload — detector event

```json
{
  "at": "2026-08-03T14:22:31.482+00:00",
  "kind": "stampede_precursor",
  "severity": "critical",
  "zone_id": 2,
  "confidence": 0.92,
  "track_id": null,
  "payload": {
    "camera_id": "CAM-02",
    "head_count": 78,
    "density": 3.42,
    "mean_speed": 0.11,
    "trend": "rising"
  },
  "snapshot_key": "snapshots/2026/08/03/CAM-02-142231.jpg",
  "clip_key": "clips/2026/08/03/CAM-02-142231.mp4"
}
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `at` | ISO 8601 with offset | No | Defaults to arrival time |
| `kind` | enum | **Yes** | Must be a valid `event_kind` |
| `severity` | enum | No | Default `info` |
| `zone_id` | int | No | |
| `confidence` | float 0–1 | No | |
| `track_id` | int | No | |
| `payload` | object | No | Free-form detector detail |
| `snapshot_key`, `clip_key` | string | No | MinIO object keys |

### Payload — zone metrics

```json
{
  "at": "2026-08-03T14:22:31.000+00:00",
  "zone_id": 2,
  "head_count": 78,
  "density": 3.42,
  "flow_in": 4,
  "flow_out": 1,
  "mean_speed": 0.11,
  "flow_bearing": 137
}
```

`flow_in` / `flow_out` are counts **since the last report**, not cumulative.

### Payload — acoustic event

```json
{
  "at": "2026-08-03T14:25:02.117+00:00",
  "label": "scream",
  "confidence": 0.87,
  "spl_db": 92.4,
  "bearing_deg": 137,
  "audio_key": null
}
```

`label` ∈ `ambient | scream | glass_break | impact`. Only the last three
escalate to an incident.

### Payload — MCU telemetry

```json
{
  "at": "2026-08-03T14:25:00.000+00:00",
  "relays": [
    {"channel": 1, "level": 80,  "watts": 58.2,  "voltage": 231.4},
    {"channel": 2, "level": 100, "watts": 143.1, "voltage": 231.4},
    {"channel": 3, "level": 100, "watts": 0.0,   "voltage": 231.4},
    {"channel": 4, "level": 0,   "watts": 0.0,   "voltage": 231.4}
  ],
  "tamper": false,
  "mains_ok": true
}
```

Channel 3 above is a **lamp fault**: commanded on, drawing nothing.

---

## 3. I-04 / I-05 — REST API

Base: `/api/v1`. Bearer JWT on everything except `/health` and
`/auth/login`.

### Authentication

| Method | Path | Role | Purpose |
|---|---|---|---|
| POST | `/auth/login` | — | Exchange credentials for tokens |
| POST | `/auth/refresh` | — | Refresh an access token |
| GET | `/auth/me` | any | Current user |
| GET | `/auth/users` | admin | List users |
| POST | `/auth/users` | admin | Create a user |
| DELETE | `/auth/users/{id}` | admin | Deactivate |

### Health

| Method | Path | Role |
|---|---|---|
| GET | `/health` | — |
| GET | `/health/full` | — |

### Topology and metrics

| Method | Path | Role |
|---|---|---|
| GET | `/zones` | viewer |
| GET | `/zones/live` | viewer |
| GET | `/zones/{id}/metrics?minutes=` | viewer |
| POST | `/metrics` | operator |
| GET | `/devices` | viewer |
| GET | `/devices/{id}` | viewer |
| POST | `/devices/health` | operator |

### Crowd capacity

Deterministic — no model, no LLM, no network beyond the database. Full subsystem
reference in `18_Crowd_Capacity_Model.md`.

| Method | Path | Role |
|---|---|---|
| GET | `/crowd/graph` | viewer |
| GET | `/crowd/outlook?horizon_s=` | viewer |
| POST | `/crowd/forecast` | viewer |

`POST /crowd/forecast` request:

```json
{ "gate_zone": 1, "cohort": 500, "release_seconds": 60, "horizon_s": 300 }
```

| Field | Range | Default |
|---|---|---|
| `gate_zone` | existing, non-egress zone id | — |
| `cohort` | 0 < n ≤ 100000 | — |
| `release_seconds` | 0–3600 | 60 |
| `horizon_s` | 30–3600 | 300 |

Response — `outlook` returns the same body plus `status` and `stale_zones`, with
`released` 0:

```json
{
  "verdict": "limit",
  "released": 5000.0,
  "admitted": 506.4,
  "not_admitted": 4493.6,
  "horizon_s": 300.0,
  "safe_cohort": 256,
  "reasons": ["Release at most 256 — ..."],
  "zones": [
    {
      "zone_id": 1, "name": "Entry Corridor",
      "start_density": 1.5, "peak_density": 5.327, "peak_at_s": 2.0,
      "level_of_service": "F", "breaches": true, "breach_at_s": 2.0,
      "headroom_persons": 140.0, "sink": false, "egress_persons": 0.0
    }
  ],
  "stale_zones": []
}
```

| Verdict | Meaning |
|---|---|
| `safe` | The whole cohort clears the horizon |
| `limit` | `safe_cohort` is the largest that does |
| `deny` | A zone is already over its ceiling with nothing released |

`outlook` `status`: `clear` · `watch` (some zone reaches the critical density) ·
`unknown` (a zone has no recent metric, so the projection is incomplete) ·
`breach`.

Zones are ordered worst-first by peak density. For an egress zone (`sink: true`),
`headroom_persons`, `capacity_at_max` and `jam_capacity` are `null` — the last is
infinite, which is not JSON — and `egress_persons` counts who left through it.

All three responses carry a `provenance` block. Consumers **must** surface it: the
model computes as confidently from an unmeasured width as from a surveyed one, and
`surveyed: false` means the figures are illustrative.

```json
"provenance": {
  "surveyed": false,
  "unsurveyed_links": ["1->2", "2->3", "2->4"],
  "estimated_areas": ["Z-ENTRY", "Z-CONCOURSE", "Z-GATE"],
  "gross_area_fallback": [],
  "warning": "This topology is not fully surveyed. ..."
}
```

`POST /crowd/forecast` also writes an audit row (`action = 'crowd.forecast'`)
recording the request and the recommendation.

| Refusal | Code |
|---|---|
| No zones configured | 409 |
| `gate_zone` has no metric within 60 s | 409 |
| Unknown `gate_zone` | 422 |
| `gate_zone` is an egress zone | 422 |

### Events and incidents

| Method | Path | Role |
|---|---|---|
| POST | `/events` | operator |
| GET | `/events?minutes=&kind=&zone_id=&severity=&limit=` | viewer |
| GET | `/incidents?state=&open_only=&limit=` | viewer |
| GET | `/incidents/{id}` | viewer |
| GET | `/incidents/{id}/events` | viewer |
| POST | `/incidents/{id}/ack` | operator |
| POST | `/incidents/{id}/dispatch` | operator |
| POST | `/incidents/{id}/resolve` | operator |

### FRS — all return 503 when `FRS_ENABLED=false`

| Method | Path | Role |
|---|---|---|
| GET | `/frs/subjects` | supervisor |
| POST | `/frs/subjects` | supervisor |
| POST | `/frs/subjects/{id}/templates` | supervisor |
| DELETE | `/frs/subjects/{id}/biometrics` | supervisor |
| POST | `/frs/identify` | operator |
| GET | `/frs/matches` | supervisor |

### LMS

| Method | Path | Role |
|---|---|---|
| GET | `/lms/fixtures` | viewer |
| POST | `/lms/fixtures/{id}/command` | operator¹ |
| POST | `/lms/zones/{id}/emergency` | supervisor |
| GET | `/lms/schedules` | viewer |
| POST | `/lms/schedules` | supervisor |
| DELETE | `/lms/schedules/{id}` | supervisor |
| POST | `/lms/schedules/evaluate` | supervisor |
| GET | `/lms/telemetry/{id}?hours=` | viewer |
| GET | `/lms/faults` | viewer |

¹ Clearing a fixture out of `emergency` mode requires supervisor.

### Gates

| Method | Path | Role |
|---|---|---|
| GET | `/gates` | viewer |
| POST | `/gates/{id}/command` | operator |
| GET | `/gates/{id}/events?hours=` | viewer |

### Error format

```json
{ "detail": "requires role 'supervisor' or higher" }
```

| Code | Meaning |
|---|---|
| 400 | Malformed request |
| 401 | Missing, invalid or expired token |
| 403 | Insufficient role |
| 404 | Not found |
| 409 | State conflict (e.g. acknowledging an already-acknowledged incident) |
| 422 | Validation failure |
| 503 | Subsystem disabled or unavailable |

---

## 4. I-06 — WebSocket

`wss://host/ws?token={access_token}`

Token is a query parameter because browsers cannot set headers on a
WebSocket handshake. It is validated before the socket is accepted.

### Frame format

```json
{ "topic": "incident.opened", "data": { ... } }
```

| Topic | When |
|---|---|
| `event` | Any detector event |
| `incident.opened` | New incident |
| `incident.updated` | State change |
| `incident.escalated` | Severity raised |
| `metrics` | Zone metrics received |
| `health` | Device health received |
| `device.state` | Device online/offline |
| `lms.fixture` | Fixture commanded |
| `gate` / `gate.command` / `gate.granted` | Gate activity |
| `mcu.telemetry` | Controller telemetry |
| `ping` | Keepalive, every 20 s |
| **`desync`** | **Client fell behind — refetch from REST** |

`desync` is the important one. A client that receives it must discard its
local view and refetch, not attempt to patch forward.

---

## 5. I-08 — Modbus RTU

```
115200 8N1, slave address 0x01
End of frame: 3.5-character silence (~334 µs)
Function codes: 0x03, 0x04, 0x06, 0x10
```

Full register map in `10_Firmware_Guide.md` §7. Summary:

| Range | Access | Contents |
|---|---|---|
| 0x0000–0x0003 | R/W holding | Relay levels 0–100 |
| 0x0010–0x0011 | R/W holding | Gate command, unlock dwell |
| 0x0020 | W holding | Watchdog kick |
| 0x0100–0x0103 | R input | Version, uptime, temperature |
| 0x0110–0x0115 | R input | Power, voltage, fault bitmap |
| 0x0120–0x0121 | R input | Gate state, tamper |
| 0x0130–0x0134 | R input | Acoustic class, confidence, SPL, bearing, sequence |

**Polling contract.** The edge node polls 0x0134 (acoustic sequence) at 1 Hz.
If it has advanced, read 0x0130–0x0133 as a set and publish. Any valid frame
resets the controller's 30 s link timeout.

**Exception codes:** 0x01 illegal function, 0x02 illegal data address,
0x03 illegal data value.

---

## 6. Timing contracts

| Interface | Constraint |
|---|---|
| I-01 | Camera keyframe interval ≤ 2 s |
| I-02 | Edge publishes an event within 100 ms of detection |
| I-03 | Backend processes within 50 ms of receipt |
| I-06 | Console receives within 100 ms of broadcast |
| I-07 | Gate command reaches the MCU within 500 ms |
| I-08 | MCU responds within 50 ms; edge times out at 200 ms and retries twice |

End-to-end alarm budget: **750 ms** from detection to console.

---

## 7. Versioning

- REST is versioned in the path (`/api/v1`). Breaking changes take `/v2`.
- MQTT payloads are additive-only. New optional fields may be added; existing
  fields never change type or meaning.
- Modbus registers are append-only. Existing addresses never get reassigned —
  a field controller running old firmware must stay readable.
- Firmware reports its version at register 0x0100 so the edge node can adapt.

---

## 8. Compatibility matrix

| Backend | Edge | Firmware | Console | Status |
|---|---|---|---|---|
| 1.0.x | 1.0.x | 1.0.x | 1.0.x | ✅ Supported |
| 1.0.x | 1.0.x | 0.9.x | 1.0.x | ⚠️ No acoustic bearing |
| 1.0.x | 0.9.x | any | 1.0.x | ❌ Unsupported |

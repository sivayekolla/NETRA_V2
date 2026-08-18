# NETRA-3 — Software Requirements Specification

Version 1.0 · IEEE 830 style

---

## 1. Introduction

### 1.1 Purpose
Specifies the functional and non-functional requirements for NETRA-3.
Audience: developers, integrators, the acceptance test team, and the
customer's technical evaluator.

### 1.2 Definitions

| Term | Meaning |
|---|---|
| ICCC | Integrated Command and Control Centre |
| FRS | Face Recognition System |
| LMS | Light Management System |
| Zone | A calibrated floor area with its own density thresholds |
| Track | A person or object followed across frames with a stable id |
| Incident | One or more correlated events presented as a single alarm |
| Homography | 3×3 image→ground transform enabling metric measurement |
| DPDP | Digital Personal Data Protection Act, 2023 (India) |

### 1.3 Actors

| Actor | Capability |
|---|---|
| Viewer | Read dashboards and history |
| Operator | Acknowledge, dispatch, resolve incidents; command lights and gates |
| Supervisor | All operator rights + FRS enrolment, schedules, clearing emergency lighting |
| Admin | All rights + user management |
| Edge node | Service account: publish events, metrics, health; call FRS identify |
| Field controller | Modbus slave; no API identity of its own |

---

## 2. Functional requirements

### 2.1 Video ingest and detection

| ID | Requirement | Priority |
|---|---|---|
| FR-1.1 | Ingest RTSP H.264/H.265 from 3 cameras concurrently | Must |
| FR-1.2 | Detect persons at ≥ 0.92 recall for subjects ≥ 60 px tall | Must |
| FR-1.3 | Detect backpack, handbag and suitcase classes | Must |
| FR-1.4 | Assign stable track ids across frames (ByteTrack) | Must |
| FR-1.5 | Sustain ≥ 10 FPS aggregate across 3 streams on Orin Nano 8GB | Must |
| FR-1.6 | Reconnect automatically after camera or network loss | Must |
| FR-1.7 | Support TensorRT INT8 engines where available | Should |
| FR-1.8 | Apply privacy masks to configured image regions | Should |

### 2.2 Crowd analytics

| ID | Requirement | Priority |
|---|---|---|
| FR-2.1 | Compute head count per zone at ≥ 1 Hz | Must |
| FR-2.2 | Compute density in persons/m² using the zone homography | Must |
| FR-2.3 | Report zero density and flag the zone when uncalibrated | Must |
| FR-2.4 | Compute mean walking speed in m/s over a rolling window | Must |
| FR-2.5 | Compute dominant flow bearing (0–359°) | Must |
| FR-2.6 | Raise `crowd_density` when density ≥ the zone warn threshold | Must |
| FR-2.7 | Raise `stampede_precursor` only when density ≥ 3.0 p/m² **and** mean speed < 0.25 m/s **and** head count ≥ 15 **and** density is rising over 20 s | Must |
| FR-2.8 | Count tripwire crossings with direction | Must |
| FR-2.9 | Raise `zone_intrusion` on entry to a restricted polygon | Must |
| FR-2.10 | Raise `loitering` after 120 s dwell within a 3 m radius | Should |
| FR-2.11 | Raise `fallen_person` after 3 s of horizontal aspect ratio | Should |
| FR-2.12 | Raise `abandoned_object` after 60 s static with no person within 3 m | Should |

### 2.3 Face recognition

| ID | Requirement | Priority |
|---|---|---|
| FR-3.1 | Disabled by default; enabling requires an explicit config change | Must |
| FR-3.2 | Extract 512-d ArcFace embeddings at the edge | Must |
| FR-3.3 | Transmit only embeddings upstream, never face crops, by default | Must |
| FR-3.4 | Reject faces below 60 px or quality 0.45 | Must |
| FR-3.5 | 1:N search against Qdrant, cosine distance | Must |
| FR-3.6 | Raise `face_match` (high) on a watchlist hit | Must |
| FR-3.7 | Unlock the gate on a staff/VIP match within 1200 ms | Must |
| FR-3.8 | Record **every** probe — hit or miss — for audit | Must |
| FR-3.9 | Require a consent reference for staff, visitor and VIP enrolment | Must |
| FR-3.10 | Support complete biometric erasure on request | Must |
| FR-3.11 | Refuse a gate opening when the subject's consent has expired | Must |

### 2.4 Acoustic detection

| ID | Requirement | Priority |
|---|---|---|
| FR-4.1 | Classify scream, glass break and impact from a 4-mic array | Must |
| FR-4.2 | Require 3 consecutive confirming frames before reporting | Must |
| FR-4.3 | Estimate bearing to ±15° via GCC-PHAT | Should |
| FR-4.4 | Report sound pressure level in dB | Should |
| FR-4.5 | Hold off repeat reports of the same class for 5 s | Must |
| FR-4.6 | Alarm within 400 ms of the acoustic event | Must |

### 2.5 Light management

| ID | Requirement | Priority |
|---|---|---|
| FR-5.1 | Control 4 channels: 3 dimmable 0–100 %, 1 on/off | Must |
| FR-5.2 | Clock-based and solar-relative (sunset/sunrise ± 30 min) schedules | Must |
| FR-5.3 | Per-day-of-week schedule masking | Should |
| FR-5.4 | Manual override from the console | Must |
| FR-5.5 | Force zone lighting to 100 % on high/critical incident dispatch | Must |
| FR-5.6 | Only a supervisor may clear emergency lighting | Must |
| FR-5.7 | Measure per-channel true RMS power | Must |
| FR-5.8 | Flag a fault when commanded on but drawing < 1 W | Must |
| FR-5.9 | Retain relay state across a controller reset | Must |

### 2.6 Access control

| ID | Requirement | Priority |
|---|---|---|
| FR-6.1 | Lock, unlock and hold-open commands | Must |
| FR-6.2 | Bound unlock dwell to 30 s regardless of the commanded value | Must |
| FR-6.3 | Detect forced entry (contact open with no grant) | Must |
| FR-6.4 | Detect propped-open (contact still open after the dwell) | Must |
| FR-6.5 | Latch the forced state until an explicit lock command | Must |
| FR-6.6 | Honour request-to-exit locally, without the command tier | Must |
| FR-6.7 | Revert to the compiled fail mode after 30 s of link loss | Must |
| FR-6.8 | Log every gate decision with reason and, where relevant, subject | Must |

### 2.7 ICCC console

| ID | Requirement | Priority |
|---|---|---|
| FR-7.1 | Live per-zone density, head count, speed and status | Must |
| FR-7.2 | Density time series over selectable windows | Must |
| FR-7.3 | Severity-ordered alarm queue with live updates | Must |
| FR-7.4 | Show the SOP prompt for each alarm | Must |
| FR-7.5 | Acknowledge / dispatch / resolve / mark false positive | Must |
| FR-7.6 | Lighting and gate control panels | Must |
| FR-7.7 | Device health at a glance | Must |
| FR-7.8 | Reconnect the live feed automatically and reconcile on desync | Must |
| FR-7.9 | Never convey status by colour alone | Must |
| FR-7.10 | Offer a table view of every chart | Should |

### 2.8 Agent base

| ID | Requirement | Priority |
|---|---|---|
| FR-8.1 | Run continuously without supervision | Must |
| FR-8.2 | Detect subsystem and device outages | Must |
| FR-8.3 | Distinguish a whole-zone outage from independent device failures | Should |
| FR-8.4 | Re-assert a faulted lamp once before reporting hardware failure | Should |
| FR-8.5 | Detect alarm storms indicating detector mis-tuning | Should |
| FR-8.6 | Detect uncalibrated or implausible density readings | Must |
| FR-8.7 | Restrict every agent to an enumerated action allowlist | Must |
| FR-8.8 | **No agent may take a life-safety action** (unlock a gate, clear emergency lighting, close an incident) | Must |
| FR-8.9 | Record every run to `agent_runs` | Must |
| FR-8.10 | Degrade to deterministic rules when the LLM router is unavailable | Must |

---

## 3. Non-functional requirements

### 3.1 Performance

| ID | Requirement |
|---|---|
| NFR-1.1 | Camera → edge decision ≤ 250 ms |
| NFR-1.2 | Edge → ICCC alarm ≤ 750 ms end to end |
| NFR-1.3 | Acoustic → alarm ≤ 400 ms |
| NFR-1.4 | API p95 latency ≤ 300 ms under nominal load |
| NFR-1.5 | Console renders 50 open incidents without perceptible lag |
| NFR-1.6 | MCU worst-case CPU ≤ 60 % at 80 MHz |

### 3.2 Reliability

| ID | Requirement |
|---|---|
| NFR-2.1 | Zone availability ≥ 99.5 % |
| NFR-2.2 | Command tier availability ≥ 99.9 % |
| NFR-2.3 | Edge buffers ≥ 5000 events through an uplink outage |
| NFR-2.4 | No event loss for outages under 30 minutes |
| NFR-2.5 | All services restart automatically after host reboot |
| NFR-2.6 | MCU watchdog recovers a hung controller within 4 s |

### 3.3 Security

| ID | Requirement |
|---|---|
| NFR-3.1 | All inter-tier traffic over TLS 1.2+ |
| NFR-3.2 | Password hashing with bcrypt |
| NFR-3.3 | JWT access tokens ≤ 30 min |
| NFR-3.4 | Role-based access control on every mutating endpoint |
| NFR-3.5 | Every privileged action written to an append-only audit log |
| NFR-3.6 | No secret in source control |
| NFR-3.7 | Cameras unable to route to the internet or to each other |
| NFR-3.8 | Containers run as non-root |

### 3.4 Privacy

| ID | Requirement |
|---|---|
| NFR-4.1 | FRS off by default |
| NFR-4.2 | Face embeddings, not images, leave the edge by default |
| NFR-4.3 | Consent reference and expiry recorded per non-watchlist subject |
| NFR-4.4 | Complete erasure available on request |
| NFR-4.5 | Retention: 7 days full-rate, 90 days event clips, 30 days face matches |
| NFR-4.6 | Signage disclosing surveillance and FRS at every entrance |

### 3.5 Maintainability and portability

| ID | Requirement |
|---|---|
| NFR-5.1 | Full stack deployable via `docker compose up` |
| NFR-5.2 | Schema versioned in SQL, not generated from the ORM |
| NFR-5.3 | Firmware A/B slots with automatic rollback |
| NFR-5.4 | Structured logging throughout |
| NFR-5.5 | Site simulator allowing full development with no hardware |
| NFR-5.6 | Runs on x86-64 (command tier) and arm64 (edge) |

---

## 4. Constraints

- Field controller must be STM32L476RGT3.
- Command tier runs on a single host; no cluster orchestration.
- Indigenous sourcing preferred wherever a qualified Indian vendor exists.
- Must operate on a network with no inbound internet access.
- Operating environment: 0–50 °C indoor, 0–95 % RH non-condensing.

---

## 5. Assumptions

- Cameras are fixed, not PTZ, in this build.
- Zone floor areas are surveyed and supplied before commissioning.
- Mains supply is 230 V 50 Hz single phase.
- The site has an earth pit below 1 Ω.
- An operator is present at the ICCC during covered hours.

---

## 6. Out of scope for NETRA-3

PTZ auto-slew, video wall controller integration, ANPR, thermal cameras,
multi-site federation, mobile app, gunshot detection (needs a wider dynamic
range front end than this array provides), gait or re-identification across
non-overlapping cameras.

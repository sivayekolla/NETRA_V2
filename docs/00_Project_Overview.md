# NETRA-3 — Project Overview

**Networked Edge Threat Recognition & Analytics**
Indigenous edge-AI crowd safety and public-space monitoring platform
Version 1.0 — 3-camera reference build

---

## 1. Purpose

NETRA detects, classifies and escalates crowd-safety events in real time at
the sensor site. Video never leaves the edge node except as short event
clips; what travels upstream is metadata and alarms.

This document set describes **NETRA-3**, the 3-camera intermediate build. It
is a functionally complete slice of the full NETRA-48 design — every
subsystem is present and working — sized for a single corridor, concourse
and access gate. It is the configuration you deploy for a pilot, a proof of
concept, or a single-entrance venue, and it scales to NETRA-48 by adding
cameras and edge nodes without architectural change.

**Target venues:** metro and railway station concourses, college and campus
entrances, temple corridors, stadium gates, smart-city plazas, industrial
site access points.

---

## 2. Scope of this build

| | NETRA-3 (this build) | NETRA-48 (full design) |
|---|---|---|
| Cameras | 3 | 48 |
| Zones | 3 | 3 (larger) |
| Edge nodes | 1 (Orin Nano 8GB) | 6 (Orin Nano / NX) |
| Acoustic nodes | 1 (4-mic) | 12 (4–8 mic) |
| Field controllers | 1 STM32L476RGT3 | 6 |
| Lighting channels | 4 | 24 |
| Access gates | 1 | 4 |
| Indicative cost | ₹14.1 lakh | ₹1.04 crore |

---

## 3. Subsystems

| Subsystem | What it does |
|---|---|
| **Vision analytics** | Person and object detection, multi-object tracking, metric crowd density, directional flow |
| **FRS** | Face recognition at the access gate: watchlist alerting and staff gate opening |
| **Acoustic** | Scream, glass-break and impact detection with direction of arrival |
| **LMS** | Light Management System — scheduled, manual and incident-driven lighting control with failed-lamp detection |
| **Capacity forecasting** | Site-wide "can the receiving zone absorb this release?" — the largest cohort a gate may pass without any downstream zone breaching a safe density |
| **Access control** | Turnstile control, forced-entry and tailgate detection, request-to-exit |
| **ICCC** | Integrated Command and Control Centre — live dashboard, alarm queue, SOP prompts, case management |
| **Agent base** | Five autonomous agents that keep the deployment healthy 24/7 |

---

## 4. Detected events

**Crowd:** density threshold breach, stampede precursor (density rising +
flow stalled), abnormal flow, counter-flow.

**Behaviour:** loitering, line crossing, restricted-zone intrusion, fallen
person, abandoned object.

**Identity:** watchlist face match, staff/VIP gate authorisation.

**Acoustic:** scream, glass break, impact — each with a bearing estimate.

**Infrastructure:** device offline, enclosure tamper, gate forced, lamp
failure, subsystem degradation.

### The stampede precursor

This is the event the system exists for, and it is worth being precise about
why it is defined the way it is.

A dense crowd is not dangerous. A stationary crowd is not dangerous. What
precedes a crush is **density above threshold, mean walking speed collapsed
toward zero, and density still rising** — people continuing to arrive into a
space nobody can leave. Any one of those signals alone produces constant
false alarms in a working concourse; the conjunction is rare and meaningful.

NETRA-3 fires this only when all four conditions hold: density ≥ 3.0 p/m²,
mean speed < 0.25 m/s, head count ≥ 15, and a positive density trend over a
20-second window.

---

## 5. Three-tier architecture

```
  COMMAND TIER   ICCC console · FastAPI · TimescaleDB · MinIO · Qdrant
                 Mosquitto · Prometheus · Grafana · Agent base
                        │  MQTT/TLS + REST
  EDGE TIER      Jetson Orin Nano: ingest → detect → track → analyse →
                 FRS → publish.  Local ring buffer, store-and-forward.
                        │  RTSP (cameras)         │  RS-485 Modbus (MCU)
  FIELD TIER     CAM-01 flow   CAM-02 density   CAM-03 gate/FRS
                 STM32L476RGT3: mic array · 4 lighting relays · turnstile
```

**Design principles**

- **Edge-first inference.** Detection happens at the sensor. The uplink
  carries events, not video.
- **Fail-soft autonomy.** Every tier keeps working when the one above it is
  unreachable. The edge node buffers; the MCU falls back to its configured
  safe state.
- **Zero trust between tiers.** mTLS on MQTT, JWT on REST, camera VLAN
  cannot route anywhere.
- **Indigenous sourcing** wherever a qualified Indian vendor exists — see
  `04_BOM.csv`. Only the Jetson SoM remains imported.

---

## 6. Performance targets

| Metric | Target |
|---|---|
| Camera → edge decision | ≤ 250 ms |
| Edge → ICCC alarm | ≤ 750 ms end to end |
| Acoustic event → alarm | ≤ 400 ms |
| Gate decision (FRS) | ≤ 1200 ms |
| Detection recall (person, ≥ 60 px) | ≥ 0.92 |
| Density accuracy vs manual count | ± 15 % |
| Zone availability | 99.5 % |
| Command tier availability | 99.9 % |
| Event clip retention | 90 days |

---

## 7. Repository layout

```
netra/
├── backend/     FastAPI command tier
├── edge/        OpenCV + YOLO + ByteTrack + FRS pipeline
├── frontend/    Next.js ICCC console
├── firmware/    STM32L476RGT3 field controller
├── agentbase/   24/7 autonomous maintenance agents
├── db/          Schema and seed data
├── infra/       Mosquitto, Prometheus, Grafana, certs
└── docs/        This document set
```

---

## 8. Document set

| Doc | Contents |
|---|---|
| `00_Project_Overview.md` | This document |
| `01_SRS.md` | Software requirements specification |
| `02_HLD.md` | High-level design |
| `03_LLD.md` | Low-level design |
| `04_BOM.csv` | Costed bill of materials |
| `05_Installation_Manual.md` | Physical and software installation |
| `06_OM_Runbook.md` | Operations and maintenance runbook |
| `07_Acceptance_Test_Procedure.md` | Acceptance tests with pass criteria |
| `08_Project_Plan.md` | Schedule, milestones, resourcing |
| `09_Security_Hardening.md` | Security posture and hardening steps |
| `10_Firmware_Guide.md` | STM32L476RGT3 configuration reference |
| `11_Privacy_and_DPDP_Compliance.md` | Biometric and privacy compliance |
| `12_ICD.md` | Interface control document |

---

## 9. Honest limitations

Stated up front, because a surveillance system oversold is a surveillance
system misused.

- **Density figures are meaningless without calibration.** Each camera needs
  a surveyed homography. Until then the system reports zero density and every
  crowd rule is inert. This is deliberate — a wrong number is worse than no
  number.
- **The acoustic classifier is a cueing device.** Four classes, small model.
  It points a camera at something; it is not evidence.
- **FRS is off by default** and gated behind a documented DPDP assessment.
  See `11_Privacy_and_DPDP_Compliance.md`.
- **Single edge node = single point of failure.** NETRA-3 has no analytics
  redundancy. Cameras keep recording, but analytics stop. NETRA-48 solves
  this with per-zone nodes.
- **Fallen-person and abandoned-object detection are the weakest rules.**
  Expect false positives from people sitting on the floor and from luggage
  set down beside a distracted owner. Both are tuned conservatively and both
  need site-specific threshold work during commissioning.

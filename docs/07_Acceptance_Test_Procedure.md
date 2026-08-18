# NETRA-3 — Acceptance Test Procedure

Version 1.0

Every test states a method and an objective pass criterion. Record actual
values, not just pass/fail — the numbers are the baseline for future
regression.

**Sign-off:** Customer representative ______________ Date __________
**Witnessed by:** Integrator ______________ Date __________

---

## A. Infrastructure

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| A-01 | Service start | `docker compose up -d` from cold | All containers healthy within 120 s | |
| A-02 | Reboot survival | Power-cycle the host | Full stack up within 5 min, no manual step | |
| A-03 | Database schema | Connect and list tables | All tables present, hypertables created | |
| A-04 | TLS on broker | `openssl s_client -connect host:8883` | Valid chain to the site CA, TLS 1.2+ | |
| A-05 | Plaintext blocked | Connect to 1883 from outside the host | Connection refused | |
| A-06 | Camera isolation | From a camera VLAN host, ping 8.8.8.8 | No route | |
| A-07 | Non-root containers | `docker compose exec backend id` | uid ≠ 0 | |

## B. Video and detection

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| B-01 | Stream ingest | Start the edge node | All 3 cameras decoding, no read errors for 10 min | |
| B-02 | Throughput | Read `fps` from health telemetry | ≥ 10 FPS aggregate | |
| B-03 | Detection recall | 20 people walk through, count manually vs detected | ≥ 92 % of subjects ≥ 60 px detected | |
| B-04 | Track stability | One person walks the corridor end to end | Track id stable, ≤ 1 break | |
| B-05 | Camera recovery | Unplug a camera 30 s, replug | Stream resumes within 60 s unattended | |
| B-06 | Object classes | Place a backpack in view | Detected as `backpack` | |

## C. Crowd analytics

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| C-01 | Calibration validity | 10 people in a marked 10 m² area | Density 1.0 ± 0.15 p/m² | |
| C-02 | Head count | Manual count vs reported, 5 samples | Within ± 10 % | |
| C-03 | Uncalibrated guard | Clear the homography for one camera | Zone reports 0 density and is flagged, does **not** report a wrong number | |
| C-04 | Tripwire in | 10 crossings in the positive direction | `flow_in` = 10 ± 1 | |
| C-05 | Tripwire out | 10 crossings in the negative direction | `flow_out` = 10 ± 1 | |
| C-06 | Density alarm | Assemble a crowd above the warn threshold | `crowd_density` medium within 5 s | |
| C-07 | **Stampede precursor** | Dense group, stop moving, keep adding people | `stampede_precursor` critical within 25 s | |
| C-08 | Precursor specificity | Dense group that keeps **moving** | **No** precursor alarm | |
| C-09 | Precursor specificity 2 | Sparse group standing still | **No** precursor alarm | |
| C-10 | Zone intrusion | Enter the restricted polygon | `zone_intrusion` high within 3 s | |
| C-11 | Loitering | Stand within 3 m for 2.5 min | `loitering` low, once only | |
| C-12 | Loitering specificity | Walk slowly through for 2.5 min | **No** loitering alarm | |
| C-13 | Abandoned object | Leave a bag, walk 5 m away, wait 90 s | `abandoned_object` high | |
| C-14 | Abandoned specificity | Set a bag down and stand beside it 90 s | **No** alarm | |
| C-15 | Fallen person | Lie down in view for 10 s | `fallen_person` high within 5 s | |

C-08, C-09, C-12 and C-14 are the tests that matter most. Any detector can
fire; a detector that does not fire on the near-miss cases is the one worth
deploying.

## D. Acoustic

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| D-01 | Scream detection | Play a scream at 90 dB, 3 m | Classified within 400 ms, confidence ≥ 0.70 | |
| D-02 | Glass break | Play a glass-break sample | Correctly classified | |
| D-03 | Ambient rejection | 10 min of normal concourse audio | Zero false alarms | |
| D-04 | Bearing accuracy | Trigger from 0°, 90°, 180°, 270° | Within ± 15° each | |
| D-05 | Holdoff | Two screams 2 s apart | One alarm only | |
| D-06 | SPL reporting | Reference tone at a metered level | Within ± 3 dB | |

## E. Face recognition *(only if FRS is in scope)*

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| E-01 | Disabled default | Fresh install, call `/frs/identify` | HTTP 503 with the DPDP message | |
| E-02 | Consent enforcement | Enrol a staff subject with no `consent_ref` | Rejected 422 | |
| E-03 | Enrolment | Enrol 5 subjects, 3 templates each | All stored, searchable | |
| E-04 | True accept | Each enrolled subject at the gate, 10 attempts | ≥ 95 % matched | |
| E-05 | False accept | 20 non-enrolled subjects | 0 matched | |
| E-06 | Gate opening | Enrolled staff subject at the gate | Unlocks within 1200 ms | |
| E-07 | Watchlist alarm | Enrolled watchlist subject | `face_match` high, gate does **not** open | |
| E-08 | Expired consent | Set consent expiry in the past, present | Gate refuses, reason logged | |
| E-09 | Audit completeness | 20 probes, 5 matches | 20 rows in `face_matches` | |
| E-10 | Erasure | Erase one subject | Templates gone from Qdrant and Postgres; `face_matches` history retained | |
| E-11 | Quality gate | Present a face at 40 px | Rejected, no probe sent | |

## F. Light management

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| F-01 | Channel mapping | Command each channel individually | Correct luminaire responds | |
| F-02 | Dimming | Set 25/50/75/100 % on a dimmable channel | Visible correct steps | |
| F-03 | Metering accuracy | Known load vs reported watts | Within ± 5 % | |
| F-04 | Lamp fault | Disconnect a lamp, leave commanded on | Fault within 2 min, appears in `/lms/faults` | |
| F-05 | Clock schedule | Schedule on 2 min ahead | Lights at the scheduled time ± 60 s | |
| F-06 | Solar schedule | Set sunset−30, check computed time | Matches an independent almanac ± 5 min | |
| F-07 | Emergency escalation | Dispatch a high-severity incident | Zone lighting to 100 %, mode `emergency` | |
| F-08 | Emergency release | Resolve the incident | Returns to auto | |
| F-09 | Operator cannot clear | Operator tries to clear emergency mode | HTTP 403 | |
| F-10 | State retention | Reset the MCU with lights on | Levels restored on boot | |

## G. Access control

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| G-01 | Manual unlock | Console unlock | Strike energises, releases after the dwell | |
| G-02 | Dwell clamp | Command 60 000 ms | Clamped to 30 000 ms | |
| G-03 | Forced entry | Force the leaf while locked | `gate_forced` high | |
| G-04 | Forced latching | After G-03, read the state | Still forced until an explicit lock | |
| G-05 | Propped open | Unlock, hold open past the dwell | `gate_forced` raised | |
| G-06 | Request to exit | Press RTE | Unlocks locally | |
| G-07 | RTE with link down | Disconnect RS-485, press RTE | Still unlocks | |
| G-08 | Link fail-safe | Disconnect RS-485 for 35 s | Reverts to the compiled fail mode | |
| G-09 | Audit | 10 mixed operations | All 10 in `gate_events` with reasons | |

## H. ICCC console

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| H-01 | Login | Valid and invalid credentials | Correct outcomes, identical error text for both failure modes | |
| H-02 | RBAC | Viewer attempts an acknowledge | HTTP 403 | |
| H-03 | Live update | Raise an event | Appears in the queue within 2 s, no reload | |
| H-04 | Severity ordering | Multiple alarms of mixed severity | Critical first | |
| H-05 | SOP display | Open a stampede alarm | SOP-CROWD-01 text shown | |
| H-06 | Lifecycle | Ack → dispatch → resolve | State transitions and persists | |
| H-07 | Reconnect | Restart the backend | Console reconnects and reconciles within 30 s | |
| H-08 | Chart | Select each time range | Correct window, all 3 series, legend present | |
| H-09 | Table view | Toggle the chart to table | Same data, readable | |
| H-10 | No colour-only status | Screenshot in greyscale | Every status still readable via glyph and label | |
| H-11 | Load | 50 open incidents | No perceptible lag | |

## I. Agent base

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| I-01 | Startup | Start with the backend down | Waits, connects when available | |
| I-02 | Offline detection | Unplug a camera | `health` agent finding within 2 min | |
| I-03 | Zone outage | Unplug two devices in one zone | Reports a **zone outage**, not two device tickets | |
| I-04 | Lamp re-assert | Create a lamp fault | Agent re-asserts once, then reports | |
| I-05 | Alarm storm | Inject 25 incidents in 10 min | Storm finding raised | |
| I-06 | Calibration | Clear a homography | Calibration agent flags the zone | |
| I-07 | Action allowlist | Attempt a disallowed action in code | Refused and logged | |
| I-08 | LLM degradation | Unset `OMNIROUT_API_KEY` | Agents still run; summaries absent, findings intact | |
| I-09 | Run recording | Let it run 10 min | `agent_runs` populated for all 5 agents | |

## J. Performance

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| J-01 | Alarm latency | Timestamp at trigger vs console display, 20 samples | p95 ≤ 750 ms | |
| J-02 | Acoustic latency | Sound to alarm, 10 samples | p95 ≤ 400 ms | |
| J-03 | Gate latency | Face presented to strike energised | ≤ 1200 ms | |
| J-04 | API latency | 100 concurrent reads | p95 ≤ 300 ms | |
| J-05 | Edge sustained | 4 hours continuous | No memory growth, FPS stable | |
| J-06 | MCU load | Measure task CPU | ≤ 60 % | |

## K. Resilience

| ID | Test | Method | Pass criterion | Result |
|---|---|---|---|---|
| K-01 | Broker outage | Stop Mosquitto 10 min, generate events | All events arrive after restart, in order | |
| K-02 | Buffer bound | Stop the broker 2 h | Events preserved, metrics dropped, no crash | |
| K-03 | Backend restart | Restart during live traffic | No event loss, console reconnects | |
| K-04 | Database restart | Restart Postgres | Backend recovers without manual intervention | |
| K-05 | MinIO outage | Stop MinIO | Health `degraded`, alarms still flow | |
| K-06 | MCU watchdog | Force a hang | Reset within 4 s, relay state restored | |
| K-07 | Restore | Full restore from backup | Data intact to the backup point | |

---

## Summary

| Section | Tests | Passed | Failed | N/A |
|---|---|---|---|---|
| A Infrastructure | 7 | | | |
| B Video | 6 | | | |
| C Crowd analytics | 15 | | | |
| D Acoustic | 6 | | | |
| E FRS | 11 | | | |
| F LMS | 10 | | | |
| G Access | 9 | | | |
| H Console | 11 | | | |
| I Agents | 9 | | | |
| J Performance | 6 | | | |
| K Resilience | 7 | | | |
| **Total** | **97** | | | |

**Acceptance requires:** all Must-priority tests passed, no open critical
defects, and every C-section specificity test (C-08, C-09, C-12, C-14)
passed.

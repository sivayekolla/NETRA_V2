# NETRA-3 — Project Plan

Version 1.0

---

## 1. Phases

| Phase | Duration | Deliverable |
|---|---|---|
| P0 Survey and design | 2 weeks | Site survey, camera placement study, BOQ, approvals |
| P1 Procurement | 4 weeks | Hardware on site (runs parallel to P2) |
| P2 Software build | 6 weeks | Backend, edge, console, agent base — this repository |
| P3 Firmware and board | 5 weeks | MCU rev B board fabricated, firmware to bring-up complete |
| P4 Model work | 4 weeks | Dataset, annotation, INT8 calibration, acoustic model |
| P5 Integration | 3 weeks | Bench integration of all subsystems |
| P6 Installation | 2 weeks | Physical install, cabling, power |
| P7 Commissioning | 2 weeks | Calibration, tuning, LMS mapping |
| P8 Acceptance | 1 week | 97-test ATP, defect closure |
| P9 Training and handover | 1 week | Operator and admin training, documentation |

**Elapsed schedule: 18 weeks** (phases overlap; see §2).

---

## 2. Schedule

```
Week   1  2  3  4  5  6  7  8  9 10 11 12 13 14 15 16 17 18
P0    ███████
P1        ████████████████
P2        ████████████████████████
P3           ████████████████████
P4                 ████████████████
P5                             ████████████
P6                                   ████████
P7                                         ████████
P8                                               ████
P9                                                  ████
```

**Critical path:** P0 → P1 → P6 → P7 → P8 → P9.

Procurement is the long pole. The turnstile (8–10 week lead) and the custom
MCU board (6 weeks including fabrication and assembly) must be ordered in
week 3 or the whole schedule slips. Software and firmware development have
slack; the hardware does not.

---

## 3. Milestones

| # | Milestone | Week | Exit criterion |
|---|---|---|---|
| M1 | Design frozen | 2 | Survey signed, BOM approved, camera positions agreed |
| M2 | Long-lead ordered | 3 | Turnstile and MCU board POs raised |
| M3 | Software feature complete | 10 | All FRs implemented, simulator demo passes |
| M4 | Board bring-up complete | 11 | Firmware guide §11 checklist passed |
| M5 | Models delivered | 14 | Detection recall ≥ 0.92, acoustic FA rate acceptable |
| M6 | Bench integration | 15 | Full stack working end to end on the bench |
| M7 | Installation complete | 16 | All devices online, cabling certified |
| M8 | Commissioned | 17 | All cameras calibrated and validated |
| M9 | **Accepted** | 18 | ATP passed, no open critical defects |
| M10 | Handover | 18 | Training delivered, site file transferred |

---

## 4. Resourcing

| Role | FTE | Weeks | Phases |
|---|---|---|---|
| Project manager | 0.5 | 18 | All |
| Solution architect | 0.5 | 8 | P0, P2, P5 |
| Backend engineer | 1.0 | 8 | P2, P5 |
| Frontend engineer | 1.0 | 6 | P2 |
| Edge / CV engineer | 1.0 | 10 | P2, P4, P5 |
| ML engineer | 1.0 | 5 | P4 |
| Embedded engineer | 1.0 | 8 | P3, P5 |
| Hardware / PCB engineer | 0.5 | 5 | P3 |
| DevOps | 0.5 | 6 | P2, P6 |
| Field engineer | 1.0 | 5 | P6, P7, P8 |
| Electrician (licensed) | 0.5 | 2 | P6 |
| Technical writer | 0.5 | 4 | P8, P9 |
| QA | 1.0 | 4 | P5, P8 |

Peak concurrency: 6.5 FTE around weeks 10–15.

---

## 5. Dependencies

| Dependency | Owner | Needed by | Risk if late |
|---|---|---|---|
| Site access for survey | Customer | Week 1 | Everything slips |
| Zone floor areas (surveyed) | Customer | Week 2 | Density cannot be computed |
| Electrical drawings | Customer | Week 2 | Lighting circuits cannot be mapped |
| Network VLANs provisioned | Customer IT | Week 15 | Integration blocked |
| Fire strategy for the gate | Customer | Week 8 | `GATE_FAIL_MODE` is compile-time; changing it late means a reflash |
| DPDP sign-off (if FRS) | Customer legal | Week 16 | FRS stays disabled at handover |
| Turnstile delivery | Vendor | Week 14 | Critical path |
| MCU board fabrication | Kaynes / VVDN | Week 11 | Critical path |
| Jetson Orin Nano | Distributor | Week 8 | P4 and P5 blocked |

---

## 6. Risks

| # | Risk | P | I | Mitigation |
|---|---|---|---|---|
| R1 | Jetson supply constrained | M | H | Order week 3; a spare unit is in the BOM; the pipeline runs on x86 + GPU as a fallback |
| R2 | Turnstile lead time overruns | M | H | Order at M2; agree a penalty clause; the gate is the only subsystem that blocks on it |
| R3 | Camera positions unusable (backlight, occlusion) | M | H | Resolve at survey with a test camera on a tripod — not on paper |
| R4 | Calibration inaccurate | M | H | Two-day dedicated calibration in P7; validate against a manual count, not by eye |
| R5 | Detection recall below target on site imagery | M | M | Reserve 2 weeks in P4 for site-specific fine-tuning |
| R6 | Acoustic false positives in a live concourse | **H** | M | Tune confirmation frames and threshold on-site; accept a lower recall for a workable false-alarm rate |
| R7 | Fallen-person / abandoned-object false positives | **H** | M | Known weak rules; tune conservatively; be explicit with the customer that these need a tuning period |
| R8 | DPDP sign-off delayed | M | L | System ships with FRS disabled; enabling it is a config change, not a redeployment |
| R9 | Customer IT delays VLANs | M | M | Escalate at M6; flat-network fallback for bench testing only |
| R10 | RS-485 noise on the 60 m run | L | M | Shielded pair, single-point earth, terminate both ends; scope the bus at commissioning |
| R11 | Scope creep to PTZ / ANPR | M | M | Out of scope is documented in the SRS; changes go through change control |
| R12 | Single edge node fails in service | L | H | Documented limitation; spare node in the AMC; config pulls from the management plane |

R6 and R7 are the two most likely to cause customer dissatisfaction, and both
are tuning problems rather than defects. Set the expectation in P0 that the
first two weeks of live running are a tuning period.

---

## 7. Quality gates

| Gate | When | Criteria |
|---|---|---|
| Code review | Every change | Two approvals, no failing checks |
| Simulator demo | M3 | Full scenario cycle drives the console correctly |
| Firmware bring-up | M4 | All 10 checklist steps pass |
| Model acceptance | M5 | Recall ≥ 0.92; documented false-alarm rate per rule |
| Integration | M6 | End-to-end alarm latency p95 ≤ 750 ms |
| Security review | Week 16 | Hardening checklist complete |
| ATP | M9 | 97 tests, all Must passed, all specificity tests passed |

---

## 8. Change control

Any change to scope, BOM or schedule needs a written change request with
impact analysis, customer approval, and a documentation update. Threshold
tuning during the commissioning window is **not** a change — it is expected
work, and it should be recorded in the site file rather than raised as a CR.

---

## 9. Post-handover

| Period | Activity |
|---|---|
| Weeks 1–2 | Daily check-in; threshold tuning; false-positive review |
| Weeks 3–4 | Weekly check-in |
| Month 2 | First monthly maintenance visit |
| Month 3 | Quarterly review: calibration re-validation, backup restore rehearsal |
| Month 12 | Annual: full re-survey, dependency updates, DPDP review |

AMC year 1 is optional in the BOM at ₹88 000. Given that R6 and R7 are tuning
risks rather than build risks, the first three months of support matter more
to the outcome than the hardware warranty does.

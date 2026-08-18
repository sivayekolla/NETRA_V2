# NETRA — Project Plan and Execution Schedule
Version 1.0 (18 weeks, NETRA-48 reference unit)

## Phase 1 — Definition (Weeks 1-2)
Site survey, camera position drawings with FOV overlays, requirement sign-off on
the SRS, threshold and event catalogue agreed with the venue safety officer.
Deliverables: survey report, approved SRS, BOQ frozen.

## Phase 2 — Design (Weeks 3-5)
HLD and LLD sign-off, IP and VLAN plan, rule schema per camera, model selection
and dataset capture plan, security hardening standard approved.
Deliverables: HLD, LLD, security standard, test plan draft.

## Phase 3 — Procurement (Weeks 4-9, overlapping)
Purchase orders against the BOM, indigenisation certificates collected from each
vendor, factory acceptance on the GPU server and NVR, spares ordered.
Deliverables: asset register, FAT reports, indigenous content statement.

## Phase 4 — Data and Models (Weeks 5-11)
Capture 40-60 hours of venue footage across day, night and peak crowd; annotate
person, fall and abandoned-object classes; train and INT8-calibrate the detector;
collect acoustic samples; validate on a held-out set. Target recall 92%+.
Deliverables: dataset, trained model versions, validation report.

## Phase 5 — Installation (Weeks 10-14)
Cabling and certification, camera and mic mounting, zone cabinets, network
bring-up, command tier build, edge node flashing and enrolment.
Deliverables: cable test reports, as-built drawings, bring-up checklist.

## Phase 6 — Calibration and Integration (Weeks 14-16)
Homography and zone areas, threshold tuning against controlled walkthroughs,
PTZ presets, rule deployment, ICCC map and SOP configuration, SIEM onboarding.
Deliverables: per-camera calibration file, tuned rule set.

## Phase 7 — Acceptance (Weeks 16-18)
Run the full ATP, 72-hour soak, defect closure, operator and admin training,
documentation handover, AMC start.
Deliverables: signed ATP, training records, handover certificate.

## Team
1 project manager, 1 systems architect, 2 AI engineers, 1 embedded engineer,
1 network engineer, 1 security engineer, 1 technical writer, installation crew
of 6 under a site supervisor.

## Key Risks and Mitigation
Jetson SoM lead time — order in Phase 3 with a buffer, qualify Orin NX as an
alternate. Glare and backlighting at entrances — confirm in survey, add WDR
cameras. Crowd threshold disputes — agree numbers with the safety officer in
writing during Phase 1. False alarm fatigue — mandatory tuning window in Phase 6
plus a monthly performance review. Vendor indigenisation claims — collect
certificates before payment.

## Cost Summary
Hardware, software and services indicative total: 88.0 lakh before tax,
103.9 lakh including 18% GST. See 04_BOM.csv for the line items.

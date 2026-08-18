# NETRA — Networked Edge Threat Recognition & Analytics
Indigenous Edge-AI Crowd Safety and Public-Space Surveillance Platform
Version 1.0 — Build Specification

## 1. Purpose
NETRA detects, classifies and escalates crowd-safety events in real time at the
sensor site, sending only metadata and alerts upstream. Target venues: metro and
railway stations, airport terminals, stadium concourses, temple corridors,
smart-city plazas.

## 2. Reference Scale (Design Unit "NETRA-48")
- 48 camera endpoints (24 corridor flow, 16 overhead density, 8 PTZ verification)
- 12 acoustic nodes (MEMS 4-8 mic arrays)
- 6 edge inference nodes (Jetson Orin Nano 8GB / Orin NX 16GB)
- 1 command centre: GPU VMS/analytics server, enterprise NVR, ICCC consoles

## 3. Detected Events
Crowd density and head count per zone, directional flow and counter-flow,
stampede precursor (density rise + flow stall), loitering, line crossing,
intrusion into restricted zone, fallen person, abandoned object,
acoustic events: scream, glass break, gunshot signature, with bearing estimate.

## 4. Three-Tier Architecture
Field Tier   — cameras, mic arrays, PoE injectors, junction boxes
Edge Tier    — Jetson inference nodes, local ring buffer, zone PoE+ switch, UPS
Command Tier — L3 core, GPU VMS/analytics, NVR RAID-6, ICCC video wall, SIEM

Design principles: edge-first inference, fail-soft autonomy per zone (each edge
node keeps running and buffering if the uplink drops), zero-trust mTLS between
tiers, indigenous sourcing wherever a qualified Indian vendor exists.

## 5. Data Flow
Camera RTSP/H.265 -> zone PoE+ switch -> Jetson node (decode, detect, track,
analytics) -> event JSON + 10 s pre/post clip -> MQTT over TLS -> VMS event bus
-> ICCC alarm console + PTZ auto-slew to flagged zone -> operator verification
-> incident record. Full-rate video goes separately to the NVR for archive.

## 6. Latency and Availability Budget
Camera to edge decision: <= 250 ms. Edge to ICCC alarm: <= 750 ms end to end.
PTZ on-target: <= 3 s. Zone availability 99.5%, command centre 99.9%.
Archive retention 30 days full rate, 90 days event clips.

## 7. Deliverables in This Package
01_SRS.md, 02_HLD.md, 03_LLD.md, 04_BOM.csv, 05_Installation_Manual.md,
06_OM_Runbook.md, 07_Acceptance_Test_Procedure.md, 08_Project_Plan.md,
09_Security_Hardening.md

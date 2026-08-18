# NETRA — Software Requirements Specification (SRS)
Version 1.0

## 1. Scope
Software of the NETRA edge analytics nodes, the VMS/analytics server, the ICCC
operator application and the device management plane.

## 2. Actors
Operator, Supervisor, System Administrator, Maintenance Technician,
External systems (city ICCC, PA system, SMS/email gateway).

## 3. Functional Requirements
FR-01 Ingest H.265/H.264 RTSP from up to 10 cameras per edge node.
FR-02 Run person detection at >= 12 FPS per stream at 1080p on the edge node.
FR-03 Maintain multi-object tracks with stable IDs across occlusion up to 2 s.
FR-04 Compute per-zone head count and density (persons/m^2) each second.
FR-05 Compute directional flow vectors and detect counter-flow above threshold.
FR-06 Raise STAMPEDE_RISK when density > D1 and mean speed < V1 for T1 seconds.
FR-07 Detect line crossing, restricted-zone intrusion, loitering, fallen person,
      abandoned object, with per-zone configurable rules.
FR-08 Classify acoustic events (scream, glass break, gunshot) and estimate
      bearing from the mic array; fuse with the nearest camera zone.
FR-09 Publish every event as signed JSON over MQTT/TLS with 10 s pre/post clip.
FR-10 Auto-slew the nearest PTZ to the flagged zone preset and start recording.
FR-11 Buffer events and clips locally for >= 24 h when the uplink is down and
      replay them in order on reconnect.
FR-12 VMS shall present a GIS map, live wall, alarm queue, and case management.
FR-13 Operator shall acknowledge, escalate, or dismiss each alarm with reason.
FR-14 Provide immutable audit log of all operator and admin actions.
FR-15 Provide OTA model and firmware update with A/B partitions and rollback.
FR-16 Health telemetry per node: CPU, GPU, thermal, disk, stream state, FPS.
FR-17 Role-based access control with four roles and per-camera visibility rules.
FR-18 Privacy mode: configurable face and licence-plate blurring in exports.

## 4. Non-Functional Requirements
NFR-01 Edge decision latency <= 250 ms; alarm to console <= 750 ms.
NFR-02 False alarm rate <= 1 per camera per 24 h after tuning.
NFR-03 Detection recall >= 92% for persons at 3-25 m, day and IR night.
NFR-04 Node uptime 99.5%; watchdog restart of any failed pipeline within 30 s.
NFR-05 Operating range 0-50 C at the edge enclosure, IP66 field housings.
NFR-06 All data in transit TLS 1.3; archive at rest encrypted (LUKS/BitLocker).
NFR-07 Horizontal scale to 512 cameras per command centre without redesign.
NFR-08 No dependency on any public cloud service for core operation.
NFR-09 Software stack fully reproducible from a signed offline package.

## 5. Interfaces
ONVIF Profile S/T for cameras and PTZ, RTSP for media, MQTT 3.1.1 over TLS for
events, REST/JSON for configuration, WebSocket for live alarm push,
SNMPv3 and syslog for infrastructure, ONVIF Profile G for NVR playback.

## 6. Constraints and Assumptions
Structured PoE cabling available; single-mode fibre between zones and core;
mains with DG backup at command centre; spectrum-free wired design only.

## 7. Acceptance Criteria
Every FR demonstrated in the ATP; NFR-01 to NFR-04 measured over a 72 h soak.

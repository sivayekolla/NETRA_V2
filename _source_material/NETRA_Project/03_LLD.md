# NETRA — Low Level Design (LLD)
Version 1.0

## 1. Edge Pipeline Detail
Per stream: rtspsrc -> rtph265depay -> nvv4l2decoder -> nvstreammux (batch 8,
width 1920 height 1080) -> nvinfer (primary detector, INT8) -> nvtracker
(ByteTrack) -> analytics probe -> nvmsgconv -> nvmsgbroker (MQTT).
Batch timeout 40 ms. Frame drop policy: drop-on-latency, never queue past 3.

## 2. Models
Detector: YOLOv8s, 640x640, INT8 TensorRT, calibrated on 5000 venue frames.
Head/density: CSRNet-lite regression head for crowds above 30 persons/frame,
switched in when detector count saturates.
Pose (fallen person): RTMPose-t on cropped tracks only, max 4 crops/frame.
Abandoned object: background subtraction + static-blob persistence > 120 s.
Audio: log-mel 64 bins, 1D-CNN 4 layers, 3 classes + background, 0.96 s window,
bearing by GCC-PHAT across the 4-mic array, +/- 10 degrees accuracy.
All models retrainable from the venue dataset; versioned in the model registry.

## 3. Rule Engine Schema (per camera, YAML)
```
camera_id: ZA-COR-04
homography: [[...3x3...]]
zones:
  - id: Z1
    polygon: [[x,y],...]
    area_m2: 42.5
    rules:
      - type: density
        d1_persons_per_m2: 4.0
        v1_m_per_s: 0.3
        t1_seconds: 8
        severity: HIGH
      - type: counterflow
        primary_heading_deg: 90
        tolerance_deg: 45
        min_tracks: 5
        severity: MEDIUM
      - type: line_cross
        line: [[x1,y1],[x2,y2]]
        direction: both
        severity: LOW
```

## 4. Event JSON
```
{
 "event_id":"uuid","node":"ZA-EDGE-01","camera":"ZA-COR-04","zone":"Z1",
 "type":"STAMPEDE_RISK","severity":"HIGH","ts":"2026-07-31T22:58:03.412Z",
 "metrics":{"density":4.6,"count":193,"mean_speed":0.21},
 "media":{"clip":"minio://netra/clips/uuid.mp4","snap":"...jpg"},
 "ptz_action":{"device":"ZA-PTZ-02","preset":7},
 "sig":"ed25519:base64"
}
```
Topic: netra/<site>/<zone>/events. QoS 1. Retained: false.

## 5. Data Model (Postgres/Timescale)
tables: sites, zones, devices, edge_nodes, events (hypertable, 90 d retention),
incidents, incident_events, operator_actions, audit_log, model_versions,
device_health (hypertable, 30 d), config_revisions.

## 6. Storage Layout
NVR: RAID-6, one volume per zone, 30-day circular recording, ONVIF Profile G.
MinIO: bucket netra/clips with 90-day lifecycle, object lock on incident clips.

## 7. Failure Handling
Stream dead > 10 s -> reconnect with backoff, raise CAMERA_DOWN.
Inference process crash -> systemd restart, raise NODE_DEGRADED.
MQTT down -> local SQLite spool, forward in order, cap 24 h then oldest-first drop.
Disk > 85% -> purge non-incident clips first, then alert.
Thermal > 85 C on Jetson -> reduce FPS to 8 and alert.

## 8. IP Plan (per zone, example Zone A)
V10 cameras 10.10.1.0/24, V20 edge 10.10.2.0/24, V30 mgmt 10.10.3.0/24,
core loopbacks 10.10.0.0/29, NTP and PKI at 10.10.0.10, MQTT broker 10.10.0.20.

## 9. Naming Convention
<ZONE>-<TYPE>-<NN>: ZA-COR-04 corridor cam, ZA-OVH-02 overhead, ZA-PTZ-01,
ZA-MIC-03, ZA-EDGE-01, ZA-SW-01.

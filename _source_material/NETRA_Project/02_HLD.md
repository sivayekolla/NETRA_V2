# NETRA — High Level Design (HLD)
Version 1.0

## 1. Topology
```
        ICCC / COMMAND CENTRE
  GPU VMS+Analytics | NVR RAID-6 | Video wall | SIEM | NTP/PKI
                |  2 x 10G fibre, LACP
        L3 CORE SWITCH (redundant pair, VRRP)
                |  10G fibre per zone
   ZONE A            ZONE B            ZONE C
 PoE+ switch       PoE+ switch       PoE+ switch
 Jetson x2         Jetson x2         Jetson x2
 8 flow cams       8 flow cams       8 flow cams
 6 overhead        6 overhead        4 overhead
 3 PTZ             3 PTZ             2 PTZ
 4 mic arrays      4 mic arrays      4 mic arrays
 1 kVA UPS         1 kVA UPS         1 kVA UPS
```
Each zone is an isolated VLAN trio: V10 cameras, V20 edge, V30 management.
Cameras cannot route to the internet or to each other; only the edge node and
NVR may reach them.

## 2. Edge Node Software Stack
L4T / JetPack (Ubuntu base) -> Docker with nvidia runtime ->
- ingest: GStreamer/DeepStream, NVDEC hardware decode, 10 streams max
- detect: YOLOv8s or RT-DETR-R18, INT8 TensorRT engine
- track: ByteTrack with Kalman smoothing, per-zone homography for metric density
- analytics: density map, flow field, rule engine (YAML rules per camera)
- audio: 1D-CNN / YAMNet-lite classifier + GCC-PHAT bearing estimation
- publisher: MQTT/TLS client, ring buffer on NVMe, store-and-forward
- agent: health telemetry, OTA updater (A/B), remote log shipper

## 3. Command Tier Software
VMS core (Network Optix Nx Witness or an indigenous VMS such as an Indian OEM
build) for media, recording and playback; analytics aggregation service that
correlates multi-camera events into single incidents; ICCC front end with GIS
map, alarm queue, case management, SOP prompts; Keycloak for identity; Postgres
+ TimescaleDB for events; MinIO for clip objects; Grafana + Prometheus for ops;
Wazuh/ELK for SIEM.

## 4. Sizing (NETRA-48)
Video bitrate: 4MP H.265 at 15 FPS ~ 4 Mbps average per camera.
48 cameras -> 192 Mbps ingest; per-zone uplink 10G is ample.
Archive 30 days: 192 Mbps x 86400 x 30 / 8 = ~62 TB usable -> 8 x 16 TB in
RAID-6 = 96 TB raw, ~80 TB usable. Add 10 TB for event clips.
Inference: Orin Nano 8GB handles 8 x 1080p at 12-15 FPS with INT8 YOLOv8s;
Orin NX 16GB used where 10 streams or dual models are needed.
PoE: 48 cameras x 9 W avg = 432 W; PTZ with heater 30 W each; budget 802.3at
switches at 370 W per 24-port unit, two per zone.
Power per zone: 2 Jetsons 40 W + switch 450 W + misc = ~550 W, 1 kVA UPS gives
15 min; command centre 3 kVA online UPS + DG.

## 5. Redundancy
Dual core switches with VRRP, dual PSU on the GPU server, RAID-6 with hot spare,
edge nodes are stateless beyond config so a spare unit can be swapped in
under 15 minutes by pulling config from the management plane.

## 6. Indigenisation Strategy
Cameras and NVR from Indian OEMs (CP PLUS/Aditya, Matrix Comsec, Sparsh CCTV,
Prama), switches from Matrix or Sparsh, racks and enclosures locally fabricated,
UPS from Vertiv India/Uniline, servers assembled by Netweb or VVDN, and the
analytics software written in-house. Only the Jetson SoM and GPU cards remain
imported; Jetson carrier boards are sourced from an Indian ODM.

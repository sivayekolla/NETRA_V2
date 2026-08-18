# NETRA-3 — Installation Manual

Version 1.0

---

## 1. Prerequisites

**Command tier host:** 8-core x86-64, 32 GB RAM, 2 TB NVMe, Ubuntu 22.04 LTS,
Docker Engine 24+ with the compose plugin.

**Edge node:** Jetson Orin Nano 8GB, JetPack 6, 256 GB NVMe, Docker with the
nvidia runtime.

**Tools:** crimping kit, cable tester, laptop with ONVIF Device Manager,
multimeter, clamp meter, laser distance measure, ST-LINK v3, tripod.

---

## 2. Physical installation

### 2.1 Camera mounting

| Camera | Zone | Height | Tilt | Note |
|---|---|---|---|---|
| CAM-01 | Entry corridor | 3.0–3.5 m | 25–30° down | Along the corridor axis, not across it |
| CAM-02 | Concourse | 4.5–6.0 m | 45–60° down | Overhead; steeper is better for density |
| CAM-03 | Gate | 2.2–2.5 m | 10–15° down | Face height, facing approaching subjects |

Rules that decide whether the analytics work at all:

- **Never point a camera into a window or doorway.** Backlight destroys both
  detection and face recognition. CAM-03 has WDR for exactly this, but WDR
  mitigates the problem — it does not remove it.
- **Overhead cameras must see the floor.** CAM-02's density figure comes from
  where feet touch the ground; if the floor is occluded by signage or ducting
  across a third of the frame, that third contributes nothing.
- **Fix everything rigidly.** A camera that drifts 2° invalidates its
  homography, and every density number it produces afterwards is wrong. Use
  thread lock on the mount bolts.
- **Keep the horizon out of frame** where possible. Points near the vanishing
  line project to near-infinity on the ground plane.

### 2.2 Cabling

Cat6 UTP, camera → PoE switch, 90 m maximum. Terminate T568B both ends. Test
every run with a certifier and keep the results — they are the first thing
you will want when a camera flaps intermittently six months later.

Surge arrestors in every junction box. Any run that leaves the building needs
one at both ends.

### 2.3 STM32 controller

Mount MCU-01 in its IP65 enclosure near the gate, within 3 m of the turnstile
controller.

| Connection | Terminal | Notes |
|---|---|---|
| 12 V DC in | J1 | From the PoE splitter or a local PSU |
| RS-485 A / B | J2 | Shielded twisted pair to the edge node, shield earthed **at one end only** |
| Relay 1–4 | J3–J6 | 230 V lighting circuits — isolate before wiring |
| CT 1–4 | J7 | Clamp around the **live** conductor of each lighting circuit |
| Mains sense | J8 | Via the isolation transformer, never a direct tap |
| Gate strike | J9 | 12 V, check polarity |
| Door contact | J10 | Normally closed |
| RTE button | J11 | Normally open |
| Mic array | J12 | 6-way to MIC-01, keep under 2 m |

> **230 V work must be done by a licensed electrician.** Isolate, lock off
> and prove dead before opening any lighting circuit.

Earth the shield at the edge-node end only. Earthing both ends creates a
ground loop that will inject noise into the RS-485 pair and produce
intermittent CRC failures that are very hard to diagnose.

### 2.4 Microphone array

Mount the pod at 2.5–3 m, horizontal, unobstructed, at least 2 m from any
HVAC diffuser. Note its orientation — **bearing is reported relative to the
pod's own north mark**, and if you do not write down which way it faces the
bearing numbers are unusable.

---

## 3. Network configuration

```
V10  Cameras          192.168.10.0/24
V20  Edge + MCU       192.168.20.0/24
V30  Command tier     192.168.30.0/24
```

| Device | Address |
|---|---|
| CAM-01 / 02 / 03 | 192.168.10.11 / .12 / .13 |
| EDGE-01 | 192.168.20.10 |
| Command tier | 192.168.30.10 |
| ICCC workstation | 192.168.30.20 |

Switch ACLs:

```
permit V20 → V10   (edge pulls RTSP)
permit V20 → V30   (edge publishes)
permit V30 → V20   (console and SSH)
deny   V10 → any   (cameras talk to nobody)
deny   any → internet from V10, V20
```

Camera hardening, on every unit: change the default password, disable UPnP,
disable ONVIF discovery once configured, set NTP to the command-tier host,
disable the cloud/P2P service.

---

## 4. Command tier deployment

```bash
git clone <repo> netra && cd netra

cp .env.example .env
$EDITOR .env          # replace every CHANGEME

./infra/scripts/bootstrap.sh    # generates certs + MQTT password file

docker compose up -d
docker compose ps
docker compose logs -f backend
```

Verify:

```bash
curl -s localhost:8000/api/v1/health | jq
```

Then open http://localhost:3000 and sign in with the bootstrap admin
credentials from `.env`.

**Immediately after first login:** create named accounts for each operator
and disable the bootstrap admin. A shared admin login makes the audit log
worthless.

---

## 5. Edge node deployment

```bash
# On the Jetson
sudo nvpmodel -m 0 && sudo jetson_clocks    # full performance mode

cd netra/edge
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Export the TensorRT INT8 engine — roughly 3x the PyTorch throughput
python tools/export_engine.py --weights models/yolov8s.pt --int8

$EDITOR config/edge.yaml    # camera RTSP URLs, MQTT credentials, API password

python -m netra_edge.main --config config/edge.yaml
```

Install as a service:

```bash
sudo cp deploy/netra-edge.service /etc/systemd/system/
sudo systemctl enable --now netra-edge
```

---

## 6. Camera calibration — **mandatory**

Until this is done every camera reports zero density and every crowd rule is
inert. The system flags uncalibrated zones rather than reporting a plausible
wrong number, but that only helps if someone acts on the flag.

For each camera:

1. Mark four points on the floor forming a rectangle of known dimensions —
   3 m × 4 m works well. Use tape and a laser measure.
2. Record the real-world coordinates in metres, origin at one corner.
3. Capture a frame and note the pixel coordinates of the same four points.
4. Compute the homography:

   ```bash
   python tools/calibrate.py --camera CAM-01 \
     --image-points  "320,880 1600,880 1580,1240 340,1240" \
     --world-points  "0,0 4,0 4,3 0,3" \
     --write-db
   ```

5. Validate: place ten people in a known 10 m² area. Reported density should
   read 1.0 ± 0.15 p/m². If it does not, the point correspondence is wrong —
   redo it rather than adjusting the threshold.

Repeat for all three cameras. Record the four point pairs in the site file;
you will need them again after any camera is knocked or replaced.

---

## 7. Firmware flashing

```bash
cd firmware
make
st-info --probe                 # confirm the part is detected
make flash                      # writes slot A at 0x08008000
```

Then work through the bring-up checklist in `10_Firmware_Guide.md` §11 in
order. Do not skip ahead — each step depends on the one before it.

---

## 8. LMS commissioning

1. Confirm each relay drives the correct luminaire — write level 100 to one
   channel at a time and watch which light comes on. Mis-mapped channels are
   the most common LMS commissioning error.
2. With a known load, check the reported wattage is within ±5 %.
3. Set the site latitude and longitude in `.env` (`SITE_LAT`, `SITE_LON`) —
   the solar scheduler is wrong everywhere else otherwise.
4. Create schedules in the console, then force an evaluation:
   `POST /api/v1/lms/schedules/evaluate`.
5. Test emergency escalation: dispatch a high-severity incident in a zone and
   confirm that zone's lighting goes to 100 %.

---

## 9. FRS commissioning — only if in scope

**Do not enable FRS until `11_Privacy_and_DPDP_Compliance.md` has been
completed and signed off.** It is off by default for a reason.

Once approved:

1. Set `FRS_ENABLED=true` and restart the backend.
2. Enrol subjects with a recorded consent reference. 3–5 templates each,
   varying pose and lighting.
3. Tune `FRS_MATCH_THRESHOLD`. Start at 0.42. Measure the false accept rate
   against a held-out set before going live — an FRS tuned by feel is an FRS
   that will let the wrong person through a gate.
4. Put up signage at every entrance disclosing that face recognition is in
   use, before the first live match.

---

## 10. Handover checklist

- [ ] All three cameras streaming, focused, correctly framed
- [ ] All three cameras calibrated and validated against a manual count
- [ ] Edge node running as a service, survives a reboot
- [ ] Command tier running, survives a reboot
- [ ] MQTT TLS working; plaintext 1883 blocked at the firewall
- [ ] Named operator accounts created; bootstrap admin disabled
- [ ] All four lighting channels mapped and metering within ±5 %
- [ ] Solar schedule configured with the correct site coordinates
- [ ] Gate lock, unlock, forced and RTE all tested
- [ ] Tamper switch tested
- [ ] Acoustic bearing tested from four directions
- [ ] Agent base running, `agent_runs` populating
- [ ] Grafana dashboards reachable
- [ ] Backup job configured and one restore rehearsed
- [ ] Acceptance tests in `07_Acceptance_Test_Procedure.md` passed and signed
- [ ] Operator training delivered
- [ ] Site file handed over: IPs, calibration points, credentials location,
      escalation contacts

# NETRA — Installation and Commissioning Manual
Version 1.0

## 1. Pre-Installation
Confirm site survey drawings, camera positions with field of view overlays,
cable routes, earth pit readings under 1 ohm, mains availability at each zone
cabinet, and a locked, air-conditioned room for the command tier.
Unpack and serial-record every device against the asset register.

## 2. Field Installation
1. Mount corridor cameras at 3.0-3.5 m, tilt 15-20 degrees, along the flow axis.
2. Mount overhead density cameras at 4-6 m, looking straight down or fisheye
   centred on the zone; avoid direct luminaire glare in frame.
3. Mount PTZ units at 4-5 m on a rigid bracket, clear of any obstruction through
   the full pan sweep; fit the heater and surge arrestor.
4. Mount mic pods 3-4 m up, at least 2 m from HVAC outlets and PA speakers.
5. Terminate Cat6 in the junction box, test every link with a certifier and file
   the report (permanent link, Cat6 pass, length under 90 m).
6. Label both ends of every cable with the naming convention.

## 3. Zone Cabinet
Rack the PoE+ switches, edge node, UPS and patch panel. Bond the rack to the
isolated earth. Fit the thermostat fan. Verify PoE budget headroom above 20%.

## 4. Network Bring-up
Load the switch configs (VLANs V10/V20/V30, 802.1X, DHCP snooping, LACP uplinks).
Bring up the VRRP pair on the core. Verify fibre loss budget with an OTDR.
Assign static addresses per the IP plan; register every device in DNS.

## 5. Command Tier Bring-up
Rack the GPU server, NVR, UPS and console workstations.
Install the OS from the signed offline image, then deploy the stack:
docker compose up on the netra-core bundle (Postgres, MinIO, MQTT broker,
Keycloak, VMS, analytics aggregator, ICCC front end, Prometheus, Grafana, Wazuh).
Create the site, zones and device records; import the camera list.

## 6. Edge Node Bring-up
Flash the JetPack image, enrol the device key, pull the netra-edge container set,
apply the per-node config, then verify: all streams up, FPS at target, GPU
utilisation under 80%, thermals under 75 C, MQTT connected.

## 7. Calibration
For each camera compute the ground-plane homography using four measured floor
points; enter the real-world distances. Draw zone polygons and enter zone area
in square metres. Set the primary flow heading per corridor. Tune density
thresholds against a controlled walkthrough with a known number of people.
Set PTZ presets for every zone and map zone to preset in the rule file.
Calibrate the mic array with a reference impulse from three known bearings.

## 8. Documentation Handover
As-built drawings, cable test reports, IP and asset register, credential vault
handover, config backup, model versions, training records, warranty documents.

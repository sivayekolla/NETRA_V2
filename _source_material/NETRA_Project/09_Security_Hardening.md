# NETRA — Security Hardening Standard
Version 1.0

## 1. Network
Cameras and mic nodes on isolated VLANs with no default gateway to the internet.
Private VLAN edge isolation so camera-to-camera traffic is dropped.
Only edge node, NVR and management jump host may open sessions to cameras.
802.1X port authentication on all access switch ports; MAC pinning as fallback.
DHCP snooping, ARP inspection, BPDU guard, storm control on all access ports.
Egress firewall default deny; explicit allow for NTP, syslog, MQTT, updates.
Management plane reachable only through a bastion with MFA.

## 2. Devices
Change all default camera credentials; unique 20-character passwords in a vault.
Disable UPnP, P2P cloud, Telnet, unused ONVIF users, and the audio-out channel.
Firmware only from vendor-signed images, verified by hash before flashing.
NTP from the local stratum-2 server; time drift alerts beyond 500 ms.

## 3. Edge Nodes
Secure boot and disk encryption where the SoM supports it.
Read-only root filesystem with an overlay; containers run non-root, no host net.
A/B partitions for OTA; signature verified with an offline release key.
Ed25519 device identity key in the TPM or secure element; mTLS to the broker.
Fail2ban and SSH key-only access on a non-standard port, disabled in production.

## 4. Command Tier
Keycloak SSO with four roles: Operator, Supervisor, Admin, Auditor.
MFA mandatory for Admin and remote access. Session timeout 15 minutes.
Postgres and MinIO on an internal network only, TLS enforced, at-rest encryption.
Immutable audit log shipped to the SIEM within 5 seconds; object lock on
incident clips so evidence cannot be altered or deleted before retention expiry.
Daily encrypted config backups, weekly restore test, offline copy monthly.

## 5. Privacy and Compliance
Purpose-limited retention: 30 days raw, 90 days incident evidence, then erased.
Face and plate blurring on all exports unless a Supervisor authorises otherwise
with a recorded reason. Signage at every monitored entrance.
Access to exports logged and reviewed monthly.
Alignment with DPDP Act 2023 principles, IS 16910 for CCTV, and MeitY/STQC
guidance for public-space surveillance procurement.

## 6. Verification
Quarterly vulnerability scan of all devices, annual third-party penetration test,
firmware currency report monthly, credential rotation every 180 days.

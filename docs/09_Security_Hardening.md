# NETRA-3 — Security Hardening

Version 1.0

---

## 1. Threat model

| Threat | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Compromised IP camera used as a pivot | **High** | High | Camera VLAN cannot route anywhere; assume a camera will be owned |
| Default camera credentials | High | High | Changed at commissioning; verified in ATP |
| MQTT event injection (fake alarms, or suppressing real ones) | Medium | High | TLS + authentication; client certs recommended |
| Stolen operator credentials | Medium | High | Bcrypt, 30-min tokens, RBAC, audit log |
| Unauthorised gate opening | Medium | **Critical** | Operator role required, every command audited, dwell clamped in firmware |
| Biometric database exfiltration | Low | **Critical** | Separate store, off by default, encrypted backups |
| RS-485 injection at the gate | Low | High | Physical: conduit inside the secure perimeter. **Unauthenticated by design — see §7** |
| Ransomware on the command tier | Medium | High | Off-host backups, tested restore |
| Insider misuse of FRS | Medium | High | Audit log, monthly review, supervisor-only enrolment |
| Supply-chain compromise in dependencies | Low | High | Pinned versions, quarterly review |

The first row drives more design decisions than any other. IP cameras are
among the most-compromised device classes on any building network, and their
firmware is frequently unpatched for years. The architecture assumes one will
be compromised and is arranged so that owning it yields nothing: no route to
the internet, no route to another camera, no route to the command tier.

---

## 2. Network

```
V10 Cameras       192.168.10.0/24
V20 Edge + MCU    192.168.20.0/24
V30 Command tier  192.168.30.0/24
```

```
permit V20 → V10 tcp 554,80    (RTSP pull, ONVIF)
permit V20 → V30 tcp 8883,8000 (publish, API)
permit V30 → V20 tcp 22        (admin, from the jump host only)
permit V30 → V20 tcp 8000      (console)
deny   V10 → any
deny   V10,V20 → internet
```

- Disable unused switch ports.
- Enable DHCP snooping and dynamic ARP inspection.
- Port security: one MAC per camera port. An unplugged camera replaced with a
  laptop should shut the port.
- No wireless anywhere in the video path.

---

## 3. Camera hardening

On every unit, at commissioning:

- [ ] Change the default admin password to a unique 20+ character value
- [ ] Create a read-only account for the edge node; do not use admin
- [ ] Disable UPnP
- [ ] Disable the cloud / P2P service (this is the one that phones home)
- [ ] Disable ONVIF discovery after configuration
- [ ] Disable unused protocols: telnet, FTP, SNMPv1/v2c, multicast
- [ ] Set NTP to the command-tier host
- [ ] Update firmware to the vendor's current release
- [ ] Enable HTTPS on the camera's own web UI
- [ ] Record the firmware version in the site file

---

## 4. Transport security

| Channel | Protection |
|---|---|
| Camera → edge | RTSP over the isolated VLAN. RTSPS where the camera supports it |
| Edge → broker | TLS 1.2+, site CA, username/password |
| Edge → API | HTTPS at the reverse proxy, JWT bearer |
| Console → API | HTTPS, JWT |
| Console → WebSocket | WSS, token validated before the socket is accepted |
| MCU → edge | RS-485, **unauthenticated** — see §7 |
| Backups | Encrypted at rest, stored off-host |

Generate the site CA and broker certificate with
`./infra/scripts/bootstrap.sh`. A self-signed site CA is the correct choice
for a closed network — there is no public trust chain worth joining, and
pinning your own CA on every device is stronger than trusting the world's.

**Production step not yet enabled:** `require_certificate true` in
`mosquitto.conf`. Issue a client certificate per field device and turn it on.
A stolen username and password should not be enough to inject events into the
alarm bus.

---

## 5. Application security

### Authentication
- Bcrypt password hashing
- Access tokens 30 min, refresh 7 days
- Identical error text and comparable work for "no such user" and "wrong
  password", so a caller cannot enumerate accounts
- Bootstrap admin disabled after named accounts are created

### Authorisation

| Role | Rank | Can |
|---|---|---|
| viewer | 0 | Read |
| operator | 1 | + acknowledge, dispatch, resolve, command lights and gates |
| supervisor | 2 | + FRS enrolment, schedules, clear emergency lighting |
| admin | 3 | + user management |

Two deliberate role choices:

- Clearing **emergency lighting** needs supervisor, not operator. An operator
  clearing it mid-incident would darken a zone responders are still in.
- **No agent** can unlock a gate, clear emergency lighting or close an
  incident, regardless of role. Those are human decisions.

### Input validation
Pydantic on every endpoint. Embeddings checked for NaN and infinity — a
crafted embedding full of NaNs would otherwise make every distance
comparison return false and silently disable watchlist matching.

### Audit
Append-only `audit_log`: actor, action, object, detail, IP, timestamp.
Written for every login, every incident transition, every gate and lighting
command, every FRS enrolment and erasure, every user change.

---

## 6. Container and host

- All containers run as uid 10001, never root
- Certificate mounts are read-only
- No host networking, no privileged containers
- Pinned image tags — no `:latest` in production
- Host: unattended-security-upgrades on, SSH key-only, root login disabled,
  UFW default deny inbound
- Secrets in `.env`, mode 0600, never committed. `.env.example` carries only
  `CHANGEME` placeholders

For production, move secrets out of `.env` into Docker secrets or a vault.
The current arrangement is adequate for a single-host pilot and is not
adequate for a fleet.

---

## 7. Known weaknesses

Stated plainly, because an undocumented weakness is worse than a documented
one.

### RS-485 Modbus is unauthenticated

Modbus RTU has no authentication, no encryption and no replay protection.
Anyone with physical access to the twisted pair between the edge node and
MCU-01 can command the gate open.

**Current mitigation is physical only:** the cable runs in conduit inside the
secure perimeter, and the gate's dwell is clamped to 30 s in firmware so even
a successful injection cannot hold the turnstile open indefinitely.

**Planned fix (rev C):** an ATECC608 secure element on the controller board
and HMAC-signed commands with a rolling counter.

This is an accepted risk for NETRA-3, not an oversight. It should be
explicitly accepted in writing by the customer.

### No hardware root of trust on the MCU
Firmware is not signed. Someone with SWD access to the board can read and
replace it. The enclosure tamper switch detects opening, but detection is not
prevention.

### Single-host command tier
No HA. A host failure is a full outage until it is restored.

### Self-signed CA
Requires manual trust on every client. That is the intended posture for a
closed network, but it means certificate rotation is a manual site visit.

### Dependency surface
The edge node pulls in PyTorch, Ultralytics and InsightFace — a large
transitive tree. Pinned, but large. Review quarterly.

---

## 8. Incident response

| Phase | Actions |
|---|---|
| **Detect** | Prometheus alerts, agent findings, audit log anomalies |
| **Contain** | Isolate the affected VLAN. Revoke tokens by rotating `JWT_SECRET`. Disable the compromised account. |
| **Eradicate** | Rebuild from a known-good image. Rotate every credential and certificate. |
| **Recover** | Restore from a pre-incident backup. Verify integrity before going live. |
| **Review** | Written post-incident report within 5 working days. |

**If biometric data is involved:** DPDP breach notification to the Data
Protection Board and to affected principals. See
`11_Privacy_and_DPDP_Compliance.md` §5.

Rotating `JWT_SECRET` invalidates every issued token immediately. It is the
fastest containment lever available and should be the first action on any
suspected credential compromise.

---

## 9. Hardening checklist

- [ ] Every `CHANGEME` in `.env` replaced
- [ ] `JWT_SECRET` from `openssl rand -hex 32`
- [ ] Bootstrap admin disabled after named accounts exist
- [ ] All camera default passwords changed
- [ ] Camera cloud/P2P services disabled
- [ ] VLANs and ACLs configured and verified
- [ ] MQTT plaintext port 1883 blocked at the firewall
- [ ] TLS certificates generated and distributed
- [ ] `require_certificate true` planned or enabled
- [ ] Reverse proxy with a valid certificate in front of the API
- [ ] Backups running, encrypted, off-host
- [ ] Restore rehearsed
- [ ] Host auto-updates enabled
- [ ] SSH key-only, root login disabled
- [ ] Audit log review scheduled monthly
- [ ] RS-485 weakness formally accepted in writing
- [ ] DPDP assessment complete if FRS is in scope

# NETRA-3 — Operations & Maintenance Runbook

Version 1.0

---

## 1. Daily operator checks

| Check | Where | Good |
|---|---|---|
| System status tile | ICCC header | `OK`, all subsystems up |
| Devices online | KPI row | 6/6 |
| Live feed indicator | ICCC header | Green, "connected" |
| Zone status | Zone cards | No zone showing "No data" |
| Open alarms | Alarm queue | Nothing high/critical unacknowledged |

Any zone reading "No data" means that camera or the edge pipeline has
stopped. Treat it as an outage, not a quiet period.

---

## 2. Standard operating procedures

Each alarm carries its SOP key; the console shows the text inline.

| SOP | Trigger | Actions |
|---|---|---|
| **SOP-CROWD-01** | Stampede precursor | Halt inbound flow at the entry. Open all egress routes. Make a hold announcement. Dispatch marshals. Escalate to the venue manager. Do not wait for a second confirmation — this alarm is tuned to be rare. |
| **SOP-CROWD-02** | Density threshold | Monitor. Position a marshal. Prepare to meter entry if it keeps rising. |
| **SOP-MED-01** | Fallen person | Dispatch first aid. Confirm on camera first — this rule has a known false-positive rate from people sitting on the floor. |
| **SOP-SEC-01** | Watchlist match | Do not approach. Track on camera. Notify the security supervisor. Log the sighting. **Treat the match as a lead, not an identification.** |
| **SOP-SEC-02** | Scream / glass break | Slew to the reported bearing. Dispatch the nearest guard. Review the pre-roll clip. |
| **SOP-SEC-03** | Abandoned object | Cordon 10 m. Do not touch. Attempt to trace the owner from the clip. Escalate to disposal protocol if unclaimed after 15 min. |
| **SOP-SEC-04** | Gate forced | Lock the gate. Dispatch a guard. Pull the gate log for the last 5 minutes. |
| **SOP-SEC-05** | Zone intrusion | Verify on camera before dispatching — check for authorised maintenance first. |
| **SOP-MNT-01** | Device offline | Check the switch port LED and the UPS. Escalate to the network team after 10 minutes. |
| **SOP-MNT-02** | Tamper | Physically inspect the enclosure. Preserve the timestamp. |

### SOP-CROWD-03 · Metering a gate release

Before opening a gate to a waiting crowd, use **Capacity & release** in the
console. Full model reference in `18_Crowd_Capacity_Model.md`.

1. **Read the outlook first.** It projects the next five minutes with nothing
   released. If it reads `Breach forecast`, do not open anything — the site is
   already heading over a ceiling on its own.
2. **Enter the cohort and the window** — how many people, over how long. Then
   read the verdict:

| Verdict | Do this |
|---|---|
| **Safe to release** | Open as planned. |
| **Release a smaller cohort** | Open for the figure shown under *Release at most*, or hold the rate at or below the persons/second beneath it. |
| **Hold the gate** | Do not open. A zone is already over its ceiling; adding people will slow its drain, not speed it. |

3. **Meter rather than refuse.** The same cohort is frequently safe over four
   minutes when it breaches over thirty seconds. Try a longer window before
   turning people away — the panel's window buttons re-forecast instantly.
4. **Watch for the "still outside the gate" warning.** A verdict can be `safe`
   for everyone who gets through while thousands remain outside. That queue is a
   hazard the model does not see. Give it a marshal.

**`Unknown` is not an all-clear.** It means a zone reported no metric and was
projected as empty. Rows read `—` and the forecast is refused outright for a
zone whose occupancy is unknown. Fix the camera (§4 "Zone shows No data")
before deciding anything from this panel.

**The model does not know about anything you have not told it.** Reported
throughput assumes the clear widths and exits in the configured topology. A
propped-open door it does not know about, or a barrier moved across a corridor
it thinks is 2.4 m wide, both make its numbers wrong. Report layout changes to
whoever maintains `zone_links`.

**If the panel says "Topology not surveyed", treat every figure as indicative.**
It means the widths and areas were never measured on site, so the arithmetic is
correct over inputs that may not be. The recommended cohort also carries *from
unsurveyed dimensions* for the same reason. Escalate for a survey rather than
building a habit around the numbers.

Every forecast is recorded in the audit log with its verdict and recommended
cohort. If you open a gate against the advice, note why in the incident — the
comparison between what was advised and what was done is how the thresholds get
corrected.

---

## 3. Alarm handling workflow

```
new → acknowledge → dispatch → resolve
                 └→ false positive
```

Acknowledge within **60 seconds** for high and critical. The incident agent
raises its own alarm when a high/critical sits unacknowledged for 5 minutes.

Mark false positives honestly. The false-positive rate per rule is the input
to threshold tuning; resolving a false alarm as "resolved" instead poisons
that data and the rule never gets fixed.

---

## 4. Common faults

### Zone shows "No data"

1. Is the camera online in the device panel?
2. `docker logs netra-edge` on the Jetson — look for read failures.
3. Can you pull the RTSP stream directly? `ffplay rtsp://...`
4. Check the PoE port LED and the switch's power budget.
5. Restart the edge service: `sudo systemctl restart netra-edge`.

### Density reads zero but people are visible

The camera is uncalibrated, or the calibration was lost. The calibration
agent flags this explicitly. Re-run `tools/calibrate.py` — see
`05_Installation_Manual.md` §6.

### Density reads implausibly high (> 8 p/m²)

Bad homography, almost always from the camera being knocked. Re-survey the
four floor points. Do **not** raise the threshold to silence it.

### Alarm storm

The incident agent flags this at 20+ incidents in 10 minutes. Check the
breakdown in the finding. A storm of one kind means that rule's threshold is
wrong for this site; a storm across kinds usually means a camera moved.

### Lamp reported faulty but visibly lit

CT clamped around the wrong conductor, or around both live and neutral (which
cancels). Re-clamp around live only. Verify against a clamp meter.

### Gate will not unlock from the console

1. Is MQTT connected? Check the health endpoint.
2. Is MCU-01 online?
3. `mbpoll -a 1 -b 115200 -t 4 -r 0x0120 /dev/ttyUSB0` — read the gate state.
4. If the state is 2 (forced), the state is latched. Send an explicit lock
   command to clear it, then unlock.

### Console shows stale data

Look for a `desync` in the browser console. The client should refetch
automatically. If not, reload. Persistent desync means the backend is
overloaded — check API latency in Grafana.

### FRS returns 503

Either `FRS_ENABLED` is false, or Qdrant is down. Check
`/api/v1/health/full`.

---

## 5. Maintenance schedule

| Interval | Task |
|---|---|
| **Daily** | Operator checks (§1). Review overnight alarms. |
| **Weekly** | Verify backups completed. Review false-positive rate per rule. Check disk headroom. |
| **Monthly** | Clean camera domes. Verify all lighting channels. Test the gate RTE. Review the audit log. Check UPS battery health. |
| **Quarterly** | Re-validate one camera's calibration against a manual count. Test acoustic bearing. Rehearse a restore from backup. Review user accounts and remove leavers. |
| **Annually** | Full calibration re-survey. Replace UPS batteries at 3 years. Firmware and dependency update cycle. Full DR rehearsal. Review the DPDP assessment. |

---

## 6. Backup and restore

### Backup

```bash
# Database — nightly, retain 30 days
docker exec netra-postgres-1 pg_dump -U netra -Fc netra \
  > /backup/netra-$(date +%F).dump

# Object store — weekly
docker run --rm --network netra_default \
  -v /backup:/backup minio/mc \
  mirror --overwrite minio/netra-clips /backup/clips

# Config — on every change
tar czf /backup/config-$(date +%F).tgz .env infra/certs edge/config
```

Store `.env` and `infra/certs` encrypted and off-host. They are the keys to
the whole system.

### Restore

```bash
docker compose down
docker volume rm netra_pgdata
docker compose up -d postgres
sleep 20
docker exec -i netra-postgres-1 pg_restore -U netra -d netra --clean < backup.dump
docker compose up -d
```

**Rehearse this quarterly.** An untested backup is a hypothesis.

---

## 7. Health endpoints

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/health` | Liveness — for the load balancer |
| `GET /api/v1/health/full` | Every subsystem, device counts, open incidents |
| `GET /metrics` | Prometheus |
| `GET /api/v1/lms/faults` | Currently faulted fixtures |

Status semantics: `ok` = everything up. `degraded` = a non-critical subsystem
is down or a device is offline; the console still works. `down` = the
database is unreachable, which means nothing works.

---

## 8. Log locations

| Component | Command |
|---|---|
| Backend | `docker compose logs -f backend` |
| Frontend | `docker compose logs -f frontend` |
| Agents | `docker compose logs -f agentbase` |
| Broker | `docker compose logs -f mosquitto` |
| Edge | `journalctl -u netra-edge -f` (on the Jetson) |
| MCU | Read Modbus registers; no serial console in production |
| Audit | `SELECT * FROM audit_log ORDER BY at DESC LIMIT 100;` |
| Agent history | `SELECT * FROM agent_runs ORDER BY started_at DESC LIMIT 50;` |

---

## 9. Escalation

| Level | Trigger | Contact |
|---|---|---|
| L1 | Single device offline, single false alarm | Site operator |
| L2 | Zone outage, repeated false alarms, gate fault | Site engineer |
| L3 | Command tier down, data loss, security incident | Platform team |
| L4 | Crowd incident with injury, confirmed breach | Venue management + police |

---

## 10. Tuning guidance

Change one threshold at a time and observe for at least a week. Record every
change with the reason — six months later nobody remembers why a threshold is
where it is.

| Symptom | Adjust | In |
|---|---|---|
| Density alarms too frequent | `density_warn` per zone | `zones` table |
| Precursor never fires | `stampede.density_threshold` | `edge.yaml` |
| Loitering fires on queues | `loitering.dwell_seconds` up, `radius_m` down | `edge.yaml` |
| Abandoned object false positives | `min_person_distance_m` up | `edge.yaml` |
| Fallen person false positives | `aspect_ratio` up, `confirm_seconds` up | `edge.yaml` |
| Acoustic false positives | `AUDIO_CONF_THRESHOLD` up, `AUDIO_CONFIRM_FRAMES` up | `netra_config.h`, needs a reflash |
| FRS false accepts | `FRS_MATCH_THRESHOLD` **down** (stricter) | `.env` |

Note the direction on the last one: the threshold is a *distance*, so lower
is stricter.

# NETRA — Operations and Maintenance Runbook
Version 1.0

## 1. Daily
Check the ops dashboard: all cameras up, all edge nodes green, FPS at target,
disk usage under 80%, UPS on mains, no unacknowledged alarms older than 15 min.
Review the previous 24 h false-alarm list and tag misfires for tuning.

## 2. Weekly
Verify recording continuity by spot-playing three random cameras.
Confirm backup job success and run one config restore into the staging node.
Check PTZ full sweep and preset accuracy. Clean lens covers on flagged units.

## 3. Monthly
Firmware and OS patch review, credential rotation queue, thermal report,
storage growth trend, model performance report (recall, false alarms per camera),
UPS battery self-test, earth resistance spot check.

## 4. Quarterly
Vulnerability scan, disaster-recovery drill (fail the core switch, fail the GPU
server), model retraining with newly annotated venue footage, operator refresher.

## 5. Incident Response Playbooks
CAMERA_DOWN: check switch port and PoE, then patch, then camera PSU; swap after
30 min of no link. Raise a spare from the 10% spares pool.
NODE_DEGRADED: read container logs, restart the pipeline, check thermals; if the
node fails twice in 24 h, swap the unit and restore config from the manager.
STORAGE_FULL: confirm lifecycle policy is running, purge non-incident clips,
never delete object-locked evidence.
UPLINK_DOWN: confirm the edge spool is filling and clips are buffered; restore
fibre; verify the spool drains in order and event count reconciles.
FALSE_ALARM_STORM: raise thresholds temporarily for the affected zone, record the
change in the config revision log, retune within 48 h.
EVIDENCE_REQUEST: Supervisor approves, export with privacy blurring unless a
lawful request says otherwise, log the export with case number and recipient.

## 6. Spares Policy
10% of each camera type, one edge node, one PoE+ switch, one HDD, one UPS module,
one PTZ, held on site with quarterly power-on checks.

## 7. Service Levels
Priority 1 (command centre or zone down): respond 30 min, restore 4 h.
Priority 2 (single camera or node): respond 4 h, restore 24 h.
Priority 3 (cosmetic or reporting): next scheduled visit.

## 8. Change Control
All configuration changes through the config revision system with reviewer
approval; every change carries a rollback note and is testable in staging first.

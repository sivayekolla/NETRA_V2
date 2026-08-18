# NETRA — Acceptance Test Procedure (ATP)
Version 1.0

Each test records: expected result, observed result, pass/fail, witness sign-off.

## A. Infrastructure
A1 Cable certification report for all 48 links, Cat6 permanent link pass.
A2 Fibre loss within budget on every zone uplink (OTDR trace attached).
A3 Earth resistance under 1 ohm at every rack.
A4 PoE budget headroom above 20% with all devices powered and PTZ heaters on.
A5 Pull mains at a zone: UPS carries the load for 30 minutes, no stream loss.
A6 Fail one core switch: VRRP failover, streams recover within 5 seconds.

## B. Devices
B1 Every camera reachable, correct name, correct time within 500 ms of NTP.
B2 Night IR image usable at 25 m on every corridor camera.
B3 PTZ reaches every preset within 3 seconds and auto-tracking engages.
B4 Mic array bearing accuracy within 10 degrees from three test positions.
B5 Default credentials removed; Telnet, UPnP and cloud P2P confirmed disabled.

## C. Edge Analytics
C1 Per-node stream count at target FPS for 60 minutes, GPU under 80%.
C2 Person detection recall at least 92% on the 500-frame witnessed test clip.
C3 Head count within 10% of a manual count in a 100-person walkthrough.
C4 Density alarm fires within 8 seconds of a staged crowd above threshold.
C5 Counter-flow alarm fires when 5 volunteers walk against the primary heading.
C6 Line crossing, restricted-zone intrusion and loitering each fire correctly.
C7 Fallen-person alarm fires within 10 seconds of a staged fall.
C8 Abandoned object alarm fires at the configured dwell time.
C9 Acoustic scream and glass-break test samples classified correctly, 8 of 10.
C10 Edge decision latency measured at or under 250 ms (timestamped frames).

## D. End to End
D1 Alarm reaches the ICCC console within 750 ms of the edge decision.
D2 PTZ auto-slews to the flagged zone and records; clip attached to the event.
D3 Operator acknowledge, escalate and dismiss all recorded in the audit log.
D4 Multi-camera correlation merges the same incident into one case.
D5 Export with privacy blurring works and is logged with the case number.

## E. Resilience
E1 Cut the zone uplink for 30 minutes: events spool locally, then replay in
   order with zero loss on reconnect.
E2 Kill the inference container: watchdog restarts it within 30 seconds.
E3 Pull a disk from the NVR: RAID-6 degrades, alert raised, rebuild completes.
E4 Restore the full configuration onto a spare edge node within 15 minutes.

## F. Security
F1 Camera VLAN cannot reach the internet or another camera (attempt logged).
F2 Unauthorised port: 802.1X denies access.
F3 Admin login without MFA is refused.
F4 Vulnerability scan report shows no critical or high findings open.
F5 Attempt to delete an object-locked incident clip fails and is logged.

## G. Soak and Handover
G1 72-hour soak: uptime at or above 99.5% per zone, false alarms at or under
   1 per camera per 24 hours, no memory growth beyond 5% on any node.
G2 Documentation set complete, operator and admin training delivered and signed.
G3 Spares delivered, asset register and credential vault handed over.

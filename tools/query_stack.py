"""Query the running command tier and print an operator-style summary.

    python tools/query_stack.py

Talks to the live API over HTTP the same way the console does, so what it
prints is what an operator would see. Read-only.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://localhost:8000/api/v1"
EMAIL = "admin@netra.io"
PASSWORD = "Netra2026"

RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def call(path: str, token: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        BASE + path,
        data=data,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
        method="POST" if data else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        print(f"  HTTP {exc.code} on {path}: {exc.read()[:200].decode()}")
        return None


def header(text: str) -> None:
    print(f"\n{'=' * 78}\n  {text}\n{'=' * 78}")


def main() -> int:
    health = call("/health")
    if health is None:
        print("Command tier is not reachable on :8000 — is the stack up?")
        return 1

    token = (call("/auth/login", body={"email": EMAIL, "password": PASSWORD}) or {}).get(
        "access_token"
    )
    if not token:
        print("Login failed.")
        return 1

    header(f"NETRA-3 COMMAND TIER  ·  site {health['site']}  ·  v{health['version']}")
    full = call("/health/full", token) or {}
    for key in ("database", "mqtt", "object_store", "vector_store"):
        print(f"  {key:<16} {'up' if full.get(key) else 'DOWN'}")
    print(f"  {'devices':<16} {full.get('devices_online')}/{full.get('devices_total')} online")
    print(f"  {'open incidents':<16} {full.get('open_incidents')}")

    header("LIVE ZONES")
    print(f"  {'ZONE':<14}{'STATUS':<10}{'HEADS':>6}{'DENSITY':>9}{'SPEED':>8}"
          f"{'IN':>5}{'OUT':>5}")
    for zone in call("/zones/live", token) or []:
        print(f"  {zone['code']:<14}{zone['status']:<10}{zone['head_count']:>6}"
              f"{zone['density']:>9.3f}"
              f"{(zone['mean_speed'] or 0):>8.2f}"
              f"{zone['flow_in']:>5}{zone['flow_out']:>5}")

    header("DEVICES")
    for device in call("/devices", token) or []:
        print(f"  {device['id']:<10}{device['kind']:<12}{device['state']:<10}"
              f"zone {device.get('zone_id')}")

    incidents = call("/incidents?limit=100", token) or []
    header(f"INCIDENT QUEUE  ({len(incidents)} incidents)")
    print(f"  {'SEVERITY':<10}{'STATE':<8}{'ZONE':>5}{'EVTS':>6}  {'SOP':<14}TITLE")
    for incident in sorted(
        incidents, key=lambda i: (RANK.get(i["severity"], 9), i["opened_at"])
    ):
        print(f"  {incident['severity']:<10}{incident['state']:<8}"
              f"{str(incident.get('zone_id') or '-'):>5}"
              f"{incident['event_count']:>6}  "
              f"{str(incident.get('sop_key') or '-'):<14}"
              f"{incident['title'][:40]}")

    by_kind: dict[str, int] = {}
    zero = 0
    for incident in incidents:
        by_kind[incident["kind"]] = by_kind.get(incident["kind"], 0) + 1
        if incident["event_count"] == 0:
            zero += 1

    header("SUMMARY")
    print(f"  incident kinds seen      {len(by_kind)}")
    for kind, count in sorted(by_kind.items()):
        print(f"    {kind:<24}{count}")
    print(f"\n  total events folded      {sum(i['event_count'] for i in incidents)}")
    print(f"  incidents at 0 events    {zero}"
          f"{'   <-- D-21 regression' if zero else '   (D-21 fix holding)'}")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

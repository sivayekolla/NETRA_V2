"""End-to-end smoke test against a running command tier.

    python tools/smoke_test.py [--simulate 90] [--base http://localhost:8000]

Brings no infrastructure up itself — `docker compose up -d` first. Drives the
simulator, then asserts the whole ingest chain worked: MQTT → backend →
Postgres → API, plus the console serving and the auth contract holding.

Exists because static review of this repository found 8 defects and actually
running it found 5 more, every one of them in a path this script exercises
inside 90 seconds. Each assertion below is a regression guard for a specific
defect, named in the check title.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((PASS if ok else FAIL, name, detail))
    print(f"  [{PASS if ok else FAIL}] {name}" + (f" — {detail}" if detail else ""))
    return ok


def call(base: str, path: str, token: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"{base}/api/v1{path}",
        data=data,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
        method="POST" if data else "GET",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read())


def status_of(url: str, method: str = "GET", body: dict | None = None) -> int:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:
        return 0


def wait_for(base: str, timeout: int) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if call(base, "/health").get("status") == "ok":
                return True
        except Exception:
            pass
        time.sleep(3)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    parser.add_argument("--console", default="http://localhost:3000")
    parser.add_argument("--email", default="admin@netra.io")
    parser.add_argument("--password", default="Netra2026")
    parser.add_argument("--mqtt-host", default="localhost")
    parser.add_argument("--mqtt-password", default="netra_local_mqtt_pw")
    parser.add_argument("--simulate", type=int, default=90,
                        help="seconds to run the simulator")
    parser.add_argument("--boot-timeout", type=int, default=180)
    args = parser.parse_args()

    print("─" * 70)
    print("  NETRA-3 SMOKE TEST")
    print("─" * 70)

    print("\n1 · Command tier")
    if not check("backend reachable", wait_for(args.base, args.boot_timeout),
                 f"waited up to {args.boot_timeout}s"):
        return 1

    health = call(args.base, "/health/full")
    for subsystem in ("database", "mqtt", "object_store", "vector_store"):
        check(f"{subsystem} up", bool(health.get(subsystem)))

    print("\n2 · Auth")
    # D-02: a .local bootstrap address can never authenticate.
    tokens = call(args.base, "/auth/login",
                  body={"email": args.email, "password": args.password})
    token = tokens.get("access_token")
    check("login succeeds (D-02)", bool(token))
    if not token:
        return 1

    refresh_token = tokens.get("refresh_token")
    check("login returns a refresh token", bool(refresh_token))

    # D-22: the refresh token was stored and never spent, logging the console
    # out every 30 minutes.
    refreshed = call(args.base, "/auth/refresh",
                     body={"refresh_token": refresh_token})
    check("refresh token is redeemable (D-22)", bool(refreshed.get("access_token")))

    # D-23: taken as a bare `str`, the token became a query parameter and was
    # written into every access log. The body form must be the only one.
    query_form = status_of(
        f"{args.base}/api/v1/auth/refresh?refresh_token={refresh_token}",
        method="POST",
    )
    check("refresh rejects the query-string form (D-23)", query_form == 422,
          f"HTTP {query_form}, want 422")

    print("\n3 · Topology seeded")
    zones = call(args.base, "/zones/live", token)
    check("three zones present", len(zones) == 3, f"got {len(zones)}")
    devices = call(args.base, "/devices", token)
    check("six devices seeded", len(devices) == 6, f"got {len(devices)}")

    print(f"\n4 · Ingest — running the simulator for {args.simulate}s")
    # D-20: on Windows the Proactor loop cannot host an MQTT client, so this
    # is also the guard that the edge entry points still start at all.
    simulator = subprocess.Popen(
        [sys.executable, "-m", "netra_edge.simulator",
         "--host", args.mqtt_host, "--port", "1883",
         "--username", "netra_edge", "--password", args.mqtt_password],
        cwd=REPO / "edge",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        time.sleep(min(args.simulate, 20))
        alive = simulator.poll() is None
        if not check("simulator stays connected (D-20)", alive):
            print((simulator.stdout.read() if simulator.stdout else "")[:1500])
            return 1
        time.sleep(max(0, args.simulate - 20))
    finally:
        simulator.terminate()
        try:
            simulator.wait(timeout=15)
        except subprocess.TimeoutExpired:
            simulator.kill()

    print("\n5 · The chain delivered")
    zones = call(args.base, "/zones/live", token)
    live = [z for z in zones if z["status"] != "stale"]
    check("zones report fresh metrics", len(live) == 3,
          f"{len(live)}/3 fresh")
    check("head counts are non-zero",
          any(z["head_count"] > 0 for z in zones),
          f"max {max((z['head_count'] for z in zones), default=0)}")

    health = call(args.base, "/health/full")
    check("devices came online", health.get("devices_online", 0) >= 2,
          f"{health.get('devices_online')}/{health.get('devices_total')}")

    incidents = call(args.base, "/incidents?limit=100", token)
    check("incidents were opened", len(incidents) > 0, f"{len(incidents)} open")

    # D-21: the AFTER INSERT trigger never saw incident_id, so the first event
    # of every incident went uncounted and single-event incidents read zero.
    zero = [i for i in incidents if i["event_count"] == 0]
    check("every incident counts its events (D-21)", not zero,
          f"{len(zero)} at zero" if zero else f"{len(incidents)} all ≥1")

    kinds = {i["kind"] for i in incidents}
    check("more than one detection kind fired", len(kinds) >= 2,
          ", ".join(sorted(kinds)))

    sop = [i for i in incidents if i["severity"] in ("high", "critical")
           and not i["sop_key"]]
    check("high/critical incidents carry an SOP", not sop,
          f"{len(sop)} missing" if sop else "")

    print("\n6 · Console")
    console = status_of(args.console)
    check("console serves", console == 200, f"HTTP {console}")

    failures = [r for r in results if r[0] == FAIL]
    print("\n" + "─" * 70)
    print(f"  {len(results) - len(failures)}/{len(results)} checks passed")
    if failures:
        print("\n  FAILED:")
        for _, name, detail in failures:
            print(f"    · {name}" + (f" — {detail}" if detail else ""))
    print("─" * 70)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

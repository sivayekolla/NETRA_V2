"""Drive the ICCC console in a real browser and screenshot the dashboard.

    python tools/shoot_console.py [--out _shots]

Uses Playwright against the locally installed Edge (`channel="msedge"`), so
there is no 130 MB Chromium download. Logs in with the bootstrap admin from
.env, waits for the live zone poll to land, and writes PNGs.

This drives the app the way an operator does — real browser, real login, real
WebSocket — rather than asserting against the API the console happens to call.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

URL = "http://localhost:3000"
EMAIL = "admin@netra.io"
PASSWORD = "Netra2026"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("_shots"))
    parser.add_argument("--channel", default="msedge",
                        help="browser channel: msedge, chrome, or '' for bundled")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        launch: dict = {"headless": True}
        if args.channel:
            launch["channel"] = args.channel
        try:
            browser = p.chromium.launch(**launch)
        except Exception as exc:
            print(f"could not launch channel={args.channel!r}: {exc}")
            print("retrying with the bundled browser…")
            browser = p.chromium.launch(headless=True)

        page = browser.new_page(viewport={"width": 1680, "height": 1050},
                                device_scale_factor=2)

        errors: list[str] = []
        page.on("console", lambda m: errors.append(f"[{m.type}] {m.text}")
                if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"[pageerror] {e}"))

        print(f"→ {URL}")
        page.goto(URL, wait_until="networkidle", timeout=45_000)

        # Unauthenticated hits redirect to /login.
        if "/login" in page.url or page.query_selector("input[type=email]"):
            print("→ login form")
            page.fill("input[type=email]", EMAIL)
            page.fill("input[type=password]", PASSWORD)
            page.screenshot(path=str(args.out / "01-login.png"))
            page.click("button[type=submit]")
            page.wait_for_url(lambda u: "/login" not in u, timeout=30_000)

        print("→ dashboard, waiting for the zone poll")
        # ZONE_POLL_MS is 2 s and SLOW_POLL_MS is 15 s, so give the slow
        # tranche (devices, fixtures, gates, health) time to arrive too.
        page.wait_for_timeout(18_000)

        title = page.title()
        text = page.inner_text("body")
        print(f"→ title: {title!r}")
        print(f"→ body: {len(text)} chars")

        page.screenshot(path=str(args.out / "02-dashboard.png"))
        page.screenshot(path=str(args.out / "03-dashboard-full.png"),
                        full_page=True)

        if errors:
            print(f"\n{len(errors)} console error(s):")
            for line in errors[:12]:
                print(f"   {line}")
        else:
            print("\nno console errors")

        # A blank frame is a failed launch, not a screenshot. Say so.
        if len(text.strip()) < 200:
            print("\nWARNING: the page rendered almost no text — check the app")

        browser.close()

    for shot in sorted(args.out.glob("*.png")):
        print(f"  wrote {shot}  ({shot.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

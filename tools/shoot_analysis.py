"""Screenshot the recorded-video analysis panel, with a report open."""

from __future__ import annotations

import sys
from pathlib import Path

URL = "http://localhost:3000"
OUT = Path("_shots")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="msedge")
        page = browser.new_page(
            viewport={"width": 1500, "height": 1300}, device_scale_factor=2
        )
        page.goto(URL, wait_until="networkidle", timeout=45_000)
        page.fill("input[type=email]", "admin@netra.io")
        page.fill("input[type=password]", "Netra2026")
        page.click("button[type=submit]")
        page.wait_for_url(lambda u: "/login" not in u, timeout=30_000)
        page.wait_for_timeout(6_000)

        panel = (
            page.locator(".card")
            .filter(has=page.get_by_text("Recorded video analysis"))
            .first
        )
        panel.scroll_into_view_if_needed()
        page.wait_for_timeout(800)
        panel.screenshot(path=str(OUT / "06-analysis-idle.png"))
        print("→ upload panel")

        # Open the finished report.
        page.click("text=NETRA_overview.mp4")
        page.wait_for_selector("text=Calibration:", timeout=15_000)
        page.wait_for_timeout(1_200)
        panel.scroll_into_view_if_needed()
        page.wait_for_timeout(500)
        panel.screenshot(path=str(OUT / "07-analysis-report.png"))
        print("→ report")
        print(panel.inner_text().replace("\n", " | ")[:700])

        browser.close()

    for shot in sorted(OUT.glob("0[67]-*.png")):
        print(f"  wrote {shot} ({shot.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

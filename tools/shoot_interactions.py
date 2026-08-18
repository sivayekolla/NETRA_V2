"""Drive the console's two new interactions and screenshot each.

    python tools/shoot_interactions.py

Clicks a camera tile to open the live-feed modal, and expands a zone card's
threshold sliders. Both are things a screenshot of the dashboard cannot show.
"""

from __future__ import annotations

import sys
from pathlib import Path

URL = "http://localhost:3000"
EMAIL = "admin@netra.io"
PASSWORD = "Netra2026"
OUT = Path("_shots")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="msedge")
        page = browser.new_page(
            viewport={"width": 1500, "height": 950}, device_scale_factor=2
        )

        page.goto(URL, wait_until="networkidle", timeout=45_000)
        page.fill("input[type=email]", EMAIL)
        page.fill("input[type=password]", PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(lambda u: "/login" not in u, timeout=30_000)
        page.wait_for_timeout(16_000)  # let the slow poll land devices

        # ── Camera modal ────────────────────────────────────────
        page.click("text=View live feed")
        page.wait_for_selector("[role=dialog]", timeout=10_000)
        # The stream points at a field IP that will not resolve from here, so
        # give the <img> time to fail and the modal to render its error state.
        page.wait_for_timeout(4_000)
        page.screenshot(path=str(OUT / "04-camera-modal.png"))
        print("→ camera modal")
        print(page.inner_text("[role=dialog]").replace("\n", " | ")[:420])

        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        gone = page.query_selector("[role=dialog]") is None
        print(f"→ Escape closes the modal: {gone}")

        # ── Threshold sliders ───────────────────────────────────
        page.click("text=Adjust thresholds >> nth=1")
        page.wait_for_timeout(900)
        sliders = page.query_selector_all("input[type=range].slider")
        print(f"→ threshold sliders visible: {len(sliders)}")

        # Screenshot the card that actually contains the sliders. Matching on
        # the zone name instead picks up the KPI tile, which also prints
        # "Main Concourse" as its peak-density status label.
        card = (
            page.locator(".card")
            .filter(has=page.locator("input[type=range].slider"))
            .first
        )
        card.scroll_into_view_if_needed()
        page.wait_for_timeout(500)
        card.screenshot(path=str(OUT / "05-threshold-sliders.png"))
        print("→ threshold sliders")
        print(card.inner_text().replace("\n", " | ")[:300])

        browser.close()

    for shot in sorted(OUT.glob("0[45]-*.png")):
        print(f"  wrote {shot} ({shot.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

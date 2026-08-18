"""Drive the capacity panel in a real browser, assert it, and screenshot it.

    python tools/shoot_capacity.py --expect live
    python tools/shoot_capacity.py --expect stale

Same approach as `shoot_console.py`: Playwright against the locally installed
Edge, real login, real polling, real clicks. Exits non-zero if a check fails, so
it is a regression guard and not only a screenshot tool — the console had no
automated coverage at all before this.

The two modes assert opposite halves of the safety behaviour, and which one
applies depends on whether any zone has reported inside the last 60 s:

    stale   no recent metrics. Status must read Unknown, every data cell must
            read as no-data, and the forecast must be REFUSED. This is the
            D-27 guard: the panel must never render an all-clear from absent
            data.
    live    fresh metrics. Status must be a real reading and a forecast must
            return a cohort.

Feed metrics while this runs for `--expect live`; see docs/14 §7.8.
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

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("_shots"))
    parser.add_argument("--expect", choices=("live", "stale"), default="live")
    parser.add_argument("--cohort", default="5000")
    parser.add_argument("--channel", default="msedge")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    tag = args.expect

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        launch: dict = {"headless": True}
        if args.channel:
            launch["channel"] = args.channel
        try:
            browser = p.chromium.launch(**launch)
        except Exception as exc:
            print(f"could not launch channel={args.channel!r}: {exc}")
            browser = p.chromium.launch(headless=True)

        page = browser.new_page(viewport={"width": 1500, "height": 1200},
                               device_scale_factor=2)

        # Two expected non-2xx responses, and everything else is a real failure:
        #
        #   404 /favicon.ico       documented under D-24; supplying a logo is a
        #                          design decision, not a fix
        #   409 /crowd/forecast    only in stale mode, where refusing to forecast
        #                          into a zone of unknown occupancy is the
        #                          behaviour under test, asserted above
        #
        # A 401 in particular must never appear: it means a panel fetched without
        # a token and has just cleared the session on its way out.
        def is_expected(status: int, url: str) -> bool:
            if "favicon" in url:
                return True
            return tag == "stale" and status == 409 and "/crowd/forecast" in url

        bad: list[str] = []
        page.on(
            "response",
            lambda r: bad.append(f"{r.status} {r.url}")
            if r.status >= 400 and not is_expected(r.status, r.url)
            else None,
        )
        page.on("pageerror", lambda e: bad.append(f"pageerror {e}"))

        page.goto(URL, wait_until="networkidle", timeout=45_000)
        if "/login" in page.url or page.query_selector("input[type=email]"):
            page.fill("input[type=email]", EMAIL)
            page.fill("input[type=password]", PASSWORD)
            page.click("button[type=submit]")
            page.wait_for_url(lambda u: "/login" not in u, timeout=30_000)

        panel = page.locator("#capacity")
        panel.wait_for(state="visible", timeout=30_000)
        page.wait_for_timeout(11_000)   # two rounds of the 5 s outlook poll
        panel.scroll_into_view_if_needed()

        print(f"\nCAPACITY PANEL — expecting {tag}\n")
        status = page.locator("#capacity .chip").first.inner_text().strip()
        before = panel.inner_text()
        panel.screenshot(path=str(args.out / f"08-capacity-outlook-{tag}.png"))

        check("panel renders the outlook table", "Zone" in before and "LoS" in before)
        check(
            "headroom column states which moment it means",
            "Headroom at +" in before,
            "unlabelled headroom contradicts a breach beside it",
        )
        check(
            "an unsurveyed topology says so",
            "not surveyed" in before.lower(),
            "the model computes as confidently from a guess as a measurement",
        )

        if tag == "stale":
            check("status reads Unknown", "Unknown" in status, status)
            check("rows disclaim missing data", "no recent metric" in before)
            check("the projection is called incomplete", "projected as empty" in before)
            check(
                "no green all-clear is shown",
                "Clear" not in status,
                "D-27: never a green light computed from absent data",
            )
        else:
            check(
                "status reflects a real reading",
                any(word in status for word in ("Clear", "Watch", "Breach")),
                status,
            )
            check("rows carry densities", "p/m²" in before)

        # Drive a release the way an operator would.
        page.fill("#capacity input[type=number]", args.cohort)
        page.click("#capacity button:has-text('Forecast release')")
        try:
            page.wait_for_selector("#capacity button:has-text('Forecasting')",
                                   state="detached", timeout=30_000)
        except Exception:
            pass
        page.wait_for_timeout(1500)
        panel.scroll_into_view_if_needed()
        after = panel.inner_text()
        panel.screenshot(path=str(args.out / f"09-capacity-forecast-{tag}.png"))

        if tag == "stale":
            check(
                "a release into an unmeasured zone is refused",
                "no recent metric" in after and "refusing" in after,
            )
            check(
                "no cohort is recommended from absent data",
                "Release at most" not in after,
            )
        else:
            verdicts = ("Safe to release", "Release a smaller cohort", "Hold the gate")
            check("a verdict is shown", any(v in after for v in verdicts))
            check("the verdict carries a word, not only a colour",
                  any(v in after for v in verdicts))
            check("a cohort figure is given", "Release at most" in after)
            check(
                "the figure is marked as coming from unsurveyed dimensions",
                "unsurveyed dimensions" in after,
            )

        check("no failing requests and no page errors", not bad, "; ".join(bad[:4]))

        browser.close()

    print()
    if failures:
        print(f"  {len(failures)} check(s) FAILED: {', '.join(failures)}")
        return 1
    print("  all checks passed")
    for shot in sorted(args.out.glob(f"*{tag}.png")):
        print(f"  wrote {shot}  ({shot.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

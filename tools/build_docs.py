"""Render the NETRA PDF document set and compile the merged manuals.

    python tools/build_docs.py

Kept in the repository so the document set can be rebuilt after an edit rather
than reconstructed from memory. Renders any HTML sources present in TEMP, then
merges the Desktop PDFs into the two working documents and an all-in-one.
"""

from __future__ import annotations

import pathlib
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from playwright.sync_api import sync_playwright
from pypdf import PdfReader, PdfWriter

DESK = pathlib.Path.home() / "Desktop"
TMP = pathlib.Path(r"C:\Users\YekollaSiva\AppData\Local\Temp")
# HTML sources live in the repository so the set can be rebuilt after an edit.
SRC = pathlib.Path(__file__).resolve().parent / "docsrc"

SW = DESK / "NETRA_Software_Setup_Guide.pdf"
IG = DESK / "NETRA_Final_Integration_Guide.pdf"
BOM = DESK / "NETRA_BuildA_Reduced_BOM.pdf"
SHOP = DESK / "NETRA_BuildA_Shopping_List.pdf"
STAGED = DESK / "NETRA_BuildA_Staged_Purchase_Plan.pdf"
MASTER = DESK / "NETRA_Master_Items_List.pdf"
FINAL = DESK / "NETRA_Final_BOM.pdf"
PACK = DESK / "NETRA_Pack_List.pdf"

# Sources rendered from docsrc/ on every run: (html, output pdf, header, footer)
RENDERED = [
    ("pack_list.html", PACK,
     "NETRA — Component Pack List (Build A)",
     "26 lines · 6 must be exact · hand this to the counter"),
    ("final_bom.html", FINAL,
     "NETRA — Final Bill of Materials (Build A, rev D)",
     "21 items · ₹4,565 · microcontroller confirmed"),
    ("master_items.html", MASTER,
     "NETRA — Master Items List (Build A)",
     "21 items · ₹4,565 · 3 purchase stages"),
    ("staged_plan.html", STAGED,
     "NETRA — Staged Purchase Plan (Build A)",
     "Board bought last · nothing idle · ₹4,565 total"),
]


def npages(p: pathlib.Path) -> int:
    return len(PdfReader(str(p)).pages)


def render(src: pathlib.Path, out: pathlib.Path, header: str, footer_left: str,
           margins=("13mm", "15mm", "11mm", "11mm")) -> None:
    top, bottom, left, right = margins
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True, channel="msedge")
        except Exception:
            b = p.chromium.launch(headless=True)
        pg = b.new_page()
        pg.goto(src.as_uri(), wait_until="load")
        pg.emulate_media(media="print")
        pg.pdf(
            path=str(out), format="A4", print_background=True,
            margin={"top": top, "bottom": bottom, "left": left, "right": right},
            display_header_footer=bool(header),
            header_template=(
                f'<div style="font-size:7pt;color:#888;width:100%;padding:0 11mm;'
                f'font-family:Segoe UI,sans-serif;">{header}</div>'
            ),
            footer_template=(
                '<div style="font-size:7pt;color:#888;width:100%;padding:0 11mm;'
                'font-family:Segoe UI,sans-serif;display:flex;justify-content:space-between;">'
                f'<span>{footer_left}</span>'
                '<span>Page <span class="pageNumber"></span> of '
                '<span class="totalPages"></span></span></div>'
            ),
        )
        b.close()


CSS = """
<style>
 @page { size: A4; margin: 0; }
 * { -webkit-print-color-adjust: exact; print-color-adjust: exact; box-sizing: border-box; }
 body { font-family: "Segoe UI", system-ui, sans-serif; margin: 0; color: #111; }
 .page { width: 210mm; height: 297mm; padding: 26mm 22mm; position: relative; }
 .bar { position: absolute; top: 0; left: 0; right: 0; height: 9mm; background: #14304f; }
 .accent { position: absolute; top: 9mm; left: 0; right: 0; height: 1.6mm; background: #218739; }
 h1 { font-size: 29pt; margin: 20mm 0 3mm 0; letter-spacing: -0.8px; line-height: 1.1; color: #14304f; }
 .sub { font-size: 12.5pt; color: #444; margin-bottom: 3mm; line-height: 1.45; }
 .rule { height: 0.6mm; background: #14304f; margin: 6mm 0; }
 .meta { font-size: 9.5pt; color: #555; line-height: 1.7; }
 .meta b { color: #14304f; }
 h2 { color: #14304f; margin: 9mm 0 3mm 0; text-transform: uppercase;
      letter-spacing: 1px; font-size: 10pt; }
 table { width: 100%; border-collapse: collapse; font-size: 10pt; }
 td { padding: 2.2mm 1mm; border-bottom: 0.4px solid #ccd3de; vertical-align: top; }
 .n { width: 10mm; color: #218739; font-weight: 700; }
 .ti { font-weight: 600; color: #14304f; }
 .de { font-size: 8.6pt; color: #666; }
 .pg { width: 22mm; text-align: right; font-variant-numeric: tabular-nums; color: #14304f; font-weight: 600; }
 .kpi { display: flex; gap: 4mm; margin-top: 7mm; }
 .kpi div { flex: 1; border: 1px solid #c3ccd9; border-radius: 3px; padding: 3mm; text-align: center; }
 .kpi b { display: block; font-size: 15pt; color: #14304f; }
 .kpi span { font-size: 7.2pt; text-transform: uppercase; letter-spacing: 0.4px; color: #666; }
 .note { position: absolute; bottom: 22mm; left: 22mm; right: 22mm; font-size: 8.4pt; color: #666;
         border-top: 0.4px solid #ccd3de; padding-top: 3mm; line-height: 1.5; }
</style>
"""


def cover(title, sub, meta, sections, kpis, note, out: pathlib.Path) -> pathlib.Path:
    rows = "".join(
        f'<tr><td class="n">{i}</td><td><div class="ti">{t}</div>'
        f'<div class="de">{d}</div></td><td class="pg">{p}</td></tr>'
        for i, (t, d, p) in enumerate(sections, 1)
    )
    kpi = "".join(f"<div><b>{v}</b><span>{k}</span></div>" for v, k in kpis)
    html = (f'<!DOCTYPE html><html><head><meta charset="utf-8">{CSS}</head><body>'
            f'<div class="page"><div class="bar"></div><div class="accent"></div>'
            f'<h1>{title}</h1><div class="sub">{sub}</div><div class="rule"></div>'
            f'<div class="meta">{meta}</div><div class="kpi">{kpi}</div>'
            f'<h2>Contents</h2><table>{rows}</table>'
            f'<div class="note">{note}</div></div></body></html>')
    src = TMP / (out.stem + ".html")
    src.write_text(html, encoding="utf-8")
    render(src, out, "", "", margins=("0", "0", "0", "0"))
    src.unlink(missing_ok=True)
    return out


def merge(out: pathlib.Path, cov: pathlib.Path, parts) -> int:
    w = PdfWriter()
    for pg in PdfReader(str(cov)).pages:
        w.add_page(pg)
    w.add_outline_item("Cover and contents", 0)
    at = 1
    for title, path in parts:
        start = at
        for pg in PdfReader(str(path)).pages:
            w.add_page(pg)
            at += 1
        w.add_outline_item(title, start)
    with open(out, "wb") as fh:
        w.write(fh)
    return len(PdfReader(str(out)).pages)


def main() -> int:
    for name, out, header, footer in RENDERED:
        src = SRC / name
        if not src.exists():
            print(f"MISSING SOURCE: {src}")
            return 1
        render(src, out, header, footer)
        print(f"rendered {out.name} — {npages(out)} pages")

    n_sw, n_ig, n_bom, n_shop, n_st, n_ma, n_fb = (
        npages(p) for p in (SW, IG, BOM, SHOP, STAGED, MASTER, FINAL))

    # 1 · BOM and pricing = final BOM first, then the master list and staging
    c = cover(
        "NETRA — Bill of Materials &amp; Pricing",
        "Build A — procurement pack. The final BOM issued after the microcontroller "
        "selection review, the master items list, and the staged purchase plan.",
        "<b>Project</b> NETRA-3 — edge-AI crowd safety platform<br>"
        "<b>Build</b> Build A (bench) · 12 V DC · no mains parts<br>"
        "<b>Revision</b> D — microcontroller confirmed, no parts changed<br>"
        "<b>Currency</b> INR, indicative retail — verify at the counter",
        [("Final Bill of Materials (rev D)",
          "The authoritative list. Microcontroller selection review, all 21 items, cost "
          "summary, deferred and excluded parts, and the firmware settings this BOM "
          "implies. <b>Supersedes earlier revisions.</b>", 2),
         ("Master Items List",
          "The same items as a working checklist — part number, quantity with spares, "
          "purchase stage, the MCU pin, price, and how to verify each one the same day",
          2 + n_fb),
         ("Staged Purchase Plan",
          "Three shop trips, development board last. What each stage costs and unlocks",
          2 + n_fb + n_ma),
         ("Reduced BOM — background",
          "How the list was cut from 42 items to 21, with the power budget",
          2 + n_fb + n_ma + n_st)],
        [("21", "items"), ("₹4,565", "total"), ("rev D", "issue"),
         ("0", "parts changed")],
        "Stage 0 costs nothing and delivers most of the project: the whole software stack, "
        "video analytics, the ICCC console and the crowd-capacity forecast all run with no "
        "hardware. The board is 48 % of the spend and is needed last.",
        TMP / "cov_bom.pdf")
    n = merge(DESK / "NETRA_BOM_and_Pricing.pdf", c,
              [("1 · Final Bill of Materials (rev D)", FINAL),
               ("2 · Master Items List", MASTER),
               ("3 · Staged Purchase Plan", STAGED),
               ("4 · Reduced BOM — background", BOM)])
    print(f"NETRA_BOM_and_Pricing.pdf -> {n} pages")

    # 2 · Technical manual, in build order
    s1, s2 = 2, 2 + n_sw
    s3 = s2 + n_shop
    c = cover(
        "NETRA — Technical Manual",
        "Software setup, procurement checklist and complete hardware integration, "
        "compiled in the order the project is actually built.",
        "<b>Project</b> NETRA-3 — edge-AI crowd safety platform<br>"
        "<b>Build</b> Build A (Reduced BOM) · STM32L476RGT3 · 12 V single rail<br>"
        "<b>Covers</b> software stack, parts checklist, wiring, commissioning<br>"
        "<b>Pins</b> authoritative from firmware/Inc/netra_config.h",
        [("Software Setup Guide",
          "Prerequisites, secrets, docker compose, verification chain, edge pipeline, "
          "firmware toolchain, known traps. <b>Start here — needs no hardware.</b>", s1),
         ("Shopping List",
          "Aisle checklist with part numbers, quantities including spares, the pin each "
          "part wires to, and the near-miss parts to refuse", s2),
         ("Hardware Integration Guide",
          "BOM comparison, system and power diagrams, full pin map, sub-circuit "
          "schematics, breadboard layout, six-phase integration and final acceptance", s3)],
        [(str(1 + n_sw + n_shop + n_ig), "pages"), ("3", "documents"),
         ("7", "diagrams"), ("21", "line items")],
        "Read in this order. The software stack runs end to end with no hardware, so proving "
        "it first means every later failure has exactly one possible cause — the breadboard. "
        "Each section keeps its own page numbering; the contents give absolute positions and "
        "PDF bookmarks are set for each section.",
        TMP / "cov_tm.pdf")
    n = merge(DESK / "NETRA_Technical_Manual.pdf", c,
              [("1 · Software Setup Guide", SW),
               ("2 · Shopping List", SHOP),
               ("3 · Hardware Integration Guide", IG)])
    print(f"NETRA_Technical_Manual.pdf -> {n} pages")

    # 3 · Everything in one file
    a1 = 2
    a2 = a1 + n_sw
    a3 = a2 + n_fb
    a4 = a3 + n_ma
    a5 = a4 + n_st
    a6 = a5 + n_bom
    a7 = a6 + n_shop
    total = 1 + n_sw + n_fb + n_ma + n_st + n_bom + n_shop + n_ig
    c = cover(
        "NETRA — Complete Documentation",
        "Every document in one file: software setup, final bill of materials, master "
        "items list, staged purchase plan, shopping checklist and hardware integration.",
        "<b>Project</b> NETRA-3 — edge-AI crowd safety platform<br>"
        "<b>Build</b> Build A · 21 line items · 12 V DC · BOM revision D<br>"
        "<b>Scope</b> everything needed to take the project from a clean machine "
        "to a working system",
        [("Software Setup Guide", "The whole stack with no hardware. Start here", a1),
         ("Final Bill of Materials (rev D)", "Authoritative list, MCU review, firmware settings", a2),
         ("Master Items List", "Every item, stage, pin, price and same-day check", a3),
         ("Staged Purchase Plan", "Three shop trips, development board last", a4),
         ("Reduced BOM — background", "How 42 items became 21, with the power budget", a5),
         ("Shopping List", "Aisle checklist with part numbers and pins", a6),
         ("Hardware Integration Guide", "Diagrams, pin map, wiring, commissioning", a7)],
        [(str(total), "pages"), ("7", "documents"), ("₹4,565", "build cost"),
         ("166", "tests")],
        "A single-file compilation for archiving or printing in one pass. The two working "
        "documents are NETRA_Technical_Manual.pdf and NETRA_BOM_and_Pricing.pdf.",
        TMP / "cov_all.pdf")
    n = merge(DESK / "NETRA_Complete_Documentation.pdf", c,
              [("1 · Software Setup Guide", SW),
               ("2 · Final Bill of Materials (rev D)", FINAL),
               ("3 · Master Items List", MASTER),
               ("4 · Staged Purchase Plan", STAGED),
               ("5 · Reduced BOM — background", BOM),
               ("6 · Shopping List", SHOP),
               ("7 · Hardware Integration Guide", IG)])
    print(f"NETRA_Complete_Documentation.pdf -> {n} pages")

    for f in (TMP / "cov_bom.pdf", TMP / "cov_tm.pdf", TMP / "cov_all.pdf"):
        f.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

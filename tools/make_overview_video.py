#!/usr/bin/env python3
"""Render the 30-second NETRA project overview video.

Produces NETRA_overview.mp4 (1920x1080, 30 fps) in the repository root.
Frames are drawn with Pillow and encoded with OpenCV's VideoWriter, so no
ffmpeg install is required.

    python tools/make_overview_video.py

Colours are the same validated dark palette the ICCC console uses
(frontend/app/globals.css): three categorical series checked all-pairs for
colour-vision separation, plus a reserved status set that never doubles as
a series colour.
"""

from __future__ import annotations

import math
import os
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ── Output ───────────────────────────────────────────────────────────────

W, H = 1920, 1080
FPS = 30
DURATION = 30.0
TOTAL = int(FPS * DURATION)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "NETRA_overview.mp4")

# ── Palette (matches frontend/app/globals.css dark theme) ────────────────

PLANE = (13, 13, 13)
SURFACE = (26, 26, 25)
INK = (255, 255, 255)
INK_2 = (195, 194, 183)
INK_MUTED = (137, 135, 129)
GRID = (44, 44, 42)
BASELINE = (56, 56, 53)

S1 = (57, 135, 229)    # blue   — Z-ENTRY
S2 = (217, 89, 38)     # orange — Z-CONCOURSE
S3 = (25, 158, 112)    # aqua   — Z-GATE

GOOD = (12, 163, 12)
WARN = (250, 178, 25)
SERIOUS = (236, 131, 90)
CRIT = (208, 59, 59)

# ── Fonts ────────────────────────────────────────────────────────────────

FONT_DIR = r"C:\Windows\Fonts"


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    path = os.path.join(FONT_DIR, name)
    if not os.path.exists(path):
        return ImageFont.load_default()
    return ImageFont.truetype(path, size)


BOLD = "segoeuib.ttf"
REG = "segoeui.ttf"
MONO = "consola.ttf"

F_HERO = font(BOLD, 168)
F_H1 = font(BOLD, 68)
F_H2 = font(BOLD, 46)
F_H3 = font(BOLD, 34)
F_BODY = font(REG, 30)
F_SMALL = font(REG, 24)
F_TINY = font(REG, 20)
F_NUM = font(BOLD, 76)
F_NUM_SM = font(BOLD, 52)
F_MONO = font(MONO, 24)
F_MONO_SM = font(MONO, 20)

# ── Easing ───────────────────────────────────────────────────────────────


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def ease_out(x: float) -> float:
    """Cubic ease-out — fast start, gentle settle."""
    return 1.0 - pow(1.0 - clamp01(x), 3)


def ease_in_out(x: float) -> float:
    x = clamp01(x)
    return 4 * x * x * x if x < 0.5 else 1 - pow(-2 * x + 2, 3) / 2


def mix(a, b, t: float):
    """Blend two RGB tuples."""
    t = clamp01(t)
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def fade(colour, t: float, bg=PLANE):
    """Fade a colour toward the background — cheaper than an alpha layer."""
    return mix(bg, colour, t)


def window(t: float, start: float, end: float) -> float:
    """Normalised 0..1 progress of t inside [start, end]."""
    if end <= start:
        return 1.0
    return clamp01((t - start) / (end - start))


# ── Drawing helpers ──────────────────────────────────────────────────────


def card(d: ImageDraw.ImageDraw, box, t: float, radius: int = 14,
         bg=SURFACE, border=None):
    """Rounded panel that fades and rises into place."""
    if t <= 0.01:
        return
    x0, y0, x1, y1 = box
    lift = int((1.0 - ease_out(t)) * 28)
    d.rounded_rectangle(
        [x0, y0 + lift, x1, y1 + lift],
        radius=radius,
        fill=fade(bg, t),
        outline=fade(border or (58, 58, 56), t),
        width=2,
    )
    return lift


def text(d, xy, s, f, colour, anchor="la"):
    d.text(xy, s, font=f, fill=colour, anchor=anchor)


def typewriter(s: str, t: float) -> str:
    """Reveal a string progressively."""
    n = int(len(s) * clamp01(t))
    return s[:n]


def status_chip(d, x, y, colour, glyph, label, t, f=F_SMALL):
    """Status is glyph + colour + text — never colour alone."""
    text(d, (x, y), glyph, F_SMALL, fade(colour, t), anchor="lm")
    text(d, (x + 26, y), label, f, fade(INK_2, t), anchor="lm")


# ── Scene 1 — title ──────────────────────────────────────────────────────


def scene_title(d, t: float, local: float):
    a = ease_out(window(local, 0.0, 0.9))
    b = ease_out(window(local, 0.5, 1.4))
    c = ease_out(window(local, 0.9, 1.8))
    out = 1.0 - ease_in_out(window(local, 3.0, 3.5))

    cx = W // 2

    # Sweep line behind the wordmark.
    sweep = ease_out(window(local, 0.2, 1.2))
    d.line(
        [(cx - int(430 * sweep), 424), (cx + int(430 * sweep), 424)],
        fill=fade(S1, 0.55 * out), width=3,
    )

    text(d, (cx, 340), "NETRA", F_HERO, fade(INK, a * out), anchor="mm")

    text(
        d, (cx, 470),
        "Networked Edge Threat Recognition & Analytics",
        F_H2, fade(INK_2, b * out), anchor="mm",
    )
    text(
        d, (cx, 534),
        "Indigenous edge-AI crowd safety and public-space monitoring",
        F_BODY, fade(INK_MUTED, b * out), anchor="mm",
    )

    # Three pillars.
    items = [
        ("3", "cameras", S1),
        ("1", "edge node", S2),
        ("1", "STM32 controller", S3),
    ]
    spacing = 400
    for i, (num, label, colour) in enumerate(items):
        p = ease_out(window(local, 1.1 + i * 0.18, 1.9 + i * 0.18))
        x = cx + (i - 1) * spacing
        text(d, (x, 672), num, F_NUM, fade(colour, p * out), anchor="mm")
        text(d, (x, 736), label, F_BODY, fade(INK_2, p * out), anchor="mm")

    text(
        d, (cx, 862),
        "NETRA-3  ·  3-camera reference build  ·  v1.0",
        F_SMALL, fade(INK_MUTED, c * out), anchor="mm",
    )


# ── Scene 2 — architecture ───────────────────────────────────────────────


def scene_arch(d, t: float, local: float):
    head = ease_out(window(local, 0.0, 0.6))
    out = 1.0 - ease_in_out(window(local, 4.0, 4.5))

    text(d, (120, 110), "Three-tier architecture",
         F_H1, fade(INK, head * out), anchor="lm")
    text(d, (120, 174), "Edge-first inference. Only metadata travels upstream.",
         F_BODY, fade(INK_MUTED, head * out), anchor="lm")

    tiers = [
        (
            "COMMAND TIER", 250,
            "ICCC console  ·  FastAPI  ·  TimescaleDB  ·  MinIO  ·  Qdrant  ·  Agent base",
            S1, 0.5,
        ),
        (
            "EDGE TIER", 500,
            "Jetson Orin Nano   ingest → detect → track → analyse → publish",
            S2, 1.1,
        ),
        (
            "FIELD TIER", 750,
            "3 cameras  ·  4-mic array  ·  4 lighting relays  ·  turnstile",
            S3, 1.7,
        ),
    ]

    for name, y, desc, colour, delay in tiers:
        p = window(local, delay, delay + 0.7)
        if p <= 0.01:
            continue
        e = ease_out(p) * out
        lift = int((1.0 - ease_out(p)) * 30)

        d.rounded_rectangle(
            [120, y + lift, 1800, y + 170 + lift],
            radius=14, fill=fade(SURFACE, e),
            outline=fade((58, 58, 56), e), width=2,
        )
        # Colour spine identifies the tier.
        d.rounded_rectangle(
            [120, y + lift, 130, y + 170 + lift], radius=5, fill=fade(colour, e)
        )
        text(d, (176, y + 58 + lift), name, F_H3, fade(colour, e), anchor="lm")
        text(d, (176, y + 116 + lift), desc, F_BODY, fade(INK_2, e), anchor="lm")

    # Connectors between tiers.
    for y0, y1, label, delay in (
        (420, 500, "MQTT / TLS  ·  events, not video", 1.55),
        (670, 750, "RTSP  ·  RS-485 Modbus", 2.15),
    ):
        p = ease_out(window(local, delay, delay + 0.45)) * out
        if p <= 0.01:
            continue
        d.line([(400, y0), (400, y1)], fill=fade(BASELINE, p), width=3)
        for k in range(3):
            yy = y0 + 18 + k * 22
            if yy < y1:
                d.ellipse([397, yy, 403, yy + 6], fill=fade(INK_MUTED, p))
        text(d, (436, (y0 + y1) // 2), label, F_SMALL,
             fade(INK_MUTED, p), anchor="lm")

    lat = ease_out(window(local, 2.6, 3.3)) * out
    text(d, (1800, 980), "Detection → operator alarm:  ≤ 750 ms",
         F_H3, fade(GOOD, lat), anchor="rm")


# ── Scene 3 — live console ───────────────────────────────────────────────

# Synthetic history mirroring edge/netra_edge/simulator.py.
def density_curve(n: int, kind: int) -> list[float]:
    out = []
    for i in range(n):
        x = i / max(n - 1, 1)
        if kind == 0:      # entry corridor, steady
            v = 1.55 + 0.30 * math.sin(x * 7.0) + 0.10 * math.sin(x * 19.0)
        elif kind == 1:    # concourse, builds toward a crush
            # Lands on 3.42 at x=1 so the line end agrees with the
            # PEAK DENSITY stat tile — a demo that contradicts itself
            # is the first thing a reviewer notices.
            v = 1.05 + 2.30 * pow(x, 1.9) + 0.12 * math.sin(x * 15.0)
        else:              # gate, low
            v = 0.85 + 0.22 * math.sin(x * 9.0 + 1.2)
        out.append(max(0.05, v))
    return out


N_PTS = 120
HIST = [density_curve(N_PTS, k) for k in range(3)]


def scene_console(d, t: float, local: float):
    head = ease_out(window(local, 0.0, 0.5))
    out = 1.0 - ease_in_out(window(local, 4.6, 5.0))

    text(d, (120, 100), "Integrated Command & Control",
         F_H1, fade(INK, head * out), anchor="lm")
    text(d, (120, 160), "Live crowd density, alarm queue, SOP prompts",
         F_BODY, fade(INK_MUTED, head * out), anchor="lm")

    # KPI tiles.
    kpis = [
        ("PEOPLE ON SITE", "126", None, GOOD, "●", "3 zones"),
        # Must match the concourse line's end label exactly — see density_curve.
        ("PEAK DENSITY", "3.43", "p/m²", CRIT, "●", "Main Concourse"),
        ("OPEN ALARMS", "3", None, WARN, "▲", "1 critical"),
        ("DEVICES ONLINE", "6/6", None, GOOD, "●", "All reporting"),
    ]
    for i, (label, val, unit, colour, glyph, sub) in enumerate(kpis):
        p = window(local, 0.35 + i * 0.12, 0.95 + i * 0.12)
        if p <= 0.01:
            continue
        e = ease_out(p) * out
        x0 = 120 + i * 428
        lift = int((1.0 - ease_out(p)) * 24)
        d.rounded_rectangle([x0, 216 + lift, x0 + 396, 388 + lift], radius=14,
                            fill=fade(SURFACE, e),
                            outline=fade((58, 58, 56), e), width=2)
        text(d, (x0 + 28, 252 + lift), label, F_TINY, fade(INK_MUTED, e), anchor="lm")
        text(d, (x0 + 28, 312 + lift), val, F_NUM_SM, fade(INK, e), anchor="lm")
        if unit:
            wv = d.textlength(val, font=F_NUM_SM)
            text(d, (x0 + 38 + wv, 326 + lift), unit, F_SMALL, fade(INK_2, e), anchor="lm")
        status_chip(d, x0 + 28, 360 + lift, colour, glyph, sub, e, F_TINY)

    # Density chart.
    cp = window(local, 0.9, 1.4)
    if cp > 0.01:
        e = ease_out(cp) * out
        cx0, cy0, cx1, cy1 = 120, 430, 1240, 940
        d.rounded_rectangle([cx0, cy0, cx1, cy1], radius=14,
                            fill=fade(SURFACE, e),
                            outline=fade((58, 58, 56), e), width=2)
        text(d, (cx0 + 32, cy0 + 44), "Crowd density by zone",
             F_H3, fade(INK, e), anchor="lm")
        text(d, (cx0 + 32, cy0 + 82), "persons per m²  ·  last 30 minutes",
             F_TINY, fade(INK_MUTED, e), anchor="lm")

        # Legend — always present for two or more series.
        names = [("Entry Corridor", S1), ("Main Concourse", S2), ("Access Gate", S3)]
        lx = cx0 + 32
        for nm, col in names:
            d.ellipse([lx, cy0 + 108, lx + 12, cy0 + 120], fill=fade(col, e))
            text(d, (lx + 22, cy0 + 114), nm, F_TINY, fade(INK_2, e), anchor="lm")
            lx += int(d.textlength(nm, font=F_TINY)) + 62

        px0, py0 = cx0 + 96, cy0 + 150
        px1, py1 = cx1 - 110, cy1 - 60
        ymax = 4.0

        for k in range(5):
            v = ymax * k / 4
            gy = py1 - (v / ymax) * (py1 - py0)
            d.line([(px0, gy), (px1, gy)], fill=fade(GRID, e), width=1)
            text(d, (px0 - 18, gy), f"{v:.1f}", F_MONO_SM,
                 fade(INK_MUTED, e), anchor="rm")
        d.line([(px0, py1), (px1, py1)], fill=fade(BASELINE, e), width=2)

        # Series draw in progressively.
        draw_p = ease_in_out(window(local, 1.3, 3.6))
        upto = max(2, int(N_PTS * draw_p))
        for si, (series, col) in enumerate(zip(HIST, (S1, S2, S3))):
            pts = []
            for i in range(upto):
                x = px0 + (px1 - px0) * i / (N_PTS - 1)
                y = py1 - (min(series[i], ymax) / ymax) * (py1 - py0)
                pts.append((x, y))
            if len(pts) > 1:
                d.line(pts, fill=fade(col, e), width=3, joint="curve")
                # Direct label at the line end.
                ex, ey = pts[-1]
                d.ellipse([ex - 6, ey - 6, ex + 6, ey + 6],
                          fill=fade(col, e), outline=fade(SURFACE, e), width=2)
                text(d, (px1 + 16, ey), f"{series[upto - 1]:.2f}",
                     F_MONO_SM, fade(INK_2, e), anchor="lm")

    # Alarm queue.
    qp = window(local, 1.6, 2.1)
    if qp > 0.01:
        e = ease_out(qp) * out
        qx0, qy0, qx1, qy1 = 1288, 430, 1800, 940
        d.rounded_rectangle([qx0, qy0, qx1, qy1], radius=14,
                            fill=fade(SURFACE, e),
                            outline=fade((58, 58, 56), e), width=2)
        text(d, (qx0 + 28, qy0 + 44), "Alarm queue", F_H3,
             fade(INK, e), anchor="lm")
        d.line([(qx0, qy0 + 76), (qx1, qy0 + 76)], fill=fade((58, 58, 56), e))

        # Glyphs limited to shapes Segoe UI actually ships — ◆ and ⬤ render
        # as tofu boxes on Windows and were replaced.
        alarms = [
            (CRIT, "●", "Stampede precursor", "Main Concourse", "CRITICAL", 2.2),
            (SERIOUS, "■", "Abandoned object", "Entry Corridor", "HIGH", 2.6),
            (WARN, "▲", "Loitering", "Access Gate", "LOW", 3.0),
        ]
        for i, (col, glyph, title, zone, sev, delay) in enumerate(alarms):
            ap = ease_out(window(local, delay, delay + 0.4)) * out
            if ap <= 0.01:
                continue
            # Spacing chosen so the third row's subtitle clears the SOP card.
            ay = qy0 + 118 + i * 104
            # Critical row pulses, mirroring the console.
            pulse = 1.0
            if i == 0:
                pulse = 0.62 + 0.38 * (0.5 + 0.5 * math.sin(local * 6.0))
            text(d, (qx0 + 30, ay), glyph, F_H3,
                 fade(col, ap * pulse), anchor="lm")
            text(d, (qx0 + 74, ay - 16), title, F_BODY, fade(INK, ap), anchor="lm")
            text(d, (qx0 + 74, ay + 22), f"{sev}  ·  {zone}",
                 F_TINY, fade(INK_MUTED, ap), anchor="lm")

        sp = ease_out(window(local, 3.4, 3.9)) * out
        if sp > 0.01:
            d.rounded_rectangle([qx0 + 28, qy1 - 132, qx1 - 28, qy1 - 28],
                                radius=10, fill=fade((22, 22, 21), sp),
                                outline=fade((58, 58, 56), sp), width=2)
            text(d, (qx0 + 48, qy1 - 100), "SOP-CROWD-01", F_TINY,
                 fade(INK, sp), anchor="lm")
            text(d, (qx0 + 48, qy1 - 66),
                 "Halt inbound flow. Open all egress.", F_TINY,
                 fade(INK_2, sp), anchor="lm")
            text(d, (qx0 + 48, qy1 - 44), "Announce hold. Dispatch marshals.",
                 F_TINY, fade(INK_2, sp), anchor="lm")


# ── Scene 4 — the stampede precursor ─────────────────────────────────────


def scene_precursor(d, t: float, local: float):
    head = ease_out(window(local, 0.0, 0.5))
    out = 1.0 - ease_in_out(window(local, 5.0, 5.5))

    text(d, (W // 2, 108), "The signal that matters",
         F_H1, fade(INK, head * out), anchor="mm")
    text(d, (W // 2, 172),
         "A dense crowd is not dangerous. A still crowd is not dangerous.",
         F_BODY, fade(INK_MUTED, head * out), anchor="mm")

    # Two mini charts side by side.
    charts = [
        ("Density", "persons / m²", S2, 0.6, False),
        ("Mean walking speed", "m / s", S1, 0.9, True),
    ]
    for ci, (title, unit, col, delay, falling) in enumerate(charts):
        p = window(local, delay, delay + 0.5)
        if p <= 0.01:
            continue
        e = ease_out(p) * out
        x0 = 200 + ci * 800
        y0, x1, y1 = 250, x0 + 660, 610

        d.rounded_rectangle([x0, y0, x1, y1], radius=14, fill=fade(SURFACE, e),
                            outline=fade((58, 58, 56), e), width=2)
        text(d, (x0 + 30, y0 + 44), title, F_H3, fade(INK, e), anchor="lm")
        text(d, (x0 + 30, y0 + 78), unit, F_TINY, fade(INK_MUTED, e), anchor="lm")

        px0, py0, px1, py1 = x0 + 40, y0 + 110, x1 - 40, y1 - 44
        for k in range(4):
            gy = py0 + (py1 - py0) * k / 3
            d.line([(px0, gy), (px1, gy)], fill=fade(GRID, e), width=1)

        prog = ease_in_out(window(local, delay + 0.4, delay + 2.6))
        n = max(2, int(70 * prog))
        pts = []
        for i in range(n):
            x = i / 69.0
            v = (1.0 - pow(x, 1.5) * 0.92) if falling else (0.18 + 0.78 * pow(x, 1.8))
            pts.append((px0 + (px1 - px0) * x,
                        py1 - (py1 - py0) * max(0.02, min(1.0, v))))
        if len(pts) > 1:
            d.line(pts, fill=fade(col, e), width=4, joint="curve")
            ex, ey = pts[-1]
            d.ellipse([ex - 7, ey - 7, ex + 7, ey + 7],
                      fill=fade(col, e), outline=fade(SURFACE, e), width=3)

        arrow = ease_out(window(local, delay + 1.6, delay + 2.4)) * out
        if arrow > 0.01:
            label = "collapsing" if falling else "rising"
            text(d, (x1 - 40, y0 + 60), label, F_H3,
                 fade(WARN if falling else CRIT, arrow), anchor="rm")

    # The conjunction.
    cp = ease_out(window(local, 2.9, 3.5)) * out
    if cp > 0.01:
        text(d, (W // 2, 686),
             "Dense  +  stalled  +  ≥ 15 people  +  still rising",
             F_H2, fade(INK, cp), anchor="mm")
        text(d, (W // 2, 742),
             "All four, or no alarm. The conjunction is rare — and it is what precedes a crush.",
             F_BODY, fade(INK_MUTED, cp), anchor="mm")

    # Alarm banner.
    ap = ease_out(window(local, 3.8, 4.3)) * out
    if ap > 0.01:
        pulse = 0.68 + 0.32 * (0.5 + 0.5 * math.sin(local * 7.5))
        bx0, bx1 = W // 2 - 470, W // 2 + 470
        d.rounded_rectangle([bx0, 820, bx1, 946], radius=16,
                            fill=fade((36, 20, 20), ap),
                            outline=fade(CRIT, ap * pulse), width=3)
        text(d, (bx0 + 46, 883), "●", F_H2, fade(CRIT, ap * pulse), anchor="lm")
        text(d, (bx0 + 100, 866), "STAMPEDE PRECURSOR", F_H3,
             fade(INK, ap), anchor="lm")
        text(d, (bx0 + 100, 908),
             "Main Concourse  ·  critical  ·  operator alerted in 480 ms",
             F_SMALL, fade(INK_2, ap), anchor="lm")


# ── Scene 5 — subsystems ─────────────────────────────────────────────────


def scene_subsystems(d, t: float, local: float):
    head = ease_out(window(local, 0.0, 0.5))
    out = 1.0 - ease_in_out(window(local, 4.0, 4.5))

    text(d, (W // 2, 108), "Seven subsystems, one platform",
         F_H1, fade(INK, head * out), anchor="mm")

    tiles = [
        ("Vision analytics", "YOLOv8 · ByteTrack · metric density", S1),
        ("Face recognition", "ArcFace · Qdrant · off by default", S2),
        ("Acoustic detection", "4-mic array · GCC-PHAT bearing", S3),
        ("Light management", "Solar schedules · lamp-fault detect", WARN),
        ("Access control", "Turnstile · forced-entry · fail-safe", SERIOUS),
        ("ICCC console", "Alarm queue · SOP prompts · live feed", S1),
        ("Agent base", "5 agents · 24/7 · action allowlists", GOOD),
    ]

    cols, cw, ch, gap = 4, 400, 240, 32
    total_w = cols * cw + (cols - 1) * gap
    ox = (W - total_w) // 2

    for i, (title, desc, colour) in enumerate(tiles):
        p = window(local, 0.35 + i * 0.13, 0.95 + i * 0.13)
        if p <= 0.01:
            continue
        e = ease_out(p) * out
        r, c = divmod(i, cols)
        # Second row has three tiles — centre them.
        row_n = min(cols, len(tiles) - r * cols)
        row_w = row_n * cw + (row_n - 1) * gap
        rx = (W - row_w) // 2
        x0 = rx + c * (cw + gap)
        y0 = 286 + r * (ch + gap)
        lift = int((1.0 - ease_out(p)) * 26)

        d.rounded_rectangle([x0, y0 + lift, x0 + cw, y0 + ch + lift], radius=14,
                            fill=fade(SURFACE, e),
                            outline=fade((58, 58, 56), e), width=2)
        d.rounded_rectangle([x0, y0 + lift, x0 + cw, y0 + 6 + lift],
                            radius=3, fill=fade(colour, e))
        text(d, (x0 + 30, y0 + 84 + lift), title, F_H3, fade(INK, e), anchor="lm")

        # Wrap the description onto two lines.
        words, line, lines = desc.split(" · "), "", []
        for wd in words:
            trial = f"{line} · {wd}" if line else wd
            if d.textlength(trial, font=F_SMALL) > cw - 60:
                lines.append(line)
                line = wd
            else:
                line = trial
        lines.append(line)
        for li, ln in enumerate(lines[:3]):
            text(d, (x0 + 30, y0 + 136 + li * 34 + lift), ln,
                 F_SMALL, fade(INK_2, e), anchor="lm")

    foot = ease_out(window(local, 2.4, 3.0)) * out
    text(d, (W // 2, 1000),
         "Fail-soft autonomy — every tier keeps working when the one above it is unreachable",
         F_BODY, fade(INK_MUTED, foot), anchor="mm")


# ── Scene 6 — hardware and cost ──────────────────────────────────────────


def scene_hardware(d, t: float, local: float):
    head = ease_out(window(local, 0.0, 0.5))
    out = 1.0 - ease_in_out(window(local, 3.5, 4.0))

    text(d, (120, 108), "Hardware", F_H1, fade(INK, head * out), anchor="lm")
    text(d, (120, 168), "88% of BOM value sourced in India",
         F_BODY, fade(INK_MUTED, head * out), anchor="lm")

    rows = [
        ("STM32L476RGT3", "Cortex-M4F · DFSDM · 4 relays · turnstile", S3, 0.4),
        ("Jetson Orin Nano 8GB", "TensorRT INT8 · 3 streams @ 12 FPS", S2, 0.6),
        ("3 × IP cameras", "flow · overhead density · gate FRS", S1, 0.8),
        ("4 × MEMS mic array", "60 mm square · 16 kHz · ±15° bearing", WARN, 1.0),
    ]
    for i, (name, desc, colour, delay) in enumerate(rows):
        p = window(local, delay, delay + 0.5)
        if p <= 0.01:
            continue
        e = ease_out(p) * out
        y = 268 + i * 150
        lift = int((1.0 - ease_out(p)) * 22)
        d.rounded_rectangle([120, y + lift, 1120, y + 120 + lift], radius=12,
                            fill=fade(SURFACE, e),
                            outline=fade((58, 58, 56), e), width=2)
        d.rounded_rectangle([120, y + lift, 128, y + 120 + lift],
                            radius=4, fill=fade(colour, e))
        text(d, (168, y + 44 + lift), name, F_H3, fade(INK, e), anchor="lm")
        text(d, (168, y + 88 + lift), desc, F_SMALL, fade(INK_2, e), anchor="lm")

    # Cost panel.
    cp = window(local, 1.3, 1.9)
    if cp > 0.01:
        e = ease_out(cp) * out
        d.rounded_rectangle([1200, 268, 1800, 868], radius=14,
                            fill=fade(SURFACE, e),
                            outline=fade((58, 58, 56), e), width=2)
        text(d, (1232, 320), "BILL OF MATERIALS", F_TINY,
             fade(INK_MUTED, e), anchor="lm")

        # Count the total up so it lands rather than just appearing.
        cu = ease_out(window(local, 1.7, 2.9))
        text(d, (1232, 396), f"₹ {14.10 * cu:.2f} L", F_NUM,
             fade(INK, e), anchor="lm")
        text(d, (1232, 452), "delivered, incl. 18% GST", F_SMALL,
             fade(INK_MUTED, e), anchor="lm")

        d.line([(1232, 500), (1768, 500)], fill=fade((58, 58, 56), e))

        splits = [
            ("Hardware & materials", "74%", S1, 2.1),
            ("Services & commissioning", "26%", S2, 2.25),
        ]
        for i, (label, pct, colour, delay) in enumerate(splits):
            sp = ease_out(window(local, delay, delay + 0.4)) * out
            yy = 548 + i * 92
            text(d, (1232, yy), label, F_SMALL, fade(INK_2, sp), anchor="lm")
            text(d, (1768, yy), pct, F_H3, fade(colour, sp), anchor="rm")
            bar = ease_out(window(local, delay + 0.15, delay + 0.9))
            frac = (0.74 if i == 0 else 0.26) * bar
            d.rounded_rectangle([1232, yy + 22, 1768, yy + 32], radius=5,
                                fill=fade(GRID, sp))
            d.rounded_rectangle([1232, yy + 22, 1232 + int(536 * frac), yy + 32],
                                radius=5, fill=fade(colour, sp))

        sc = ease_out(window(local, 2.6, 3.1)) * out
        text(d, (1232, 760), "Scales to NETRA-48", F_H3, fade(INK, sc), anchor="lm")
        text(d, (1232, 806), "48 cameras · 6 edge nodes · ₹1.04 Cr",
             F_SMALL, fade(INK_MUTED, sc), anchor="lm")


# ── Scene 7 — close ──────────────────────────────────────────────────────


def scene_close(d, t: float, local: float):
    a = ease_out(window(local, 0.0, 0.7))

    text(d, (W // 2, 250), "Production-ready. Documented. Deployable.",
         F_H1, fade(INK, a), anchor="mm")

    stats = [
        ("101", "files", S1, 0.35),
        ("14,500", "lines", S2, 0.5),
        ("13", "documents", S3, 0.65),
        ("97", "acceptance tests", WARN, 0.8),
    ]
    spacing = 400
    for i, (num, label, colour, delay) in enumerate(stats):
        p = ease_out(window(local, delay, delay + 0.6))
        x = W // 2 + (i - 1.5) * spacing
        text(d, (x, 450), num, F_NUM, fade(colour, p), anchor="mm")
        text(d, (x, 516), label, F_BODY, fade(INK_2, p), anchor="mm")

    b = ease_out(window(local, 1.0, 1.7))
    d.line([(W // 2 - 420, 618), (W // 2 + 420, 618)], fill=fade(GRID, b), width=2)

    text(d, (W // 2, 700),
         "Backend · Edge CV · FRS · Acoustic · LMS · Access · ICCC · Firmware · Agents",
         F_BODY, fade(INK_MUTED, b), anchor="mm")

    c = ease_out(window(local, 1.5, 2.2))
    d.rounded_rectangle([W // 2 - 400, 786, W // 2 + 400, 878], radius=12,
                        fill=fade(SURFACE, c),
                        outline=fade((58, 58, 56), c), width=2)
    text(d, (W // 2, 832), "FULL_BASE_PROJECT_NETRA", F_MONO,
         fade(INK, c), anchor="mm")

    e = ease_out(window(local, 1.9, 2.6))
    text(d, (W // 2, 958), "docker compose up -d      ·      then run the simulator",
         F_SMALL, fade(INK_MUTED, e), anchor="mm")


# ── Timeline ─────────────────────────────────────────────────────────────

SCENES = [
    (0.0, 3.5, scene_title),
    (3.5, 8.0, scene_arch),
    (8.0, 13.0, scene_console),
    (13.0, 18.5, scene_precursor),
    (18.5, 23.0, scene_subsystems),
    (23.0, 27.0, scene_hardware),
    (27.0, 30.0, scene_close),
]


def progress_bar(d, t: float):
    """Thin timeline across the very bottom."""
    frac = clamp01(t / DURATION)
    d.rectangle([0, H - 5, W, H], fill=(20, 20, 19))
    d.rectangle([0, H - 5, int(W * frac), H], fill=S1)


def render(t: float) -> Image.Image:
    img = Image.new("RGB", (W, H), PLANE)
    d = ImageDraw.Draw(img)

    for start, end, fn in SCENES:
        if start <= t < end:
            fn(d, t, t - start)
            break

    progress_bar(d, t)
    return img


def main() -> int:
    writer = cv2.VideoWriter(OUT, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    if not writer.isOpened():
        print(f"error: could not open {OUT} for writing", file=sys.stderr)
        return 1

    for i in range(TOTAL):
        t = i / FPS
        frame = np.asarray(render(t))
        writer.write(cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))

        if i % 90 == 0:
            print(f"  {i:4d}/{TOTAL}  t={t:5.2f}s")

    writer.release()

    size_mb = os.path.getsize(OUT) / (1024 * 1024)
    print(f"\nWrote {OUT}")
    print(f"  {W}x{H} @ {FPS} fps · {DURATION:.0f} s · {TOTAL} frames · {size_mb:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())

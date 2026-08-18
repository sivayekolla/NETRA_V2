#!/usr/bin/env python3
"""Render the NETRA cinematic film — 84 s, 24 fps, 2.39:1 anamorphic.

There is no live-action footage here and no generative image model. The
crowd is a simulated one: 412 agents under a social-force model, rendered as
points of light. For a film about what a machine sees when it watches a
crowd, that is the honest aesthetic rather than a compromise — the audience
is looking at the same abstraction the analytics layer works on.

    python tools/make_cinematic_video.py

Writes _video/silent.mp4. tools/assemble_film.py muxes it with the audio.
"""

from __future__ import annotations

import math
import os
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ── Format ───────────────────────────────────────────────────────────────

W, H = 1920, 1080
ASPECT = 2.39
AH = int(W / ASPECT)              # 803 — active image height
BAR = (H - AH) // 2               # letterbox bar height
FPS = 24
DURATION = 84.0
TOTAL = int(FPS * DURATION)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTDIR = os.path.join(ROOT, "_video")
OUT = os.path.join(OUTDIR, "silent.mp4")

# ── Palette ──────────────────────────────────────────────────────────────

WARM_KEY = np.array([255, 168, 78], dtype=np.float32)     # sodium vapour
WARM_DIM = np.array([120, 74, 34], dtype=np.float32)
COLD_KEY = np.array([57, 135, 229], dtype=np.float32)     # #3987e5
ALERT = np.array([250, 178, 25], dtype=np.float32)        # #fab219
ALARM = np.array([208, 59, 59], dtype=np.float32)         # #d03b3b
WHITE = np.array([255, 255, 255], dtype=np.float32)

# ── Scene timeline (matches make_cinematic_audio.py) ─────────────────────

SCENES = [
    ("establish", 0.0, 11.0),
    ("thicken",   11.0, 19.0),
    ("machine",   19.0, 30.0),
    ("detect",    30.0, 44.0),
    ("command",   44.0, 51.0),
    ("intervene", 51.0, 60.0),
    ("machinery", 60.0, 72.0),
    ("resolve",   72.0, 84.0),
]

DETECT_CROSS = 41.4          # the silence, and the alarm
GATE_OPENS = 51.0

# ── Fonts ────────────────────────────────────────────────────────────────

FDIR = r"C:\Windows\Fonts"


def font(name, size):
    p = os.path.join(FDIR, name)
    return ImageFont.truetype(p, size) if os.path.exists(p) else ImageFont.load_default()


F_TITLE = font("segoeuib.ttf", 132)
F_SUB = font("segoeui.ttf", 34)
F_LABEL = font("segoeui.ttf", 26)
F_MONO = font("consola.ttf", 24)
F_MONO_S = font("consola.ttf", 19)
F_BIG = font("segoeuib.ttf", 60)


# ── Easing ───────────────────────────────────────────────────────────────


def c01(x):
    return max(0.0, min(1.0, x))


def ease(x):
    return 1.0 - pow(1.0 - c01(x), 3)


def eio(x):
    x = c01(x)
    return 4 * x ** 3 if x < 0.5 else 1 - pow(-2 * x + 2, 3) / 2


def win(t, a, b):
    return c01((t - a) / (b - a)) if b > a else 1.0


def band(t, a, b, fade=0.6):
    """1.0 inside [a,b] with soft edges — used to cross-dissolve scenes."""
    return min(win(t, a, a + fade), 1.0 - win(t, b - fade, b))


# ═════════════════════════════════════════════════════════════════════════
# Crowd simulation
# ═════════════════════════════════════════════════════════════════════════

N_AGENTS = 412

# Concourse in metres. Agents move right and exit through a stairwell gap
# in the right-hand wall.
# Concourse dimensions, metres.
#
# Tuning note: narrowing this to a 11 m corridor to try to force higher local
# density made things worse, not better — the aperture becomes a larger
# fraction of the wall and the wall-following behaviour dominates. 18 m gives
# the cleanest signal shapes.
#
# The simulation settles at a peak of roughly 2.9 p/m2 with flow collapsing
# to ~0.4 m/s. That is short of the 4 p/m2 seen in a full crush, and it
# should be: a precursor detector exists to fire BEFORE the crush, not at it.
# Rising density plus collapsing flow at 2.9 p/m2 is exactly the state worth
# alarming on, and it is the honest thing to put on screen.
FIELD_W, FIELD_H = 44.0, 18.0
EXIT_X = FIELD_W - 1.0
EXIT_Y = FIELD_H * 0.5


def gap_width(t: float) -> float:
    """Half-width of the exit aperture, metres.

    Wide and healthy at first. From 16 s it closes — a service shutter, a
    stalled escalator, whatever the cause — and the crowd starts to bank up.
    At the intervention it reopens.
    """
    if t < 16.0:
        return 4.2
    if t < DETECT_CROSS:
        return 4.2 - 3.5 * eio(win(t, 16.0, 38.0))
    if t < GATE_OPENS:
        return 0.7
    return 0.7 + 6.0 * eio(win(t, GATE_OPENS, GATE_OPENS + 5.0))


def simulate() -> dict:
    """Pre-compute the whole crowd trajectory. Deterministic."""
    rng = np.random.default_rng(42)
    dt = 1.0 / FPS

    # N_AGENTS (412) is the number of people who pass through during the
    # film, not the number standing there at once. Roughly 120 are present
    # at the start and the rest arrive over time. Holding a fixed population
    # on the field instead saturates it immediately and it jams in the first
    # few seconds no matter how wide the exit is.
    pos = np.full((N_AGENTS, 2), FIELD_W + 5.0, dtype=np.float32)
    vel = np.zeros_like(pos)
    desired = rng.normal(1.30, 0.16, N_AGENTS).astype(np.float32)  # m/s
    active = np.zeros(N_AGENTS, dtype=bool)

    INITIAL = 120
    pos[:INITIAL, 0] = rng.uniform(0.5, FIELD_W * 0.75, INITIAL)
    pos[:INITIAL, 1] = rng.uniform(1.0, FIELD_H - 1.0, INITIAL)
    active[:INITIAL] = True

    # Arrivals per second. Aperture throughput is roughly 1.3 persons per
    # metre of width per second, so at the initial 4.2 m the exit clears
    # ~5.5/s and this rate flows freely. Once the aperture is down to 0.7 m
    # it clears under 1/s, arrivals overwhelm it, and the jam builds on its
    # own. When it reopens to 6.7 m the backlog drains. The whole dramatic
    # arc falls out of that imbalance rather than being keyframed.
    ARRIVAL_RATE = 4.7
    ARRIVALS_END = 62.0
    spawn_carry = 0.0
    next_agent = INITIAL

    P = np.zeros((TOTAL, N_AGENTS, 2), dtype=np.float32)
    A = np.zeros((TOTAL, N_AGENTS), dtype=bool)
    SPEED = np.zeros(TOTAL, dtype=np.float32)
    DENS = np.zeros(TOTAL, dtype=np.float32)

    for f in range(TOTAL):
        t = f / FPS
        g = gap_width(t)

        # Pairwise distances, used for both crowd friction and contact.
        d = pos[:, None, :] - pos[None, :, :]
        r = np.linalg.norm(d, axis=2) + 1e-6
        np.fill_diagonal(r, 1e3)

        # ── Crowd friction: the mechanism that actually produces a stall ──
        #
        # An agent surrounded by others cannot walk at its preferred speed no
        # matter how much it wants to. Counting neighbours within 1.2 m and
        # scaling the preferred speed down is what makes speed collapse
        # toward zero while density keeps climbing — people continuing to
        # arrive into a space nobody can leave.
        #
        # Modelling this as repulsion instead (the obvious first attempt)
        # does the opposite: it pushes agents back out of the crush zone, so
        # density falls exactly when it should be rising.
        # Goal direction: the exit aperture.
        to_exit = np.array([EXIT_X, EXIT_Y], dtype=np.float32) - pos
        dist = np.linalg.norm(to_exit, axis=1, keepdims=True) + 1e-6
        heading = to_exit / dist

        # ── Directional crowd friction ──
        #
        # Only people IN YOUR PATH slow you down. Counting neighbours in all
        # directions deadlocks the crowd permanently: the agent at the very
        # front of the pack, with an open exit directly ahead, is still
        # "surrounded" by the two hundred people behind them, so it never
        # walks away and the jam cannot drain even after the aperture
        # reopens.
        #
        # Counting only those ahead makes the release propagate backward as
        # a rarefaction wave — the front steps off, the space opens behind
        # it, and so on up the queue. That is how real crowds clear, and it
        # is what makes the intervention beat actually resolve.
        rel = -d                                     # vector from i to j
        ahead = np.einsum("ijk,ik->ij", rel, heading) > 0.2
        blockers = ((r < 1.2) & ahead).sum(axis=1).astype(np.float32)

        jam = np.clip((blockers - 2.0) / 4.0, 0.0, 1.0)
        effective = desired * (1.0 - 0.95 * jam)

        drive = heading * effective[:, None]

        # Contact repulsion only — enough to stop bodies occupying the same
        # point, far too weak to unjam the crowd.
        # 0.45 m minimum separation caps achievable packing near 4 p/m2,
        # which is the right order for a genuine crush.
        contact = r < 0.45
        push = np.zeros_like(pos)
        if contact.any():
            wgt = np.where(contact, (0.45 - r) / 0.45, 0.0)
            push = np.einsum("ij,ijk->ik", wgt, d / r[:, :, None]) * 0.50

        # Wall at the exit: only the aperture lets anyone through. Blocked
        # agents are steered laterally toward the opening rather than shoved
        # back upstream.
        wall = np.zeros_like(pos)
        near_wall = pos[:, 0] > EXIT_X - 1.2
        off_axis = np.abs(pos[:, 1] - EXIT_Y) > g
        blocked = near_wall & off_axis
        wall[blocked, 0] -= 1.1
        wall[blocked, 1] += np.sign(EXIT_Y - pos[blocked, 1]) * 2.2

        # Top and bottom walls.
        wall[:, 1] += np.clip(1.0 - pos[:, 1], 0, None) * 3.0
        wall[:, 1] -= np.clip(pos[:, 1] - (FIELD_H - 1.0), 0, None) * 3.0

        # Jammed agents also lose the ability to accelerate — a heavily
        # packed crowd is viscous, not elastic.
        tau = 0.45 + 1.6 * jam
        accel = (drive - vel) / tau[:, None] + push + wall
        vel += accel * dt

        speed = np.linalg.norm(vel, axis=1)
        cap = np.minimum(speed, np.maximum(effective * 1.4, 0.06)) / (speed + 1e-6)
        vel *= cap[:, None]
        pos += vel * dt * active[:, None]

        # Through the aperture and out.
        through = (pos[:, 0] > EXIT_X) & (np.abs(pos[:, 1] - EXIT_Y) <= g)
        active &= ~through
        pos[~active, 0] = FIELD_W + 5.0

        # Arrivals enter from the left at a steady rate.
        if t < ARRIVALS_END and next_agent < N_AGENTS:
            spawn_carry += ARRIVAL_RATE * dt
            n_spawn = int(spawn_carry)
            spawn_carry -= n_spawn
            for _ in range(n_spawn):
                if next_agent >= N_AGENTS:
                    break
                pos[next_agent, 0] = rng.uniform(0.2, 1.4)
                pos[next_agent, 1] = rng.uniform(1.2, FIELD_H - 1.2)
                vel[next_agent] = 0.0
                active[next_agent] = True
                next_agent += 1

        P[f] = pos
        A[f] = active

        live = active & (pos[:, 0] < EXIT_X)
        # ── Metrics ──
        #
        # Density is LOCAL, not headcount over a nominal zone area. Dividing
        # a headcount by 8 x 18 m spreads a tight pack across 144 m2 and
        # reports ~1.7 p/m2 for what is physically a 4 p/m2 crush. Counting
        # neighbours inside a 1.5 m disc and taking a high percentile
        # measures the densest part of the crowd, which is the part that
        # kills people. The real system does the same thing via the
        # per-camera homography.
        #
        # Speed is averaged over that same densest cohort, for the reason
        # discovered earlier: a whole-field mean is dominated by people
        # upstream who are still walking freely.
        # Both signals are read from a FIXED spatial zone — the 10 m bank in
        # front of the aperture — exactly as a real camera would.
        #
        # An earlier version tracked "the densest 30% of agents" instead.
        # That looks equivalent but never recovers: once the exit reopens and
        # the free-moving people leave, the metric simply follows whoever is
        # still stuck, so it reports a permanent stall while the concourse
        # visibly empties. Anchoring to geometry rather than to a cohort is
        # what lets the zone clear and the speed come back.
        zone = live & (pos[:, 0] > EXIT_X - 10.0)
        if zone.sum() > 8:
            disc_area = np.pi * 1.5 ** 2
            local = (r[np.ix_(zone, zone)] < 1.5).sum(axis=1) / disc_area
            DENS[f] = float(np.percentile(local, 85))
            SPEED[f] = float(np.linalg.norm(vel[zone], axis=1).mean())
        elif f > 0:
            # Zone empty: hold density, let speed drift back to free walking.
            DENS[f] = DENS[f - 1] * 0.97
            SPEED[f] = SPEED[f - 1] * 0.9 + 1.25 * 0.1

    return {"pos": P, "active": A, "speed": SPEED, "dens": DENS}


# ═════════════════════════════════════════════════════════════════════════
# Rendering
# ═════════════════════════════════════════════════════════════════════════

# Concourse maps into the frame with a slight perspective squeeze.
MX, MY = 60, 70
PW, PH = W - 2 * MX, AH - 2 * MY


def project(p: np.ndarray) -> np.ndarray:
    """Field metres to frame pixels, with a mild vertical perspective."""
    x = p[:, 0] / FIELD_W
    y = p[:, 1] / FIELD_H
    squeeze = 0.62 + 0.38 * x            # far side compresses slightly
    py = 0.5 + (y - 0.5) * squeeze
    return np.column_stack([MX + x * PW, MY + py * PH])


def splat(buf, pts, colour, radius, intensity):
    """Additive dots. cv2.circle is C++, so this stays cheap at 412 agents."""
    layer = np.zeros(buf.shape[:2], dtype=np.float32)
    for x, y in pts.astype(np.int32):
        if -20 < x < W + 20 and -20 < y < AH + 20:
            cv2.circle(layer, (x, y), radius, 1.0, -1, cv2.LINE_AA)
    buf += layer[:, :, None] * colour[None, None, :] * intensity


def draw_architecture(buf, t, warm):
    """Suggested station geometry — floor grid, platform edge, exit throat."""
    layer = np.zeros((AH, W), dtype=np.float32)

    for i in range(11):
        x = MX + PW * i / 10
        cv2.line(layer, (int(x), MY), (int(x), MY + PH), 0.055, 1, cv2.LINE_AA)
    for j in range(6):
        y = MY + PH * j / 5
        cv2.line(layer, (MX, int(y)), (MX + PW, int(y)), 0.045, 1, cv2.LINE_AA)

    # Exit throat, tracking the live aperture.
    g = gap_width(t)
    ex = MX + PW * (EXIT_X / FIELD_W)
    y0 = MY + PH * (0.5 + ((EXIT_Y - g) / FIELD_H - 0.5) * 1.0)
    y1 = MY + PH * (0.5 + ((EXIT_Y + g) / FIELD_H - 0.5) * 1.0)
    cv2.line(layer, (int(ex), MY), (int(ex), int(y0)), 0.30, 3, cv2.LINE_AA)
    cv2.line(layer, (int(ex), int(y1)), (int(ex), MY + PH), 0.30, 3, cv2.LINE_AA)

    buf += layer[:, :, None] * warm[None, None, :] * 0.55


def draw_density_field(buf, pos, strength):
    """Blurred occupancy heat, cool where sparse and hot where it banks up."""
    if strength <= 0.01:
        return
    acc = np.zeros((AH, W), dtype=np.float32)
    for x, y in pos.astype(np.int32):
        if 0 <= x < W and 0 <= y < AH:
            acc[y, x] += 1.0

    # Blur at quarter resolution and scale back up — a 34-px sigma blur on a
    # full-res plate is the single most expensive call in the frame, and the
    # result is a soft field where the extra detail is invisible anyway.
    small = cv2.resize(acc, (W // 4, AH // 4), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), 34 / 4)
    acc = cv2.resize(small, (W, AH), interpolation=cv2.INTER_LINEAR)

    m = acc.max()
    if m < 1e-6:
        return
    acc /= m

    heat = np.zeros((AH, W, 3), dtype=np.float32)
    cool = np.clip(acc * 2.2, 0, 1)
    hot = np.clip((acc - 0.42) * 2.6, 0, 1)
    heat += cool[:, :, None] * COLD_KEY[None, None, :] * 0.30
    heat += hot[:, :, None] * ALARM[None, None, :] * 0.55
    buf += heat * strength


def draw_tracking(buf, pos, alpha, boxed=True):
    """Thin instrument-style boxes and velocity tails over each agent."""
    if alpha <= 0.01:
        return
    layer = np.zeros((AH, W), dtype=np.float32)
    for x, y in pos.astype(np.int32):
        if not (0 <= x < W and 0 <= y < AH):
            continue
        if boxed:
            cv2.rectangle(layer, (x - 7, y - 11), (x + 7, y + 11),
                          0.55, 1, cv2.LINE_AA)
        else:
            cv2.circle(layer, (x, y), 3, 0.5, 1, cv2.LINE_AA)
    buf += layer[:, :, None] * COLD_KEY[None, None, :] * alpha


def instrument_panel(img, t, sim, alpha):
    """Two readouts: density climbing, speed collapsing, and the crossing."""
    if alpha <= 0.01:
        return
    d = ImageDraw.Draw(img, "RGBA")
    a = int(255 * alpha)

    x0, y0, x1, y1 = W - 640, 130, W - 90, 560
    d.rounded_rectangle([x0, y0, x1, y1], 10,
                        fill=(10, 10, 10, int(200 * alpha)),
                        outline=(58, 58, 56, a), width=2)

    f0, f1 = int(19 * FPS), int(min(t, DETECT_CROSS + 1.4) * FPS)
    if f1 <= f0 + 2:
        return

    dens = sim["dens"][f0:f1]
    spd = sim["speed"][f0:f1]
    n = len(dens)

    for gi, (series, label, unit, colour, top) in enumerate([
        (dens, "DENSITY", "p/m2", ALERT, 190),
        (spd, "MEAN SPEED", "m/s", COLD_KEY, 380),
    ]):
        col = tuple(int(c) for c in colour) + (a,)
        d.text((x0 + 28, top - 42), label, font=F_MONO_S,
               fill=(150, 148, 142, a))

        gx0, gx1 = x0 + 28, x1 - 110
        gy0, gy1 = top, top + 120
        for k in range(4):
            gy = gy0 + (gy1 - gy0) * k / 3
            d.line([(gx0, gy), (gx1, gy)], fill=(44, 44, 42, a), width=1)

        smax = max(series.max(), 1e-3) * 1.15
        pts = [
            (gx0 + (gx1 - gx0) * i / max(n - 1, 1),
             gy1 - (series[i] / smax) * (gy1 - gy0))
            for i in range(n)
        ]
        if len(pts) > 1:
            d.line(pts, fill=col, width=3, joint="curve")
            ex, ey = pts[-1]
            d.ellipse([ex - 5, ey - 5, ex + 5, ey + 5], fill=col)

        d.text((x1 - 96, gy0 + 44), f"{series[-1]:.2f}", font=F_MONO,
               fill=(255, 255, 255, a))
        d.text((x1 - 96, gy0 + 74), unit, font=F_MONO_S,
               fill=(150, 148, 142, a))

    # The threshold crossing.
    if t >= DETECT_CROSS:
        p = ease(win(t, DETECT_CROSS, DETECT_CROSS + 0.5))
        pulse = 0.65 + 0.35 * math.sin(t * 9.0)
        aa = int(255 * alpha * p * pulse)
        d.rounded_rectangle([x0 + 24, y1 - 84, x1 - 24, y1 - 24], 8,
                            fill=(48, 16, 16, int(200 * alpha * p)),
                            outline=tuple(int(c) for c in ALARM) + (aa,), width=2)
        d.ellipse([x0 + 44, y1 - 62, x0 + 60, y1 - 46],
                  fill=tuple(int(c) for c in ALARM) + (aa,))
        d.text((x0 + 78, y1 - 64), "STAMPEDE PRECURSOR", font=F_LABEL,
               fill=(255, 255, 255, int(255 * alpha * p)))


def centred(d, y, s, f, colour, alpha):
    if alpha <= 0.01:
        return
    d.text((W // 2, y), s, font=f,
           fill=tuple(int(c) for c in colour) + (int(255 * alpha),),
           anchor="mm")


# ── Scenes ───────────────────────────────────────────────────────────────


def render_frame(t: float, sim: dict) -> np.ndarray:
    f = min(int(t * FPS), TOTAL - 1)
    buf = np.zeros((AH, W, 3), dtype=np.float32)

    pos_m = sim["pos"][f]
    live = sim["active"][f] & (pos_m[:, 0] < EXIT_X + 0.5)
    pts = project(pos_m[live])

    # How far we have travelled from the warm human world into the cold
    # machine one. Drives grade, architecture tint and overlay strength.
    cold = eio(win(t, 17.0, 24.0)) * (1.0 - eio(win(t, 52.0, 60.0)))
    warm_now = WARM_KEY * (1 - cold * 0.55) + COLD_KEY * (cold * 0.55)

    draw_architecture(buf, t, warm_now)

    # Intervention floods the space with clean white light.
    flood = eio(win(t, 51.0, 53.5)) * (1.0 - 0.35 * eio(win(t, 70.0, 84.0)))

    # ── Crowd ──
    if t < 74.0:
        agent_col = warm_now * (1 - flood) + WHITE * flood
        base_i = 0.85 + 0.35 * flood
        splat(buf, pts, agent_col, 5, base_i * 0.55)
        splat(buf, pts, agent_col, 2, base_i * 1.0)

    # ── Analytics overlay ──
    draw_density_field(buf, pts, cold * 0.9)
    draw_tracking(buf, pts, cold * 0.55, boxed=t < 44.0)

    # ── Hardware macro beat: abstract PCB / array / lens ──
    if 60.0 <= t < 72.0:
        buf *= 1.0 - eio(win(t, 60.0, 61.2)) * 0.92
        draw_machinery(buf, t)

    # ── Post: bloom (computed at quarter res — 16x cheaper, same look) ──
    bright = np.clip(buf - 0.55, 0, None)
    small = cv2.resize(bright, (W // 4, AH // 4), interpolation=cv2.INTER_AREA)
    b1 = cv2.GaussianBlur(small, (0, 0), 22 / 4)
    b2 = cv2.GaussianBlur(small, (0, 0), 70 / 4)
    glow = b1 * 1.5 + b2 * 0.7
    buf += cv2.resize(glow, (W, AH), interpolation=cv2.INTER_LINEAR)

    # ── Text and instrumentation ──
    img = Image.fromarray(np.clip(buf * 255, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img, "RGBA")
    draw_text_layer(d, img, t, sim)

    frame = np.asarray(img).astype(np.float32)

    # ── Grade ──
    frame = apply_grade(frame, t, cold)

    return frame


def draw_machinery(buf, t):
    """Four macro beats — PCB traces, mic array, breathing LED, lens."""
    local = t - 60.0
    idx = min(3, int(local / 3.0))
    p = (local - idx * 3.0) / 3.0
    a = min(win(local - idx * 3.0, 0.0, 0.5), 1.0 - win(local - idx * 3.0, 2.5, 3.0))
    layer = np.zeros((AH, W), dtype=np.float32)
    cx, cy = W // 2, AH // 2

    if idx == 0:      # PCB traces
        rng = np.random.default_rng(2)
        for i in range(46):
            x = int(rng.uniform(200, W - 200))
            y = int(rng.uniform(120, AH - 120))
            for _ in range(rng.integers(2, 5)):
                nx = x + int(rng.choice([-1, 0, 1]) * rng.uniform(40, 190))
                ny = y + int(rng.choice([-1, 0, 1]) * rng.uniform(40, 130))
                cv2.line(layer, (x, y), (nx, ny), 0.5, 2, cv2.LINE_AA)
                x, y = nx, ny
            cv2.circle(layer, (x, y), 5, 0.85, -1, cv2.LINE_AA)
        buf += layer[:, :, None] * COLD_KEY[None, None, :] * a * 0.8

    elif idx == 1:    # 4-mic MEMS array
        s = 150
        for dx in (-s, s):
            for dy in (-s, s):
                cv2.circle(layer, (cx + dx, cy + dy), 42, 0.55, 2, cv2.LINE_AA)
                cv2.circle(layer, (cx + dx, cy + dy), 12, 0.9, -1, cv2.LINE_AA)
        cv2.rectangle(layer, (cx - s - 90, cy - s - 90),
                      (cx + s + 90, cy + s + 90), 0.35, 2, cv2.LINE_AA)
        # A wavefront crossing the array.
        rad = int(120 + 620 * p)
        cv2.circle(layer, (cx - 420, cy - 180), rad, 0.30 * (1 - p), 2, cv2.LINE_AA)
        buf += layer[:, :, None] * COLD_KEY[None, None, :] * a * 0.9

    elif idx == 2:    # status LED breathing in the dark
        pulse = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(local * 3.4))
        cv2.circle(layer, (cx, cy), 16, 1.0, -1, cv2.LINE_AA)
        cv2.circle(layer, (cx, cy), 70, 0.10, 2, cv2.LINE_AA)
        buf += layer[:, :, None] * np.array([80, 255, 130], np.float32)[None, None, :] * a * pulse * 0.9

    else:             # lens element, concourse inverted within it
        cv2.circle(layer, (cx, cy), 250, 0.30, 3, cv2.LINE_AA)
        cv2.circle(layer, (cx, cy), 186, 0.22, 2, cv2.LINE_AA)
        cv2.ellipse(layer, (cx - 70, cy - 90), (110, 46), -32, 0, 360, 0.28, -1, cv2.LINE_AA)
        buf += layer[:, :, None] * COLD_KEY[None, None, :] * a * 0.75


def draw_text_layer(d, img, t, sim):
    # Scene 1 — opening figures
    a = band(t, 1.2, 10.4, 1.0)
    if a > 0.01:
        centred(d, AH - 130, "1 9 0 0   H O U R S", F_SUB, WARM_KEY * 0.9, a * 0.85)
        centred(d, AH - 88, "412 people   ·   nothing is wrong",
                F_LABEL, np.array([170, 168, 160], np.float32), a * 0.75)

    # Scene 3 — the machine announces itself
    a = band(t, 19.6, 29.4, 0.8)
    if a > 0.01:
        d.text((70, 70), "ANALYTICS LAYER  ·  40 fps  ·  412 tracked",
               font=F_MONO_S, fill=(150, 200, 255, int(200 * a)))

    # Scene 4 — instrument panel
    instrument_panel(img, t, sim, band(t, 30.2, 43.6, 0.9))

    # Scene 5 — command centre caption
    a = band(t, 44.4, 50.6, 0.7)
    if a > 0.01:
        centred(d, AH - 120, "480 ms  concourse to control room",
                F_LABEL, COLD_KEY, a * 0.9)

    # Scene 6 — the intervention
    a = band(t, 52.0, 59.4, 0.8)
    if a > 0.01:
        centred(d, AH - 120, "LIGHTS TO FULL   ·   EGRESS OPENED",
                F_SUB, WHITE, a * 0.85)
        centred(d, AH - 74, "ninety seconds of warning",
                F_LABEL, np.array([180, 178, 170], np.float32), a * 0.7)

    # Scene 7 — hardware captions
    for i, label in enumerate([
        "STM32L476RGT3   ·   field controller",
        "4x MEMS array   ·   GCC-PHAT bearing",
        "edge inference node   ·   INT8",
        "3 cameras   ·   that is all it took",
    ]):
        a = band(t, 60.4 + i * 3.0, 62.9 + i * 3.0, 0.45)
        if a > 0.01:
            centred(d, AH - 96, label, F_LABEL, COLD_KEY, a * 0.95)

    # Scene 8 — resolution
    a = ease(win(t, 74.0, 76.5))
    if a > 0.01:
        out = 1.0
        centred(d, AH // 2 - 40, "NETRA", F_TITLE, WHITE, a * out)
        b = ease(win(t, 76.0, 78.0))
        centred(d, AH // 2 + 56,
                "Networked Edge Threat Recognition & Analytics",
                F_SUB, np.array([180, 178, 170], np.float32), b * 0.9)
        c = ease(win(t, 79.0, 81.0)) * (1.0 - win(t, 83.0, 84.0))
        centred(d, AH // 2 + 150, "nothing happened.  that was the point.",
                F_LABEL, np.array([140, 138, 132], np.float32), c * 0.9)


def apply_grade(frame, t, cold):
    """Colour grade, chromatic aberration, grain, vignette, letterbox."""
    # Warm/cold channel balance.
    frame[:, :, 0] *= 1.06 - 0.16 * cold          # R
    frame[:, :, 2] *= 0.90 + 0.24 * cold          # B

    # Lift/crush: filmic toe, slightly raised blacks.
    frame = np.clip(frame, 0, 255) / 255.0
    frame = np.clip(frame * 1.06 - 0.012, 0, 1)
    frame = frame ** 0.98

    # Chromatic aberration — a one-pixel opposed shift on R and B. A proper
    # radial warp needs three warpAffine calls per frame; at this magnitude
    # the shift is visually indistinguishable and effectively free.
    frame[:, 1:, 0] = frame[:, :-1, 0]      # red  drifts right
    frame[:, :-1, 2] = frame[:, 1:, 2]      # blue drifts left

    # Vignette.
    global _VIG
    if _VIG is None or _VIG.shape[:2] != frame.shape[:2]:
        h, w = frame.shape[:2]
        yy, xx = np.mgrid[0:h, 0:w]
        r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
        _VIG = np.clip(1.0 - 0.42 * np.clip(r - 0.35, 0, None) ** 1.6, 0, 1)[:, :, None]
    frame *= _VIG

    # 35 mm grain — stronger in shadow, as real stock behaves.
    #
    # Generated at quarter resolution and bilinearly upscaled. This is both
    # ~16x cheaper than full-res noise plus a blur, and a better match for
    # real grain, which clumps rather than sitting one grain per pixel.
    h, w = frame.shape[:2]
    rng = np.random.default_rng(int(t * 1000) % 99991)
    g_small = rng.standard_normal((h // 4, w // 4)).astype(np.float32)
    g = cv2.resize(g_small, (w, h), interpolation=cv2.INTER_LINEAR)
    lum = frame.mean(axis=2)
    frame += (g * (0.026 + 0.024 * (1.0 - lum)))[:, :, None]

    frame = np.clip(frame * 255, 0, 255).astype(np.uint8)

    # Letterbox into the 16:9 delivery frame.
    out = np.zeros((H, W, 3), dtype=np.uint8)
    out[BAR:BAR + AH] = frame
    return out


_VIG = None


# ── Main ─────────────────────────────────────────────────────────────────


def main() -> int:
    os.makedirs(OUTDIR, exist_ok=True)

    print("simulating crowd (412 agents)...")
    sim = simulate()
    print(f"  peak density {sim['dens'].max():.2f} p/m2  "
          f"min speed {sim['speed'][int(20*FPS):int(42*FPS)].min():.2f} m/s")

    writer = cv2.VideoWriter(OUT, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    if not writer.isOpened():
        print(f"error: cannot open {OUT}", file=sys.stderr)
        return 1

    print(f"rendering {TOTAL} frames...")
    for i in range(TOTAL):
        t = i / FPS
        frame = render_frame(t, sim)
        writer.write(cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
        if i % 120 == 0:
            print(f"  {i:5d}/{TOTAL}  t={t:5.1f}s")

    writer.release()
    mb = os.path.getsize(OUT) / (1024 * 1024)
    print(f"\nWrote {OUT}  ({mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# NETRA-3 — Crowd Capacity Model

Version 1.0 — the site as capacity nodes and metered routes

Reference for `backend/app/services/crowdgraph.py`, the `/crowd/*` endpoints in
`backend/app/routers/crowd.py`, and the `zones` / `zone_links` tables that
configure them. Read alongside `03_LLD.md` §1 and `12_ICD.md` §3.

---

## 1. What this subsystem answers

One question, for the whole site at once:

> If gate G releases N people over T seconds, does any downstream zone breach a
> safe density within the forecast horizon — and if not all of them, what is the
> largest cohort that would not?

Plus its continuous form, with nothing released: *given what the cameras report
right now, is the site already on a trajectory that ends over a safety ceiling?*

This is the layer that **decides**. Everything about its construction follows
from that: deterministic, cheap enough to run for every sector on every tick,
and identical every time it runs on the same inputs.

---

## 2. Why physics and not a trained model

There is no corpus of labelled stampedes. Crowd disasters are rare, the footage
that exists is fragmentary and uncalibrated, and a classifier trained on a
handful of events would have memorised eleven video clips.

Pedestrian *dynamics* has been measured empirically for fifty years and is well
characterised. So the safety loop is arithmetic over published relations, and
the learned models sit either side of it:

| Layer | Method | Why |
|---|---|---|
| Upstream — counts, flows, tracks from pixels | Learned (YOLOv8, ByteTrack) | Training data is abundant |
| **Decision — will this breach, and at what cohort** | **Deterministic** | **No training data exists; must be reproducible and auditable** |
| Downstream — narration, prioritisation for operators | Learned (agent base) | Wrong wording is recoverable; a wrong gate decision is not |

A forecast that a review board can recompute by hand is worth more here than one
that is marginally better calibrated and unexplainable.

---

## 3. The physics

### 3.1 Speed falls with density — Weidmann (1993)

```
v(ρ) = v_free · (1 − exp(−γ · (1/ρ − 1/ρ_jam)))
```

| Constant | Value | Meaning |
|---|---|---|
| `FREE_SPEED_MPS` | 1.34 m/s | Unimpeded walking speed |
| `JAM_DENSITY` | 5.4 p/m² | Movement stops |
| `WEIDMANN_GAMMA` | 1.913 | Shape parameter |

The exponential form is used rather than a linear decay because linear
over-predicts speed across the 2–4 p/m² band, which is exactly the band where
the answer matters.

### 3.2 Throughput peaks and then collapses

Specific flow — persons per metre of clear width per second — is `ρ · v(ρ)`. It
rises, peaks, and **falls**:

| Quantity | Value | |
|---|---|---|
| `CRITICAL_DENSITY` | ≈ **1.75 p/m²** | Where specific flow peaks (solved numerically, so it tracks the constants) |
| Peak specific flow | ≈ **1.225 p/m/s** | Per metre of clear width |

**This is the counter-intuitive half of the model and the reason it exists.** A
denser crowd does not move more people through a gate. Past ~1.75 p/m²,
throughput *falls*, so releasing more people into a congested corridor reduces
the rate at which it drains. Progressive crowd collapse is the mechanism, and it
is arithmetic, not a pattern to be learned.

Every counter-intuitive recommendation the system makes traces to the falling
half of this curve.

### 3.3 Level of service — Fruin

Reported per zone, and it depends on what the floor is *for*: someone standing
in a queue expects to be closer to strangers than someone walking down a
corridor. Upper density bound per band, p/m²:

| Band | Walkway | Queuing |
|---|---|---|
| A | 0.31 | 0.83 |
| B | 0.43 | 1.11 |
| C | 0.72 | 1.43 |
| D | 1.08 | 3.33 |
| E | 2.17 | 5.00 |
| F | > 2.17 | > 5.00 |

1.0 p/m² is queuing band **B** and walkway band **D** — the same density,
comfortable standing and degraded walking. Set `zones.is_queuing` accordingly;
it changes reported LoS but not the safety ceiling.

### 3.4 Link flow — Daganzo supply and demand

A route's throughput is the lesser of what upstream offers and what downstream
will accept:

```
capacity = width_m · max_specific_flow
demand   = capacity                    if ρ_up   ≥ ρ_crit  else width · q(ρ_up)
supply   = capacity                    if ρ_down ≤ ρ_crit  else width · q(ρ_down)
flow     = min(demand, supply)
```

The supply half must use the **falling** branch only. An earlier version derived
capacity from the destination density alone; because specific flow rises up to
~1.75 p/m², a filling downstream zone appeared to *pull harder* and congestion
propagated the wrong way — blocking the exit made the feeding corridors emptier.
Getting this backwards inverts the entire model, so
`TestBackPressure::test_link_flow_falls_as_the_receiving_zone_congests` pins it.

---

## 4. The site as a graph

Deliberately **not** the camera layout. A zone is a piece of floor with an area
and a safe density; it may be watched by one camera, four, or none.

### 4.1 Zones

`CapacityZone` ← `zones` table.

| Field | Column | Notes |
|---|---|---|
| `usable_area_sqm` | `usable_area_sqm` | Floor a person can actually stand on |
| `queuing` | `is_queuing` | Fruin band selection only |
| `max_density` | `max_density` | The **safety ceiling** |
| `sink` | `is_egress` | This row is a way *out* of the site |

**Usable area, not gross.** Gross area minus pillars, barriers, planters and the
dead strip against walls. Using gross area is the most common way a capacity
model flatters itself. `usable_area_sqm` is nullable and falls back to
`area_sqm`; when it does, `/crowd/outlook` says so.

### 4.2 The two ceilings are different numbers

| | Value | Role |
|---|---|---|
| `max_density` | per zone, ≤ 4.0 | Breaches are judged against this |
| `CRUSH_DENSITY` | 4.0 p/m² | People lose control of their own movement; pressure waves propagate |
| `JAM_DENSITY` | 5.4 p/m² | The simulation is *clamped* here |

Conflating them hides exactly the event this module exists to predict. Clamp
occupancy at the safety ceiling and a zone pins at 3.99 p/m² and never registers
a breach — so a release that would drive a hall to a lethal 5 p/m² reports as
safe. The simulation is clamped at the physical limit; breaches are judged well
below it.

**`max_density` is not `density_crit`.** They look like the same number and are
not. `density_crit` is a console alarm threshold that operators retune freely —
in this deployment it had drifted to 5.30 for one zone, which as a *safety*
ceiling is above the crush density and just under the jam density. Set
`max_density` explicitly and keep every value at or below `CRUSH_DENSITY`. See
`15_Defects_and_Fixes.md` D-29.

### 4.3 Links

`Link` ← `zone_links` table. Directed; `(src, dst)` is unique.

**`width_m` is the CLEAR width at the narrowest point.** A 4 m corridor with a
1.2 m gate in it is a **1.2 m** link, because the gate is what meters the flow.
This single number decides where the bottleneck is, and every forecast
downstream of it depends on being right. It is survey data, which is why
`02_seed.sql` upserts links with `DO UPDATE` — the file wins, so re-running
corrects drift rather than preserving it (D-28).

### 4.4 Side exits are sink zones

A fire exit, side passage or set of street doors is modelled as a zone with
`is_egress = true` plus a link into it. A sink:

- has **zero density** however many arrive — outside does not fill up
- has **infinite jam capacity**, so it never refuses people
- **never breaches**, and reports `headroom_persons: null` rather than `0.0`,
  which would read as "full"
- is **flushed every step**, accumulating into `egress_persons`
- **needs no camera**, and is therefore exempt from the metric-freshness check.
  Without that exemption a sink could never be fresh and would park the whole
  site on `status: "unknown"` for ever
- **cannot be released into** — `/crowd/forecast` returns 422

`zones.area_sqm` is `NOT NULL CHECK (> 0)`, so an egress row needs a nominal
value. It is ignored: a sink has no density.

**Why a zone-and-link rather than a drain rate.** A scalar drain removes people
at a fixed persons/second however dense the crowd at the door. A link removes
them at what the door's clear width can actually pass — which *falls* once the
crowd in front of it packs past the critical density. A door that quietly stops
coping exactly when it is needed most is the failure worth seeing, and only the
link form can see it.

---

## 5. Drain semantics — the invariant that bit us

`ZoneState.drain_pps` counts **only** what leaves by routes the graph does not
model.

A camera's `flow_out` is the zone's **total** outflow. Feeding that in for a zone
that also has an outbound link subtracts those people twice — once as drain, once
along the link — and the drained copy is *destroyed* rather than delivered. Both
sides of the link then read emptier than they will be.

The error is **optimistic**, which is the one direction a gate decision must not
lean. `/crowd/outlook` had 300 standing people drain to zero inside the horizon,
and the authorised cohort was 41% too large (D-26).

So the loader takes drain **only from terminal zones**, asking
`CrowdGraph.has_outbound()`:

```python
drain_pps = 0.0 if crowd.has_outbound(zone_id) else float(metric.flow_out or 0)
```

The cost: a zone with a modelled link *and* real unmodelled side exits reads
slightly **pessimistic**, because its genuine drain is dropped too. That is the
safe direction, and the honest fix is §4.4 — give the exit a zone and a link
rather than smuggle it in through a field that means something else.

---

## 6. The simulation

Explicit discrete time (`dt = 1 s` by default), not a closed form, because link
capacities depend on the densities they are feeding and those change as the
cohort moves. The system is coupled, and the coupling is the interesting part.

Per step, in this order:

1. **Admit** part of the cohort, metered by the room physically available. People
   who do not fit stay outside and are reported, not silently dropped.
2. **Move** people along links, computed against the state at the *start* of the
   step, so the order zones are visited cannot change the result.
3. **Flush sinks**, accumulating egress.
4. **Apply unmodelled drain** (terminal zones only).
5. **Record** peak density, and the first time each zone crosses its ceiling.

### 6.1 Conservation

Nobody may be created or destroyed. With every drain zeroed, a site holds
exactly what it started with plus what was admitted; the only way out is through
a modelled door. Verified live at `300.0` of 300 people, and pinned by
`TestSideExits::test_nobody_is_lost_between_the_compartment_and_the_street`.

This invariant is the one that would have caught D-26 immediately, which is why
it is now a test.

### 6.2 The recommended cohort

`limit` verdicts bisect for the largest cohort that breaches nothing. Peak
density is monotone in cohort size — a larger release cannot make a zone less
dense — so bisection is exact to its tolerance rather than a heuristic, and
`TestMonotonicity` pins the property it relies on.

Tolerance is 1 person, floored, so the recommendation errs conservative by at
most ~2. Measured against the reference site, releasing into the Entry Corridor
over 60 s: **256 safe** at 3.491 p/m², **257 breaching** at 3.516, recommendation
**256** — the boundary itself.

Metering is the lever an operator actually has. The same 5000-person request
yields **167 / 256 / 432 / 784** as the release window stretches 30 s → 240 s.
Roughly linear in the window, because the binding constraint is how fast people
arrive rather than how many there are in total.

---

## 7. The endpoints

Base `/api/v1`, bearer JWT, **viewer** role. No model, no LLM, no network beyond
the database.

The console surfaces all three in **Capacity & release**
(`frontend/components/CapacityForecast.tsx`): the outlook polls every 5 s, the
forecast runs on demand. Two rules that panel follows, both of them consequences
of defects in this document — a verdict is never conveyed by colour alone, and a
zone with no recent metric renders as `—` rather than as the zeros the API
projects for it.

### `GET /crowd/graph`

The capacity topology plus the constants the forecast rests on — critical
density, peak specific flow, and per-link capacity. `capacity_at_max` and
`jam_capacity` are `null` for a sink (the latter is literally infinite, which is
not JSON).

### `GET /crowd/outlook?horizon_s=`

Project forward from current camera state, releasing nothing. A breach here is
not hypothetical: it says the site is already on a trajectory that ends over a
ceiling without anyone opening anything.

| `status` | Meaning |
|---|---|
| `clear` | Every zone reported, nothing near the critical density |
| `watch` | Some zone reaches ≥ `CRITICAL_DENSITY` within the horizon |
| `unknown` | **One or more zones have no recent metric** |
| `breach` | Some zone crosses its ceiling |

`unknown` outranks `watch` and `clear`; a real `breach` outranks `unknown`,
because it came from a zone that *did* report and is the more urgent fact.

Stale zones are projected as **empty**, so reporting `clear` would be a green
light computed from absent data — the one thing a wall display must never show
(D-27). `stale_zones` lists them.

### `POST /crowd/forecast`

```json
{ "gate_zone": 1, "cohort": 500, "release_seconds": 60, "horizon_s": 300 }
```

| Verdict | Meaning |
|---|---|
| `safe` | The whole cohort clears the horizon |
| `limit` | `safe_cohort` is the largest that does |
| `deny` | A zone is already over its ceiling with nothing released |

`admitted` / `not_admitted` report how many physically got through the gate. A
forecast that says `safe` when most of the cohort never fit is not safe, it is
unfinished — the remainder are still outside the gate, which is its own hazard
and one this graph does not see. That case is downgraded to `limit` and stated in
`reasons`.

`reasons` is prose aimed at an operator, and always explains *why*: an operator
told only "no" will override it; told that adding people slows the drain, they
have something to act on.

Every response carries **`provenance`** — whether the topology it computed from
was measured or invented, which routes are unmeasured, and which zones fell back
to gross area. The model cannot tell the difference and will render a cohort just
as confidently either way, so the distinction has to travel with the answer.

`POST /crowd/forecast` writes an **audit-log** row (`crowd.forecast`) carrying the
request, the verdict, the recommended cohort and the worst zone. It is the only
call to `audit()` in this codebase that changes no state, and it is there because
the pair *(what was recommended, what the operator then did)* is the only
evidence that would ever show this model was wrong. Without it there is no record
of a gate opened against a `deny`, no post-incident review, and no data for
recalibrating the ceilings.

| Refusal | Code |
|---|---|
| No zones configured | 409 |
| Gate zone has no recent metric | 409 |
| Unknown release zone | 422 |
| Release zone is an exit | 422 |

Refusing to forecast a release into a zone whose occupancy is unknown is
deliberate: the alternative is a confident answer computed from a zero.

---

## 8. Configuring a site

1. Survey **usable** area per zone, not gross. Set `zones.area_surveyed = true`
   only once measured.
2. Set `max_density` explicitly per zone, at or below 4.0. Do not alias
   `density_crit`.
3. Set `is_queuing` where people stand and wait rather than walk.
4. Add a `zone_links` row per route, with the **clear width at the narrowest
   point**. Set `surveyed`, `surveyed_at` and `surveyed_by` when it has been
   measured on site — and not before.
5. Add an `is_egress` zone plus a link for **every** unmodelled way out. A zone
   with an outbound link and an unmodelled exit reads pessimistic until you do.

Until steps 1 and 4 are done, `/crowd/*` reports `provenance.surveyed: false` and
the console shows **Topology not surveyed** above every figure, with *from
unsurveyed dimensions* beside the recommended cohort. That is deliberate: the
arithmetic is sound, which is exactly what makes an unsurveyed graph dangerous —
without the label, a guessed width produces a confident-looking instruction to
move several hundred people.

The NETRA-3 reference site, as seeded:

| Zone | Usable | Type | Ceiling |
|---|---|---|---|
| Entry Corridor | 40 m² | walkway | 3.50 |
| Main Concourse | 155 m² | walkway | 4.00 |
| Access Gate | 18 m² | queuing | 3.00 |
| West street doors | — | **egress** | — |

| Link | Clear width | Length |
|---|---|---|
| Entry → Concourse | 2.40 m | 20 m |
| Concourse → Gate (turnstile) | **1.20 m** | 18 m |
| Concourse → West doors | 1.80 m | 12 m |

The turnstile is the site's bottleneck by design. The link widths and the exit
here are **illustrative, not surveyed** — replace them before this drives a real
gate.

---

## 9. Tests

```bash
cd backend && python -m pytest    # 69 tests, no database required
```

Two suites, and neither needs infrastructure:

| File | Covers |
|---|---|
| `test_crowdgraph.py` | The fundamental diagram, Fruin bands, back-pressure direction, monotonicity, bisection tightness, the two ceilings, sinks, conservation, route allocation |
| `test_crowdstate.py` | Interpretation: drain semantics, freshness, sink exemption, status precedence |

The second exists because the first was not enough. The capacity model had 37
tests while the code deciding *what to feed it* had none — and both of the
safety-class defects (D-26, D-27) lived in that untested code. Splitting the
interpretation into `services/crowdstate.py` as pure functions was what made it
reachable.

**Mutation-verified.** Reintroducing D-26 (drain taken from a zone whose outflow
is modelled) and D-27 (status computed without regard to stale zones) produces
five failures across those names, so the tests are known to be load-bearing
rather than merely present.

**Still not covered:** the SQL in `routers/crowd.py` — that the queries select
what the interpretation expects. That needs a Postgres fixture. It is a much
narrower gap than before: the router now holds queries and nothing else, and
`tools/smoke_test.py` plus `tools/shoot_capacity.py` exercise it end to end
against a running stack.

### The console

```bash
python tools/shoot_capacity.py --expect stale   # no recent metrics
python tools/shoot_capacity.py --expect live    # metrics flowing
```

Drives the real panel in a real browser and exits non-zero on failure. `stale`
mode is the D-27 guard: it asserts the panel shows no verdict, no cohort and no
green status when it has no data, and that a release into an unmeasured zone is
refused. Both modes assert no request fails and no 401 occurs — a 401 means a
panel fetched without a token and cleared the session on its way out (D-24).

---

## 10. Known simplifications

| Simplification | Effect |
|---|---|
| People are shared across outbound routes in proportion to **what each route can pass**, not by signage, familiarity or crowd-following | A neutral assumption, and strictly better than the even split it replaced (D-32). Real route choice needs data this system does not collect |
| `flow_out` is read as persons/second | True at the default 1 s `analytics.metrics_interval`; wrong if that is retuned, and nothing detects the mismatch |
| `headroom_persons` is computed at **end of horizon**, not now | A zone that breached on the way may have drained again by then, so the figure can sit beside a breach and look like a contradiction. The console labels the column `Headroom at +N min` for this reason; anything else consuming it must not read it as current |
| No group behaviour, and no counter-flow *within* a link | Counter-flow is detected upstream, per-zone, by the edge rule engine |
| The horizon is simulated at `dt = 1 s` | Adequate at these link lengths; a very short link could pass more in a step than its length allows |
| Occupancy comes from head counts, which come from a detector | A zone the cameras systematically under-count reads as having headroom it does not have. `07_Acceptance_Test_Procedure.md` covers count accuracy; the capacity model cannot detect the error itself |

---

## 11. Related

| Document | For |
|---|---|
| `06_OM_Runbook.md` SOP-CROWD-03 | The operator procedure for metering a release |
| `03_LLD.md` §1, §4 | Schema, module map, console panel |
| `12_ICD.md` §3 | REST contract |
| `15_Defects_and_Fixes.md` D-25…D-30 | How each of the above was found |
| `07_Acceptance_Test_Procedure.md` | Site acceptance |

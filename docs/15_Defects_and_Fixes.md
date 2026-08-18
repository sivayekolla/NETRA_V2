# NETRA-3 — Defect Log

Version 1.0 — findings from the first end-to-end bring-up

---

## 1. Purpose

Record of defects found while bringing NETRA-3 up for the first time on a
clean host, the fix applied to each, and the issues knowingly left open. Read
alongside `14_Local_Test_Environment.md`.

Severity is judged by effect on a first-time deployment:

| | Meaning |
|---|---|
| **Blocker** | Nothing works until fixed |
| **Major** | A subsystem is silently broken |
| **Minor** | Wrong documentation, dead code, noise |

---

## 2. Fixed — blockers

### D-01 · Backend could not start at all · `Blocker`

**Files.** `backend/app/routers/auth_router.py:109`,
`backend/app/routers/lms_router.py:119`

Uvicorn aborted during import:

```
AssertionError: Status code 204 must not have a response body
```

Both routes declare `status_code=204` on a handler annotated `-> None`. Because
those modules use `from __future__ import annotations`, the return annotation
reaches FastAPI as the *string* `"None"`. FastAPI resolves it through
`evaluate_forwardref`, and `typing._type_check` normalises `None` to
`NoneType` — a class, therefore truthy. FastAPI then builds a response model
and trips its own assertion that 204 must carry no body.

Without the future import the same code is fine, which is why it reads as
correct.

**Fix.** Declare the absence of a body explicitly:

```python
@router.delete("/users/{user_id}", status_code=204, response_model=None)
```

**Watch for.** Any future `204`/`304` route in a module with
`from __future__ import annotations` needs `response_model=None`. These two
were the only occurrences.

---

### D-02 · The documented admin account cannot log in · `Blocker`

**Files.** `.env.example:46`, `backend/app/schemas.py:25`

Every login attempt returned **422** before the password was checked:

```json
{"detail":[{"type":"value_error","loc":["body","email"],
  "msg":"value is not a valid email address: The part after the @-sign is a
         special-use or reserved name that cannot be used with email."}]}
```

`LoginRequest.email` is a pydantic `EmailStr`; `email-validator` rejects
`.local` as a reserved special-use TLD. The shipped
`BOOTSTRAP_ADMIN_EMAIL=admin@netra.local` can never authenticate.

**Fix.** Set `BOOTSTRAP_ADMIN_EMAIL` to a routable domain. Where the row
already exists, update it directly — `bootstrap_admin()`
(`backend/app/auth.py:150`) only runs when the user table is empty, so editing
`.env` alone does not help.

**Scope.** `UserCreate.email` (`schemas.py:46`) is also `EmailStr`, so no
`.local` service account can be created through `POST /api/v1/auth/users`
either. This includes `edge@netra.local` in `edge/config/edge.yaml:22`,
currently harmless because only `FaceWorker` authenticates and `frs.enabled`
is false.

**Recommendation.** Decide a service-account domain convention centrally
before writing more deployment documentation around `.local` addresses.

---

### D-03 · Firmware link would always have failed · `Blocker`

**File.** `firmware/Makefile`

`firmware/Src/netra_audio.c` calls `arm_rfft_fast_f32`,
`arm_rfft_fast_init_f32`, `arm_mult_f32` and `arm_rms_f32` in ordinary
compiled code, but the Makefile listed **no** CMSIS-DSP translation units —
only the DSP include path. All four symbols would be undefined at link.

**Fix.** Added the four per-directory aggregator sources:

```make
DSP_SRC = $(CMSIS_DSP)/Source
C_SOURCES += \
  $(DSP_SRC)/TransformFunctions/TransformFunctions.c \
  $(DSP_SRC)/CommonTables/CommonTables.c \
  $(DSP_SRC)/BasicMathFunctions/BasicMathFunctions.c \
  $(DSP_SRC)/StatisticsFunctions/StatisticsFunctions.c
```

`CommonTables` is not optional — `arm_rfft_fast_init_f32()` resolves its
twiddle and bit-reversal tables from there. `--gc-sections` discards whatever
goes unreferenced.

CMSIS-NN remains correctly absent: `netra_cnn.c:43-44` guards both the
`arm_nnfunctions.h` include and every `arm_*_s8()` call behind
`NETRA_CNN_WEIGHTS_TRAINED`, which is `0`.

---

### D-04 · `netra_modbus.c` did not compile · `Blocker`

**File.** `firmware/Src/netra_modbus.c:17-30` (include block)

```
error: implicit declaration of function 'vTaskDelay'
error: implicit declaration of function 'pdMS_TO_TICKS'
```

`netra_modbus_task()` uses both but the file included neither `FreeRTOS.h` nor
`task.h`, relying on a transitive include that does not exist.

**Fix.** Added both includes.

---

### D-05 · MQTT broker crash-looped · `Blocker`

**File.** `infra/scripts/bootstrap.sh:70-71`

```
Error: Unable to open pwfile "/mosquitto/config/passwd"
```

`mosquitto_passwd` writes the file `0600 root:root`. The broker drops to uid
1883 and cannot read it. Because the backend `depends_on` mosquitto, this took
the whole command tier down with it.

**Fix.** `chown 1883:1883` and `chmod 0400` the password file.

**Root cause in the script.** `bootstrap.sh` chowns `server.key` but never
`passwd`, so a fresh clone reproduces this on every platform, not only
Windows. Worth folding the missing chown into the script.

---

## 3. Fixed — major

### D-06 · `EXTI15_10_IRQn` enabled with no handler · `Major`

**File.** `firmware/Src/netra_hal.c:132-135`

`netra_hal_gpio_init()` configures the gate contact, request-to-exit and
tamper inputs for interrupt-on-change, sets the NVIC priority and enables
`EXTI15_10_IRQn`. `HAL_GPIO_EXTI_Callback()` is implemented at
`netra_hal.c:138` and dispatches to `netra_gate_on_contact_irq()` and
`netra_gate_on_rte_irq()`.

Nothing defined `EXTI15_10_IRQHandler`. The vector therefore resolved to the
startup file's weak `Default_Handler` — an infinite loop. The first press of
the request-to-exit button would have hung the controller, with the watchdog
resetting it repeatedly.

The intent was documented but unimplemented; `netra_hal.c:132` reads *"EXTI
10–15 share one vector; the ISR demultiplexes."*

**Fix.** Implemented the demultiplexer in the new
`firmware/Src/stm32l4xx_it.c`, calling `HAL_GPIO_EXTI_IRQHandler()` once per
configured pin. That function tests each line's pending bit itself, so only
lines that actually fired reach the callback.

---

### D-07 · Six firmware build inputs absent from source control · `Major`

**Directory.** `firmware/`

`make` could not run. Four files are named by the Makefile and two more are
required transitively:

| File | Provenance |
|---|---|
| `startup_stm32l476xx.s` | CMSIS device template, **gcc** variant |
| `Src/system_stm32l4xx.c` | CMSIS device template, then edited |
| `STM32L476RGTx_FLASH.ld` | NUCLEO-L476RG CubeIDE script, then edited |
| `Inc/stm32l4xx_hal_conf.h` | ST template, unmodified |
| `Inc/FreeRTOSConfig.h` | written — no template applies |
| `Src/stm32l4xx_it.c` | written — no template applies |

`vendor/` was also absent entirely (STM32CubeL4, FreeRTOS-Kernel, CMSIS-DSP,
CMSIS-NN).

Take the startup file from
`Drivers/CMSIS/Device/ST/STM32L4xx/Source/Templates/gcc/`. The copies under
`Projects/*/EWARM/` share the same filename but are IAR assembler syntax and
will not assemble with `arm-none-eabi-gcc`.

**Fix.** See `16_Firmware_Build.md` for the two files that required real
edits and the reasoning behind `FreeRTOSConfig.h`.

**Note.** Cloning STM32CubeL4 with `--depth 1` leaves
`Drivers/STM32L4xx_HAL_Driver` **empty** — ST splits the HAL and the CMSIS
device headers into submodules. Use `--recurse-submodules`, or initialise
those two paths explicitly.

---

### D-08 · Containerised edge node cannot read RTSP · `Major`

**File.** `edge/netra_edge/pipeline.py:84`

Every camera logged `30 consecutive read failures` and reconnected forever.
`cv2.VideoCapture(source, cv2.CAP_FFMPEG)` passes no transport preference, so
FFmpeg negotiates RTP over UDP. The RTSP control handshake succeeds over TCP —
so the stream looks open and `_open()` logs success — but Docker's NAT does
not route the inbound UDP media into the container, and every `read()` returns
empty.

**Fix.** Force TCP through OpenCV's environment hook:

```
OPENCV_FFMPEG_CAPTURE_OPTIONS=rtsp_transport;tcp
```

Cameras then open in 1–4 seconds rather than timing out after 30.

**Scope.** This is not test-rig-specific. Any containerised deployment of the
edge node reading RTSP is affected, including on the Jetson with real cameras.
Consider making the transport an explicit setting in `edge.yaml` and applying
it in `_open()` rather than depending on an environment variable being
present.

---

## 3a. Fixed — second pass (code review, August 2026)

### D-13 · Abandoned-object alarms depend on detector output order · `Major`

**File.** `edge/netra_edge/analytics.py:200-221` (`update()`)

`_check_abandoned()` decides whether a bag is unattended by measuring the
distance to the nearest tracked person. It was called from inside the same
loop that *builds* the person list:

```python
for det in detections:
    if det.cls_name == PERSON:
        people.append(state)
    elif det.cls_name in OBJECT_CLASSES:
        events.extend(self._check_abandoned(state, det, now, people))
```

So the rule only saw the people the detector happened to emit *before* the
bag. YOLO orders its output by confidence and position, not class, so a bag
listed ahead of its owner was evaluated against an empty list — reported as
abandoned with the owner standing beside it, `nearest_person_m: null` in the
payload. Nothing downstream could tell that apart from a genuine find.

This is a false-alarm generator on exactly the detection an operator is most
expected to act on, and it fires intermittently, which is worse than always.

**Fix.** Objects are collected during the first pass and evaluated in a
second one, after every person in the frame is known.

**Found by.** `tests/test_analytics.py::TestAbandonedObject::
test_bag_with_its_owner_beside_it_is_not_abandoned` — written before the bug
was suspected.

---

### D-14 · Two advertised detections were never implemented · `Major`

**Files.** `edge/netra_edge/analytics.py`, `edge/config/edge.yaml`

`counter_flow` and `flow_anomaly` appear in the events enum
(`db/init/01_schema.sql:15-16`), the incident coalescing table and titles
(`backend/app/services/incidents.py:29,53`), the model literal
(`backend/app/models.py:43`), the HLD (`02_HLD.md:121`) and the README's
"Detected events" list. No code anywhere emitted either one. The command tier
was fully prepared to receive two event kinds the edge could not produce.

**Fix.** Both rules implemented in `analytics.py`, with thresholds added to
`edge.yaml` and `edge.local.yaml`:

- **`counter_flow`** — per-track, gated on a crowd that is both large enough
  and *coherent* enough to have a direction worth running against. Coherence
  is the magnitude of the mean unit heading, in [0, 1]. Without that gate the
  rule fires constantly in a milling concourse, where "against the flow" is
  meaningless.
- **`flow_anomaly`** — zone-level, measured against the zone's *own* rolling
  baseline rather than a fixed speed. A temple corridor at 0.4 m/s and a
  metro concourse at 1.4 m/s are both healthy; no absolute threshold
  describes both. Fires on a speed collapse relative to baseline, or on an
  orderly column breaking up into a mill. The baseline deliberately excludes
  the confirmation window so a sustained anomaly cannot drag its own
  reference down and clear itself.

---

### D-15 · The trained CNN branch could not compile · `Major`

**Files.** `firmware/Src/netra_cnn.c:75`, `firmware/Inc/netra_config.h`

`argmax_softmax()` calls `expf()` without including `<math.h>`, and
multiplies by `NETRA_CNN_LOGIT_SCALE`, which was not defined anywhere in the
tree. Both sit inside `#if NETRA_CNN_WEIGHTS_TRAINED`, which is `0`, so the
build stayed green — the errors were waiting for whoever first turned the
acoustic classifier on, at which point they would read as a broken toolchain
rather than an unfinished file.

**Fix.** Added the include; defined `NETRA_CNN_LOGIT_SCALE` in
`netra_config.h` as a documented placeholder that `tools/train_acoustic.py`
now overrides with the real output-tensor scale.

---

### D-16 · Two referenced build tools did not exist · `Major`

`tools/train_acoustic.py` is named in `netra_cnn.c:5,25,40`,
`firmware/Makefile:119`, `16_Firmware_Build.md:286,298` and
`14_Local_Test_Environment.md:360`. `tools/export_engine.py` is named in
`edge/config/edge.yaml:27` and `05_Installation_Manual.md:158`. Neither was
in the tree. Two documented procedures — enabling the acoustic classifier and
building the INT8 TensorRT engine — could not be carried out.

**Fix.** Both written.

`tools/train_acoustic.py` reimplements `netra_audio.c`'s DSP exactly (DC
blocker, symmetric Hann, 512-point RFFT, the firmware's non-standard
`N_MELS+1` mel band spacing, and the fixed input quantisation of scale 0.05 /
zero point −64 hardcoded at `netra_audio.c:164`). Feature parity is the whole
game here: a mel bank taken from librosa or torchaudio uses the textbook
`N_MELS+2` spacing and will not match, and the failure mode is a model that
scores well offline and detects nothing on the board.

**Not yet verified.** The generated `netra_cnn_weights.h` has not been
compiled — that needs a real dataset, and steps 1-4 printed at the end of the
run (adding CMSIS-NN sources to the Makefile, re-checking the RAM budget,
confirming the CMSIS-NN scratch-buffer sizes) are still manual.

---

### D-22 · The console logged the operator out every 30 minutes · `Major`

**Files.** `frontend/lib/api.ts`, `backend/app/routers/auth_router.py:58`

Found by driving the console in a real browser. `POST /auth/login` returns a
`TokenPair` — access token plus refresh token — and `api.ts` stored both:

```ts
const REFRESH_KEY = "netra.refresh_token";
function setTokens(access: string, refresh: string) { … }
```

Nothing ever read `REFRESH_KEY`. `request()` treated any 401 as terminal:

```ts
if (response.status === 401) {
  clearTokens();
  throw new ApiError("session expired", 401);
}
```

`POST /api/v1/auth/refresh` exists and works. It was simply never called.

With `ACCESS_TOKEN_TTL_MINUTES=30`, the ICCC console therefore dropped to a
login form every half hour — on a control-room wall display, unattended,
potentially with an incident open — while the seven-day refresh token that
exists precisely to prevent that sat unused in localStorage.

**Fix.** `request()` now spends the refresh token before giving up: on a 401 it
refreshes once, retries the original request, and only clears tokens and
bounces if the refresh itself fails. The refresh is deduplicated through a
module-level promise, because the dashboard fires six requests in parallel on
every slow poll and six concurrent refreshes would each present a token the
first had already rotated away.

---

### D-23 · The refresh token travelled in the URL · `Major` (security)

**File.** `backend/app/routers/auth_router.py:59`

```python
async def refresh(refresh_token: str, db: DB) -> TokenPair:
```

A bare `str` parameter that is not a path component becomes a **query
parameter** in FastAPI. So the endpoint expected
`POST /auth/refresh?refresh_token=eyJ…`, which writes a credential valid for
`REFRESH_TOKEN_TTL_DAYS` (7) into uvicorn's access log, any reverse-proxy log
in front of it, and the browser's history. Confirmed in the running container:

```
"POST /api/v1/auth/refresh?refresh_token=eyJhbGciOi… HTTP/1.1" 200 OK
```

`09_Security_Hardening.md` is otherwise careful about credential handling;
this was a typed-signature accident rather than a decision.

**Fix.** Added `RefreshRequest` to `schemas.py` and took the token in the body.
The same log line is now `"POST /api/v1/auth/refresh HTTP/1.1" 200 OK`. The
old query-param form returns 422.

Safe to change: nothing called the endpoint, because of D-22.

---

### D-24 · Cold page load fired six unauthenticated requests · `Minor`

**File.** `frontend/app/page.tsx:87`

The dashboard's polling effect called `refreshZones`/`refreshIncidents`/
`refreshSlow` unconditionally on mount. The auth-check effect above it calls
`router.replace("/login")`, but that is queued rather than immediate, so on a
cold visit six requests went out with no `Authorization` header, took six
401s, and each called `clearTokens()` on the way out — a burst of console
errors on every first load, and the noise that made D-22 hard to spot.

**Fix.** `if (!getToken()) return;` at the top of both polling effects.
Browser console errors on a cold login went from 11 to 1, and the one that
remains is a missing `favicon.ico` (`frontend/public/` holds only
`.gitkeep`) — cosmetic, and supplying a logo is a design decision, not a fix.

**Recurrence, fourth pass.** The fix guarded the two effects that existed; it
could not guard panels written afterwards. `VideoAnalysis.tsx:48` fetched
`/analysis` on mount with no token check and had been firing a 401 on every cold
load since it was added, and `CapacityForecast.tsx` reintroduced the same defect
the day it was written. Both now guard.

The general form is worth stating, because a third panel will be added: **any
component that fetches on mount must check for a token first.** The redirect to
`/login` is queued, not immediate, and the 401 path clears tokens. Verified by
tracing every response with status ≥ 400 across a cold load and a login — the
only one left is the favicon.

---

### D-20 · The edge node could not run on Windows at all · `Blocker` (Windows)

**Files.** `edge/netra_edge/main.py:163`, `edge/netra_edge/simulator.py:360`

Found by actually starting the stack. Running the simulator against a live
broker died immediately:

```
ERROR  Exception in callback AbstractEventLoop.add_reader()
  File "asyncio/events.py", line 588, in add_reader
    raise NotImplementedError
```

aiomqtt wraps paho-mqtt, and paho registers its socket with the running loop
via `loop.add_reader()` / `add_writer()`. Windows has defaulted to
`ProactorEventLoop` since Python 3.8, and Proactor implements neither. The
failure surfaces from inside a callback, so the traceback names
`AbstractEventLoop.add_reader` and never mentions MQTT.

This is not simulator-only: `main.py` calls plain `asyncio.run()` too, so
**the edge node itself cannot start on Windows** — and
`14_Local_Test_Environment.md` documents Windows as a supported local test
path, with `tools/local_test.ps1` to drive it. Every one of those workflows
failed at the first broker connection.

**Fix.** `edge/netra_edge/runtime.py` provides `run_async()`, used by both
entry points. On Windows it selects `SelectorEventLoop`, which implements both
calls; on Linux it is plain `asyncio.run()`. It prefers `asyncio.run(...,
loop_factory=...)` on 3.12+ over `set_event_loop_policy()`, which is
deprecated from 3.14 and scheduled for removal.

`SelectorEventLoop`'s Windows limits — 512 sockets, no subprocesses — do not
bind here: an edge node holds one broker connection, a few cameras, and
spawns nothing.

---

### D-21 · `incident.event_count` was always one short · `Major`

**Files.** `backend/app/services/incidents.py:92`,
`db/init/01_schema.sql:424`

Every incident in the live console read `0 events`, including ones that had
just been created by an event.

The schema is right: `events_bump_incident` is an `AFTER INSERT` trigger on
`events` that increments `incidents.event_count` when `NEW.incident_id` is not
null. Verified directly — inserting an event with `incident_id` already set
bumps the count to 1 as intended.

The ordering in `ingest_event()` defeated it:

```python
db.add(event)                                   # pending, incident_id = NULL
incident = await _attach_to_incident(db, event) # flushes to get the new id …
                                                # …which also writes the event,
                                                #    with incident_id NULL
event.incident_id = incident.id                 # now an UPDATE
await db.flush()                                # AFTER INSERT never re-fires
```

When the event opened a *new* incident, `_attach_to_incident()` had to flush to
obtain the incident's id, and that flush wrote the pending event too — with
`incident_id` still null. The trigger fired, saw null, and declined to count
it. The later assignment was an UPDATE, which an `AFTER INSERT` trigger does
not watch.

Events folded into an *existing* incident were counted correctly, because that
path never flushes before the assignment. So the count was short by exactly
one on every incident, and a single-event incident read zero.

**Blast radius.** `schemas.py:123` publishes it, the console incident queue
shows it, and `agentbase/agents.py:221` feeds it to the model when composing
the shift-handover brief — so the LLM was told every incident had zero events.
It made real single-event incidents look like phantom rows, which is the worst
possible failure for an alarm queue an operator is meant to trust.

**Fix.** Resolve the incident and assign `incident_id` *before* the event joins
the session, so the INSERT carries it and the trigger fires as designed. No
schema change.

**Verified live.** Truncated `events`/`incidents`, rebuilt the backend, re-ran
the scenario: every incident now reports `event_count ≥ 1`.
`tools/query_stack.py` asserts this and flags a regression explicitly.

---

### D-19 · The field controller was wired to nothing · `Blocker` (field)

**Files.** `edge/netra_edge/` (whole package), `docs/12_ICD.md` §5

The largest gap in the system, and invisible from any one file.

- The firmware implements a complete Modbus RTU slave (`netra_modbus.c`) —
  four function codes, the full register map, framing by 3.5-character
  silence on TIM7.
- The backend implements handlers for everything that slave produces:
  `_on_acoustic`, `_on_mcu_telemetry`, `_on_gate` in `services/mqtt.py`.
- `12_ICD.md` specifies the link as interface **I-08**, names the edge node
  as the Modbus master, and even fixes the polling contract: poll 0x0134 at
  1 Hz, read 0x0130–0x0133 as a set when it advances.
- `02_HLD.md:28` draws the RS-485 line into the edge node.

Nothing implemented the master. `edge/netra_edge/` contained no Modbus code
of any kind, and `main.py` started camera pipelines and a health reporter and
nothing else. The only thing that ever published to `netra/<site>/mcu/…` was
`simulator.py`.

The effect: on a real site, the entire STM32 field controller is silent.
Acoustic events, per-channel lighting power, lamp-failure detection, gate
decisions, forced-gate alarms and enclosure tamper never reach the command
tier — and because the console and database model all of it correctly, the
result reads as a quiet site rather than a disconnected one. Every demo
worked because the simulator supplied exactly the messages the missing code
should have produced.

**Fix.** `edge/netra_edge/fieldbus.py` implements the master:

- **Uplink** — a 1 Hz poll following the ICD contract. Register blocks are
  read separately rather than as one sweep, because the firmware rejects any
  address it does not map and the gaps around 0x0104–0x010F would fail a
  contiguous read. The watchdog kick is written *first* in each cycle, so a
  transient read fault cannot cause the controller to trip its 30 s link
  timeout and fall back to its fail mode.
- **Downlink** — subscribes to `netra/<site>/cmd/<mcu>/#` and translates to
  register writes. Gate commands dispatch on the *topic* segment, not
  `body["action"]`: the backend's `publish_command()` splices the payload
  over its own envelope, so for a gate command `body["action"]` is the verb
  (`"unlock"`), not `"gate"`. Unlock dwell is staged into 0x0011 before
  0x0010 is written, matching the firmware's staging rule that a dwell write
  alone must never open the gate.
- Gate state is edge-triggered rather than level-reported, or the 1 Hz poll
  would write one `GateEvent` row per second forever.
- Modbus is implemented in-tree rather than via pymodbus. The wire format is
  four function codes and a CRC, the slave half is hand-rolled, and having
  both sides visible is worth more than the dependency saves.

Enabled by a new `fieldbus:` block in `edge.yaml` (on by default) and
`edge.local.yaml` (off, since the bench has no adapter). Adds `pyserial`.

**Tested.** 19 tests in `edge/tests/test_fieldbus.py` covering framing, CRC,
byte order, exception responses, truncation, wrong-slave replies and the two
protocol constant tables that have to agree with the firmware and the
backend. The CRC is pinned against the CRC catalogue check value
(`crc16("123456789") == 0x4B37`) rather than a frame from a datasheet, so the
test validates seed, polynomial and reflection rather than one lucky message.

**Not yet verified on hardware.** No STM32 has been on the other end of this.
The framing is tested against recorded frames; the timing — 3.5-character
inter-frame silence at 115200 baud, and RS-485 driver-enable turnaround — can
only be confirmed on the bench.

---

### D-17 · No tests existed · `Major`

The repository contained no test of its own at any tier. Every `test_*.py` in
the tree belonged to `vendor/` or `_source_material/`.

**Fix.** `edge/tests/` added — 51 tests over the geometry primitives and the
full rule engine, covering each rule firing when it should *and* staying
quiet when it should not. The rule engine was the right place to start: every
rule is stateful across frames by design, which makes it the code least
likely to be correct by inspection, and a false stampede precursor empties a
concourse.

D-13 was found by this suite on its first run.

```
cd edge && python -m pytest        # 51 passed
```

Still untested: the backend (needs a Postgres fixture), the incident
coalescing window logic, the firmware Modbus framing state machine, and the
frontend.

**Update, fourth pass.** The backend now has 69 tests, in two suites that need no
database:

- `test_crowdgraph.py` — the capacity model behind `/crowd/forecast`
- `test_crowdstate.py` — the *interpretation* of camera metrics, which is where
  D-26 and D-27 actually lived

The second was the important one. Covering the model but not the code deciding
what to feed it left both safety-class defects in untested territory; the fix was
to extract that logic into `services/crowdstate.py` as pure functions, leaving the
router holding only queries. Reintroducing either defect now produces five
failures, so the tests are known to bite.

The console has coverage too — `tools/shoot_capacity.py --expect stale|live`
drives the real panel in a browser and exits non-zero on failure.

Still untested: the SQL itself, which needs a Postgres fixture.

```
cd backend && python -m pytest     # 69 passed
```

---

## 3b. Fixed — fourth pass (crowd capacity, August 2026)

Found while bringing up the site-wide capacity model —
`backend/app/services/crowdgraph.py` and the `/crowd/*` endpoints. Full
subsystem reference in `18_Crowd_Capacity_Model.md`.

Most are the same species of bug: a number that means one thing being read as
though it meant another. None would have raised an error. They were found by
asking what each field actually measures, and the later ones (D-30, D-31) are
consequences of fixing the earlier ones — which is itself the pattern to expect
here.

### D-25 · The `/crowd` endpoints were unreachable, and would have crashed on import · `Major`

**Files.** `backend/app/main.py:164`, `backend/app/models.py:132`

`routers/crowd.py` was complete and did `from app.models import Zone, ZoneLink,
ZoneMetric`. There was no `ZoneLink` model, and `Zone` was missing
`usable_area_sqm`, `is_queuing` and `max_density` — the SQL had all four, the ORM
had none of them.

The router was also never mounted in `main.py`, which is the only reason the app
still started: nothing imported the module, so the `ImportError` never fired.
Registering it without the ORM work would have taken the whole backend down at
startup.

**Fix.** `ZoneLink` model added, three columns added to `Zone`, router mounted.
No ORM relationship on `ZoneLink`: two foreign keys into `zones` need explicit
disambiguation and nothing walks the graph through the ORM.

**Watch for.** The SQL is the source of truth for DDL and the ORM mirrors it by
hand, so any `ALTER TABLE` in `01_schema.sql` needs a matching `models.py` edit.
Nothing enforces it.

### D-26 · A camera's total outflow was counted twice, making every forecast optimistic · `Major` (safety)

**File.** `backend/app/routers/crowd.py:100`

`_load_states` set `drain_pps = metric.flow_out` for **every** zone. But
`flow_out` is a zone's *total* measured outflow, while `drain_pps` means only
what leaves by routes the graph does not model. For a zone with an outbound link
the simulation is already walking those people down it, so the measured total
removed them a second time — and the second copy was destroyed rather than
delivered downstream.

Both sides of every link therefore read emptier than they would be. The error is
**optimistic**, which is the one direction a gate decision must not lean.

Visible in `/crowd/outlook` as 300 standing people draining to zero inside the
horizon, with `headroom_persons` equal to full capacity in all three zones. The
Entry Corridor alone shed 3 p/s × 300 s = 900 people it never had.

**Fix.** `CrowdGraph.has_outbound()` added; the loader takes drain only from
terminal zones. The corrected forecast authorised **255 people where it had
authorised 435** — it had been 41% too generous.

**Cost.** A zone with a modelled link *and* real unmodelled exits now reads
slightly pessimistic. That is the safe direction, and D-30 is the honest fix.

### D-27 · `/crowd/outlook` reported `clear` when it had no data at all · `Major` (safety)

**File.** `backend/app/routers/crowd.py:210`

Zones with no recent metric are projected as **empty**. `status` was then
computed from that projection, so a site with every camera silent returned
`"status": "clear"` — a green light derived entirely from absent data. The
`reasons` array did say the outlook was incomplete, but `status` is the
machine-readable field a console colours on.

**Fix.** A fourth value, `unknown`, outranking `watch` and `clear`. A real
`breach` still outranks `unknown`: it came from a zone that *did* report and is
the more urgent fact. Verified with metrics aged past the 60 s window.

Also fixed alongside: `stale_zones` came from an unordered `SELECT` and arrived
as `[3, 2, 1]`. Now ordered.

### D-28 · The seed could not correct a database that had drifted from it · `Major`

**File.** `db/init/02_seed.sql`

`db/init/*.sql` runs only on a **fresh** Postgres volume. The live database had
hand-applied capacity values that diverged from the seed — different usable
areas, a different zone flagged as queuing, and a link recorded as 3.00 m × 30 m
where the file said 2.40 m × 20 m.

Re-running the seed could never fix it, because the link insert ended
`ON CONFLICT (src_zone_id, dst_zone_id) DO NOTHING`.

That matters more than it sounds. `width_m` is the clear width at the narrowest
point, so a stale value puts the bottleneck in the wrong place and every forecast
downstream of it is wrong.

**Fix.** `DO UPDATE` on the link upsert — link geometry is survey data, so the
file is its source of truth and re-running corrects drift rather than preserving
it.

**Watch for.** An existing volume still needs the capacity sections applied by
hand; `14_Local_Test_Environment.md` §7.8 has the command.

### D-29 · A safety ceiling aliased to an operator-tunable alarm threshold · `Major` (safety)

**File.** `db/init/02_seed.sql`

Caught before it shipped, and recorded because the reasoning was seductive. The
seed originally set `max_density = zones.density_crit`, on the argument that one
zone should not carry two different ceilings.

But `density_crit` is a **console alarm threshold that operators retune freely**,
and in this deployment it had already drifted to **5.30** for the Entry Corridor.
As a *safety* ceiling that is nonsense: it sits above the 4.0 crush density and a
shade under the 5.4 jam density, so `/crowd/forecast` would have judged breaches
against a lethal number and approved the release that produced it.

**Fix.** `max_density` set explicitly per zone, every value at or below
`CRUSH_DENSITY`. See `18_Crowd_Capacity_Model.md` §4.2.

**Watch for.** Any future reuse of `density_warn` / `density_crit` for anything
load-bearing. They are display thresholds.

### D-30 · Side exits existed in the building but not in the graph · `Major`

**Files.** `backend/app/services/crowdgraph.py`, `db/init/01_schema.sql`,
`db/init/02_seed.sql`

Consequence of the D-26 fix. With drain taken only from terminal zones, a zone
whose real side exits were unmodelled lost them entirely — the model believed the
only way out of the Main Concourse was the 1.20 m turnstile, over-stating its
density and under-stating how fast the hall could clear.

**Fix.** Exits modelled as what they are: a sink zone (`zones.is_egress`) plus a
`zone_links` row carrying the door's clear width.

Deliberately *not* a drain rate. A scalar drain empties at a fixed
persons/second however bad it gets at the door; a link empties at what the width
can actually pass, which **falls** once the crowd in front of it packs past the
critical density. A door that quietly stops coping exactly when it is needed most
is the failure worth seeing, and only the link form sees it.

Sinks have zero density, infinite jam capacity, never breach, report
`headroom_persons: null` rather than `0.0`, are flushed each step into
`egress_persons`, and cannot be released into (422).

**The trap this nearly walked into.** A sink has no camera, so it can never
satisfy the metric-freshness rule. Held to it, one exit row would have parked the
entire site on D-27's new `unknown` status permanently. Sinks are exempt.

**Effect.** On the zone the doors serve, forecast peak fell from 3.688 to
**2.836 p/m²** — the pessimism D-26's fix introduced, removed. Conservation now
holds exactly: 300 of 300 people either inside a zone or out through a modelled
door.

### D-31 · The new exit appeared on the console as a phantom monitored zone · `Major`

**File.** `backend/app/routers/topology.py:38`

Consequence of D-30, and the reason to be careful about adding rows to `zones`:
every consumer of that table got the exit too. `GET /zones` and `GET /zones/live`
select all zones unconditionally, so "West street doors" arrived in the console
as a fourth zone card — permanently `stale`, because nothing will ever report a
metric for a doorway.

Two further effects. The density chart would have been handed a fourth series,
and `ZONE_SERIES` in `frontend/lib/types.ts` fixes only three slots, so the new
zone would have drawn with no assigned colour — breaking the documented rule
that zone→slot is fixed and never derived from array order. And a permanently
stale card is exactly the signal an operator is trained to treat as a broken
camera.

**Fix.** A `MONITORED` predicate (`Zone.is_egress.is_(False)`) on both
endpoints. The capacity endpoints deliberately keep egress zones; the
camera-facing ones must not have them.

**Watch for.** Any future zone flag that means "not a piece of monitored floor"
needs the same treatment, and any new consumer of `zones` needs to decide which
kind of zone it wants rather than inheriting all of them.

### D-32 · People were stranded behind a blocked route while a wider one stood open · `Major`

**File.** `backend/app/services/crowdgraph.py` — `simulate()`

A zone with several outbound links gave each of them `available / len(outbound)`:
an even split, taking no account of what each route could pass. With the 1.20 m
turnstile and the 1.80 m street doors both leaving the Main Concourse, half the
crowd was allocated to whichever was narrower or blocked, could not pass, and
waited there while capacity went unused beside them.

Latent until D-30 gave a zone its second outbound link, and invisible while
people were plentiful — the flow caps bind first, so it only shows when the crowd
is scarce relative to capacity, or when one route is jammed.

**Fix.** Each route's capacity for the step is computed first, then the people
present are shared **in proportion to those capacities**, scaled to at most 1.0 so
that every route still runs flat out when there is demand for it. A route that can
accept nobody now receives nobody.

Verified differentially: a blocked route present clears a hall at the same rate
as no second route at all. Under the even split it cleared roughly half as many.
The reference site's figures did not move — capacity was the binding constraint in
all of them — so this is a correctness fix rather than a retune.

### D-33 · A tool that advises moving crowds kept no record of its advice · `Major`

**File.** `backend/app/routers/crowd.py`

`POST /crowd/forecast` recommended cohorts and wrote nothing down. There was no
record that a gate was opened against a `deny`, nothing to review after an
incident, and no dataset from which the ceilings could ever be recalibrated — so
the one measurement that would show this model was wrong did not exist.

**Fix.** The endpoint writes a `crowd.forecast` audit row carrying the request,
the verdict, the recommended cohort, the admitted count and the worst zone. It is
the only `audit()` call here that changes no state; the justification is that the
recommendation has to be written down at the moment it is given, because the pair
*(recommended, done)* is the evidence.

**Still open.** Nothing records what the operator then *did*. Closing the loop
needs the gate-command path to reference the forecast that preceded it.

### D-34 · Invented dimensions were presented exactly like measured ones · `Major`

**Files.** `db/init/01_schema.sql`, `backend/app/routers/crowd.py`,
`frontend/components/CapacityForecast.tsx`

The shipped topology is illustrative — plausible widths for a reference build,
measurements of nowhere. The model cannot tell, and computed from them with no
more hesitation than from a survey, rendering "release at most 256" in a large
numeral with nothing to indicate its inputs were guesses.

This is the most dangerous class of defect in the subsystem, because everything
about it looks right. Sound arithmetic over invented inputs is more misleading
than obviously broken output.

**Fix.** `zone_links.surveyed` / `surveyed_at` / `surveyed_by` and
`zones.area_surveyed`, all defaulting to **false**, which is the honest default.
`/crowd/*` returns a `provenance` block on every response naming the unmeasured
routes and any zone falling back to gross area. The console shows **Topology not
surveyed** above every figure and *from unsurveyed dimensions* beside the
recommended cohort, so the caveat travels with the number that gets screenshotted.

`02_seed.sql` sets none of the flags and says so in a comment.

---

## 4. Open — not fixed

### D-09 · HAL timeouts never expire · `Major` · left open by design

`HAL_Init()` is never called and nothing increments `uwTick`, so
`HAL_GetTick()` always returns 0. Every HAL timeout loop of the form
`while ((HAL_GetTick() - tickstart) > TIMEOUT)` therefore never fires.

On working hardware this is invisible: the peripheral becomes ready and the
loop exits normally. On failure it is a hang rather than an error return —
most consequentially in `netra_hal_clock_init()`, where a dead HSE crystal
would spin forever inside `HAL_RCC_OscConfig()` instead of returning
`HAL_TIMEOUT`.

Not fixed because it is a design decision, not an oversight: the firmware
deliberately does not use the HAL timebase, and giving it one changes SysTick
ownership. `Inc/FreeRTOSConfig.h` documents the exact change required —
remove `xPortSysTickHandler` from the handler mapping and write a
`SysTick_Handler` in `stm32l4xx_it.c` that calls `HAL_IncTick()` before
chaining to `xPortSysTickHandler()`.

### D-18 · Unrelated material vendored into the repository · `Minor` · open

`upgrade/upgrade.txt` is a build prompt for an entirely different product (an
"Autonomous AI Media Company" desktop app), and `_source_material/` contains
two unrelated cloned projects. Neither has anything to do with NETRA. They
inflate the tree, and `_source_material/` is where every stray `test_*.py`
hit in the search that established D-17. Left in place because deleting other
people's material is not a code-review decision.

### D-10 · Dead lower-bound check in the Modbus register window · `Minor` · FIXED

Now fixed. `relay_channel_for()` (`netra_modbus.c:58`) replaces the two-sided
comparison with a single unsigned test on the offset:

```c
const uint16_t offset = (uint16_t)(addr - REG_RELAY_BASE);
return (offset < RELAY_COUNT) ? (uint8_t)(offset + 1U) : 0U;
```

The subtraction wraps modulo 2^16 for any address below the base, producing a
large offset that fails the bound — a genuine two-sided check in one
comparison, warning-free, and still correct if `REG_RELAY_BASE` ever moves off
zero. Both `read_holding()` and `write_holding()` use it. Firmware rebuilds
clean at 117 496 B text / 69 252 B bss.

The original entry is kept below for context.

### D-10 (original) · Dead lower-bound check in the Modbus register window

`firmware/Src/netra_modbus.c:60` and `:80`, warned by `-Wtype-limits`:

```
warning: comparison is always true due to limited range of data type
    if (addr >= REG_RELAY_BASE && addr < REG_RELAY_BASE + RELAY_COUNT) {
```

`REG_RELAY_BASE` is `0x0000U` (`netra_config.h:236`) and `addr` is `uint16_t`,
so the lower bound can never be false. Harmless today, but the guard reads as
a range check while being a one-sided one — if `REG_RELAY_BASE` ever moves off
zero, it will not do what it appears to. Not fixed because correcting it
changes protocol-handling logic beyond making the build work.

### D-11 · `README.md` simulator command is wrong · `Minor` · fixed in README

`python -m netra_edge.simulator --cameras 3` fails with
`unrecognized arguments: --cameras 3`. No such flag exists; the camera count
is fixed at 3 in the `ZONES` table at `edge/netra_edge/simulator.py:39`.

### D-12 · `edge/requirements.txt` is Jetson-only · `Minor` · FIXED

`torch==2.5.1` from the default index resolves to the CUDA build — several GB
of GPU kernels — and `insightface`/`onnxruntime` are pulled unconditionally
despite loading only inside `FaceWorker`. Workable on a CPU host but wasteful.

**Fix.** `edge/requirements-cpu.txt` added, pinning `+cpu` wheels via
`--extra-index-url https://download.pytorch.org/whl/cpu` and omitting the FRS
packages (with a comment on how to add them back for bench work).
`requirements.txt` is untouched, so the documented deployment target has not
moved.

---

## 4a. Also fixed in the second pass

Two items previously recorded only as recommendations inside other entries:

- **D-05's root cause.** `infra/scripts/bootstrap.sh` now `chown 1883:1883`s
  and `chmod 0400`s the broker password file, alongside the `server.key` chown
  it already did. A fresh clone previously reproduced the broker crash-loop on
  every platform.
- **D-08's scope note.** The RTSP transport is now an explicit
  `node.rtsp_transport` setting in `edge.yaml`, applied in
  `CameraPipeline._open()` rather than depending on an environment variable
  being present in the deployment. It defaults to `tcp` and is only applied to
  `rtsp://` sources.

---

## 5. Summary

| ID | Severity | Area | State |
|---|---|---|---|
| D-01 | Blocker | Backend routing | Fixed |
| D-02 | Blocker | Auth / config | Fixed |
| D-03 | Blocker | Firmware build | Fixed |
| D-04 | Blocker | Firmware source | Fixed |
| D-05 | Blocker | Infra / MQTT | Fixed |
| D-06 | Major | Firmware ISR | Fixed |
| D-07 | Major | Firmware build inputs | Fixed |
| D-08 | Major | Edge RTSP transport | Fixed |
| D-09 | Major | HAL timebase | Open, by design |
| D-10 | Minor | Modbus range check | Fixed (2nd pass) |
| D-11 | Minor | README | Fixed |
| D-12 | Minor | Edge dependencies | Fixed (2nd pass) |
| D-13 | Major | Abandoned-object ordering | Fixed (2nd pass) |
| D-14 | Major | Missing flow detections | Fixed (2nd pass) |
| D-15 | Major | Acoustic CNN build | Fixed (2nd pass) |
| D-16 | Major | Missing build tools | Fixed (2nd pass) |
| D-17 | Major | No test coverage | Fixed (2nd pass) |
| D-18 | Minor | Unrelated vendored material | Open |
| D-19 | **Blocker (field)** | Edge Modbus master absent | Fixed (2nd pass) |
| D-20 | **Blocker (Windows)** | Proactor loop breaks MQTT | Fixed (3rd pass) |
| D-21 | Major | incident.event_count always short by 1 | Fixed (3rd pass) |
| D-22 | Major | Refresh token stored, never used | Fixed (3rd pass) |
| D-23 | Major (security) | Refresh token in the URL query string | Fixed (3rd pass) |
| D-24 | Minor | Unauthenticated requests on cold mount | Fixed (3rd pass) |
| D-25 | Major | `/crowd` router unmounted, ORM models absent | Fixed (4th pass) |
| D-26 | **Major (safety)** | Camera outflow double-counted as drain | Fixed (4th pass) |
| D-27 | **Major (safety)** | `outlook` reported `clear` on missing data | Fixed (4th pass) |
| D-28 | Major | Seed could not correct a drifted database | Fixed (4th pass) |
| D-29 | **Major (safety)** | Safety ceiling aliased to an alarm threshold | Fixed (4th pass) |
| D-30 | Major | Side exits absent from the capacity graph | Fixed (4th pass) |
| D-31 | Major | Egress zone leaked into the camera-facing zone list | Fixed (4th pass) |
| D-32 | Major | Even route split stranded people behind a blocked link | Fixed (4th pass) |
| D-33 | Major | Release recommendations were never recorded | Fixed (4th pass) |
| D-34 | **Major (safety)** | Invented dimensions presented as measured | Fixed (4th pass) |

Five of the first pass's eight fixed items were blockers, and no subsystem had
been run end to end before that bring-up: the backend could not import, the
firmware could not compile, and the broker could not start.

The second pass found one blocker and it was structural. D-19 is not a bug in
a file — every file involved is correct on its own. The firmware speaks
Modbus, the backend parses what Modbus would deliver, the ICD specifies the
link, and no code connects them. It was survivable only because `simulator.py`
publishes exactly the messages the missing component should have produced, so
every demonstration of the system exercised a stand-in for the gap rather than
the gap itself.

The rest of the pass found the class of defect that only appears once
something works: rules that fire on the wrong input (D-13), capability the
command tier expects and the edge never sends (D-14), and code paths that
compile only because they are switched off (D-15). D-13 was found by the new
test suite rather than by reading, which is the argument for D-17 in one line.

**Third pass — actually running the stack.** D-20 through D-24 came from
`docker compose up`, driving the simulator through the live broker, and then
driving the console in a real browser. None was findable by reading one file.

- D-20 is an OS-specific runtime failure in a documented workflow.
- D-21 needed the app code and a database trigger read *together*: both halves
  are individually correct and the defect lives in the order they interact.
- D-22 and D-23 needed the browser. A stored-but-unused token and a
  query-parameter credential both read as ordinary code; only the console's
  own network traffic and the container's access log show what they do.

Static review found 8 defects. Actually running the system found 5 more —
including a blocker on a documented platform and a credential in a log file.
Every one of them was in a path a demo exercises within its first hour. That
ratio is the argument for a compose smoke test in CI, which is the single
highest-value item left on this project.

**Standing risk.** Three of these — D-14, D-19, and the two tools in D-16 —
were gaps between a component and its own documentation, not defects inside a
component. The docs described a more complete system than the code
implemented. That is worth a specific check at the next review: for each
interface in `12_ICD.md`, confirm both ends exist.

**Remaining open:** D-09 (deliberate — changing SysTick ownership is a bench
decision, not a cleanup) and D-18 (not a code decision). No open defect blocks
deployment.

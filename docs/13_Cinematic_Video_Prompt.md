# NETRA — Cinematic Film Prompt Pack

For generating a 64-second cinematic AI film with narration and sound design.

Structured as **eight 8-second shots** because that is the native clip length
of most audio-capable video models (Veo 3, Kling, Runway). If your tool
handles longer takes (Sora 2 does ~25 s), merge shots 1–3, 4–6 and 7–8 into
three longer prompts.

---

## 1. The story

Do not make a feature reel. Make a **near-miss**.

The most persuasive way to explain a crowd-safety system is to show the
disaster that *didn't* happen — the ordinary evening where nothing went wrong
because something was watching. Feature lists are forgettable; a averted
crush is not.

```
Act I    An ordinary evening. 412 people. Nothing is wrong.
Act II   Something is wrong, and no human can see it yet.
Act III  The machine sees it. Density rising, movement dying.
Act IV   Ninety seconds of warning. That is the whole product.
Act V    Nothing happened. Everyone went home.
```

---

## 2. MASTER PROMPT

> Paste this as the style/system brief, then feed the shot prompts in §3.

```
Create a cinematic 64-second short film — documentary-thriller tone, in the
visual language of a Denis Villeneuve or Christopher Nolan technology
sequence. Subject: NETRA, an edge-AI crowd-safety system that detects the
precursors of a human crush ninety seconds before it happens.

VISUAL GRAMMAR
Anamorphic 2.39:1 widescreen, shot on ARRI Alexa with vintage anamorphic
primes. Shallow depth of field, natural lens flares, subtle film grain.
Handheld with a slow deliberate drift for human scenes; locked-off precision
and slow push-ins for technology scenes. Never frantic — the tension comes
from stillness, not shaking.

COLOUR
Human world: warm sodium-vapour amber and tungsten, practical station
lighting, breath visible in cold air, wet reflective concrete.
Machine world: cold cyan #3987e5, deep near-black #0d0d0d, alert amber
#fab219, alarm red #d03b3b. Data overlays are precise, thin-stroked,
translucent — engineering instrumentation, not science-fiction hologram
clutter. No glowing blue wireframe clichés, no floating rotating globes.

The two colour worlds should feel like two different kinds of seeing laid
over the same moment.

PACING
Slow build for the first 24 seconds. Do not cut fast early — earn the
tension. Tighten cutting through the detection beat. Release into stillness
at the end.

SOUND DESIGN
Open on real ambience: crowd murmur, footsteps on tile, distant train brakes,
a station announcement bleeding through reverb. Introduce a low sub-bass
drone under the crowd that rises almost imperceptibly. At the detection
moment, strip the ambience to near-silence and leave a single sustained
tone. Resolve into a warm sustained string chord as the crowd flows again.
Sparse, precise interface sounds — soft clicks, one clean alert chime. No
generic cinematic braams. No dubstep. No stock "technology whoosh".

NARRATION
A calm male AI voice in the manner of a British-accented artificial
intelligence assistant — measured, precise, quietly authoritative, entirely
unhurried. Never dramatic, never salesy. The voice states facts and lets
them land. Slight warmth underneath the precision. Think of an instrument
that happens to speak. Leave long silences between lines; the voice should
occupy less than half the runtime.

NEGATIVE
No text overlays except where specified. No stock-footage look. No lens
whip-pans. No neon cyberpunk. No holographic UI floating in mid-air. No
faces in close identifiable detail. No visible brand logos. No gore, no
depicted injury, no actual crowd crush — the film is about prevention, and
must never show harm.
```

---

## 3. Shot-by-shot prompts

Each shot is 8 seconds. Run them individually, then assemble.

### Shot 1 — 0:00–0:08 · Establishing

```
Wide anamorphic shot, slowly pushing in. A metro station concourse on a cold
evening. Several hundred commuters moving through warm amber sodium light.
Wet concrete reflects the overhead lamps. Steam rises from a vent. The
movement is calm, ordinary, unremarkable — people going home. Shallow depth,
gentle handheld drift. Film grain. Distant train rumble.
No text. No overlays.
```

**VO:** *(0:03)* "Nineteen hundred hours. Four hundred and twelve people."
*(pause)* "Nothing is wrong."

**SFX:** Crowd murmur, footsteps, distant brakes, muffled announcement.

---

### Shot 2 — 0:08–0:16 · The invisible problem

```
Slow tracking shot at chest height through a thickening crowd near the base
of a stairwell. People are closer together than before. Someone shifts their
weight. A parent draws a child's hand nearer. Two people turn to look back
the way they came. Nobody is alarmed. The crowd is simply — denser. Warm
light, shallow focus, faces soft and out of focus, deliberately not
identifiable. The camera keeps drifting forward, and it is getting harder
to move.
No text. No overlays.
```

**VO:** *(0:12)* "That is the difficulty. Nothing is wrong — yet."

**SFX:** Ambience narrows slightly. A low sub-bass drone enters at the edge
of hearing.

---

### Shot 3 — 0:16–0:24 · The machine's view

```
Same concourse, now seen through the analytics layer. Thin cyan tracking
boxes settle over each person with precise, mechanical calm. Faint flow
vectors trail behind each one. A translucent density field blooms across the
floor, cool blue where the crowd is sparse, warming toward amber where it
thickens near the stairwell. The overlay is minimal and engineered — hairline
strokes, small monospace figures, nothing decorative. Warm human world
visible beneath the cold data. Locked-off camera, very slow push in.
No text except small technical figures within the overlay.
```

**VO:** *(0:19)* "I see forty frames a second." *(pause)* "I am not watching
people. I am watching the space between them."

**SFX:** Ambience ducks. Soft precise interface ticks. Drone rises.

---

### Shot 4 — 0:24–0:32 · Detection

```
Split composition. Left: the crowd, still moving, still ordinary. Right: two
clean instrument readouts on near-black. The upper line — density — climbs
steadily in warm orange. The lower line — mean walking speed — falls in cool
blue toward zero. The two lines converge toward each other. At the moment
they cross a threshold, a single red indicator resolves. Everything else
holds perfectly still. Precise, restrained, instrumentation aesthetic.
Minimal text: "DENSITY 3.4 p/m²" and "SPEED 0.11 m/s".
```

**VO:** *(0:26)* "Density rising. Movement dying." *(beat)* "Both at once."
*(beat)* "That is the shape a crush makes before it becomes one."

**SFX:** All ambience strips away to near-silence. One sustained tone. A
single clean alert chime lands on the threshold cross.

---

### Shot 5 — 0:32–0:40 · Command centre

```
Interior, dim command and control room, lit almost entirely by screens. A
wall of monitors showing camera feeds and a live density map. Two operators
in silhouette. One straightens in their chair. A red alarm card resolves in
the queue with its standard operating procedure beside it. A hand moves to
the console — unhurried, trained, already knowing what to do — and presses
dispatch. Cold blue key light on faces from below. Shallow focus. Slow push
toward the screen.
Minimal text on the alarm card: "STAMPEDE PRECURSOR — CRITICAL".
```

**VO:** *(0:35)* "Four hundred and eighty milliseconds from the concourse to
this room."

**SFX:** Room tone. A soft alert. The scrape of a chair. Silence around a
single word of radio traffic.

---

### Shot 6 — 0:40–0:48 · Intervention

```
Back at the concourse. Overhead lighting rises smoothly to full brightness,
washing the amber into clean white and opening up the space visually. A
secondary gate swings open. Two marshals in high-visibility vests move
calmly into frame, arms wide, directing flow. The crowd begins to spread and
move again. The density visibly eases. Nobody panics. Nobody runs. It looks
like nothing happened. Warm light returning, wider framing, camera easing
back.
No text. No overlays.
```

**VO:** *(0:43)* "Lights to full. Egress opened. Inbound flow held."
*(pause)* "Ninety seconds of warning."

**SFX:** Ambience returns and opens out. The drone releases. A warm sustained
string chord enters underneath.

---

### Shot 7 — 0:48–0:56 · The machinery

```
A series of four slow macro shots, each held for two seconds, cutting on
stillness. One: an STM32 microcontroller board in extreme close-up, solder
joints and copper traces catching a raking light. Two: a four-microphone
MEMS array in a weatherised pod, rain beading on it. Three: an edge compute
module, a single status LED breathing in the dark. Four: the curved front
element of a camera lens, the concourse reflected small and inverted within
it. Shallow macro depth, cold precise light, shot like jewellery.
No text.
```

**VO:** *(0:50)* "Three cameras. One edge node. One microcontroller."
*(pause)* "The intelligence is not in the hardware. It is in knowing what to
look for."

**SFX:** Near silence. Tiny mechanical detail — a relay click, a fan, a lens
focus motor.

---

### Shot 8 — 0:56–1:04 · Resolution

```
Return to the wide establishing frame from shot one, now later in the
evening. The concourse is emptying. The last commuters walk out through the
exit into the night. The space is calm and almost still. Hold the frame
longer than feels comfortable. Then, from the tracking points still faintly
visible on the floor, small particles of light drift upward and settle into
clean typography: NETRA. Beneath it, smaller: Networked Edge Threat
Recognition and Analytics. Simple, restrained, no flourish.
Text: "NETRA" then "Networked Edge Threat Recognition & Analytics".
```

**VO:** *(0:58)* "Four hundred and twelve people arrived." *(long pause)*
"Four hundred and twelve people went home." *(beat)* "Nothing happened."
*(beat)* "That was the point."

**SFX:** The string chord resolves and decays into silence. One last distant
train. Nothing else.

---

## 4. Narration script — clean copy

Feed this to your voice model as one block. Timings in brackets are cues, not
to be spoken.

```
[0:03]  Nineteen hundred hours. Four hundred and twelve people.
        Nothing is wrong.

[0:12]  That is the difficulty. Nothing is wrong — yet.

[0:19]  I see forty frames a second.
        I am not watching people. I am watching the space between them.

[0:26]  Density rising. Movement dying.
        Both at once.
        That is the shape a crush makes before it becomes one.

[0:35]  Four hundred and eighty milliseconds from the concourse to this room.

[0:43]  Lights to full. Egress opened. Inbound flow held.
        Ninety seconds of warning.

[0:50]  Three cameras. One edge node. One microcontroller.
        The intelligence is not in the hardware.
        It is in knowing what to look for.

[0:58]  Four hundred and twelve people arrived.
        Four hundred and twelve people went home.
        Nothing happened.
        That was the point.
```

**Word count:** 118 words across 64 seconds — deliberately sparse. The
silences carry as much as the lines.

### Voice direction

```
A calm, measured male voice with a refined British accent. Artificial
intelligence assistant character — precise, quietly authoritative, entirely
unhurried, with a trace of warmth beneath the precision.

Delivery: understated throughout. Never dramatic. Never selling. State each
fact and let it settle. Full stops are long. The line "Nothing happened" is
almost gentle. The final line, "That was the point", is the quietest in the
piece — not emphasised, simply true.

Pace: slow, roughly 110 words per minute. Generous pauses between sentences.
Do not rush into the next line.

Tone reference: an instrument that happens to speak.
```

**Settings for ElevenLabs** (or equivalent): Stability 0.55 · Similarity 0.80
· Style exaggeration 0.15 · Speaker boost on. Suggested voices: *Daniel*,
*George*, or a cloned British RP baritone.

---

## 5. Sound design layers

Build in this order. Each layer should be barely noticeable on its own.

| Layer | 0:00–0:16 | 0:16–0:32 | 0:32–0:48 | 0:48–1:04 |
|---|---|---|---|---|
| **Ambience** | Full concourse — murmur, footsteps, tannoy | Narrowing, hollowing out | Room tone, then concourse returning | Emptying, then near-silence |
| **Sub-bass drone** | Enters at −40 dB, inaudible | Rises to −18 dB | Cuts to nothing at detection | Absent |
| **Interface** | — | Soft ticks | One alert chime, one click | One relay click |
| **Music** | — | — | Single sustained tone | Warm string chord, resolving |
| **Silence** | — | — | **Full stop at 0:29** | Final 3 seconds |

The most important cue in the whole film is the **silence at 0:29**. Strip
everything for roughly one second at the moment of detection. Nothing sells
gravity like the sound going away.

---

## 6. Which tool to use

| Tool | Native audio | Max clip | Best for |
|---|---|---|---|
| **Google Veo 3** | ✅ dialogue + SFX | 8 s | Best overall; can generate the VO in-shot |
| **Sora 2** | ✅ | ~25 s | Longer takes; merge shots 1–3 and 4–6 |
| **Kling 2.5** | ❌ | 10 s | Strongest human crowd motion; add audio after |
| **Runway Gen-4** | ❌ | 10 s | Best camera-move control |
| **Luma Ray 3** | ❌ | 10 s | Good macro/product shots (use for shot 7) |

**Recommended pipeline for the best result:**

1. Generate visuals shot-by-shot in **Veo 3** or **Kling 2.5**
2. Generate narration separately in **ElevenLabs** — you get far more control
   over the Jarvis performance than any in-model voice
3. Source ambience and drone from a library, or generate in **ElevenLabs
   Sound Effects** / **Stable Audio**
4. Assemble in **DaVinci Resolve** (free) — it handles 2.39:1, grading and
   audio mixing in one place
5. Grade: crush the blacks slightly, warm the human scenes, cool the machine
   scenes, and add a light 35 mm grain over the whole timeline for cohesion

---

## 7. Cutting to 30 seconds

If you need the short version, keep shots **1, 3, 4, 6, 8** — that is 40
seconds, then trim shots 1 and 6 to 5 seconds each. You lose the machinery
beat, which is the least essential: the story survives without seeing the
hardware, but it does not survive without the detection moment.

Narration for the 30-second cut:

```
Nineteen hundred hours. Four hundred and twelve people. Nothing is wrong.
That is the difficulty.

I am not watching people. I am watching the space between them.

Density rising. Movement dying. Both at once.
That is the shape a crush makes before it becomes one.

Ninety seconds of warning.

Four hundred and twelve people went home. Nothing happened.
That was the point.
```

---

## 8. One caution

Every figure in this film should stay true to the built system: 3 cameras,
one edge node, one STM32 controller, ≤750 ms detection-to-alarm, density and
speed as the paired signal. The temptation with an AI-generated film is to
inflate — forty cameras, instant omniscience, a glowing city-wide grid.

Don't. A demo that overstates what the system does is the fastest way to lose
a technical evaluator in the first thirty seconds, and the honest version is
more impressive anyway: *ninety seconds of warning, from three cameras and a
microcontroller.*

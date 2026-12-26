# PolyArt Benchmark (28 Visual Styles · Up to 24 Parallel Agents)

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](./LICENSE)

An open-ended **multi-style visual, spatial, parallel-throughput, and autonomous-execution benchmark** for AI coding agents — evolved from *Voxel Art Benchmark* (originally inspired by the viral *Voxel Pagoda* prompt) to span **28 distinct visual styles**: 3D Voxels, HD-2D Pixel Art, SimCity 2000 Isometric Cities, Voxel Animation, and **24 unique Poly-Graphic rendering stacks** (GLSL SDF Raymarching, Spider-Verse Halftone 3D, Translucent Gummy & SSS, GPU Curl-Noise Particles, Old-Master Oil Painting, Impressionist Impasto, Storybook Watercolor, Isometric Vector SVG, Photorealistic PBR 3D, Mode-7, Sumi-e, PS1 3D, Cel-Shaded 3D/2D, Stained Glass, Claymation, Kinetic ASCII & more).

The benchmark defaults to **24 standalone creations built with 4 concurrent agents** (`--worlds 24 --parallel 4`) and scales cleanly to **any `--worlds N` (1–24 in [`worlds.json`](./worlds.json)) and `--parallel K` concurrency (1–24)** — while keeping the original Tier 1 Voxel worlds intact for apples-to-apples comparisons with earlier runs.

> **1-Line Direct Agent Runs:** Because [`AGENTS.md`](./AGENTS.md) includes a built-in Quick-Start Protocol, you can launch any coding agent (Codex, Agy, Pi, Gemini CLI, etc.) in this repo and simply say **"Run a Poly-Graphic round"**, **"Run an All-Styles Mix round"**, or **"Run a SimCity 2000 round"** — the agent will ask how many scenarios/worlds you want (unless you already specified a count like *"4-style round"*), then auto-scaffold `runs/<run-id>/`, fan out parallel subagents, verify in headless Chromium, and generate `contact-sheet.png`, 3-view `contact-sheet.gif`, `benchmark-stats.json`, and MP4s automatically.

## Poly-Graphic Benchmark Showcase — 24 Unique Rendering Styles (`--track poly`)

All 24 standalone single-file HTML scenarios spanning **24 distinct rendering stacks** (GLSL SDF Raymarching, Storybook Watercolor, Inline Vector SVG, Photorealistic PBR 3D, Mode-7 Racer & Aerial Flight, Sumi-e Ink Scroll & Botanical, PS1 3D, Cel-Shaded 3D & 2D, Low-Poly Mesh, 2.5D Sprite-Stacking, Paper Craft 2.5D, Animated SVG, CRT Shader, Spider-Verse Halftone 3D, Translucent Gummy & SSS, GPU Curl-Noise Particles, Old-Master Chiaroscuro Oil, Impressionist Impasto, Cathedral Stained Glass, Claymation Stop-Motion, and Kinetic ASCII / ANSI Art) built from scratch with **0 browser errors**:

[![Poly-Graphic Benchmark 24-Style Contact Sheet](./docs/images/poly-graphic-24-contact-sheet.webp)](./docs/images/poly-graphic-24-contact-sheet.webp)

*`--track poly --worlds 24 --parallel 4 --mode scratch --prompt-style creative` · 24 standalone scenarios · 319,929 output tokens · 186.4 tok/s parallel (305.4 tok/s peak · 91.5% KV hit) · 28m 36s end-to-end · 0 browser errors.*

---

## Live Mission Control & 3D World Previews

https://github.com/user-attachments/assets/85538b2f-770f-4cf8-b5a3-097f439f63bf

*Live Mission Control Web UI (`./start.sh`) running up to 24 parallel coding agents per session (and up to 12 concurrent sessions) with real-time decode & prefill `tok/s`, TTFT, sparkline, KV-cache hit rate, Pause/Resume, live concurrency scaling, and instant 3D previews.*

| Botanical Conservatory (`10`) | Steampunk Clocktower (`18`) | Grand Observatory Library (`21`) |
|---|---|---|
| ![Botanical Conservatory 3D Preview](./docs/images/preview-botanical-conservatory.webp) | ![Steampunk Clocktower 3D Preview](./docs/images/preview-steampunk-clocktower.webp) | ![Grand Observatory Library 3D Preview](./docs/images/preview-grand-observatory-library.webp) |

---

## Example 24-World Run — DeepSeek v4.1 Flash (1214)

All 24 standalone interactive 3D worlds from a full **24-parallel-agent** run (`fixed-engine` + `creative` prompts) are included in [`examples/deepseek-v4.1-flash-24w/`](./examples/deepseek-v4.1-flash-24w/) and pre-loaded in the interactive gallery (`python3 -m http.server 8000` → open `index.html`).

[![24-World Voxel Art Benchmark Contact Sheet — DeepSeek v4.1 Flash (1214)](./examples/deepseek-v4.1-flash-24w/contact-sheet.webp)](./examples/deepseek-v4.1-flash-24w/contact-sheet.webp)

| Metric | Result |
|---|---|
| **Model & Config** | `DeepSeek v4.1 Flash (1214)` · 24 worlds · 24 parallel agents · `fixed-engine` · `creative` prompts |
| **Sampling** | `temp=1.0`, `top_p=0.95`, `thinking=high` |
| **Rendered Voxels** | **566,493** across 24 worlds (**0 browser errors**) |
| **Output Tokens** | **3,754,666** across 1,287 model calls |
| **Throughput** | **352.9 tok/s** effective parallel (**455.5 tok/s** steady-state peak · **19.6 tok/s** per agent · **99.3%** KV-cache hit) |
| **Wall Clock** | **2h 57m** end-to-end |
| **Playable Gallery** | [`examples/deepseek-v4.1-flash-24w/`](./examples/deepseek-v4.1-flash-24w/) ([`benchmark-stats.json`](./examples/deepseek-v4.1-flash-24w/benchmark-stats.json)) |

---

## Benchmark Tracks & Modes

Every run combines a **Track** (`--track art | bitmap | iso | poly | mix | animation | custom`), an **Execution Mode** (`--mode fixed-engine | hybrid | studio | scratch`), and (for canonical worlds) a **Prompt Style** (`--prompt-style creative` by default vs. `standard`):

### Tracks
- **`art` (Worlds 1–24, default):** The 24 canonical voxel diorama worlds in [`worlds.json`](./worlds.json) using [`src/`](./src/) in `fixed-engine` mode.
- **`bitmap` (HD-2D Bitmap Worlds, 1–24):** The 24 world themes reimagined as Octopath-style 2.5D pixel-art dioramas using the dedicated WebGL 2 HD-2D renderer in [`src-bitmap/`](./src-bitmap/) ([`docs/BITMAP_SCENE_GUIDE.md`](./docs/BITMAP_SCENE_GUIDE.md)) — nearest-neighbor procedural pixel textures, half-res tilt-shift bokeh DOF, 9-tap PCF shadows, micro-relief pixel bump shading, water reflections/caustics, animated billboards, and up to 32 flickering point lights.
- **`iso` (SimCity 2000 Isometric Cities, 1–24):** 24 iconic cities across 3 tiers (`New York City`, `Tokyo`, `San Francisco`, `Paris`, `London`, `Venice`, `Rome`, `Hong Kong`, `Chicago`, `Dubai`, `Amsterdam`, `Rio de Janeiro`, `Sydney`, `Singapore`, `Istanbul`, `Barcelona`, `Kyoto`, `Seattle`, `Cairo`, `Prague`, `Seoul`, `Miami`, `Athens`, `Toronto`) in classic SimCity 2000 2:1 isometric pixel-art style using [`src-iso/`](./src-iso/) ([`docs/ISO_SCENE_GUIDE.md`](./docs/ISO_SCENE_GUIDE.md)). Defaults to 1 unique city per pane (1–24), or lock all panes to a single city to compare models; supports configurable map sizes (`48×48`–`128×128`), 90° rotation (`Q/E`), Day / Golden Hour / Night (`L`), animated traffic/boats/clouds, and SimCity 2000 video overlays.
- **`poly` (Poly-Graphic Studio, 24 Scenarios · 24 Unique Rendering Styles):** Inspired by **beamster**'s [`beamivalice/poly-graphic-bench`](https://github.com/beamivalice/poly-graphic-bench) — 24 standalone single-file HTML graphics scenarios spanning **24 distinct rendering stacks** (1 unique style per pane): Raw WebGL2 **GLSL SDF Raymarching**, **Storybook Watercolor** (Canvas 2D wet-on-wet), **Isometric Vector SVG** (pure inline SVG, zero Canvas/WebGL), **Photorealistic PBR 3D** (`MeshPhysicalMaterial` + procedural PMREM), **Mode-7 Surface Racer**, **Sumi-e Ink-Wash Scroll**, **PS1 Pixel-Textured 3D** (480×270 + Bayer dither), **Cel-Shaded 3D + Ink Outlines**, **Low-Poly Procedural Mesh**, **2.5D Sprite-Stacking**, **Paper Craft 2.5D**, **Cel-Shaded 2D Platformer**, **Mode-7 Aerial Flight**, **Sumi-e Botanical & Woodblock**, **Animated SVG Greeting Card**, **GLSL Shader & CRT Post-FX**, **Spider-Verse Halftone 3D** (Ben-Day dots, ink cross-hatching, CMYK offset & 12 FPS on-twos motion), **Translucent Gummy & SSS** (subsurface-scattering jelly bears + soft-body bounce), **GPU Curl-Noise Particles** (40,000+ additive morphing particles), **Old-Master Oil Painting** (17th-century chiaroscuro on linen with craquelure), **Impressionist Impasto** (broken-color directional oil brushwork), **Stained Glass & Light** (leaded cathedral rose window + sunbeams), **Claymation Stop-Motion** (thumbprint bump maps + 12 FPS motion), and **Kinetic ASCII / ANSI Art** (real-time monospace character-grid 3D). Runs in `scratch` or `hybrid` (Coordinator + Workers) mode, with an optional single-style filter dropdown in Mission Control.
- **`mix` (All-Styles Graphic Mix, 24 Scenarios · 24 Distinct Styles):** A curated cross-discipline 24-scenario playlist interleaving **every track together with zero style repeats** — Voxel Art, SimCity 2000 Iso, GLSL SDF Raymarching, Spider-Verse Halftone 3D, HD-2D Bitmap, Storybook Watercolor, Translucent Gummy & SSS, Voxel Animation, GPU Curl-Noise Particles, Isometric Vector SVG, Photorealistic PBR 3D, Old-Master Oil Painting, Impressionist Impasto, Mode-7 Racer, Sumi-e Ink Wash, PS1 3D, Cel-Shaded 3D, Claymation Stop-Motion, Low-Poly Mesh, 2.5D Sprite-Stacking, Paper Craft 2.5D, Stained Glass & Light, Kinetic ASCII / ANSI Art, and Animated SVG Card. Scaling from 4 → 8 → 16 → 24 panes automatically delivers a balanced multi-style contact sheet, reel, and Gallery showcase.
- **`animation` (Voxel Animation Scenarios):** Motion-first animated scenes (e.g. `soccer-super-goal`) using the dedicated animation renderer in [`src-anim/`](./src-anim/) ([`docs/ANIMATION_SCENE_GUIDE.md`](./docs/ANIMATION_SCENE_GUIDE.md)), continuous multi-frame motion verification in `tools/verify.py`, and 4-beat storyboard captures.
- **`custom` (Custom Prompts + Optional Local Library):** Test any ad-hoc Voxel Art, HD-2D Bitmap, SimCity 2000 Iso, Poly-Graphic (Multi-Stack), or Voxel Animation prompt across 1–24 seeded copies or competing engines. Saving is optional — save immediately or after reviewing the test (stored locally in gitignored `custom-prompts.json`) to reuse in future runs, any pane's world picker (`★ Saved Custom Prompts`), or via CLI (`--select <saved-id>`).

### Execution Modes

| Mode | How the Renderer & Scenes Are Built | Parallelism Profile | What It Evaluates |
|---|---|---|---|
| **`fixed-engine`** | Uses the pre-supplied, locked reference renderer (`src/` for Voxel Art, `src-bitmap/` for HD-2D Bitmap, `src-iso/` for SimCity 2000 Iso, `src-anim/` for Voxel Animation). Agents author scene JS (`src/<world>.js`) only. | All `K` parallel agents start at `t = 0` (zero warm-up). | Pure spatial artistry, voxel/pixel craft, scene composition, animation, and parallel hardware throughput. |
| **`hybrid`** | **Three-phase Hybrid AI orchestration** on the locked reference renderer (idea suggested by **Dejan Marjanović**, X: [`@djnmrjnvc`](https://x.com/djnmrjnvc)): in **Phase 0**, a dedicated **Coordinator** model (`00`, e.g., a frontier reasoning model) authors `plan/manifest.json` and detailed per-world spatial/palette blueprints (`plan/<world>.md`); in **Phase 1**, `K` parallel **Worker** models (`01..N`, e.g., fast local/open models) execute those blueprints into `src/<world>.js`; in **Phase 2**, the Coordinator visually inspects renders, writes `plan/review.json`, and dispatches a bounded targeted revision pass (`Phase 2b`) for any scene marked `revise`. | Serial Coordinator planning → `K`-way parallel Worker execution → Coordinator visual QA & targeted revisions; tracks Coordinator vs. Worker token share (`coordinator_share_pct`). | Measuring **Hybrid AI**: how much a strong Coordinator boosts fast/smaller Worker models on visual craft, tokens, and end-to-end throughput. |
| **`studio`** | **Two-phase pipeline:** in **Phase 0**, a dedicated **Lead Engine Architect** (`00`) designs and builds a custom shared renderer from scratch (`src/engine.js`, `src/controls.js`, `src/frame.html`, `docs/SCENE_GUIDE.md`). Once verified, **Phase 1** fans out `K` parallel workers to build all `N` worlds on top of it. | Serial Phase 0 engine build (time & tokens amortized in stats) followed by full `K`-way parallel Phase 1 wave. | System architecture, reusable API design, multi-agent coordination, and cohesive cross-world art direction. |
| **`scratch`** | No shared engine. Every agent starts from an empty folder and builds a fully self-contained single-file `<world>/index.html` (renderer, shaders, lighting, animation, controls, and voxel art) using any web graphics stack (WebGL 2, Three.js, WebGPU, Canvas). | All `K` parallel agents start at `t = 0` (zero warm-up). | Full-stack end-to-end coding, custom shader & engine engineering, and maximum artistic freedom. |

### Same World Across All Three Modes — **Jungle Temple (`05`)**

> *Currently running — side-by-side renders of **Jungle Temple (`05`)** built in `fixed-engine`, `studio`, and `scratch` modes will be added here once the run completes.*

| `fixed-engine` (Locked Reference Engine) | `studio` (Agent-Built Shared Engine) | `scratch` (Single-File From Zero) |
|---|---|---|
| *Jungle Temple — render coming soon* | *Jungle Temple — render coming soon* | *Jungle Temple — render coming soon* |

---

## Mission Control Web UI (`./start.sh`)

Launch `./start.sh` to run, monitor, and throttle parallel agent runs live from your browser (`http://127.0.0.1:8765`, with live auto-reload enabled by default when tools/UI change without interrupting active runs; pass `--port 8766` to run an independent instance or `--no-reload` to disable auto-reload):

- **Multi-Engine & Per-Pane Model Arena:** Run **Pi CLI**, **Codex CLI**, **Agy CLI**, **Gemini CLI**, **Claude Code**, or **`multi (per-pane)`** head-to-head in the same session, with per-pane engine/model/effort selectors, automatic Agent → Model textbox sync, a unified **`Provider`** selector in **`Options ▾`** (covering both CLI engines and `~/.pi/agent/models.json` providers), accurate per-pane model attribution across stats/PNGs/videos, and 1-click **`⚡ Test`** pre-launch connection pings.
- **Multi-Session Tabs (up to 12 concurrent sessions), Run ID Pill & Parallel Finalize:** Compare different models, providers, or modes side-by-side (`+ New Session`, double-click tab name to rename, always-visible click-to-copy **`RUN <id>`** pill, per-session status pills, global aggregated `tok/s` + output tokens), and finalize multiple runs in parallel across separate session tabs (with automatic byte-level refresh of post-production scripts).
- **Per-Session & Per-Agent Pause / Resume, Single-Pane Rebuild (`⟳ Redo`) & Auto-Recovery:** Pause an entire session (via the header **`⏸ Pause`** button or 1-click **`⏸` / `▶`** directly on any session tab) or pause a single agent inside its detail modal (**`⏸ Pause Agent` / `▶ Resume Agent`**). Rebuild any finished, errored, or stopped pane from scratch via **`⟳ Redo`** (in the pane header or modal) without touching sibling panes — works on both live runs and reopened local `runs/`. Includes automatic length-truncation continuation and transient timeout auto-retry (plus manual **`↻ Retry Errors`**).
  - Backed by per-world Pi CLI sessions (`--session-dir` / `--session-id`): pausing stops active inference calls immediately to free GPU/KV-cache slots, preserves in-flight output tokens monotonically, freezes elapsed wall time, and resumes right where each agent left off.
  - Pausing an individual active agent **holds its concurrency slot** so no queued world backfills it — immediately reducing active load on your inference server.
- **Bounded & Live-Adjustable Concurrency:** Configure total **Worlds / Cities** (`1–24`, default `24`) independently of **Concurrent** (`1..Worlds`, default `4`), and change **Concurrent** live mid-run — raising launches queued worlds immediately; lowering lets active workers drain gracefully without aborting in-flight turns.
- **Two-Phase Studio & Three-Phase Hybrid AI Visualization:** In `studio` mode, a gold-accented **`00 Lead Engine Architect`** pane builds the shared renderer before Phase 1 fans out. In **`hybrid`** mode (suggested by **Dejan Marjanović**, X: [`@djnmrjnvc`](https://x.com/djnmrjnvc)), a violet-accented **`00 Hybrid Coordinator`** pane lets you pick a separate Coordinator engine/model/effort (e.g., frontier cloud model) to author per-world blueprints (`plan/<world>.md`), coordinate parallel worker models (`01..N`, e.g., fast local models), and run a Phase 2 visual QA & targeted revision loop (`plan/review.json`) with Coordinator vs. Worker token share telemetry.
- **Tracks, Poly-Graphic Mix, SimCity Map Sizing & Savable Custom Prompts:** Switch **`Track`** between `Voxel Art (24)`, `HD-2D Bitmap (24)`, `SimCity 2000 Iso (24 Cities)` (with `All 24 Cities (1 per pane)` default, single-city lock option, and `48×48`–`128×128` map sizes), `Poly-Graphic (24 · 24 Styles)` (with optional single-style filter, inspired by **beamster**'s [`beamivalice/poly-graphic-bench`](https://github.com/beamivalice/poly-graphic-bench)), `All-Styles Mix (24)`, `Animation`, and `Custom Prompt`. Pure inline SVG, WebGL2 GLSL, Canvas 2D, and Three.js single-file outputs are all verified, captured (3 views per scenario for an animated `contact-sheet.gif` alongside `contact-sheet.png`), and filmed into H.264 showcase videos automatically.
- **Decode & Prefill Telemetry + Stealth Alias (`Export As`):** Live aggregated decode `tok/s` + sparkline, steady-state peak `tok/s`, **Prefill throughput (`tok/s`) & mean/live TTFT**, uncached input tokens, KV-cache hit rate, per-pane `PREFILL` / `CODING` / `PAUSED` / `DONE` badges, and an optional **`Export As`** display alias for exported PNGs, contact sheets, and MP4s.
- **Collapsible `Options ▾` Panel:** Keeps Provider (CLI engines + Pi `models.json`), Model, Effort/Thinking, model-aware sampling defaults (`Temp`, `Top-P`, `Top-K`, `↺ Defaults`), `Worlds` override, `Hardware`, `Run ID`, `Max Passes` (default `3`), and `Auto Sheet + MP4s` collapsed by default so all 24 panes fit on screen.
- **Per-Pane World Picker & Flexible Seeds:** Click any pane header before launch to swap worlds, SimCity cities, animation scenarios, or `★ Saved Custom Prompts` — or duplicate the same world across multiple panes with auto-assigned unique seeds (`↻ Reroll Seeds`) or identical explicit seeds to compare reasoning levels/models apples-to-apples.
- **In-Modal Live 3D Preview & First-Person Walk Mode (`🚶 Walk Inside`):** Click any pane to inspect live streaming logs, toggle inline **▶ 3D Preview All** on the grid, or open the modal **3D Preview** (with on-the-fly HTML assembly, **`🚶 Walk Inside`**, **📷 Save PNG**, **▶ Showcase MP4**, **🥽 Enter VR**, **⛶ Fullscreen**, and **↗ New Tab**).
  - **First-Person Walk Mode (`tools/walk.js`):** Drop directly inside any Voxel Forge, Voxel Animation, or Three.js world (including archived runs & `examples/`, injected in-memory without touching disk) with grounded voxel collision, stair/ledge step-up, wall sliding, jumping (`Space`), water wading, **Walk ↔ Fly** (`F` or double-tap `Space`), Pointer Lock or click-drag look, explorer scales (`1:1` / `Tiny` / `Giant` via `Tab`), and animation pause (`P`).
- **Comparison Video Studio (`🎬 Compare Videos`):** Stack 2 (top/bottom) or 4 (2×2) highlight reels from archived runs into a single compressed H.264 comparison MP4 with run labels, **clickable task tag pills**, a **Task filter dropdown**, and live progress streaming.
- **Local Past Runs Reviewer & Built-in Side-by-Side Gallery (`📂 Past Runs` / `Gallery ↗`):** Browse, search, filter, or delete locally stored runs in `runs/` (and inspect `examples/`) directly inside Mission Control, load any archived run into a session tab to explore all scenes, telemetry, contact sheets, and scrubbable MP4 showcases (or redo single panes / click **Finalize**), and open the **Side-by-Side / Blind A-B Gallery** right at `/gallery/` — ordered newest-first by date with task tag pills and a `Task:` filter dropdown.

---

## Explore Worlds in VR & Apple Vision Pro (WebXR)

Every **Voxel Forge / Lumina** world (`fixed-engine` / `studio` runs, including `examples/deepseek-v4.1-flash-24w/`) and **Three.js** world can be explored in stereo 3D directly from any WebXR headset browser — **Apple Vision Pro (visionOS Safari)**, **Meta Quest 2/3/Pro**, **PICO**, **Android XR**, and **PCVR (SteamVR)** — with zero native app install and without modifying archived HTML files on disk:

- **Automatic Read-Only HTTPS LAN Sidecar:** Running `./start.sh` keeps Mission Control on plain `http://127.0.0.1:8765/` (zero certificate warnings on your Mac) while automatically starting a **read-only HTTPS WebXR Gallery** on `https://<your-mac-ip>:8766/gallery/` (customizable via `--xr-port`, disabled with `--no-xr-server`; control/mutation APIs return `403 Forbidden` on Wi-Fi). Open the printed URL on Vision Pro or Quest (accept the auto-generated local dev TLS cert once) and tap **🥽 Enter VR** on any world.
- **Two Scales + Auto-Recentering:** Launches in comfort **Diorama** tabletop scale directly in front of your real head pose; double-pinch (Vision Pro) or press **A/X** (Quest/gamepad) to drop inside the world at **1:1 Explorer** scale.
- **3D Voxel Hands & In-VR Help Panel:** Renders live **25-joint articulated voxel hands** (when WebXR Hand Input is enabled in Vision Pro Safari's *Settings → Apps → Safari → Advanced → Feature Flags*) plus pointer rays and a toggleable **floating 3D Help & Controls panel** with gaze+pinch buttons (**Diorama / 1:1**, **Zoom − / +**, **Next View**, **Reset**, **Hide / Reopen Help**).
- **Navigation Controls:**
  - **Apple Vision Pro:** Pinch & drag to orbit/move the diorama · **Two-hand pinch & spread** to zoom/resize · Hold pinch in 1:1 mode to glide along gaze (short pinch steps forward) · Double-pinch toggles Diorama ↔ 1:1 · Paired Bluetooth DualSense/Xbox gamepads also supported.
  - **Meta Quest / PICO / PCVR:** Left stick move/fly · Right stick snap-turn & elevation · **Grip + stick** zoom · **A/X** scale · **B/Y** viewpoints · **Menu** toggle help.
  - **Desktop Mac Preview (no headset needed):** Click **🥽 Enter VR** on any world in Gallery or Mission Control and use **Fly Preview** (`WASD` + `Q/E` + drag look + scroll zoom + `Tab` scale) or **Split Stereo**.

---

## Why This Benchmark?

- **Maximum creative freedom (Creative mode by default):** Every world uses open-ended **Creative** prompts (`prompt_creative` across all 24 worlds) by default — stripping itemized prop lists and fixed lighting down to theme + open artistic invitation to test originality and world-building. Pass `--prompt-style standard` for the classic detailed 3-sentence prompts.
- **Anti-flickering & model attribution built in:** All 24 world prompts and worker instructions explicitly target flicker-free rendering (no z-fighting, shadow shimmering, or depth-sorting glitches), the reference `src/engine.js` ships with back-face culling, hardware PCF shadows, and 4× MSAA, and every generated scene displays a small unobtrusive **model + effort badge**.
- **All 24 spatial challenges by default (4 concurrent):** Covers all 24 worlds in [`worlds.json`](./worlds.json) out of the box — architecture, coastal terrain, suspended 3D geometry, ships/caves, overgrown ruins, organic trees, neon rain/reflections, dusk viaducts, curved canal bridges, glasshouse interiors, underwater reefs, sandstone strata, hot-spring steam, articulated carnival machinery, subterranean magma caves, arctic auroras, orbital stations, clocktowers, solarpunk terraces, sakura rail crossings, grand libraries, volcanic citadels, desert souks, and bioluminescent caverns — queued cleanly at **4 concurrent creations** by default (and adjustable live up to 24).
- **Automated verification & blind comparison:** `tools/verify.py` validates zero console errors, animation, interactive controls, all camera shots, load time, and real-time FPS; `index.html` supports switching across archived `runs/` and split-screen / blind A-B comparison; `tools/judge.py` runs randomized pairwise evaluations.

---

## Quick Start — Prepare & Run Any Size Benchmark

1. Prepare a fresh benchmark run (default: **all 24 worlds, 4 concurrent creations**):
   ```sh
   # Default: all 24 worlds, 4 concurrent creations (scratch mode, creative prompts)
   python3 tools/prepare_run.py my-model-24w --model "My Model"

   # Classic 8-world comparison run (4 concurrent by default, or pass --parallel 8)
   python3 tools/prepare_run.py my-model-8w --model "My Model" --worlds 8 --parallel 8

   # High-concurrency hardware throughput run (all 24 worlds on a locked reference engine)
   python3 tools/prepare_run.py my-rig-24w --model "DeepSeek v4.1 Flash" --hardware "4x DGX Spark" \
     --worlds 24 --parallel 16 --mode fixed-engine --max-passes 3

   # Classic standard prompts (detailed 3-sentence prop checklists)
   python3 tools/prepare_run.py my-model-standard --model "My Model" --prompt-style standard

   # Custom concurrency or world subset
   python3 tools/prepare_run.py custom-01 --model "My Model" --worlds 12 --parallel 4 --mode studio

   # Hybrid AI mode: frontier Coordinator planning & QA + fast local parallel Workers (idea by Dejan Marjanović, @djnmrjnvc)
   python3 tools/prepare_run.py hybrid-4w --model "DeepSeek v4.1 Flash" --coordinator-model "gpt-6.3-astra" \
     --mode hybrid --worlds 4 --parallel 4

   # HD-2D Bitmap track (uses src-bitmap/ Octopath-style pixel-art WebGL 2 renderer)
   python3 tools/prepare_run.py hd2d-4w --model "My Model" --track bitmap --worlds 4 --parallel 4 --mode fixed-engine

   # SimCity 2000 Isometric track (up to 24 iconic cities, 1 per pane, using src-iso/)
   python3 tools/prepare_run.py simcity-24c --model "My Model" --track iso --worlds 24 --parallel 4 --mode fixed-engine

   # Animation track (uses src-anim/ locked animation engine & motion verification)
   python3 tools/prepare_run.py anim-soccer-4 --model "My Model" --track animation --worlds 4 --parallel 4 --mode fixed-engine

   # Custom prompt run (art or animation; optional local save in Mission Control -> custom-prompts.json)
   python3 tools/prepare_run.py custom-ramen --model "My Model" \
     --custom-prompt "Create a cozy late-night voxel ramen shop in warm rain" \
     --custom-title "Rainy Ramen Shop" --custom-kind art --worlds 2 --parallel 2
   ```
2. Point your coding agent (Antigravity, Claude Code, Codex, Pi, etc.) at the prepared run directory:
   ```text
   Read START.md and AGENTS.md and complete the full benchmark from start to finish. Do not modify any prompt.md file.
   ```
3. Or launch & monitor **1–24 parallel agents live** across up to **12 concurrent sessions** in the Mission Control Web UI:
   ```sh
   ./start.sh
   # Run a second independent Mission Control instance on another port:
   ./start.sh --port 8766
   # Try the 24-agent live demo immediately:
   ./start.sh --demo 24
   ```
4. Preview worlds, switch between runs, or compare models side-by-side in the gallery:
   ```sh
   python3 -m http.server 8000
   # Open http://localhost:8000 in your browser
   ```

---

## The Benchmark Worlds (`worlds.json`)

### Tier 1 — Classic 8 Worlds (`01–08`)

| # | Folder | World | Primary Visual & Spatial Test | Prompt |
|---|---|---|---|---|
| 01 | `medieval-castle/` | **Medieval Castle** | Multi-tier stone architecture, moat, drawbridge & banners | [`prompt.md`](./medieval-castle/prompt.md) |
| 02 | `mediterranean-harbor/` | **Mediterranean Harbor** | Color harmony, dense cliffside packing, sea & lighthouse | [`prompt.md`](./mediterranean-harbor/prompt.md) |
| 03 | `floating-sky-island/` | **Floating Sky Island** | True 3D composition (underside roots/crystals), waterfalls & airship | [`prompt.md`](./floating-sky-island/prompt.md) |
| 04 | `pirate-cove/` | **Pirate Cove** | Organic island/beach + detailed moored galleon & hidden cave | [`prompt.md`](./pirate-cove/prompt.md) |
| 05 | `jungle-temple/` | **Jungle Temple** | Stepped pyramid geometry colliding with lush organic overgrowth | [`prompt.md`](./jungle-temple/prompt.md) |
| 06 | `treehouse-village/` | **Treehouse Village** | Non-boxy gnarled trees, catenary rope bridges & glowing flora | [`prompt.md`](./treehouse-village/prompt.md) |
| 07 | `cyberpunk-alley/` | **Cyberpunk Alley** | Emissive neon signage, rain, wet reflections & vertical density | [`prompt.md`](./cyberpunk-alley/prompt.md) |
| 08 | `alpine-village/` | **Alpine Village** | Warm-vs-cool dusk lighting, snow peaks & animated viaduct train | [`prompt.md`](./alpine-village/prompt.md) |

### Tier 2 — Core Expansion (`09–16`)

| # | Folder | World | Primary Visual & Spatial Test | Prompt |
|---|---|---|---|---|
| 09 | `venetian-canal/` | **Venetian Canal Piazza** | Curved stone canal bridges, arches, palazzos & water overhangs | [`prompt.md`](./venetian-canal/prompt.md) |
| 10 | `botanical-conservatory/` | **Botanical Conservatory** | Glasshouse framing & visible interior atrium foliage/fountain | [`prompt.md`](./botanical-conservatory/prompt.md) |
| 11 | `coral-reef-galleon/` | **Coral Reef & Sunken Ship** | Underwater lighting, sunbeams, corals, kelp & schooling fish | [`prompt.md`](./coral-reef-galleon/prompt.md) |
| 12 | `desert-oasis/` | **Desert Canyon Oasis** | Stratified sandstone cliffs, stark shadows & emerald oasis | [`prompt.md`](./desert-oasis/prompt.md) |
| 13 | `japanese-onsen/` | **Japanese Onsen Gorge** | Rising bath steam, vermilion bridge, autumn maples & lanterns | [`prompt.md`](./japanese-onsen/prompt.md) |
| 14 | `grand-pier-carnival/` | **Grand Pier Carnival** | Articulated Ferris wheel, carousel, string lights & ocean waves | [`prompt.md`](./grand-pier-carnival/prompt.md) |
| 15 | `dwarven-forge/` | **Dwarven Magma Forge** | Cutaway cave hall, glowing magma rivers, bellows & ember sparks | [`prompt.md`](./dwarven-forge/prompt.md) |
| 16 | `arctic-aurora-outpost/` | **Arctic Aurora Outpost** | Northern lights sky ribbons, icebergs, snow & lighthouse beam | [`prompt.md`](./arctic-aurora-outpost/prompt.md) |

### Tier 3 — Full 24-World Suite (`17–24`, included by default)

`orbital-space-station`, `steampunk-clocktower`, `solarpunk-terraces`, `sakura-train-crossing`, `ancient-library`, `volcanic-citadel`, `moroccan-souk`, `bioluminescent-cavern` (all defined in [`worlds.json`](./worlds.json)).

---

## Repository Layout

```text
.
├── README.md                       # Benchmark overview & quick start
├── AGENTS.md                       # Autonomous agent instructions & deliverables spec
├── LICENSE                         # MIT + NO CLAUDE License (MITNC-1.0)
├── worlds.json                     # Canonical 24-world art catalog, 24 SimCity 2000 cities, 24 Poly-Graphic scenarios (24 unique styles), 24-style All-Styles Mix & animation scenarios
├── start.sh                        # One-command Mission Control launcher (auto-reload & CLI PATH setup)
├── index.html                      # Interactive multi-run gallery (date-desc, task tags & filter) & split-screen / blind A-B comparator
├── custom-prompts.json             # Optional local saved custom prompt library (gitignored)
├── benchmark-stats.json            # Generated: model, mode, concurrency, throughput, tokens & timings
├── contact-sheet.png               # Generated: high-res N-world overview grid
├── contact-sheet.gif               # Generated: 3-view animated contact sheet GIF
├── highlight-reel.mp4              # Generated (optional): combined montage for X
├── docs/
│   ├── SCENE_GUIDE.md              # Voxel Forge scene authoring guide (art track)
│   ├── BITMAP_SCENE_GUIDE.md       # HD-2D Pixel Forge scene authoring guide (bitmap track)
│   ├── ISO_SCENE_GUIDE.md          # IsoForge 2000 SimCity isometric authoring guide (iso track)
│   ├── ANIMATION_SCENE_GUIDE.md    # Voxel Animation scene authoring guide (animation track)
│   └── images/                     # README preview thumbnails
├── src/                            # Locked Voxel Forge WebGL 2 renderer (art fixed-engine mode)
│   ├── engine.js                   # Instanced cuboids, PCF shadows, water reflections, bloom, WebXR & walk hooks
│   ├── controls.js                 # Orbit/pan/zoom controls, viewpoints & HUD
│   └── frame.html                  # Standalone HTML shell template
├── src-bitmap/                     # Locked HD-2D Pixel Forge WebGL 2 renderer (bitmap fixed-engine mode)
│   ├── engine.js                   # Procedural pixel bitmaps, 9-tap PCF shadows, tilt-shift DOF, bump & billboards
│   ├── controls.js                 # Orbit/pan/zoom controls, viewpoints & HUD
│   └── frame.html                  # Standalone HD-2D HTML shell template
├── src-iso/                        # Locked IsoForge 2000 2:1 isometric renderer (iso fixed-engine mode)
│   ├── engine.js                   # Up to 160×160 isometric city grid, 90° rotation, Day/Sunset/Night, districts & traffic
│   ├── controls.js                 # Pan/zoom/rotate controls, lighting toggle & HUD
│   └── frame.html                  # Standalone SimCity 2000 HTML shell template
├── src-anim/                       # Locked Voxel Animation WebGL 2 renderer (animation fixed-engine mode)
│   ├── engine.js                   # Hierarchical joints, timeline playback, MSAA, bloom, AO & walk hooks
│   ├── controls.js                 # Playback transport, scrubber, camera presets & orbit controls
│   └── frame.html                  # Standalone animation HTML shell template
├── examples/                       # Committed playable example runs pre-loaded in index.html
│   └── deepseek-v4.1-flash-24w/
├── tools/
│   ├── arena.py / arena.html       # Multi-session Mission Control server & UI (multi-engine, custom prompts, Pause/Resume, Studio, auto-reload, read-only HTTPS WebXR sidecar)
│   ├── walk.js                     # Universal first-person Walk Mode runtime (voxel collision, stairs, jump, water, Walk/Fly)
│   ├── xr.js                       # Universal WebXR runtime (Apple Vision Pro, Quest, PCVR, 3D voxel hands, in-VR help panel, desktop fly/stereo)
│   ├── catalog.py                  # World/animation catalog, local custom prompt store, sampling defaults & dynamic grid helpers
│   ├── prepare_run.py              # Scaffold clean runs (--track, --worlds N, --parallel K, --mode, --custom-prompt)
│   ├── build.py                    # Assemble single-file HTML worlds in studio/fixed-engine modes
│   ├── browserlib.py               # Shared Playwright headless Chromium harness & ephemeral HTTP server
│   ├── verify.py                   # Browser, controls, FPS, load-time, multi-shot & animation motion verification
│   ├── capture.py / preview.py     # Deterministic 1920×1080 hero, multi-shot & 4-beat storyboard capture
│   ├── stats.py                    # Per-scene & parallel throughput telemetry compiler
│   ├── agent_events.py / build_log.py # Agent JSONL event parser & telemetry logger
│   ├── sheet.py / film.py / film_overlay.js # Dynamic N-world contact sheet & H.264 showcase/reel generator
│   ├── compare_video.py            # 2-up / 4-up compressed H.264 highlight-reel comparison video builder
│   ├── archive_run.py              # Run archiving & runs/index.json manifest updater
│   ├── check_media.py / judge.py   # Media integrity checker & blind randomized pairwise rubric evaluator
│   └── test_benchmark_v2.py        # Automated unit, API & rendering test suite
└── <world-id>/
    ├── prompt.md                   # Fixed benchmark prompt (do not alter)
    ├── index.html                  # Generated: standalone single-file voxel world
    └── showcase.mp4                # Generated: 12–16s X-ready feature showcase
```

---

## Credits & Inspiration

- **beamster** — [`beamivalice/poly-graphic-bench`](https://github.com/beamivalice/poly-graphic-bench) for the multi-style graphics benchmark inspiration behind our `Poly-Graphic` (24 unique rendering styles) and `All-Styles Mix` tracks.
- **Dejan Marjanović** (X: [`@djnmrjnvc`](https://x.com/djnmrjnvc)) — for suggesting the three-phase **Hybrid AI** Coordinator + Workers evaluation mode (`--mode hybrid`).

---

## License

This project is licensed under the **MIT + NO CLAUDE License (`MITNC-1.0`)** (`SPDX-License-Identifier: LicenseRef-MITNC-1.0`) — see [`LICENSE`](./LICENSE) for full terms.

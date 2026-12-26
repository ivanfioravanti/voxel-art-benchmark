# PolyArt Benchmark (`AGENTS.md`)

An open-ended multi-style visual, spatial, parallel-throughput, and autonomous-execution benchmark (formerly *Voxel Art Benchmark*, originally inspired by the viral *Voxel Pagoda* prompt), spanning 3D Voxels, HD-2D Pixel Art, SimCity 2000 Isometric Cities, Voxel Animation, 24 unique Poly-Graphic rendering stacks, and All-Styles Mix runs.

By default, a benchmark run builds **all 24 standalone scenarios with `4` concurrent agents** (`--worlds 24 --parallel 4`), and can be configured for **any count (`--worlds N`, 1–24 in `worlds.json`) and concurrency (`--parallel K`, 1–24)** — including classic `8`-world or `16`-world runs for direct comparison with earlier runs.

Your job as the agent is to build every configured standalone creation in this run (listed in `tools/run.json` or `worlds.json`), verify that every scene renders cleanly in a real browser, assemble a high-resolution contact sheet (`contact-sheet.png` + 3-view animated `contact-sheet.gif`) showing all creations together, log structured performance and parallel-throughput telemetry to `benchmark-stats.json`, and produce X-ready MP4 showcase videos highlighting each creation's main features.

---

## One-Line Quick-Start Protocol (Direct Coding Agent Requests)

When a user in the repository root asks you to run a benchmark round with a short prompt (e.g., *"Run a Poly-Graphic round"*, *"Run an All-Styles Mix round"*, *"Run a SimCity 2000 round"*, *"Run a Voxel Art round"*):

1. **Confirm scenario/world count first (unless already specified)**:
   - If the user did **not** specify a number (e.g., *"Run a Poly-Graphic round"*), ask **one brief question** asking how many scenarios/worlds (`N`, e.g., `4`, `8`, `16`, or `24` — or `1–4` for Animation) they want to run before scaffolding.
   - If the user **already specified** a count or explicit scenario list (e.g., *"Run a Poly-Graphic 8-style round"*), skip asking and start immediately.
   - Do **not** ask unnecessary questions about model, effort, or mode: auto-detect `--model "<your-active-model>"` and `--effort "<your-reasoning-level>"` (or omit `--effort` if unset) from your active session configuration, and use the track defaults below (`--parallel 4`, capped at `N`).
2. **Map the user's request to `tools/prepare_run.py`** (use `.venv/bin/python` if present, else `python3`; pass the chosen `--worlds N` and `--parallel min(4, N)` unless the user overrides concurrency or passes specific scenario IDs via `--select`):

| User Request | `--track` | Default `--mode` | Default `--worlds` | Deliverable per Worker |
|---|---|---|---|---|
| **"Run a Poly-Graphic round"** | `poly` | `scratch` | `24` (24 unique styles) | `<id>/index.html` (strictly match `prompt.md` stack) |
| **"Run an All-Styles Mix round"** | `mix` | `scratch` | `24` (24 distinct styles) | `<id>/index.html` |
| **"Run a Voxel Art round"** | `art` | `fixed-engine` | `24` | `src/<id>.js` (or `<id>/index.html` if `scratch`) |
| **"Run an HD-2D Bitmap round"** | `bitmap` | `fixed-engine` | `24` | `src/<id>.js` (or `<id>/index.html` if `scratch`) |
| **"Run a SimCity 2000 round"** | `iso` | `fixed-engine` | `24` | `src/<id>.js` (or `<id>/index.html` if `scratch`) |
| **"Run a Voxel Animation round"** | `animation` | `fixed-engine` | `4` | `src/<id>.js` (or `<id>/index.html` if `scratch`) |

3. **Scaffold an isolated run folder under `runs/`**:
   ```bash
   .venv/bin/python tools/prepare_run.py <track>-<N>-<YYYYMMDD-HHMMSS> \
     --model "<your-model>" --effort "<your-effort>" \
     --track <track> --worlds <N> --parallel <K> --mode <mode>
   ```
   All work happens strictly inside `runs/<run-id>/` — never overwrite the repository root.
4. **Execute in parallel (`K` concurrent subagents, default `4`)**:
   - Act as coordinator and dispatch up to `K` parallel subagents at a time (one scenario per subagent, strict per-scenario file ownership).
   - Each worker reads `<id>/prompt.md` (plus `docs/SCENE_GUIDE.md` in `fixed-engine` mode), builds its creation, visually previews with `.venv/bin/python tools/preview.py <id>` (max `3` passes; inspect compact `.captures/agents/<id>/hero.jpg` & `strip.jpg`), passes `.venv/bin/python tools/verify.py <id>` with **0 browser errors**, and writes `.captures/agents/<id>/timing.json` (`started_at`, `finished_at`, `iterations`).
5. **Finalize inside `runs/<run-id>/` and refresh the Gallery**:
   ```bash
   .venv/bin/python tools/capture.py
   .venv/bin/python tools/stats.py
   .venv/bin/python tools/sheet.py                  # builds contact-sheet.png + 3-view contact-sheet.gif
   .venv/bin/python tools/film.py --reel --jobs 2   # builds showcase.mp4s + highlight-reel.mp4 (max 2 Chrome)
   .venv/bin/python tools/verify.py --gallery
   # From repo root:
   .venv/bin/python tools/judge.py index            # registers the run in runs/index.json for Gallery
   ```

---

## Run Modes & Concurrency

Check `tools/run.json` (created by `tools/prepare_run.py`) for the active run configuration:

- **`worlds` / `world_count`**: Ordered list of world IDs to build (default: **24**, all tiers in `worlds.json`; classic mode: **8**, Tier 1).
- **`parallel_agents`**: Target number of concurrent scene-authoring agents (default: **4**, or user-defined `1..24`).
- **`mode`**:
  - `scratch` — Each agent builds a fully self-contained `<folder>/index.html` from zero (tests engine/shader engineering + art; zero serial warm-up).
  - `studio` — A lead agent builds a shared renderer/engine (`src/engine.js`, `src/controls.js`, `src/frame.html`), then `K` parallel agents author `src/<world>.js` and assemble single-file HTML outputs.
  - `fixed-engine` — Uses the pre-supplied reference renderer in `src/` so all `K` parallel agents start authoring immediately at `t = 0` (isolates spatial art quality and pure parallel hardware throughput).
- **`prompt_style`**:
  - `creative` (**default**) — Uses open-ended theme + invitation prompts (`prompt_creative` in `worlds.json`) that omit prop checklists and fixed lighting/mood instructions to evaluate creativity, originality, and world-building. Orthogonal to `mode`.
  - `standard` — Uses the canonical detailed benchmark prompts (`prompt` in `worlds.json`) for checklist-faithful execution or legacy comparisons.
- **`budget`** (optional): Optional `max_passes`, `max_minutes`, or `max_output_tokens_per_world` constraints for standardized comparisons.

---

## Mandatory Parallel Execution Protocol

When `parallel_agents > 1` (default **4**), the primary agent **MUST act as a coordinator** and spawn concurrent worker/subagent sessions rather than building worlds sequentially in one thread:

1. **Fan out `parallel_agents` concurrent workers**: Launch one dedicated agent per world, keeping up to `parallel_agents` workers running simultaneously (when `world_count > parallel_agents`, dispatch remaining queued worlds immediately as slots free up).
2. **Zero unnecessary serial warm-up**:
   - In `scratch` and `fixed-engine` modes, launch the initial `parallel_agents` wave immediately at `t = 0`.
   - In `studio` mode, build and smoke-test the shared engine first, then launch the scene-author worker pool immediately.
3. **Strict per-world file ownership** (prevents write collisions across concurrent agents):
   - Each worker may ONLY write its own `<world-id>/index.html` (in `scratch` mode) or `src/<world-id>.js` (in `studio`/`fixed-engine` mode) plus `.captures/agents/<world-id>/`.
   - Workers must NEVER edit shared files (`src/engine.js`, `tools/*`, `index.html`, `worlds.json`, `benchmark-stats.json`, or any `prompt.md`).
4. **Per-worker timing & verification**: Each worker records `.captures/agents/<world-id>/timing.json` (`started_at`, `finished_at`, `iterations`) and runs `tools/verify.py <world-id>` before reporting done.
5. **Coordinator aggregation**: Once all workers finish, the coordinator runs `tools/verify.py`, `tools/stats.py`, `tools/sheet.py`, `tools/film.py`, and `tools/verify.py --gallery`.
6. **External parallel launcher**: Users can also launch and monitor `1..24` live parallel agent streams directly via the Mission Control Web UI (`python3 tools/arena.py`).

---

## Directory Structure

```text
.
├── README.md                   # Benchmark overview & quick start
├── AGENTS.md                   # This benchmark specification
├── worlds.json                 # Canonical 24-world catalog (Tier 1: 01–08, Tier 2: 09–16, Tier 3: 17–24)
├── index.html                  # Fixed gallery harness (auto-loads active worlds & compares runs)
├── benchmark-stats.json        # Deliverable: model, mode, concurrency, throughput, tokens & voxel counts
├── contact-sheet.png           # Deliverable: high-res overview grid (4×4 for 16 worlds, 4×2 for 8)
├── highlight-reel.mp4          # Deliverable (optional): combined montage of all worlds for X
└── <world-id>/
    ├── prompt.md               # Benchmark prompt (do not alter)
    ├── index.html              # Deliverable: single-file voxel scene
    └── showcase.mp4            # Deliverable: X-ready showcase video
```

---

## Phase 1 — Build All Configured Voxel Art Scenes

For every active world `<folder>` in the run:

1. **Read the active prompt for `<folder>`** — by default this benchmark uses **Creative mode** (`prompt_creative` in `worlds.json`, which is also written to `<folder>/prompt.md` by default; use `prompt` only when `tools/run.json` explicitly sets `"prompt_style": "standard"`). Do not modify `prompt.md`.
2. **Create `<folder>/index.html`** as a **single, completely self-contained HTML file** that anyone can paste into one `.html` file and open directly.
   - Include a small, unobtrusive, yet clearly visible badge or label in the HTML showing the **model name** and **effort level** used to create the scene (from `tools/run.json`'s `model` and `sampling.effort` / `sampling.thinking`; in `fixed-engine` mode, `src/frame.html` renders this automatically via `tools/build.py`).
3. **Maximum creative freedom** (unless `mode` is `fixed-engine`, which uses the bundled `src/engine.js`):
   - In `scratch` or `studio` mode you may use any web rendering library (e.g., Three.js, custom WebGL 2, WebGPU, Canvas) and any artistic style, palette, lighting, animation, or interactivity you choose.
   - Aim for high architectural variety, rich color harmony, atmospheric lighting, living animated details, and smooth interactive camera controls (orbit/zoom/pan).
   - Provide clean camera viewpoints or smooth auto-orbit and a way to hide UI overlays (`?capture` query param and/or `H` key) for cinematic recording.
4. **Optional verification hook (`window.__VOXEL_BENCH__`)**:
   - Exposing a lightweight global object (or `window.world` in `studio`/`fixed-engine` mode) enables exact voxel counts, deterministic multi-shot checks, and clean capture across all engines:
     ```js
     window.__VOXEL_BENCH__ = {
       ready: true,
       count: 42000,                // rendered voxel / instanced cuboid count
       shots: ["hero", "detail", "aerial", "mood"],
       setShot(index) { /* jump camera to shot index */ },
       setHudVisible(visible) { /* toggle overlay UI */ },
     };
     ```
5. **Verify every scene in a real browser**:
   - Serve the directory over HTTP and open each `<folder>/index.html` in a real browser (e.g., `tools/verify.py`).
   - Confirm **zero console errors**, **zero uncaught page errors**, live animation, interactive camera controls, healthy frame rate, and non-blank unobstructed views.

---

## Phase 2 — Create the Contact Sheet (`contact-sheet.png`) & Stats (`benchmark-stats.json`)

Produce a crisp, publication-ready contact sheet at the repository root:

- **Files**: `contact-sheet.png` (high-res static grid) and `contact-sheet.gif` (3-view animated GIF showing 3 distinct angles/beats per scenario, generated automatically by `tools/sheet.py`).
- **Layout**: Balanced landscape grid adapted to `N` (`4 × 4` for 16 worlds, `4 × 2` at `3840 × 2160` for 8 worlds, `6 × 4` for 24 worlds).
- **Per-tile presentation**:
  - Capture a clean, well-framed 16:9 hero screenshot of each scene with HUD/controls hidden so the artwork fills the frame.
  - Add a subtle, legible title label and creation stats for each tile (world number/name, rendered voxel count, output tokens, throughput, error count).
- **Header / Footer**:
  - Clean header banner naming the benchmark (`PolyArt Benchmark` / track title), **model name**, `mode`, **parallel agent count**, and aggregate totals (total voxels/elements, total output tokens, effective & peak parallel `tok/s`, KV-cache hit rate if available, total build time).
  - Dark neutral matte framing with thin consistent gutters so colors pop.
- **Stats File (`benchmark-stats.json`)**:
  - Save structured per-scene and aggregate metrics: model name, hardware, mode, `world_count`, `parallel_agents`, rendered voxels, output/input/cache tokens, per-agent `tok/s`, effective `parallel_tok_s`, `peak_parallel_tok_s` (steady-state full-concurrency overlap), concurrency curve, call latency percentiles (`p50`/`p95`/`max`), FPS/load verification metrics, and file sizes.

---

## Phase 3 — Record X-Ready MP4 Showcase Videos

Produce a short, cinematic, X-ready showcase video for **each** configured scene, plus an optional combined montage:

- **Per-scene file**: `<folder>/showcase.mp4`
- **Duration**: `12–16 seconds` per scene.
- **Content & Pacing**:
  - Record smooth real-time motion directly from the rendered scene (orbiting camera, transitioning through key viewpoints and/or lighting moods, showcasing live animations).
  - Highlight **3–4 main visual features** of that creation using clean, unobtrusive lower-third text overlays, along with the **model name** and per-scene stats.
  - Hide raw scene UI buttons during recording.
- **X (Twitter) Encoding Requirements**:
  - Container: MP4 (`.mp4`) with `-movflags +faststart`
  - Video Codec: H.264 (`libx264`), High/Main profile, pixel format `yuv420p`
  - Resolution: `1280×720` or `1920×1080` (16:9)
  - Frame rate: `30 fps`
  - Target quality: `-crf 20`
- **Optional Combined Sizzle Reel**:
  - `highlight-reel.mp4` at the repository root (`16:9`, H.264 `yuv420p`): fast 3–3.5 second hero cuts from every world in the run with title/outro cards.

---

## Completion Checklist

Before declaring the benchmark run complete, verify:

- [ ] All configured `<folder>/index.html` files exist, are self-contained single HTML files, and pass `tools/verify.py` with zero runtime/console errors.
- [ ] `benchmark-stats.json` exists with complete per-scene metrics and parallel throughput telemetry.
- [ ] `contact-sheet.png` and `contact-sheet.gif` exist, are visually inspected, and cleanly show all configured worlds framed and labeled.
- [ ] All `<folder>/showcase.mp4` files exist, play cleanly (`h264`, `yuv420p`, `faststart`), highlight key features, and have zero blank/corrupted frames.
- [ ] `highlight-reel.mp4` (if generated) plays cleanly and showcases all configured worlds.

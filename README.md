# Voxel Art Benchmark (Configurable N-World · Default 16 Parallel Agents)

An open-ended visual, spatial, parallel-throughput, and autonomous-execution benchmark for AI coding agents — inspired by the viral *Voxel Pagoda* prompt.

Originally launched with 8 worlds, the benchmark now defaults to **16 worlds built by 16 parallel agents** and scales cleanly to **any `--worlds N` (1–24 in [`worlds.json`](./worlds.json)) and `--parallel K` concurrency** — while keeping the original 8 worlds intact as Tier 1 for apples-to-apples comparisons with earlier runs.

## Live Mission Control & 3D World Previews

<!-- Paste your GitHub video URL (drag & drop releases/mission-control-demo.mp4 into GitHub's editor) on the line below to render an inline video player -->

![24-Agent Mission Control Dashboard](./docs/images/mission-control-dashboard.webp)
*Live Mission Control Web UI (`./start.sh`) running 24 parallel coding agents simultaneously with real-time aggregated throughput, sparkline, KV-cache hit rate, and live streaming logs.*

| Botanical Conservatory (`10`) | Steampunk Clocktower (`18`) | Grand Observatory Library (`21`) |
|---|---|---|
| ![Botanical Conservatory 3D Preview](./docs/images/preview-botanical-conservatory.webp) | ![Steampunk Clocktower 3D Preview](./docs/images/preview-steampunk-clocktower.webp) | ![Grand Observatory Library 3D Preview](./docs/images/preview-grand-observatory-library.webp) |

---

## Why This Benchmark?

- **Maximum creative freedom:** Every world has a short 3-sentence `prompt.md`, with an optional `--prompt-style creative` mode (`prompt_creative` across all 24 worlds) that strips itemized prop lists down to theme + open artistic invitation to test originality and world-building.
- **16 default spatial challenges (24 in catalog):** Tests architecture, coastal terrain, suspended 3D geometry, ships/caves, overgrown ruins, organic trees, neon rain/reflections, dusk viaducts, curved canal bridges, glasshouse interiors, underwater reefs, sandstone strata, hot-spring steam, articulated carnival machinery, subterranean magma caves, and arctic auroras.
- **Configurable parallelism & benchmark modes:** Prepare runs with `--worlds N --parallel K --mode scratch|studio|fixed-engine --prompt-style standard|creative` to benchmark either end-to-end autonomous coding, pure multi-agent local/cloud inference scaling, or open-ended creative world-building.
- **Automated verification & blind comparison:** `tools/verify.py` validates zero console errors, animation, interactive controls, all camera shots, load time, and real-time FPS; `index.html` supports switching across archived `runs/` and split-screen / blind A-B comparison; `tools/judge.py` runs randomized pairwise evaluations.

---

## Quick Start — Prepare & Run Any Size Benchmark

1. Prepare a fresh benchmark run (default: **16 worlds, 16 parallel agents**):
   ```sh
   # Default 16 worlds, 16 parallel agents (scratch mode)
   python3 tools/prepare_run.py my-model-16w --model "My Model"

   # Classic 8-world comparison run
   python3 tools/prepare_run.py my-model-8w --model "My Model" --worlds 8 --parallel 8

   # Pure parallel hardware throughput run (all 16 agents start at t=0 on a fixed reference engine)
   python3 tools/prepare_run.py my-rig-16p --model "DeepSeek v4.1 Flash" --hardware "4x DGX Spark" \
     --worlds 16 --parallel 16 --mode fixed-engine --max-passes 4

   # Creative mode (same themes, open-ended prompts with no prop checklist)
   python3 tools/prepare_run.py my-model-creative --model "My Model" --prompt-style creative

   # Custom concurrency or world subset
   python3 tools/prepare_run.py custom-01 --model "My Model" --worlds 12 --parallel 6 --mode studio
   ```
2. Point your coding agent (Antigravity, Claude Code, Codex, Pi, etc.) at the prepared run directory:
   ```text
   Read START.md and AGENTS.md and complete the full benchmark from start to finish. Do not modify any prompt.md file.
   ```
3. Or launch & monitor **1–24 parallel agents live** in the Mission Control Web UI (real-time aggregated `tok/s`, sparkline, and up to 24 streaming coding panes):
   ```sh
   ./start.sh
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

### Tier 2 — Default 16-World Expansion (`09–16`)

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

### Tier 3 — Extended Cluster Pool (`17–24`, materialized on demand via `--worlds 24`)

`orbital-space-station`, `steampunk-clocktower`, `solarpunk-terraces`, `sakura-train-crossing`, `ancient-library`, `volcanic-citadel`, `moroccan-souk`, `bioluminescent-cavern` (all defined in [`worlds.json`](./worlds.json)).

---

## Repository Layout

```text
.
├── README.md                   # Benchmark overview & quick start
├── AGENTS.md                   # Autonomous agent instructions & deliverables spec
├── worlds.json                 # Canonical 24-world catalog (Tiers 1–3)
├── index.html                  # Interactive multi-run gallery & split-screen / blind A-B comparator
├── benchmark-stats.json        # Generated: model, mode, concurrency, throughput, tokens & timings
├── contact-sheet.png           # Generated: high-res N-world overview grid
├── highlight-reel.mp4          # Generated (optional): combined montage for X
├── tools/
│   ├── catalog.py              # World catalog, run config & dynamic grid helpers
│   ├── prepare_run.py          # Scaffold clean runs (--worlds N --parallel K --mode ...)
│   ├── build.py                # Assemble single-file HTML worlds in studio/fixed-engine modes
│   ├── verify.py               # Browser, controls, FPS, load-time & multi-shot verification
│   ├── capture.py / preview.py # Deterministic 1920×1080 hero & multi-shot capture
│   ├── stats.py                # Per-scene & parallel throughput telemetry compiler
│   ├── sheet.py / film.py      # Dynamic N-world contact sheet & H.264 showcase/reel generator
│   └── judge.py                # Blind randomized pairwise comparison & rubric scoring
└── <world-id>/
    ├── prompt.md               # Fixed 3-sentence benchmark prompt (do not alter)
    ├── index.html              # Generated: standalone single-file voxel world
    └── showcase.mp4            # Generated: 12–16s X-ready feature showcase
```

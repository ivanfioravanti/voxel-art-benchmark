"""Prepare a clean, logged N-world benchmark run with configurable parallelism and mode.

Default: 24 worlds, 4 concurrent agents, scratch mode, creative prompts.

Examples:
  python3 tools/prepare_run.py my-run --model "Model Name"
  python3 tools/prepare_run.py classic-8 --model "Model Name" --worlds 8 --parallel 4
  python3 tools/prepare_run.py rig-24w --model "DeepSeek v4.1 Flash" --hardware "4x DGX Spark" \\
      --worlds 24 --parallel 4 --mode fixed-engine --max-passes 3
  python3 tools/prepare_run.py standard-24 --model "Model Name" --prompt-style standard
  python3 tools/prepare_run.py custom --model "Model Name" --select 1,2,9,14 --parallel 4
"""

import argparse
import json
import re
import shutil
from pathlib import Path

import catalog

ROOT = catalog.ROOT

SHARED_FILES = [
    "AGENTS.md",
    "README.md",
    "index.html",
    "worlds.json",
    ".gitignore",
    "tools/catalog.py",
    "tools/build_log.py",
    "tools/agent_events.py",
    "tools/browserlib.py",
    "tools/verify.py",
    "tools/capture.py",
    "tools/preview.py",
    "tools/stats.py",
    "tools/sheet.py",
    "tools/film.py",
    "tools/film_overlay.js",
    "tools/check_media.py",
    "tools/judge.py",
    "tools/arena.py",
    "tools/arena.html",
    "traces/.gitignore",
]

STUDIO_TOOL_FILES = [
    "tools/build.py",
]

FIXED_ENGINE_FILES = [
    "src/frame.html",
    "src/engine.js",
    "src/controls.js",
    "docs/SCENE_GUIDE.md",
    *STUDIO_TOOL_FILES,
]

FIXED_ANIM_ENGINE_MAP = [
    ("src-anim/frame.html", "src/frame.html"),
    ("src-anim/engine.js", "src/engine.js"),
    ("src-anim/controls.js", "src/controls.js"),
    ("docs/ANIMATION_SCENE_GUIDE.md", "docs/SCENE_GUIDE.md"),
]

FIXED_BITMAP_ENGINE_MAP = [
    ("src-bitmap/frame.html", "src/frame.html"),
    ("src-bitmap/engine.js", "src/engine.js"),
    ("src-bitmap/controls.js", "src/controls.js"),
    ("docs/BITMAP_SCENE_GUIDE.md", "docs/SCENE_GUIDE.md"),
]

FIXED_ISO_ENGINE_MAP = [
    ("src-iso/frame.html", "src/frame.html"),
    ("src-iso/engine.js", "src/engine.js"),
    ("src-iso/controls.js", "src/controls.js"),
    ("docs/ISO_SCENE_GUIDE.md", "docs/SCENE_GUIDE.md"),
]


def build_start_md(
    world_list,
    parallel_agents,
    mode,
    budget,
    prompt_style=catalog.DEFAULT_PROMPT_STYLE,
    model="",
    effort="",
    track=catalog.DEFAULT_TRACK,
    run_kind="art",
):
    n = len(world_list)
    is_mix = track == "mix"
    is_poly = track == "poly" or run_kind == "graphic"
    is_bitmap = (not is_mix and not is_poly) and (run_kind == "bitmap" or track == "bitmap")
    is_iso = (not is_mix and not is_poly) and (run_kind == "iso" or track == "iso")
    is_anim = (not is_mix and not is_poly) and (run_kind == "animation" or track == "animation")
    is_scratch_target = mode == "scratch" or is_mix or is_poly
    bench_heading = (
        f"Fresh {n}-Scenario All-Styles Graphic Mix Benchmark Run"
        if is_mix
        else (
            f"Fresh {n}-Scenario Poly-Graphic Multi-Stack Benchmark Run"
            if is_poly
            else (
                f"Fresh {n}-World Isometric 2D Bitmap (SimCity 2000) Benchmark Run"
                if is_iso
                else (
                    f"Fresh {n}-World HD-2D Bitmap Benchmark Run"
                    if is_bitmap
                    else (f"Fresh {n}-World Voxel Animation Benchmark Run" if is_anim else f"Fresh {n}-World Voxel Benchmark Run")
                )
            )
        )
    )
    ids_line = ", ".join(w["id"] for w in world_list)
    model_line = f"- **Model**: `{model}`\n" if model else ""
    effort_line = f"- **Effort level**: `{effort}`\n" if effort else ""
    badge_note = (
        f"Ensure each world's single-file HTML displays a small, unobtrusive, yet clearly visible badge or label showing the model name (`{model or 'from tools/run.json'}`) and effort level (`{effort or 'from tools/run.json'}`)."
        if (mode != "fixed-engine" or is_scratch_target)
        else "The shared `src/frame.html` template automatically displays the model name and effort level badge from `tools/run.json` when built via `tools/build.py`."
    )
    prompt_style_notes = {
        "standard": "Standard detailed benchmark prompts from `worlds.json`.",
        "creative": (
            "Open-ended theme-only creative prompts (`prompt_creative` in `worlds.json`) — "
            "each agent has full artistic freedom over composition, mood, time of day, and world-building details."
        ),
    }[prompt_style]
    mode_notes = {
        "scratch": (
            "Each world is built from scratch as a fully self-contained `<world-id>/index.html`. "
            "No shared engine is pre-supplied; all parallel agents can begin immediately at t=0."
        ),
        "studio": (
            "A lead agent designs and verifies a shared renderer/engine under `src/`, then "
            f"{parallel_agents} parallel scene-author agents build each world and assemble standalone HTML files."
        ),
        "fixed-engine": (
            "A pinned reference renderer (`src/frame.html`, `src/engine.js`, `src/controls.js`) and "
            "`docs/SCENE_GUIDE.md` are pre-supplied so all "
            f"{parallel_agents} parallel agents can start authoring `src/<world-id>.js` immediately at t=0 "
            "with zero serial warm-up. Do not modify `src/engine.js`, `src/controls.js`, or `src/frame.html`."
        ),
        "hybrid": (
            "Hybrid AI orchestration: Phase 0 runs a dedicated **Coordinator** "
            "model to author `plan/manifest.json` and detailed per-scenario blueprints (`plan/<world-id>.md`); "
            f"Phase 1 fans out {parallel_agents} parallel **Worker** agents to build "
            f"`{'<world-id>/index.html' if is_scratch_target else 'src/<world-id>.js'}` from those briefs; "
            "Phase 2 wakes the Coordinator to visually inspect renders, write `plan/review.json`, and trigger targeted revisions."
        ),
    }[mode]

    budget_lines = []
    if budget.get("max_passes"):
        budget_lines.append(
            f"- Max review passes per world: **{budget['max_passes']}** (hard-enforced by `tools/preview.py`; batch edits cleanly and finish immediately after `tools/verify.py` passes)"
        )
    if budget.get("max_minutes"):
        budget_lines.append(f"- Max wall-clock budget: **{budget['max_minutes']} minutes**")
    if budget.get("max_output_tokens_per_world"):
        budget_lines.append(f"- Max output tokens per world: **{budget['max_output_tokens_per_world']:,}**")
    budget_section = (
        "\n## Budget Constraints\n\n" + "\n".join(budget_lines) + "\n"
        if budget_lines
        else ""
    )

    return f"""# {bench_heading}

Read `AGENTS.md` and complete the full benchmark here. Use only this folder as your project. Do not modify `worlds.json`, `index.html`, or any `<world-id>/prompt.md`.

## Run Configuration (`tools/run.json`)

{model_line}{effort_line}- **Worlds ({n})**: {ids_line}
- **Parallel agents**: `{parallel_agents}` concurrent scene-authoring agents
- **Mode**: `{mode}` — {mode_notes}
- **Prompt style**: `{prompt_style}` — {prompt_style_notes}
{budget_section}
## Mandatory Parallel Agent Execution

**Do NOT build these {n} worlds sequentially in a single agent loop.** Act as the coordinator and spawn **{parallel_agents} parallel worker agents** (one per world, up to `{parallel_agents}` in flight concurrently):

1. {"Start all parallel workers immediately at `t = 0`." if mode in ("scratch", "fixed-engine") else ("Phase 0: Coordinator authors `plan/manifest.json` + `plan/<world-id>.md`; Phase 1: spawn parallel worker agents; Phase 2: Coordinator reviews rendered previews (`plan/review.json`) and dispatches targeted revisions." if mode == "hybrid" else "Build and verify the shared engine under `src/` first, then immediately spawn all parallel scene-author workers together.")}
2. Assign each worker strictly one world ID (`<world-id>`). Each worker may ONLY write `{"<world-id>/index.html" if is_scratch_target else "src/<world-id>.js"}` and `.captures/agents/<world-id>/`.
3. Each worker must read `<world-id>/prompt.md`, build and visually verify its world (`python3 tools/verify.py <world-id>`), and write `.captures/agents/<world-id>/timing.json` (`started_at`, `finished_at`, `iterations`). {badge_note}
4. Wait for all {n} workers to complete, then run `python3 tools/stats.py`, `python3 tools/sheet.py`, `python3 tools/film.py`, and `python3 tools/verify.py --gallery`.

## Recording the Run

The run configuration and model label live in `tools/run.json`. Replace `SCENE` with the exact world folder ID and `FILE.jpg` with your browser screenshot. Keep previews outside the scene folders (for example in `.captures/`).

1. Before starting each world, run `python3 tools/build_log.py start SCENE` and record a brief design plan:
   `python3 tools/build_log.py plan SCENE --goal "visual goal" --approach "concrete design choices"`.
2. After the first render, each meaningful revision, and the final browser check, save a clean 16:9 JPEG and run:
   `python3 tools/build_log.py snapshot SCENE --preview FILE.jpg --browser-errors N`.
   Record failed renders before fixing them using `--error "shareable failure description"`.
3. Inspect the render. Before editing, log `python3 tools/build_log.py critique SCENE --issue "..." --check "..."`.
4. After each revision, record `python3 tools/build_log.py note SCENE --issue "..." --change "..." --check "..." --result "..." --outcome improved`.
5. Record per-agent start/finish timestamps and iteration counts in `.captures/agents/SCENE/timing.json` so `tools/stats.py` can compute parallel throughput and concurrency utilization.
6. Verify every scene with `python3 tools/verify.py`, compile metrics with `python3 tools/stats.py`, generate `contact-sheet.png` (`tools/sheet.py`), record `showcase.mp4` + `highlight-reel.mp4` (`tools/film.py`), and run `python3 tools/build_log.py export`.

Preserve `.captures/` throughout the run. Leave files local.
"""


def parse_select(select_arg):
    if not select_arg:
        return None
    items = []
    for chunk in select_arg:
        for part in str(chunk).split(","):
            part = part.strip()
            if part:
                items.append(part)
    return items or None


def prepare(
    name,
    model,
    *,
    hardware="",
    worlds_count=catalog.DEFAULT_WORLDS,
    select=None,
    seeds=None,
    parallel=None,
    mode="scratch",
    prompt_style=catalog.DEFAULT_PROMPT_STYLE,
    sampling=None,
    max_passes=catalog.DEFAULT_MAX_PASSES,
    max_minutes=None,
    max_tokens_per_world=None,
    dest_root=None,
    export_model="",
    track=catalog.DEFAULT_TRACK,
    custom_prompt="",
    custom_title="",
    custom_kind="art",
    iso_size=None,
    coordinator_model="",
    coordinator_backend="",
    coordinator_thinking="",
):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", name) or name in {"off", "local"}:
        raise ValueError("Choose a distinct run name using letters, digits, - or _")
    if mode not in catalog.VALID_MODES:
        raise ValueError(f"Mode must be one of {catalog.VALID_MODES}, got {mode!r}")
    prompt_style = (prompt_style or catalog.DEFAULT_PROMPT_STYLE).strip().lower()
    if prompt_style == "open":
        prompt_style = "creative"
    elif prompt_style == "directed":
        prompt_style = "standard"
    if prompt_style not in catalog.VALID_PROMPT_STYLES:
        raise ValueError(f"Prompt style must be one of {catalog.VALID_PROMPT_STYLES}, got {prompt_style!r}")
    track = (track or catalog.DEFAULT_TRACK).strip().lower()
    if track not in catalog.VALID_TRACKS:
        raise ValueError(f"Track must be one of {catalog.VALID_TRACKS}, got {track!r}")
    custom_kind = (custom_kind or "art").strip().lower()
    if custom_kind not in catalog.VALID_KINDS:
        raise ValueError(f"Custom kind must be one of {catalog.VALID_KINDS}, got {custom_kind!r}")

    cat = catalog.load_catalog(ROOT)
    combined_catalog = catalog.all_catalog_worlds(cat)
    clean_custom_prompt = str(custom_prompt or "").strip()
    clean_custom_title = str(custom_title or "").strip()

    effective_select = select
    if clean_custom_prompt and not effective_select:
        repeat_n = max(1, int(worlds_count or 1))
        base_custom = catalog.make_custom_world(
            clean_custom_prompt,
            title=clean_custom_title,
            kind=custom_kind,
        )
        effective_select = [dict(base_custom) for _ in range(repeat_n)]
        track = "custom"
    elif track == "animation" and not effective_select:
        anims = cat.get("animations") or []
        if not anims:
            raise ValueError("No animation scenarios defined in worlds.json")
        repeat_n = max(1, int(worlds_count or 1))
        effective_select = [anims[i % len(anims)]["id"] for i in range(repeat_n)]
    elif track == "iso" and not effective_select:
        isos = cat.get("iso_worlds") or []
        if isos:
            repeat_n = max(1, int(worlds_count or 1))
            effective_select = [isos[i % len(isos)]["id"] for i in range(repeat_n)]
    elif track == "poly" and not effective_select:
        gfx = cat.get("graphic_worlds") or []
        if not gfx:
            raise ValueError("No poly-graphic scenarios defined in worlds.json")
        repeat_n = max(1, int(worlds_count or 1))
        effective_select = [gfx[i % len(gfx)]["id"] for i in range(repeat_n)]
    elif track == "mix" and not effective_select:
        mix_pool = cat.get("mix_worlds_resolved") or catalog.resolve_mix_worlds(cat)
        if not mix_pool:
            raise ValueError("No mix_worlds scenarios defined in worlds.json")
        repeat_n = max(1, int(worlds_count or 1))
        effective_select = [
            {
                "id": mix_pool[i % len(mix_pool)]["id"],
                "base_id": mix_pool[i % len(mix_pool)]["id"],
                "title": mix_pool[i % len(mix_pool)]["title"],
                "kind": mix_pool[i % len(mix_pool)].get("kind", "art"),
                "style_id": mix_pool[i % len(mix_pool)].get("style_id"),
                "style_name": mix_pool[i % len(mix_pool)].get("style_name"),
                "render_stack": mix_pool[i % len(mix_pool)].get("render_stack"),
            }
            for i in range(repeat_n)
        ]

    if effective_select:
        selected = catalog.select_worlds(
            combined_catalog,
            count=worlds_count,
            select=effective_select,
            allow_duplicates=True,
            seeds=seeds,
        )
    else:
        selected = catalog.select_worlds(
            cat["worlds"],
            count=worlds_count,
            select=None,
            allow_duplicates=True,
            seeds=seeds,
        )

    n = len(selected)
    distinct_kinds = {str(w.get("kind") or "art").strip().lower() for w in selected}
    is_mix_run = track == "mix" or (len(distinct_kinds) > 1)
    is_poly_run = (
        not is_mix_run
        and (
            track == "poly"
            or (track == "custom" and custom_kind == "graphic")
            or (n > 0 and all(catalog.is_graphic_world(w) for w in selected))
        )
    )
    is_scratch_only = is_mix_run or is_poly_run or ("graphic" in distinct_kinds)
    if is_scratch_only and mode in ("fixed-engine", "studio"):
        mode = "scratch"
    is_anim_run = (
        not is_mix_run
        and not is_poly_run
        and (
            track == "animation"
            or (track == "custom" and custom_kind == "animation")
            or (n > 0 and all(catalog.is_animation_world(w) for w in selected))
        )
    )
    is_iso_run = (
        not is_mix_run
        and not is_poly_run
        and not is_anim_run
        and (
            track == "iso"
            or (track == "custom" and custom_kind == "iso")
            or (n > 0 and all(catalog.is_iso_world(w) for w in selected))
        )
    )
    is_bitmap_run = (
        not is_mix_run
        and not is_poly_run
        and not is_anim_run
        and not is_iso_run
        and (
            track == "bitmap"
            or (track == "custom" and custom_kind == "bitmap")
            or (n > 0 and all(catalog.is_bitmap_world(w) for w in selected))
        )
    )
    if is_iso_run:
        for w in selected:
            w["kind"] = "iso"
    elif is_bitmap_run:
        for w in selected:
            w["kind"] = "bitmap"
    elif is_poly_run:
        for w in selected:
            w["kind"] = "graphic"
    run_kind = (
        "graphic" if (is_poly_run or is_mix_run)
        else ("animation" if is_anim_run else ("iso" if is_iso_run else ("bitmap" if is_bitmap_run else "art")))
    )
    if not clean_custom_prompt and any(w.get("custom") for w in selected):
        track = "custom"
    elif track == "art" and is_mix_run:
        track = "mix"
    elif track == "art" and is_poly_run:
        track = "poly"
    elif track == "art" and is_anim_run:
        track = "animation"
    elif track == "art" and is_iso_run:
        track = "iso"
    elif track == "art" and is_bitmap_run:
        track = "bitmap"

    parallel_agents = min(n, catalog.DEFAULT_PARALLEL) if parallel is None else int(parallel)
    if parallel_agents < 1:
        raise ValueError("Parallel agent count must be at least 1")

    budget = {}
    if max_passes is not None and int(max_passes) > 0:
        budget["max_passes"] = int(max_passes)
    if max_minutes is not None:
        budget["max_minutes"] = int(max_minutes)
    if max_tokens_per_world is not None:
        budget["max_output_tokens_per_world"] = int(max_tokens_per_world)

    base = Path(dest_root) if dest_root else ROOT / "runs"
    dest = base / name
    dest.mkdir(parents=True, exist_ok=False)

    copy_list = list(SHARED_FILES)
    if mode in ("fixed-engine", "hybrid"):
        if is_scratch_only:
            # Poly-Graphic & All-Styles Mix scenarios build standalone single-file HTML per world
            if mode == "hybrid":
                (dest / "plan").mkdir(parents=True, exist_ok=True)
        else:
            if is_anim_run and (ROOT / "src-anim" / "frame.html").is_file():
                copy_list.extend(STUDIO_TOOL_FILES)
            elif is_iso_run and (ROOT / "src-iso" / "frame.html").is_file():
                copy_list.extend(STUDIO_TOOL_FILES)
            elif is_bitmap_run and (ROOT / "src-bitmap" / "frame.html").is_file():
                copy_list.extend(STUDIO_TOOL_FILES)
            else:
                copy_list.extend(FIXED_ENGINE_FILES)
            if mode == "hybrid":
                (dest / "plan").mkdir(parents=True, exist_ok=True)
    elif mode == "studio":
        copy_list.extend(STUDIO_TOOL_FILES)
        (dest / "src").mkdir(parents=True, exist_ok=True)
        (dest / "docs").mkdir(parents=True, exist_ok=True)

    for rel in copy_list:
        src = ROOT / rel
        if not src.exists():
            continue
        dst = dest / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)

    if mode in ("fixed-engine", "hybrid") and not is_scratch_only and is_anim_run and (ROOT / "src-anim" / "frame.html").is_file():
        for src_rel, dst_rel in FIXED_ANIM_ENGINE_MAP:
            src = ROOT / src_rel
            if not src.exists():
                continue
            dst = dest / dst_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
    elif mode in ("fixed-engine", "hybrid") and not is_scratch_only and is_iso_run and (ROOT / "src-iso" / "frame.html").is_file():
        for src_rel, dst_rel in FIXED_ISO_ENGINE_MAP:
            src = ROOT / src_rel
            if not src.exists():
                continue
            dst = dest / dst_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
    elif mode in ("fixed-engine", "hybrid") and not is_scratch_only and is_bitmap_run and (ROOT / "src-bitmap" / "frame.html").is_file():
        for src_rel, dst_rel in FIXED_BITMAP_ENGINE_MAP:
            src = ROOT / src_rel
            if not src.exists():
                continue
            dst = dest / dst_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)

    for w in selected:
        world_dir = dest / w["id"]
        world_dir.mkdir(parents=True, exist_ok=True)
        (world_dir / "prompt.md").write_text(
            catalog.prompt_markdown(w, prompt_style=prompt_style),
            encoding="utf-8",
        )

    resolved_defaults = catalog.resolve_model_defaults(model)
    sampling_cfg = {
        "preset": resolved_defaults["id"],
        "temperature": resolved_defaults["temperature"],
        "top_p": resolved_defaults["top_p"],
        "top_k": resolved_defaults["top_k"],
        "thinking": resolved_defaults["thinking"],
        "effort": resolved_defaults["effort"],
        "source": "auto-default",
        "note": resolved_defaults["note"],
    }
    if isinstance(sampling, dict) and sampling:
        for key in ("preset", "temperature", "top_p", "top_k", "thinking", "effort", "provider", "note", "source"):
            if key in sampling and sampling[key] is not None:
                sampling_cfg[key] = sampling[key]
        if sampling.get("thinking") and not sampling.get("effort"):
            sampling_cfg["effort"] = sampling["thinking"]
        if "source" not in sampling:
            sampling_cfg["source"] = "explicit"
    sampling_cfg = {k: v for k, v in sampling_cfg.items() if v not in (None, "")}

    export_model_clean = str(export_model or "").strip()
    run_cfg = {
        "run": name,
        "model": model,
        "hardware": hardware,
        "benchmark": catalog.benchmark_title(n, track=track, kind=run_kind),
        "mode": mode,
        "prompt_style": prompt_style,
        "sampling": sampling_cfg,
        "world_count": n,
        "parallel_agents": parallel_agents,
        "worlds": [w["id"] for w in selected],
        "record_source": True,
    }
    if track != catalog.DEFAULT_TRACK:
        run_cfg["track"] = track
    if run_kind != "art":
        run_cfg["kind"] = run_kind
    if clean_custom_prompt:
        run_cfg["custom_prompt"] = clean_custom_prompt
    if clean_custom_title:
        run_cfg["custom_title"] = clean_custom_title
    if export_model_clean:
        run_cfg["export_model"] = export_model_clean
    if is_iso_run and iso_size:
        try:
            run_cfg["iso_size"] = max(32, min(160, int(iso_size)))
        except Exception:
            pass
    if mode == "hybrid":
        if str(coordinator_model or "").strip():
            run_cfg["coordinator_model"] = str(coordinator_model).strip()
        if str(coordinator_backend or "").strip():
            run_cfg["coordinator_backend"] = str(coordinator_backend).strip()
        if str(coordinator_thinking or "").strip():
            run_cfg["coordinator_thinking"] = str(coordinator_thinking).strip()
    has_custom_specs = is_mix_run or is_poly_run or any(
        (w.get("base_id") and w["base_id"] != w["id"])
        or w.get("seed") is not None
        or w.get("custom")
        or w.get("kind") in ("animation", "graphic")
        or w.get("style_id")
        or w.get("backend")
        or w.get("model")
        for w in selected
    )
    if has_custom_specs:
        run_cfg["world_specs"] = [
            {
                k: v
                for k, v in {
                    "id": w["id"],
                    "base_id": w.get("base_id") or w["id"],
                    "title": w["title"],
                    "variant": w.get("variant"),
                    "seed": w.get("seed"),
                    "kind": w.get("kind") if w.get("kind") in ("art", "animation", "bitmap", "iso", "graphic") and (is_mix_run or w.get("kind") != "art") else None,
                    "style_id": w.get("style_id"),
                    "style_name": w.get("style_name"),
                    "render_stack": w.get("render_stack"),
                    "custom": True if w.get("custom") else None,
                    "prompt": w.get("prompt") if w.get("custom") else None,
                    "backend": w.get("backend"),
                    "model": w.get("model"),
                    "provider": w.get("provider"),
                    "thinking": w.get("thinking"),
                }.items()
                if v is not None
            }
            for w in selected
        ]
    if budget:
        run_cfg["budget"] = budget

    (dest / "tools" / "run.json").write_text(json.dumps(run_cfg, indent=2) + "\n", encoding="utf-8")
    display_model = catalog.resolve_export_model(run_cfg, fallback=model)
    (dest / "START.md").write_text(
        build_start_md(
            selected,
            parallel_agents,
            mode,
            budget,
            prompt_style=prompt_style,
            model=display_model,
            effort=catalog.resolve_run_effort(run_cfg, fallback_model=model),
            track=track,
            run_kind=run_kind,
        ),
        encoding="utf-8",
    )
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="Unique run identifier (letters, digits, - or _)")
    parser.add_argument("--model", required=True, help="Human-readable model name")
    parser.add_argument("--export-model", default="", help="Optional display alias used in exported images, videos & scene badges (for stealth models)")
    parser.add_argument("--hardware", default="", help="Optional hardware label (e.g. '4x DGX Spark')")
    parser.add_argument(
        "--worlds",
        type=int,
        default=catalog.DEFAULT_WORLDS,
        help=f"Number of worlds to include from worlds.json (default: {catalog.DEFAULT_WORLDS})",
    )
    parser.add_argument(
        "--select",
        action="append",
        help="Explicit world IDs or 1-based catalog numbers (comma-separated or repeated); overrides --worlds",
    )
    parser.add_argument(
        "--parallel",
        type=int,
        default=None,
        help=f"Number of concurrent scene-authoring agents (default: up to {catalog.DEFAULT_PARALLEL}, capped by world count)",
    )
    parser.add_argument(
        "--mode",
        choices=catalog.VALID_MODES,
        default="scratch",
        help="Benchmark mode: scratch (default), studio, fixed-engine, or hybrid (coordinator + workers)",
    )
    parser.add_argument("--coordinator-model", default="", help="Coordinator model name for --mode hybrid")
    parser.add_argument(
        "--prompt-style",
        choices=catalog.VALID_PROMPT_STYLES,
        default=catalog.DEFAULT_PROMPT_STYLE,
        help="Prompt style: creative (default open-ended theme prompts) or standard (canonical detailed prompts)",
    )
    parser.add_argument("--temperature", type=float, default=None, help="Optional sampling temperature override (defaults to model recommendation)")
    parser.add_argument("--top-p", type=float, default=None, help="Optional sampling top_p override")
    parser.add_argument("--top-k", type=int, default=None, help="Optional sampling top_k override")
    parser.add_argument("--thinking", default=None, help="Optional thinking level (e.g. for Pi)")
    parser.add_argument("--effort", default=None, help="Optional reasoning/effort level label (defaults to --thinking or model default)")
    parser.add_argument(
        "--max-passes",
        type=int,
        default=catalog.DEFAULT_MAX_PASSES,
        help=f"Review-pass cap per world (default: {catalog.DEFAULT_MAX_PASSES}; pass 0 for unlimited)",
    )
    parser.add_argument("--max-minutes", type=int, default=None, help="Optional wall-clock budget in minutes")
    parser.add_argument(
        "--max-tokens-per-world",
        type=int,
        default=None,
        help="Optional output-token budget per world",
    )
    parser.add_argument(
        "--track",
        choices=catalog.VALID_TRACKS,
        default=catalog.DEFAULT_TRACK,
        help="Benchmark track: art (24 voxel worlds), bitmap (HD-2D), iso (SimCity 2000), animation, poly (24 multi-stack graphic scenarios), mix (all-styles mix), or custom",
    )
    parser.add_argument("--custom-prompt", default="", help="Custom prompt text to test across 1..N seeded copies (implies --track custom)")
    parser.add_argument("--custom-title", default="", help="Optional display title for a --custom-prompt run")
    parser.add_argument(
        "--custom-kind",
        choices=catalog.VALID_KINDS,
        default="art",
        help="Scene kind for --custom-prompt: art, animation, bitmap, iso, or graphic (self-contained multi-stack HTML)",
    )
    parser.add_argument("--dest", default=None, help="Optional parent directory instead of runs/")
    args = parser.parse_args()
    sampling_overrides = {}
    if args.temperature is not None:
        sampling_overrides["temperature"] = args.temperature
    if args.top_p is not None:
        sampling_overrides["top_p"] = args.top_p
    if args.top_k is not None:
        sampling_overrides["top_k"] = args.top_k
    if args.thinking is not None:
        sampling_overrides["thinking"] = args.thinking
    if args.effort is not None:
        sampling_overrides["effort"] = args.effort

    dest = prepare(
        args.run,
        args.model,
        hardware=args.hardware,
        worlds_count=args.worlds,
        select=parse_select(args.select),
        parallel=args.parallel,
        mode=args.mode,
        prompt_style=args.prompt_style,
        sampling=sampling_overrides or None,
        max_passes=args.max_passes,
        max_minutes=args.max_minutes,
        max_tokens_per_world=args.max_tokens_per_world,
        dest_root=args.dest,
        export_model=args.export_model,
        track=args.track,
        custom_prompt=args.custom_prompt,
        custom_title=args.custom_title,
        custom_kind=args.custom_kind,
        coordinator_model=args.coordinator_model,
    )
    print(dest)


if __name__ == "__main__":
    main()

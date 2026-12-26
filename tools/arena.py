"""Live 1-to-24 Parallel Agent Mission Control server for the PolyArt Benchmark (formerly Voxel Art Benchmark).

Starts up to 24 parallel coding agents (one per world), streams every agent's live coding
output into its own browser pane over Server-Sent Events (SSE), displays live aggregated
tok/s + peak tok/s + KV cache stats, and automatically saves timing & telemetry artifacts.

Usage:
  .venv/bin/python tools/arena.py                   # open http://127.0.0.1:8765
  .venv/bin/python tools/arena.py --port 8765 --open
  .venv/bin/python tools/arena.py --demo 24         # auto-start 24-agent demo stream
"""

import argparse
import collections
import contextlib
import html as html_lib
import json
import os
import py_compile
import queue
import random
import re
import shlex
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import catalog
import compare_video
import judge
import prepare_run

ROOT = catalog.ROOT
MAX_AGENTS = 24
DEFAULT_AGENTS = 24
DEFAULT_PARALLEL = 4
DEFAULT_MAX_PASSES = catalog.DEFAULT_MAX_PASSES
MAX_SESSIONS = 12
STUDIO_ENGINE_ID = "__studio_engine__"
HYBRID_COORDINATOR_ID = "__hybrid_coordinator__"
STUDIO_ENGINE_FILES = ("src/engine.js", "src/controls.js", "src/frame.html", "docs/SCENE_GUIDE.md")


def _is_lead_role(role):
    return role in ("engine", "coordinator")
ARENA_HTML = Path(__file__).resolve().parent / "arena.html"
XR_JS = Path(__file__).resolve().parent / "xr.js"
WALK_JS = Path(__file__).resolve().parent / "walk.js"
SERVER_BOOT_ID = f"{int(time.time() * 1000)}-{os.getpid()}"
ROLLING_WINDOW_S = 15.0
PEAK_WARMUP_S = 5.0
PEAK_SAMPLE_INTERVAL_S = 1.0
PEAK_MEDIAN_WINDOW = 7
MAX_LOG_LINES = 240
DEFAULT_MAX_RETRIES = 3
RETRY_BACKOFF_BASE_S = 8.0
RETRY_BACKOFF_MAX_S = 30.0
RETRY_FRESH_SESSION_BYTES = 4 * 1024 * 1024

_NON_RETRYABLE_ERROR_PATTERNS = (
    "400 ",
    "status 400",
    "bad request",
    "401 ",
    "status 401",
    "unauthorized",
    "invalid api key",
    "authentication",
    "403 ",
    "status 403",
    "forbidden",
    "model not allowed",
    "404 ",
    "status 404",
    "model not found",
    "vision is disabled",
    "missing deliverable",
)

_TIMEOUT_ERROR_PATTERNS = (
    "request timed out",
    "operation was aborted",
    "aborterror",
    "timed out",
    "timeout",
    "etimedout",
    "und_err_connect_timeout",
    "und_err_headers_timeout",
    "und_err_body_timeout",
    "stream stall",
    "gateway timeout",
    "504",
    "524",
)

_TRANSIENT_ERROR_PATTERNS = _TIMEOUT_ERROR_PATTERNS + (
    "connection error",
    "econnreset",
    "econnrefused",
    "enotfound",
    "eai_again",
    "epipe",
    "socket hang up",
    "fetch failed",
    "network error",
    "other side closed",
    "unexpected eof",
    "stream ended",
    "without finish_reason",
    "rate limit",
    "too many requests",
    "429",
    "overloaded",
    "service unavailable",
    "bad gateway",
    "500",
    "502",
    "503",
    "520",
    "522",
    "temporarily unavailable",
)

_THINKING_STEP_DOWN = {
    "max": "high",
    "xhigh": "high",
    "high": "medium",
    "medium": "low",
    "low": "minimal",
}


def is_timeout_agent_error(error_text):
    """Return True when an agent error string indicates a request/connect/stream timeout or abort."""
    low = str(error_text or "").strip().lower()
    if not low:
        return False
    return any(pat in low for pat in _TIMEOUT_ERROR_PATTERNS)


def is_transient_agent_error(error_text):
    """Return True for transient timeout, network, or provider overload errors worth retrying."""
    low = str(error_text or "").strip().lower()
    if not low:
        return False
    if any(pat in low for pat in _NON_RETRYABLE_ERROR_PATTERNS):
        return False
    return any(pat in low for pat in _TRANSIENT_ERROR_PATTERNS)

DEMO_SNIPPETS = [
    "// Seeding procedural terrain & palette harmony",
    "V.seed(4096); const stone = V.palette('#7b818c', '#636a76', '#9197a2', '#525864');",
    "function buildTerrain(V) { for (let x = -48; x <= 48; x += 2) { const h = Math.round(heightAt(x, z)); V.box(x, h/2, z, 2, h, 2, stone); } }",
    "[tool] write_file src/{world}.js (18,420 bytes)",
    "// Sculpting layered silhouettes, arches, and trim accents",
    "for (let i = 0; i < 64; i++) { const a = (i / 64) * Math.PI * 2; V.box(Math.cos(a)*r, y, Math.sin(a)*r, 1.4, 3.2, 1.4, accent, { glow: 1.4 }); }",
    "// Adding atmospheric particle pool (smoke, sparks, lanterns, ripples)",
    "this.particles = Array.from({length: 140}, (_, i) => V.dyn(0, 0, 0, 0.45, 0.45, 0.45, '#ffd79a', { glow: 1.8 }));",
    "[tool] run_command .venv/bin/python tools/preview.py {world} --t 2.0",
    "[preview] OK · 41,280 voxels · 4 views · load 612ms · render 148ms",
    "// Critique pass 2: deepening horizon contrast & tightening shadow bounds",
    "settings.shadow = { enabled: true, center: [0, 12, 0], span: 72, resolution: 2048, normalBias: 0.14 };",
    "settings.bloom = { strength: 0.58, threshold: 0.95, knee: 0.42, radius: 1.25 };",
    "[tool] edit_file src/{world}.js (+94 / -22 lines)",
    "[tool] run_command .venv/bin/python tools/verify.py {world}",
    "[verify] PASS · 46,840 voxels · 60.0 fps (p95 16.7ms) · 0 errors · 20 checks",
    "[tool] write_file .captures/agents/{world}/timing.json",
]

DEMO_STUDIO_SNIPPETS = [
    "// Phase 0 (Studio): Designing shared instanced WebGL 2 voxel renderer",
    "const VS = '#version 300 es\\nlayout(location=0) in vec3 aPos; ...';",
    "[tool] write_file src/engine.js (28,640 bytes)",
    "// Adding orbit/pan/zoom camera rig, HUD toggle (H / ?capture), and shot switcher",
    "[tool] write_file src/controls.js (6,120 bytes)",
    "// Writing standalone HTML template with %%TITLE%%, %%INDEX%%, %%MODEL_BADGE%%, %%ENGINE%%, %%ART%%, %%CONTROLS%%",
    "[tool] write_file src/frame.html (4,280 bytes)",
    "// Documenting shared scene API & anti-flickering guidelines for parallel workers",
    "[tool] write_file docs/SCENE_GUIDE.md (7,840 bytes)",
    "[done] Shared Studio engine verified · spawning parallel scene-author workers",
]

DEMO_HYBRID_PLAN_SNIPPETS = [
    "// Phase 0 (Hybrid Coordinator): Reading engine guide & all world prompts to coordinate workers",
    "// Designing cohesive art direction, coordinate budgets, landmark hierarchies & color palettes",
    "[tool] write_file plan/manifest.json (shared art direction & worker assignments)",
    "[tool] write_file plan/{world}.md (detailed spatial blueprint & palette brief for workers)",
    "[done] Coordinator plan ready · dispatching parallel worker models",
]

DEMO_HYBRID_REVIEW_SNIPPETS = [
    "// Phase 2 (Hybrid Coordinator): Inspecting rendered hero.jpg previews & verify.json across workers",
    "// Scoring silhouette, lighting harmony, prompt fidelity, and visual craft",
    "[tool] write_file plan/review.json (all scenes reviewed & scored)",
    "[done] Coordinator QA review complete",
]


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_duration_label(seconds):
    sec = int(round(max(0.0, float(seconds or 0.0))))
    m, s = divmod(sec, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}h {m:02d}m"
    return f"{m}m {s:02d}s" if m else f"{s}s"


def _parse_iso_epoch(text):
    if not text:
        return None
    try:
        s = str(text).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _safe_read_json(path):
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _scan_run_artifacts(run_dir):
    run_dir = Path(run_dir)
    sheet_file = ""
    if (run_dir / "contact-sheet.png").is_file():
        sheet_file = "contact-sheet.png"
    elif (run_dir / "contact-sheet.webp").is_file():
        sheet_file = "contact-sheet.webp"
    showcases = sum(1 for p in run_dir.glob("*/showcase.mp4") if p.is_file())
    return {
        "stats": (run_dir / "benchmark-stats.json").is_file(),
        "contact_sheet": bool(sheet_file),
        "contact_sheet_file": sheet_file,
        "contact_sheet_gif": (run_dir / "contact-sheet.gif").is_file(),
        "highlight_reel": (run_dir / "highlight-reel.mp4").is_file(),
        "showcases": showcases,
    }


def resolve_local_run_dir(root, raw_path):
    """Resolve a local run directory strictly confined inside <root>/runs/ or <root>/examples/."""
    root = Path(root).resolve()
    raw = str(raw_path or "").strip().strip("/")
    if not raw or ".." in Path(raw).parts:
        raise ValueError(f"Invalid run path: {raw_path!r}")
    allowed_parents = [(root / "runs").resolve(), (root / "examples").resolve()]
    candidates = []
    if raw.startswith(("runs/", "examples/")):
        candidates.append((root / raw).resolve())
    else:
        candidates.append((root / "runs" / raw).resolve())
        candidates.append((root / "examples" / raw).resolve())
    for cand in candidates:
        if not cand.is_dir():
            continue
        for parent in allowed_parents:
            try:
                rel = cand.relative_to(parent)
            except ValueError:
                continue
            if rel.parts and len(rel.parts) == 1:
                return cand
    raise FileNotFoundError(f"Local run not found: {raw_path!r}")


def delete_local_run_dir(root, raw_path):
    """Permanently delete a run directory strictly confined to direct children of <root>/runs/."""
    root_res = Path(root).resolve()
    runs_dir = (root_res / "runs").resolve()
    raw = str(raw_path or "").strip().strip("/")
    if not raw or ".." in Path(raw).parts:
        raise ValueError(f"Invalid run path: {raw_path!r}")
    if raw.startswith("examples/"):
        raise ValueError("Cannot delete curated example runs under examples/")
    if raw.startswith("runs/"):
        cand = root_res / raw
    else:
        cand = runs_dir / raw
    if cand.is_symlink():
        raise ValueError(f"Refusing to delete symlinked run path: {raw_path!r}")
    target = cand.resolve()
    try:
        rel = target.relative_to(runs_dir)
    except ValueError:
        raise ValueError(f"Run path must be inside runs/: {raw_path!r}")
    if len(rel.parts) != 1 or not target.is_dir():
        raise FileNotFoundError(f"Local run not found in runs/: {raw_path!r}")
    shutil.rmtree(target)

    # Keep runs/index.json in sync for Gallery if present
    rel_str = f"runs/{target.name}"
    idx_path = runs_dir / "index.json"
    if idx_path.is_file():
        try:
            idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(idx_data, dict) and isinstance(idx_data.get("runs"), list):
                before = len(idx_data["runs"])
                idx_data["runs"] = [
                    r for r in idx_data["runs"]
                    if isinstance(r, dict)
                    and r.get("id") != target.name
                    and r.get("path") != rel_str
                ]
                if len(idx_data["runs"]) != before:
                    idx_data["generated_at"] = utc_now()
                    idx_path.write_text(json.dumps(idx_data, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
    return rel_str


def _summarize_local_run(root, run_dir, source, cat_data=None):
    root = Path(root).resolve()
    run_dir = Path(run_dir).resolve()
    run_cfg = _safe_read_json(run_dir / "tools" / "run.json") or {}
    stats_obj = _safe_read_json(run_dir / "benchmark-stats.json") or {}
    tel_obj = _safe_read_json(run_dir / ".captures" / "run" / "agent-telemetry.json") or {}

    worlds = run_cfg.get("worlds") or run_cfg.get("scenarios") or [s.get("id") for s in (stats_obj.get("scenes") or []) if s.get("id")]
    if not worlds:
        worlds = sorted(
            p.parent.name
            for p in run_dir.glob("*/index.html")
            if p.parent.name not in ("tools", "src", "docs", ".captures")
        )
    if not run_cfg and not stats_obj and not tel_obj and not worlds:
        return None

    built_count = 0
    for wid in worlds:
        if (run_dir / wid / "index.html").is_file() or (run_dir / "src" / f"{wid}.js").is_file():
            built_count += 1
    if not worlds:
        built_count = sum(1 for p in run_dir.glob("*/index.html") if p.is_file())

    verified_dir = run_dir / ".captures" / "run" / "verified"
    verified_count = 0
    error_count = 0
    if verified_dir.is_dir():
        for vp in verified_dir.glob("*.json"):
            v = _safe_read_json(vp) or {}
            verified_count += 1
            if (v.get("browser_errors") or 0) > 0 or (v.get("console_errors") or 0) > 0 or (v.get("page_errors") or 0) > 0:
                error_count += 1
    elif stats_obj.get("scenes"):
        verified_count = sum(1 for s in stats_obj["scenes"] if s.get("verified"))
        error_count = sum(
            1
            for s in stats_obj["scenes"]
            if (s.get("browser_errors") or 0) > 0 or (s.get("console_errors") or 0) > 0 or (s.get("page_errors") or 0) > 0
        )

    totals = stats_obj.get("totals") or {}
    tel_agents = tel_obj.get("agents") or []
    tel_pf = tel_obj.get("prefill") if isinstance(tel_obj.get("prefill"), dict) else {}

    rendered_voxels = int(totals.get("rendered_voxels") or 0)
    output_tokens = int(totals.get("output_tokens") or sum(int(a.get("output") or 0) for a in tel_agents))
    input_tokens = int(totals.get("input_tokens") or sum(int(a.get("input") or 0) for a in tel_agents))
    cache_tokens = int(totals.get("cache_read_tokens") or sum(int(a.get("cache") or 0) for a in tel_agents))
    parallel_tok_s = float(totals.get("parallel_tok_s") or 0.0)
    peak_parallel_tok_s = float(totals.get("peak_parallel_tok_s") or 0.0)
    prefill_tok_s = float(
        totals.get("mean_prefill_tok_s")
        or totals.get("prefill_tok_s_per_agent")
        or tel_pf.get("mean_prefill_tok_s")
        or tel_pf.get("prefill_tok_s_per_agent")
        or 0.0
    )
    mean_ttft_s = float(totals.get("mean_ttft_seconds") or 0.0)
    duration_s = float(totals.get("duration_seconds") or 0.0)
    if duration_s <= 0.0 and tel_agents:
        starts = [t for t in (_parse_iso_epoch(a.get("started")) for a in tel_agents) if t is not None]
        ends = [t for t in (_parse_iso_epoch(a.get("finished")) for a in tel_agents) if t is not None]
        if starts and ends and max(ends) > min(starts):
            duration_s = max(ends) - min(starts)
            if output_tokens > 0 and parallel_tok_s <= 0.0:
                parallel_tok_s = round(output_tokens / duration_s, 1)
    duration_label = totals.get("duration_label") or (_format_duration_label(duration_s) if duration_s > 0 else "—")

    artifacts = _scan_run_artifacts(run_dir)
    try:
        mtime = max(
            [run_dir.stat().st_mtime]
            + [
                p.stat().st_mtime
                for p in (
                    run_dir / "benchmark-stats.json",
                    run_dir / "contact-sheet.png",
                    run_dir / "contact-sheet.webp",
                    run_dir / "highlight-reel.mp4",
                    run_dir / ".captures" / "run" / "agent-telemetry.json",
                    run_dir / "tools" / "run.json",
                )
                if p.is_file()
            ]
        )
    except OSError:
        mtime = 0.0
    updated_at = (
        stats_obj.get("generated_at")
        or tel_obj.get("generated_at")
        or datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    world_count = int(run_cfg.get("world_count") or stats_obj.get("world_count") or len(worlds))
    parallel_agents = int(run_cfg.get("parallel_agents") or stats_obj.get("parallel_agents") or 0)
    model = catalog.resolve_effective_run_model(run_cfg, stats_obj, fallback="Unknown Model")
    export_model = str(run_cfg.get("export_model") or stats_obj.get("export_model") or "").strip()
    hardware = str(run_cfg.get("hardware") or stats_obj.get("hardware") or "")
    mode = str(run_cfg.get("mode") or stats_obj.get("mode") or "scratch")
    prompt_style = str(run_cfg.get("prompt_style") or stats_obj.get("prompt_style") or catalog.DEFAULT_PROMPT_STYLE)
    sampling = run_cfg.get("sampling") or stats_obj.get("sampling") or {}
    effort = str(sampling.get("effort") or sampling.get("thinking") or "")
    run_track = str(
        run_cfg.get("track")
        or stats_obj.get("track")
        or (
            "poly"
            if catalog.is_graphic_world(run_cfg=run_cfg) or catalog.is_graphic_world(run_cfg=stats_obj)
            else (
                "iso"
                if catalog.is_iso_world(run_cfg=run_cfg) or catalog.is_iso_world(run_cfg=stats_obj)
                else (
                    "bitmap"
                    if catalog.is_bitmap_world(run_cfg=run_cfg) or catalog.is_bitmap_world(run_cfg=stats_obj)
                    else (
                        "animation"
                        if catalog.is_animation_world(run_cfg=run_cfg) or catalog.is_animation_world(run_cfg=stats_obj)
                        else "art"
                    )
                )
            )
        )
    )
    run_kind = str(
        run_cfg.get("kind")
        or stats_obj.get("kind")
        or (
            "graphic"
            if run_track in ("poly", "mix")
            else ("iso" if run_track == "iso" else ("bitmap" if run_track == "bitmap" else ("animation" if run_track == "animation" else "art")))
        )
    )
    if cat_data is None:
        cat_data = catalog.load_catalog(root)
    _, run_tags = judge._extract_run_tags(stats_obj, run_cfg, worlds, cat_data, run_dir=run_dir)
    iso_map_size, _ = judge._detect_iso_map_sizes(run_dir, run_cfg, worlds) if run_track == "iso" else ("", {})

    return {
        "run_id": str(run_cfg.get("run") or stats_obj.get("run") or run_dir.name),
        "dir_name": run_dir.name,
        "path": str(run_dir.relative_to(root)),
        "source": source,
        "model": model,
        "export_model": export_model,
        "display_model": export_model or model,
        "hardware": hardware,
        "mode": mode,
        "prompt_style": prompt_style,
        "track": run_track,
        "kind": run_kind,
        "tags": run_tags,
        **({"iso_map_size": iso_map_size} if iso_map_size else {}),
        "effort": effort,
        "world_count": world_count,
        "parallel_agents": parallel_agents,
        "built_count": built_count,
        "verified_count": verified_count,
        "error_count": error_count,
        "rendered_voxels": rendered_voxels,
        "output_tokens": output_tokens,
        "input_tokens": input_tokens,
        "cache_read_tokens": cache_tokens,
        "parallel_tok_s": round(parallel_tok_s, 1),
        "peak_parallel_tok_s": round(peak_parallel_tok_s, 1),
        "prefill_tok_s": round(prefill_tok_s, 1),
        "mean_ttft_s": round(mean_ttft_s, 2),
        "duration_seconds": round(duration_s, 1),
        "duration_label": duration_label,
        "updated_at": updated_at,
        "mtime": mtime,
        "artifacts": artifacts,
    }


def scan_local_runs(root=ROOT):
    """Scan local archived runs in <root>/runs/ and <root>/examples/, sorted newest-first."""
    root = Path(root).resolve()
    cat_data = catalog.load_catalog(root)
    items = []
    for source in ("runs", "examples"):
        parent = root / source
        if not parent.is_dir():
            continue
        for child in sorted(parent.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            info = _summarize_local_run(root, child, source, cat_data=cat_data)
            if info is not None:
                items.append(info)
    items.sort(key=lambda r: (r["mtime"], r["run_id"]), reverse=True)
    return items


def _merge_intervals_wall(spans):
    """Return total union wall-clock duration of (start, end) intervals."""
    if not spans:
        return 0.0
    ordered = sorted(spans, key=lambda x: x[0])
    total = 0.0
    cur_s, cur_e = ordered[0][0], ordered[0][1]
    for s, e in ordered[1:]:
        if s <= cur_e:
            if e > cur_e:
                cur_e = e
        else:
            total += max(0.0, cur_e - cur_s)
            cur_s, cur_e = s, e
    total += max(0.0, cur_e - cur_s)
    return total


def compute_prefill_aggregates(
    intervals,
    now_mono,
    *,
    prefilling_agents=0,
    per_agent_prefill_tok_s=0.0,
    window_s=ROLLING_WINDOW_S,
    active=True,
):
    """Compute exact aggregate prefill Peak, Mean, and Live tok/s from (start, end, input_toks) intervals.

    - peak_prefill_tok_s: sweep-line max of overlapping turn prefill rates (tokens / max(0.01, dur)).
    - mean_prefill_tok_s: total uncached prefill tokens divided by union wall-clock prefill duration.
    - agg_prefill_tok_s: live cluster prefill rate over active prefill wall time in the rolling window
      (or active prefilling estimate, bounded by measured cluster peak); 0.0 when paused/stopped.
    """
    valid = []
    for s, e, tok in intervals:
        tok_i = int(tok or 0)
        if tok_i <= 0:
            continue
        start = float(s)
        dur = max(0.01, float(e) - start)
        end = start + dur
        valid.append((start, end, dur, tok_i))

    if not valid:
        return {
            "agg_prefill_tok_s": 0.0,
            "peak_prefill_tok_s": 0.0,
            "mean_prefill_tok_s": 0.0,
            "prefill_wall_s": 0.0,
        }

    # 1. Union wall-clock prefill duration for true aggregate cluster mean prefill tok/s
    total_tok = sum(v[3] for v in valid)
    merged_wall = _merge_intervals_wall([(v[0], v[1]) for v in valid])
    mean_prefill = round(total_tok / max(0.01, merged_wall), 1)

    # 2. Exact sweep-line peak overlapping aggregate prefill tok/s
    # Prefer substantial turns (>= 32 uncached tokens) so tiny cache-hit headers don't distort peak
    peak_items = [v for v in valid if v[3] >= 32] or valid
    events = []
    for start, end, dur, tok_i in peak_items:
        rate = float(tok_i) / dur
        events.append((start, 1, rate))
        events.append((end, 0, -rate))
    # Process ends (0) before starts (1) at identical timestamps so back-to-back turns don't overlap
    events.sort(key=lambda x: (x[0], x[1]))
    active_count = 0
    running_rate = 0.0
    peak_prefill = 0.0
    for idx, (ts, kind, delta) in enumerate(events):
        if kind == 1:
            active_count += 1
            running_rate += delta
        else:
            active_count = max(0, active_count - 1)
            running_rate = 0.0 if active_count == 0 else max(0.0, running_rate + delta)
        next_ts = events[idx + 1][0] if idx + 1 < len(events) else ts
        if next_ts - ts >= 0.02 and running_rate > peak_prefill:
            peak_prefill = running_rate
    if peak_prefill == 0.0:
        peak_prefill = max(float(v[3]) / v[2] for v in peak_items)
    peak_prefill = round(max(peak_prefill, mean_prefill), 1)

    # 3. Live / recent cluster prefill tok/s over active prefill wall time inside the rolling window
    if not active:
        agg_prefill = 0.0
    else:
        win_start = now_mono - float(window_s)
        recent_tok = 0.0
        recent_spans = []
        for start, end, dur, tok_i in valid:
            ov_s = max(start, win_start)
            ov_e = min(end, now_mono)
            if ov_e > ov_s:
                ov = ov_e - ov_s
                recent_tok += tok_i * (ov / dur)
                recent_spans.append((ov_s, ov_e))
        recent_wall = _merge_intervals_wall(recent_spans)
        rolling_live = (
            recent_tok / max(0.01, recent_wall)
            if (recent_tok > 0.0 and recent_wall > 0.0)
            else 0.0
        )
        active_est = (
            float(prefilling_agents) * float(per_agent_prefill_tok_s)
            if (prefilling_agents > 0 and per_agent_prefill_tok_s > 0.0)
            else 0.0
        )
        agg_prefill = round(min(max(rolling_live, active_est), peak_prefill), 1)

    return {
        "agg_prefill_tok_s": agg_prefill,
        "peak_prefill_tok_s": peak_prefill,
        "mean_prefill_tok_s": mean_prefill,
        "prefill_wall_s": round(merged_wall, 2),
    }


VALID_THINKING = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
SUPPORTED_BACKENDS = ("pi", "codex", "claude", "agy", "gemini", "demo")
ENGINE_LABELS = {
    "pi": "Pi",
    "codex": "Codex",
    "claude": "Claude",
    "agy": "Agy",
    "gemini": "Gemini",
    "demo": "Demo",
}


def _semver_key(name):
    nums = [int(x) for x in re.findall(r"\d+", str(name or ""))]
    return tuple(nums) if nums else (0,)


def _cli_search_path():
    parts = [
        str(Path.home() / ".local" / "bin"),
        str(Path.home() / ".bun" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ]
    nvm_dir = Path.home() / ".nvm" / "versions" / "node"
    try:
        if nvm_dir.is_dir():
            versions = sorted((p for p in nvm_dir.iterdir() if p.is_dir()), key=lambda p: _semver_key(p.name))
            if versions:
                parts.append(str(versions[-1] / "bin"))
    except OSError:
        pass
    cur = os.environ.get("PATH", "")
    if cur:
        parts.append(cur)
    return os.pathsep.join(parts)


def pi_models_candidates(root=ROOT, explicit_path=None):
    """Return ordered candidate paths for Pi's models.json."""
    paths = []
    if explicit_path:
        paths.append(Path(explicit_path).expanduser())
    env_dir = os.environ.get("PI_CODING_AGENT_DIR")
    if env_dir:
        paths.append(Path(env_dir).expanduser() / "models.json")
    root = Path(root)
    paths.append(root / "models.json")
    paths.append(root / ".pi" / "agent" / "models.json")
    paths.append(Path.home() / ".pi" / "agent" / "models.json")
    # Deduplicate preserving priority order
    seen = set()
    unique = []
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def load_pi_models(root=ROOT, explicit_path=None):
    """Load safe provider + model metadata from Pi's models.json (never exposes apiKey/headers)."""
    chosen = None
    for candidate in pi_models_candidates(root, explicit_path):
        try:
            if candidate.is_file():
                chosen = candidate
                break
        except OSError:
            continue

    if not chosen:
        return {
            "found": False,
            "path": None,
            "searched": [str(p) for p in pi_models_candidates(root, explicit_path)],
            "providers": [],
            "error": None,
        }

    try:
        raw = json.loads(chosen.read_text(encoding="utf-8"))
    except Exception as exc:
        return {
            "found": True,
            "path": str(chosen),
            "searched": [str(p) for p in pi_models_candidates(root, explicit_path)],
            "providers": [],
            "error": f"{type(exc).__name__}: {exc}",
        }

    raw_providers = raw.get("providers") if isinstance(raw, dict) else {}
    providers = []
    if isinstance(raw_providers, dict):
        for pid, pcfg in raw_providers.items():
            if not isinstance(pcfg, dict):
                continue
            models_out = []
            for m in pcfg.get("models") or []:
                if isinstance(m, str) and m.strip():
                    mid = m.strip()
                    models_out.append(
                        {
                            "id": mid,
                            "name": mid,
                            "reasoning": False,
                            "contextWindow": None,
                            "defaults": catalog.resolve_model_defaults(mid),
                        }
                    )
                elif isinstance(m, dict) and m.get("id"):
                    mid = str(m["id"]).strip()
                    mname = str(m.get("name") or mid)
                    defaults = catalog.resolve_model_defaults(f"{mid} {mname}")
                    # Honor any explicit sampling overrides declared in models.json
                    temp_val = m.get("temperature")
                    top_p_val = m.get("top_p", m.get("topP"))
                    top_k_val = m.get("top_k", m.get("topK"))
                    think_val = m.get("thinking")
                    if isinstance(temp_val, (int, float)):
                        defaults["temperature"] = float(temp_val)
                    if isinstance(top_p_val, (int, float)):
                        defaults["top_p"] = float(top_p_val)
                    if isinstance(top_k_val, int):
                        defaults["top_k"] = int(top_k_val)
                    if isinstance(think_val, str) and think_val.strip().lower() in VALID_THINKING:
                        defaults["thinking"] = think_val.strip().lower()
                    models_out.append(
                        {
                            "id": mid,
                            "name": mname,
                            "reasoning": bool(m.get("reasoning", False)),
                            "contextWindow": m.get("contextWindow"),
                            "defaults": defaults,
                        }
                    )
            providers.append(
                {
                    "id": str(pid),
                    "name": str(pcfg.get("name") or pid),
                    "api": str(pcfg.get("api") or ""),
                    "models": models_out,
                }
            )

    return {
        "found": True,
        "path": str(chosen),
        "searched": [str(p) for p in pi_models_candidates(root, explicit_path)],
        "providers": providers,
        "error": None,
    }


def detect_backends():
    sp = _cli_search_path()
    return {
        "pi": shutil.which("pi", path=sp) is not None,
        "codex": shutil.which("codex", path=sp) is not None,
        "claude": shutil.which("claude", path=sp) is not None,
        "agy": shutil.which("agy", path=sp) is not None,
        "gemini": shutil.which("gemini", path=sp) is not None,
        "demo": True,
    }


_ENGINE_MODELS_LOCK = threading.Lock()
_AGY_MODELS_CACHE = {"ts": 0.0, "data": None, "fetching": False}
ENGINE_MODELS_TTL_S = 180.0


def load_codex_models(codex_home=None):
    base = Path(codex_home) if codex_home else Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    default_model = ""
    default_effort = ""
    cfg_path = base / "config.toml"
    try:
        if cfg_path.is_file():
            for raw in cfg_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw.strip()
                if line.startswith("["):
                    break
                m_mod = re.match(r'^model\s*=\s*"([^"]+)"', line)
                if m_mod:
                    default_model = m_mod.group(1).strip()
                m_eff = re.match(r'^model_reasoning_effort\s*=\s*"([^"]+)"', line)
                if m_eff:
                    default_effort = m_eff.group(1).strip()
    except OSError:
        pass
    models = []
    seen = set()
    cache_path = base / "models_cache.json"
    source = ""
    try:
        if cache_path.is_file():
            source = str(cache_path)
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            raw_list = payload.get("models") if isinstance(payload, dict) else payload
            if isinstance(raw_list, list):
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    slug = str(item.get("slug") or item.get("id") or "").strip()
                    if not slug or slug in seen:
                        continue
                    vis = str(item.get("visibility") or "list").strip().lower()
                    if vis == "hide" and slug != default_model:
                        continue
                    seen.add(slug)
                    models.append(
                        {
                            "id": slug,
                            "name": str(item.get("display_name") or item.get("name") or slug).strip(),
                            "default_effort": str(item.get("default_reasoning_level") or "").strip(),
                            "is_default": bool(default_model and slug == default_model),
                        }
                    )
    except Exception:
        pass
    if default_model and default_model not in seen:
        models.insert(0, {"id": default_model, "name": default_model, "default_effort": default_effort, "is_default": True})
    if not source:
        try:
            if cfg_path.is_file():
                source = str(cfg_path)
        except OSError:
            pass
    return {"engine": "codex", "source": source, "default_model": default_model, "default_effort": default_effort, "models": models}


def load_agy_models(search_path=None, timeout=6.0):
    sp = search_path or _cli_search_path()
    agy_bin = shutil.which("agy", path=sp)
    if not agy_bin:
        return {"engine": "agy", "source": "", "default_model": "", "models": []}
    models = []
    seen = set()
    try:
        env = dict(os.environ)
        env["PATH"] = sp
        res = subprocess.run([agy_bin, "models"], capture_output=True, text=True, timeout=timeout, env=env)
        for raw in (res.stdout or "").splitlines():
            line = raw.strip()
            if not line or line.lower().startswith("fetching") or "\t" not in line:
                continue
            mid, label = line.split("\t", 1)
            mid, label = mid.strip(), label.strip()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            models.append({"id": mid, "name": label or mid})
    except Exception:
        pass
    return {"engine": "agy", "source": "agy models", "default_model": "", "models": models}


def load_gemini_models(search_path=None, gemini_home=None):
    sp = search_path or _cli_search_path()
    g_home = Path(gemini_home) if gemini_home else (Path.home() / ".gemini")
    default_model = ""
    try:
        settings_path = g_home / "settings.json"
        if settings_path.is_file():
            cfg = json.loads(settings_path.read_text(encoding="utf-8"))
            m_cfg = cfg.get("model")
            if isinstance(m_cfg, str) and m_cfg.strip():
                default_model = m_cfg.strip()
            elif isinstance(m_cfg, dict) and isinstance(m_cfg.get("name"), str):
                default_model = m_cfg["name"].strip()
    except Exception:
        pass
    models = []
    seen = set()
    source = ""
    gem_bin = shutil.which("gemini", path=sp)
    if gem_bin:
        try:
            bdir = Path(os.path.realpath(gem_bin)).parent
            for js_file in sorted(bdir.glob("*.js")):
                txt = js_file.read_text(encoding="utf-8", errors="ignore")
                if "VALID_GEMINI_MODELS" not in txt or "PREVIEW_GEMINI_MODEL" not in txt:
                    continue
                source = str(js_file)
                consts = dict(re.findall(r'var\s+([A-Z0-9_]+)\s*=\s*"([^"]+)"', txt))
                m_set = re.search(r"VALID_GEMINI_MODELS\s*=\s*(?:/\*[^*]*\*/\s*)?new Set\(\[([^\]]+)\]\)", txt)
                ordered_ids = [consts[a] for a in ("PREVIEW_GEMINI_MODEL_AUTO", "DEFAULT_GEMINI_MODEL_AUTO") if a in consts]
                if m_set:
                    for tok in m_set.group(1).split(","):
                        tok = tok.strip().strip('"').strip("'")
                        val = consts.get(tok, tok)
                        if val and "embedding" not in val:
                            ordered_ids.append(val)
                for mid in ordered_ids:
                    if mid in seen:
                        continue
                    seen.add(mid)
                    models.append({"id": mid, "name": mid, "is_default": bool(default_model and mid == default_model)})
                if models:
                    break
        except Exception:
            pass
    if default_model and default_model not in seen:
        models.insert(0, {"id": default_model, "name": default_model, "is_default": True})
    return {"engine": "gemini", "source": source, "default_model": default_model, "models": models}


def load_claude_models(claude_home=None):
    base = Path(claude_home) if claude_home else (Path.home() / ".claude")
    default_model = ""
    models = []
    seen = set()
    settings_path = base / "settings.json"
    source = "aliases"
    try:
        if settings_path.is_file():
            source = str(settings_path)
            cfg = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(cfg.get("model"), str) and cfg["model"].strip():
                default_model = cfg["model"].strip()
            for item in cfg.get("availableModels") or []:
                mid = str(item.get("id") if isinstance(item, dict) else item).strip()
                if mid and mid not in seen:
                    seen.add(mid)
                    models.append({"id": mid, "name": str(item.get("name") if isinstance(item, dict) else mid).strip(), "is_default": bool(default_model and mid == default_model)})
    except Exception:
        pass
    for alias, label in (("opus", "Claude Opus (alias)"), ("sonnet", "Claude Sonnet (alias)"), ("haiku", "Claude Haiku (alias)")):
        if alias not in seen:
            seen.add(alias)
            models.append({"id": alias, "name": label, "is_default": bool(default_model and alias == default_model)})
    if default_model and default_model not in seen:
        models.insert(0, {"id": default_model, "name": default_model, "is_default": True})
    return {"engine": "claude", "source": source, "default_model": default_model, "models": models}


def _pi_models_flat(pi_data):
    models = []
    seen = set()
    for prov in (pi_data or {}).get("providers") or []:
        pid = str(prov.get("id") or "").strip()
        for m in prov.get("models") or []:
            mid = str(m.get("id") or "").strip()
            if not mid or (pid, mid) in seen:
                continue
            seen.add((pid, mid))
            name = str(m.get("name") or mid).strip()
            models.append({"id": mid, "name": f"{name} ({pid})" if pid else name, "provider": pid})
    return {"engine": "pi", "source": (pi_data or {}).get("path") or "", "default_model": "", "models": models}


def _refresh_agy_models_async(search_path):
    try:
        data = load_agy_models(search_path=search_path)
        with _ENGINE_MODELS_LOCK:
            _AGY_MODELS_CACHE["data"] = data
            _AGY_MODELS_CACHE["ts"] = time.monotonic()
            _AGY_MODELS_CACHE["fetching"] = False
    except Exception:
        with _ENGINE_MODELS_LOCK:
            _AGY_MODELS_CACHE["fetching"] = False


def load_engine_models(root=ROOT, pi_models_path=None, force_refresh=False, fast_only=False):
    now = time.monotonic()
    sp = _cli_search_path()
    pi_data = load_pi_models(root, pi_models_path)
    with _ENGINE_MODELS_LOCK:
        agy_cached = _AGY_MODELS_CACHE["data"]
        agy_fresh = agy_cached is not None and (now - _AGY_MODELS_CACHE["ts"]) < ENGINE_MODELS_TTL_S and not force_refresh
        agy_fetching = _AGY_MODELS_CACHE["fetching"]
    if agy_fresh:
        agy_data = agy_cached
    elif fast_only:
        agy_data = agy_cached or {"engine": "agy", "source": "loading", "default_model": "", "models": [], "loading": True}
        if not agy_fetching and shutil.which("agy", path=sp):
            with _ENGINE_MODELS_LOCK:
                _AGY_MODELS_CACHE["fetching"] = True
            threading.Thread(target=_refresh_agy_models_async, args=(sp,), daemon=True).start()
    else:
        agy_data = load_agy_models(search_path=sp)
        with _ENGINE_MODELS_LOCK:
            _AGY_MODELS_CACHE["data"] = agy_data
            _AGY_MODELS_CACHE["ts"] = time.monotonic()
            _AGY_MODELS_CACHE["fetching"] = False
    return {
        "pi": _pi_models_flat(pi_data),
        "codex": load_codex_models(),
        "agy": agy_data,
        "gemini": load_gemini_models(search_path=sp),
        "claude": load_claude_models(),
        "demo": {
            "engine": "demo",
            "source": "built-in",
            "default_model": "Demo Voxel Simulator",
            "models": [{"id": "Demo Voxel Simulator", "name": "Demo Voxel Simulator", "is_default": True}],
        },
    }


def build_studio_engine_prompt(
    worlds,
    prompt_style=catalog.DEFAULT_PROMPT_STYLE,
    model="",
    effort="",
    kind="art",
):
    world_summary = ", ".join(f"{w['id']} ({w['title']})" for w in (worlds or [])[:24])
    model_str = str(model or "").strip()
    effort_str = str(effort or "").strip()
    is_anim = str(kind or "art").strip().lower() == "animation" or (
        bool(worlds) and all(catalog.is_animation_world(w) for w in worlds)
    )
    badge_desc = (
        f"model `{model_str}` and effort `{effort_str}`"
        if (model_str and effort_str)
        else (f"model `{model_str}`" if model_str else "the model name and effort level from `tools/run.json`")
    )
    if is_anim:
        return (
            f"You are the Phase 0 Lead Engine Architect in Studio mode for the Voxel Animation Benchmark ({len(worlds or [])} scenarios: {world_summary}). "
            f"Read `AGENTS.md` and `tools/build.py`. Your sole job in Phase 0 is to design and build a clean, reusable, self-contained shared voxel animation engine "
            f"from scratch so parallel scene-director agents can author animated scenes on top of it in Phase 1. "
            f"Create ALL FOUR shared files:\n"
            f"1. `src/engine.js` — Your custom voxel animation renderer (e.g. WebGL 2 instanced cuboids, Three.js, or WebGPU) supporting hierarchical/articulated voxel groups, keyframe/timeline sequencing, smooth dynamic camera rails, lighting, shadows, particles/net motion, deterministic seeded RNG, and strong anti-flickering craft (no z-fighting or shadow shimmering). "
            f"Expose `window.world` (and `window.__VOXEL_ANIM__`) with `ready: true`, `count`, `hero`, `shots`, `meta`, `settings`, `state()`, `setTime(t)`, `setCamera(cam)`, "
            f"`goTo(cam, immediate)`, `reset()`, `setAutoOrbit(v)`, `setPlaying(v)`, `orbit(dx, dy)`, `zoom(f)`, `pan(dx, dy)`, `renderAt(t, cam)`, `present(t, cam)`, `capture(t, cam, mime, quality)`, `webglError()`, and `canvas` so `tools/preview.py`, `tools/verify.py`, `tools/capture.py`, and `tools/film.py` work seamlessly.\n"
            f"2. `src/controls.js` — Interactive orbit/zoom/pan controls, playback/replay controls, `?capture` query param & `H` key HUD toggle, `O` auto-orbit, `Space` pause.\n"
            f"3. `src/frame.html` — Single-file HTML template containing the exact placeholders `%%TITLE%%`, `%%INDEX%%`, `%%MODEL_BADGE%%`, `%%ENGINE%%`, `%%ART%%`, and `%%CONTROLS%%` "
            f"(used by `tools/build.py`) and rendering `%%MODEL_BADGE%%` as a small, unobtrusive, visible badge for {badge_desc}.\n"
            f"4. `docs/SCENE_GUIDE.md` — Clear, concise API guide + minimal working animated example so Phase 1 scene-director agents know exactly how to author `src/<scenario-id>.js`.\n"
            f"Do NOT author any individual scenario files (`src/<scenario-id>.js` or `<scenario-id>/index.html`) and do NOT edit `tools/*`, `index.html`, `worlds.json`, or any `prompt.md`. "
            f"Verify `src/engine.js` and `src/controls.js` have zero syntax errors and confirm all four files are complete before finishing."
        )
    creative_note = (
        " This run uses Creative prompt mode: make the engine expressive and versatile across diverse lighting moods, times of day, biomes, and palettes."
        if prompt_style == "creative"
        else ""
    )
    return (
        f"You are the Phase 0 Lead Engine Architect in Studio mode for the Voxel Art Benchmark ({len(worlds or [])} worlds: {world_summary}). "
        f"Read `AGENTS.md` and `tools/build.py`. Your sole job in Phase 0 is to design and build a clean, reusable, self-contained shared voxel rendering engine "
        f"from scratch so parallel scene-author agents can build every world on top of it in Phase 1.{creative_note} "
        f"Create ALL FOUR shared files:\n"
        f"1. `src/engine.js` — Your custom voxel renderer (e.g. WebGL 2 instanced cuboids, Three.js, or WebGPU) with lighting, shadows, sky/atmosphere, glow/emissives, "
        f"water/particles/animation, deterministic seeded RNG, and strong anti-flickering craft (back-face culling, smooth shadow filtering/polygonOffset, clean depth precision, no z-fighting). "
        f"Expose `window.world` (and `window.__VOXEL_BENCH__`) with `ready: true`, `count`, `hero`, `shots`, `meta`, `settings`, `state()`, `setTime(t)`, `setCamera(cam)`, "
        f"`goTo(cam, immediate)`, `reset()`, `setAutoOrbit(v)`, `setPlaying(v)`, `orbit(dx, dy)`, `zoom(f)`, `pan(dx, dy)`, `renderAt(t, cam)`, `present(t, cam)`, `capture(t, cam, mime, quality)`, `webglError()`, and `canvas` so `tools/preview.py`, `tools/verify.py`, `tools/capture.py`, and `tools/film.py` work seamlessly.\n"
        f"2. `src/controls.js` — Interactive orbit/zoom/pan controls, shot buttons, `?capture` query param & `H` key HUD toggle, `O` auto-orbit, `Space` pause.\n"
        f"3. `src/frame.html` — Single-file HTML template containing the exact placeholders `%%TITLE%%`, `%%INDEX%%`, `%%MODEL_BADGE%%`, `%%ENGINE%%`, `%%ART%%`, and `%%CONTROLS%%` "
        f"(used by `tools/build.py`) and rendering `%%MODEL_BADGE%%` as a small, unobtrusive, visible badge for {badge_desc}.\n"
        f"4. `docs/SCENE_GUIDE.md` — Clear, concise API guide + minimal working example so Phase 1 scene-author agents know exactly how to author `src/<world-id>.js`.\n"
        f"Do NOT author any individual world files (`src/<world-id>.js` or `<world-id>/index.html`) and do NOT edit `tools/*`, `index.html`, `worlds.json`, or any `prompt.md`. "
        f"Verify `src/engine.js` and `src/controls.js` have zero syntax errors and confirm all four files are complete before finishing."
    )


def build_hybrid_coordinator_plan_prompt(
    worlds,
    prompt_style=catalog.DEFAULT_PROMPT_STYLE,
    model="",
    effort="",
    kind="art",
    iso_size=None,
    scratch_target=False,
):
    wlist = worlds or []
    world_lines = "\n".join(
        f"- `{w['id']}` — {w['title']}"
        + (f" [{w.get('style_name')}]" if w.get("style_name") else "")
        + (f" — stack: {w.get('render_stack')}" if w.get("render_stack") else "")
        for w in wlist
    )
    kind_l = str(kind or "art").strip().lower()
    if scratch_target or kind_l == "graphic":
        kind_desc = "self-contained single-file HTML multi-stack graphic scenarios (each targeting its own native rendering stack — WebGL2 GLSL, Inline SVG, Canvas 2D, Three.js PBR/Cel/PS1/Voxel, etc.)"
    elif kind_l == "iso":
        grid_n = int(iso_size) if iso_size else 72
        kind_desc = f"SimCity 2000 2:1 isometric 2D pixel-art cities (target {grid_n}×{grid_n} grid via `docs/SCENE_GUIDE.md`)"
    elif kind_l == "bitmap":
        kind_desc = "HD-2D pixel-art bitmap 3D worlds (via `docs/SCENE_GUIDE.md`)"
    elif kind_l == "animation":
        kind_desc = "Voxel Animation scenarios (via `docs/SCENE_GUIDE.md`)"
    else:
        kind_desc = "Voxel Art 3D diorama worlds (via `docs/SCENE_GUIDE.md`)"
    creative_note = (
        " This run uses Creative prompt mode: give each worker a bold, original artistic vision and memorable focal storytelling."
        if prompt_style == "creative"
        else " Ensure every checklist element in each world's `prompt.md` is explicitly mapped in its blueprint."
    )
    code_target = "`<world-id>/index.html`" if (scratch_target or kind_l == "graphic") else "`src/<world-id>.js`"
    read_step = (
        "1. Read each `<world-id>/prompt.md` carefully (noting each scenario's exact rendering stack & constraints)."
        if (scratch_target or kind_l == "graphic")
        else "1. Read `docs/SCENE_GUIDE.md` (to know the exact engine API & coordinate conventions) and each `<world-id>/prompt.md`."
    )
    return (
        f"You are the **Phase 0 Hybrid AI Coordinator** leading a team of parallel worker models to build {len(wlist)} {kind_desc}.\n"
        f"Your job is ONLY high-level architecture, spatial planning, art direction, and task coordination — you do NOT write any {code_target} scene code yourself.{creative_note}\n\n"
        f"Assigned scenarios:\n{world_lines}\n\n"
        f"Instructions:\n"
        f"{read_step}\n"
        f"2. Write `plan/manifest.json` containing:\n"
        f"   - `art_direction`: concise shared quality standards, rendering-stack fidelity rules & anti-flicker guidelines\n"
        f"   - `worlds`: array of `{{\"id\", \"brief\", \"focal_landmark\", \"palette\", \"mood\"}}` for all {len(wlist)} scenarios\n"
        f"3. For EVERY scenario ID above, write a concrete, worker-ready blueprint at `plan/<world-id>.md` covering:\n"
        f"   - Exact rendering-stack architecture & spatial layout (hero centerpiece, secondary structures, bounds/framing)\n"
        f"   - Curated color palette (exact hex codes for primary, accent, shadow, emissive/lighting)\n"
        f"   - Detailed craft checklist + animated living details & interactive controls\n"
        f"   - Recommended camera framing / viewpoints and benchmark hook (`window.__VOXEL_BENCH__` + `?capture` / `H` HUD toggle)\n"
        f"   - Common pitfalls to avoid (zero console errors, smooth 60 FPS, clean framing, no z-fighting/flicker)\n"
        f"4. Do NOT write {code_target} or edit `src/engine.js`, `src/controls.js`, `src/frame.html`, `tools/*`, `worlds.json`, or any `prompt.md`.\n"
        f"5. Keep each brief crisp, actionable, and high-signal so smaller/faster worker models can execute it in 1–2 passes. Confirm `plan/manifest.json` and all {len(wlist)} `plan/<world-id>.md` files exist before finishing."
    )


def build_hybrid_coordinator_review_prompt(worlds, kind="art", scratch_target=False):
    wlist = worlds or []
    code_ref = (lambda wid: f"{wid}/index.html") if (scratch_target or str(kind or "").lower() == "graphic") else (lambda wid: f"src/{wid}.js")
    world_lines = "\n".join(
        f"- `{w['id']}` ({w['title']}): preview `.captures/agents/{w['id']}/hero.jpg` (or `strip.jpg`), verify `.captures/run/verified/{w['id']}.json`, code `{code_ref(w['id'])}`"
        for w in wlist
    )
    return (
        f"You are the **Phase 2 Hybrid AI Coordinator** performing final visual QA review of {len(wlist)} worker-built scenes.\n\n"
        f"Completed worker scenes:\n{world_lines}\n\n"
        f"Instructions:\n"
        f"1. Inspect the compact `.captures/agents/<world-id>/hero.jpg` (never read large `hero.png`) and `.captures/run/verified/<world-id>.json` for each scenario above.\n"
        f"2. Score each scenario (1–10) on composition, prompt & rendering-stack fidelity, lighting/palette harmony, craft detail, and cleanliness.\n"
        f"3. Write `plan/review.json` with this exact JSON structure:\n"
        f"   ```json\n"
        f"   {{\n"
        f"     \"summary\": \"concise overall team QA assessment\",\n"
        f"     \"worlds\": {{\n"
        f"       \"<world-id>\": {{\n"
        f"         \"score\": 8,\n"
        f"         \"status\": \"approve\",\n"
        f"         \"feedback\": \"brief praise or concrete code-level fix instructions if status is revise\"\n"
        f"       }}\n"
        f"     }}\n"
        f"   }}\n"
        f"   ```\n"
        f"4. Set `\"status\": \"approve\"` for solid, clean scenes (score >= 7 and 0 browser errors). Set `\"status\": \"revise\"` ONLY when a scene has a clear visual flaw, missing landmark, wrong rendering stack, poor framing, or error — and provide specific, concrete `feedback` the worker model can apply immediately in one focused edit.\n"
        f"5. Do NOT edit any worker scene files yourself; workers will execute any requested revisions in Phase 2b. Finish immediately after writing valid `plan/review.json`."
    )


def build_worker_prompt(
    world,
    mode,
    max_passes=None,
    prompt_style=catalog.DEFAULT_PROMPT_STYLE,
    model="",
    effort="",
    iso_size=None,
    review_feedback="",
    scratch_target=False,
):
    wid = world["id"]
    base_id = world.get("base_id") or wid
    seed = world.get("seed")
    variant = world.get("variant")
    is_anim = catalog.is_animation_world(world)
    is_bmp = catalog.is_bitmap_world(world)
    is_iso = catalog.is_iso_world(world)
    is_gfx = catalog.is_graphic_world(world)
    is_custom = bool(world.get("custom"))
    use_scratch_file = (mode == "scratch") or bool(scratch_target) or is_gfx
    target_file = f"{wid}/index.html" if use_scratch_file else f"src/{wid}.js"
    if max_passes:
        pass_note = (
            f" HARD LIMIT: at most {max_passes} visual preview passes (hard-enforced by `tools/preview.py`, which blocks further renders once {max_passes}/{max_passes} are used)."
        )
    else:
        pass_note = ""
    motion_verify_note = " (including its multi-timestamp animation motion check)" if is_anim else ""
    workflow_note = (
        " Workflow discipline: keep initial exploration brief (read only `{wid}/prompt.md`, `AGENTS.md`, and `docs/SCENE_GUIDE.md` when present — skip extra repo inspection). "
        f"Write a complete, {'fluid' if is_anim else 'rich'} `{target_file}` cleanly in one write, batch any visual{' or motion' if is_anim else ''} fixes into 1–2 consolidated edits per pass instead of many tiny sequential edits, "
        f"and stop immediately once `python3 tools/verify.py {wid}` passes with zero browser errors{motion_verify_note} and `.captures/agents/{wid}/timing.json` is saved."
    ).format(wid=wid, target_file=target_file)
    if is_anim:
        creative_note = (
            " Invent expressive articulated character/object motion, choreography, lighting atmosphere, and dynamic camera direction to bring the animation prompt to life."
        )
    elif is_iso:
        grid_n = int(iso_size) if iso_size else 72
        creative_note = (
            f" Build a spacious, richly detailed {grid_n}×{grid_n} SimCity 2000-style 2:1 isometric 2D pixel-art city (`settings: {{ gridW: {grid_n}, gridD: {grid_n} }}` and `I.terrain({grid_n}, {grid_n}, ...)`): "
            "stepped terrain & waterfront seawalls, crisp road/avenue grids with crosswalks, multiple distinct neighborhoods & landmarks, multi-tier Art Deco/modern skyscrapers & domes with sheared pixel window grids, rooftop water towers, suspension bridges, lush parks (`I.park`), dense districts (`I.district`), pixel-art sprites, living traffic (taxis/ferries/trains/helicopters), drifting clouds, and Day/Golden/Night lighting."
        )
    elif is_bmp:
        creative_note = (
            " Craft rich procedural pixel-art bitmaps (tiled brick/wood/stone/roof textures, emissive windows, animated multi-frame pixel sprites, layered billboards & crossed foliage, sculpted terrain, dynamic point lights, and atmospheric HD-2D lighting)."
        )
    elif is_gfx:
        style_lbl = str(world.get("style_name") or "Poly-Graphic").strip()
        stack_lbl = str(world.get("render_stack") or "").strip()
        stack_note = f" Strictly follow the required rendering stack: {stack_lbl}." if stack_lbl else ""
        creative_note = (
            f" Craft a showcase-quality `{style_lbl}` graphic scene with distinctive visual artistry, smooth real-time animation, and responsive interactive controls.{stack_note}"
        )
    elif is_custom:
        creative_note = (
            " Follow the custom prompt in `{wid}/prompt.md` faithfully with high craft, composition, lighting, and lively details."
        ).format(wid=wid)
    else:
        creative_note = (
            " This run uses Creative prompt mode: embrace full artistic freedom over composition, mood, time of day, and original world-building details."
            if prompt_style == "creative"
            else ""
        )
    if variant is not None and seed is not None:
        seed_note = (
            f" This is independent variant #{variant} of `{base_id}` (seed: {seed}). "
            f"Use seed {seed} for your procedural RNG (e.g. `V.seed({seed})` or your seeded PRNG) "
            f"and craft an original {'choreography, camera direction, and lighting' if is_anim else 'composition, layout, and lighting/palette'} interpretation distinct from other runs."
        )
    elif seed is not None:
        seed_note = f" Use seed {seed} for your procedural RNG (e.g. `V.seed({seed})` or your seeded PRNG)."
    else:
        seed_note = ""
    if mode == "hybrid" and review_feedback:
        return (
            f"You are the worker model assigned to `{wid}` ({world['title']}) executing a **Phase 2b Coordinator QA Revision** in Hybrid mode. "
            f"The Hybrid Coordinator inspected your Phase 1 render and requested this targeted fix:\n"
            f"Coordinator Feedback: {review_feedback}\n\n"
            f"Read `plan/{wid}.md`, `plan/review.json`, and your existing `{target_file}`. "
            f"Apply the Coordinator's feedback cleanly in 1 consolidated edit to `{target_file}`, run `python3 tools/preview.py {wid}` "
            f"(if pass budget allows; inspect compact `hero.jpg`/`strip.jpg`), verify with `python3 tools/verify.py {wid}` until zero browser errors, "
            f"and update `.captures/agents/{wid}/timing.json`. Do NOT edit any other world's files, `plan/*`, or shared engine files."
        )
    if use_scratch_file:
        hybrid_brief = (
            f" First read the Coordinator's shared brief `plan/manifest.json` and your dedicated blueprint `plan/{wid}.md` — follow the Coordinator's layout, palette, and rendering-stack architecture faithfully."
            if mode == "hybrid"
            else ""
        )
        if is_gfx:
            style_lbl = str(world.get("style_name") or "Poly-Graphic").strip()
            extra = (
                f"Build a completely self-contained single-file HTML `{style_lbl}` scene at `{target_file}`.{hybrid_brief} "
                f"Expose `window.__VOXEL_BENCH__ = {{ ready: true, count: <element_or_primitive_count>, style: {json.dumps(world.get('style_id') or style_lbl)}, setHudVisible(v) {{ ... }} }}` "
                f"(and support `?capture` query param and `H` key to hide HUD overlays so clean screenshots & MP4 filming work smoothly). "
                f"Visually inspect your scene via `python3 tools/preview.py {wid}` (read the compact `.captures/agents/{wid}/strip.jpg` and `hero.jpg` — avoid reading large PNGs like `hero.png`, and do NOT waste turns writing custom screenshot scripts)."
            )
        elif is_anim:
            extra = (
                f"Build a completely self-contained single-file HTML voxel animation at `{target_file}`.{hybrid_brief} "
                f"(expose `window.__VOXEL_ANIM__` with `ready: true`, `count`, `duration`, `setTime(seconds)`, and `setHudVisible(visible)` so multi-timestamp verification, storyboard previews, and MP4 filming work cleanly; also support `?capture` and `H` to hide UI overlays). "
                f"Visually inspect your animation beats via `python3 tools/preview.py {wid}` (read the compact `.captures/agents/{wid}/strip.jpg` 4-beat storyboard and `hero.jpg` — avoid reading large PNGs like `hero.png`, and do NOT waste turns writing custom screenshot scripts)."
            )
        elif is_iso:
            extra = (
                f"Build a completely self-contained single-file HTML SimCity 2000-style 2:1 isometric 2D pixel-art bitmap world at `{target_file}`.{hybrid_brief} "
                f"using crisp nearest-neighbor pixel rendering, stepped isometric terrain, skyscrapers, bridges, animated pixel traffic, pan/zoom, and 90-degree rotation "
                f"(expose `window.__VOXEL_BENCH__` with `ready: true`, `count`, `shots`, `setShot(index)`, and `setHudVisible(visible)` so multi-angle previews and filming work cleanly). "
                f"Visually inspect your scene via `python3 tools/preview.py {wid}` (read the compact `.captures/agents/{wid}/strip.jpg` and `hero.jpg` — avoid reading large PNGs like `hero.png`, and do NOT waste turns writing custom screenshot scripts)."
            )
        elif is_bmp:
            extra = (
                f"Build a completely self-contained single-file HTML HD-2D pixel-art bitmap 3D world at `{target_file}`.{hybrid_brief} "
                f"using procedural nearest-neighbor pixel-art bitmaps and animated sprites on 3D geometry/billboards with lighting, shadows, and orbit controls "
                f"(expose `window.__VOXEL_BENCH__` with `ready: true`, `count`, `shots`, `setShot(index)`, and `setHudVisible(visible)` so multi-angle previews and filming work cleanly). "
                f"Visually inspect your scene via `python3 tools/preview.py {wid}` (read the compact `.captures/agents/{wid}/strip.jpg` and `hero.jpg` — avoid reading large PNGs like `hero.png`, and do NOT waste turns writing custom screenshot scripts)."
            )
        else:
            extra = (
                f"Build a completely self-contained single-file HTML voxel scene at `{target_file}`.{hybrid_brief} "
                f"(expose `window.__VOXEL_BENCH__` with `ready: true`, `count`, `shots`, `setShot(index)`, and `setHudVisible(visible)` so multi-angle previews and filming work cleanly). "
                f"Visually inspect your scene via `python3 tools/preview.py {wid}` (read the compact `.captures/agents/{wid}/strip.jpg` and `hero.jpg` — avoid reading large PNGs like `hero.png`, and do NOT waste turns writing custom screenshot scripts)."
            )
    else:
        eng_kind_lbl = "animation " if is_anim else ("SimCity 2000 isometric 2D bitmap " if is_iso else ("HD-2D bitmap " if is_bmp else ""))
        hybrid_brief = (
            f" First read the Coordinator's shared brief `plan/manifest.json` and your dedicated spatial blueprint `plan/{wid}.md` — follow the Coordinator's layout, landmarks, palette, and framing faithfully while bringing rich detail."
            if mode == "hybrid"
            else ""
        )
        extra = (
            f"Read `docs/SCENE_GUIDE.md` and author `{target_file}` for the shared {eng_kind_lbl}engine.{hybrid_brief} "
            f"Build and preview via `python3 tools/preview.py {wid}` (inspect compact `.captures/agents/{wid}/strip.jpg` and `hero.jpg` rather than lossless `hero.png` to keep vision requests fast)."
        )
    model_str = str(model or "").strip()
    effort_str = str(effort or "").strip()
    if not use_scratch_file and mode in ("fixed-engine", "studio", "hybrid"):
        if model_str and effort_str:
            badge_note = (
                f" The shared `src/frame.html` template automatically displays a small visible badge with the model name (`{model_str}`) "
                f"and effort level (`{effort_str}`) when assembled via `tools/build.py` / `tools/preview.py` — do not edit `src/frame.html`."
            )
        else:
            badge_note = (
                " The shared `src/frame.html` template automatically displays a small visible badge with the model name "
                "and effort level from `tools/run.json` when assembled via `tools/build.py` / `tools/preview.py` — do not edit `src/frame.html`."
            )
    else:
        if model_str and effort_str:
            badge_note = (
                f" Include a small, unobtrusive, yet clearly visible badge or label in the HTML showing the model name (`{model_str}`) "
                f"and effort level (`{effort_str}`)."
            )
        elif model_str:
            badge_note = (
                f" Include a small, unobtrusive, yet clearly visible badge or label in the HTML showing the model name (`{model_str}`) "
                f"and effort level (from `tools/run.json` `sampling.effort`/`sampling.thinking`, or `default` if unset)."
            )
        else:
            badge_note = (
                " Include a small, unobtrusive, yet clearly visible badge or label in the HTML showing the model name "
                "and effort level (read `model` and `sampling.effort`/`sampling.thinking` from `tools/run.json`)."
            )
    if is_anim:
        return (
            f"You are one parallel scene-director agent in the Voxel Animation Benchmark, assigned strictly to scenario `{wid}` ({world['title']}). "
            f"Read `{wid}/prompt.md` and `AGENTS.md`. {extra}{creative_note}{seed_note}{badge_note} "
            f"Ensure the animation plays continuously and smoothly on load (verified across multiple timestamps by `tools/verify.py`) and avoid visual flickering "
            f"(eliminate z-fighting from coplanar voxel faces, shadow shimmering, depth-sorting glitches, and harsh strobing). "
            f"Do NOT edit any other world's files, shared engine files, `index.html`, `worlds.json`, or any `prompt.md`.{pass_note}{workflow_note}"
        )
    if is_gfx:
        style_lbl = str(world.get("style_name") or "Poly-Graphic").strip()
        return (
            f"You are one parallel graphics-author agent in the Poly-Graphic Benchmark, assigned strictly to scenario `{wid}` ({world['title']} · {style_lbl}). "
            f"Read `{wid}/prompt.md` and `AGENTS.md`. {extra}{creative_note}{seed_note}{badge_note} "
            f"Ensure the scene renders cleanly on load at smooth FPS with zero console/page errors, crisp framing, and faithful adherence to the requested rendering stack. "
            f"Do NOT edit any other world's files, shared engine files, `index.html`, `worlds.json`, or any `prompt.md`.{pass_note}{workflow_note}"
        )
    return (
        f"You are one parallel scene-author agent in the Voxel Art Benchmark, assigned strictly to world `{wid}` ({world['title']}). "
        f"Read `{wid}/prompt.md` and `AGENTS.md`. {extra}{creative_note}{seed_note}{badge_note} "
        f"Pay careful attention to avoiding unwanted visual flickering in the final voxel creation "
        f"(eliminate z-fighting from overlapping/coplanar voxel faces, shadow shimmering, depth-sorting glitches, and harsh strobing). "
        f"Do NOT edit any other world's files, shared engine files, `index.html`, `worlds.json`, or any `prompt.md`.{pass_note}{workflow_note}"
    )


def sanitize_pi_session_id(raw):
    """Normalize a Pi --session-id: non-empty, [A-Za-z0-9._-], starting and ending with alphanumeric."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw or ""))
    cleaned = re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$", "", cleaned)
    return cleaned or "agent-session"


def build_command(
    backend,
    prompt,
    world,
    run_dir,
    model="",
    provider="",
    thinking="",
    sampling=None,
    session_dir=None,
    session_id=None,
):
    bk = str(backend or "").strip().lower()
    if bk == "pi":
        cmd = ["pi", "--mode", "json"]
        if provider:
            cmd.extend(["--provider", provider])
        if model:
            cmd.extend(["--model", model])
        if thinking:
            if thinking not in VALID_THINKING:
                raise ValueError(f"Unsupported thinking level: {thinking!r}")
            cmd.extend(["--thinking", thinking])
        if session_dir:
            cmd.extend(["--session-dir", str(session_dir)])
        if session_id:
            cmd.extend(["--session-id", sanitize_pi_session_id(session_id)])
        cmd.append(prompt)
        return cmd
    if bk == "codex":
        cmd = [
            "codex", "exec", "--json", "--skip-git-repo-check",
            "--dangerously-bypass-approvals-and-sandbox", "-c", 'approval_policy="never"',
        ]
        if model:
            cmd.extend(["-m", model])
        if thinking and thinking not in ("off", "none"):
            effort_map = {"minimal": "low", "low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "xhigh"}
            mapped = effort_map.get(thinking)
            if mapped:
                cmd.extend(["-c", f'model_reasoning_effort="{mapped}"'])
        cmd.append(prompt)
        return cmd
    if bk == "claude":
        cmd = [
            "claude", "-p", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--dangerously-skip-permissions",
        ]
        if model:
            cmd.extend(["--model", model])
        cmd.append(prompt)
        return cmd
    if bk == "agy":
        cmd = [
            "agy", "-p", prompt, "--output-format", "stream-json",
            "--mode", "auto", "--dangerously-skip-permissions",
        ]
        if model:
            cmd.extend(["--model", model])
        if thinking:
            effort_map = {"off": "none", "minimal": "low", "low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "max"}
            mapped = effort_map.get(thinking)
            if mapped:
                cmd.extend(["--effort", mapped])
        return cmd
    if bk == "gemini":
        cmd = ["gemini", "-p", prompt, "--output-format", "stream-json", "--yolo", "--skip-trust"]
        if model:
            cmd.extend(["-m", model])
        return cmd
    raise ValueError(f"Unsupported backend: {backend!r} (supported: {', '.join(SUPPORTED_BACKENDS)})")


_CONN_TEST_PROMPT = (
    "Connection test: do NOT run any tools, shell commands, or edit any files. "
    "Reply with ONLY the single word: PONG"
)


def _kill_process_group(proc, grace_s=1.0):
    if not proc or proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
    except Exception:
        pgid = None
    try:
        if pgid is not None:
            os.killpg(pgid, signal.SIGTERM)
        else:
            proc.terminate()
    except OSError:
        return
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.05)
    if proc.poll() is None:
        try:
            if pgid is not None:
                os.killpg(pgid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass


def test_engine_connection(
    backend,
    model="",
    provider="",
    thinking="",
    sampling=None,
    timeout_s=45.0,
):
    """Run a fast, side-effect-free live ping against the configured CLI + model before launching."""
    bk = str(backend or "").strip().lower()
    if bk not in SUPPORTED_BACKENDS:
        raise ValueError(f"Unsupported backend: {bk!r} (supported: {', '.join(SUPPORTED_BACKENDS)})")
    mod = str(model or "").strip()
    prov = str(provider or "").strip()
    think = str(thinking or "").strip().lower()
    timeout_s = max(5.0, min(90.0, float(timeout_s or 45.0)))
    t0 = time.monotonic()

    if bk == "demo":
        return {
            "ok": True,
            "backend": "demo",
            "model": mod or "Demo Voxel Simulator",
            "provider": "",
            "thinking": think,
            "binary": "built-in",
            "latency_ms": max(1, int(round((time.monotonic() - t0) * 1000))),
            "reply": "PONG (demo simulator ready)",
            "usage": {"output": 1, "input": 1, "cache": 0},
            "error": "",
            "exit_code": 0,
        }

    sp = _cli_search_path()
    binary = shutil.which(bk, path=sp)
    if not binary:
        return {
            "ok": False,
            "backend": bk,
            "model": mod,
            "provider": prov,
            "thinking": think,
            "binary": "",
            "latency_ms": int(round((time.monotonic() - t0) * 1000)),
            "reply": "",
            "usage": None,
            "error": f"{bk} CLI not found on PATH",
            "exit_code": 127,
        }

    if bk == "pi" and think and think not in VALID_THINKING:
        return {
            "ok": False,
            "backend": bk,
            "model": mod,
            "provider": prov,
            "thinking": think,
            "binary": binary,
            "latency_ms": int(round((time.monotonic() - t0) * 1000)),
            "reply": "",
            "usage": None,
            "error": f"Unsupported thinking level for pi: {think!r}",
            "exit_code": 2,
        }

    world_stub = {"id": "connection-test", "title": "Connection Test"}
    samp = sampling if isinstance(sampling, dict) else {}
    env = dict(os.environ)
    env["PATH"] = sp
    if mod:
        env["VOXEL_MODEL"] = mod
    if think:
        env["VOXEL_THINKING"] = think
        env["VOXEL_EFFORT"] = think
    if samp.get("temperature") is not None:
        env["VOXEL_TEMPERATURE"] = str(samp["temperature"])
    if samp.get("top_p") is not None:
        env["VOXEL_TOP_P"] = str(samp["top_p"])
    if samp.get("top_k") is not None:
        env["VOXEL_TOP_K"] = str(samp["top_k"])

    reply_chunks = []
    error_msgs = []
    raw_lines = []
    usage = None
    timed_out = False
    exit_code = None

    with tempfile.TemporaryDirectory(prefix="voxel-conn-test-") as tmp_dir:
        cmd = build_command(
            bk,
            _CONN_TEST_PROMPT,
            world_stub,
            ROOT,
            model=mod,
            provider=prov,
            thinking=think,
            sampling=samp or None,
            session_dir=tmp_dir,
        )
        proc = subprocess.Popen(
            cmd,
            cwd=tmp_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )

        def _drain():
            nonlocal usage
            assert proc.stdout is not None
            try:
                for raw_line in proc.stdout:
                    s = raw_line.strip()
                    if s:
                        raw_lines.append(s[:400])
                    ev = parse_stream_event(raw_line, json_only=True)
                    if ev.get("error"):
                        error_msgs.append(str(ev["error"]).strip())
                    elif ev["kind"] == "error" and ev["text"]:
                        error_msgs.append(ev["text"].strip())
                    elif ev["kind"] == "delta" and ev["text"]:
                        reply_chunks.append(ev["text"])
                    if ev.get("usage"):
                        usage = ev["usage"]
            finally:
                try:
                    proc.stdout.close()
                except Exception:
                    pass

        reader = threading.Thread(target=_drain, daemon=True)
        reader.start()
        try:
            exit_code = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_process_group(proc, grace_s=1.0)
            exit_code = proc.poll()
        reader.join(timeout=2.0)

    latency_ms = int(round((time.monotonic() - t0) * 1000))
    reply_text = "".join(reply_chunks).strip()
    if len(reply_text) > 160:
        reply_text = reply_text[:157] + "…"

    err_text = ""
    if timed_out:
        err_text = f"Timed out after {int(round(timeout_s))}s waiting for {bk} response"
    elif error_msgs:
        err_text = error_msgs[-1][:300]
    elif exit_code != 0:
        diag = ""
        for ln in reversed(raw_lines):
            low = ln.lower()
            if any(k in low for k in ("error", "invalid", "not supported", "not found", "unauthorized", "denied", "failed", "exception")):
                diag = ln
                break
        if not diag and raw_lines:
            diag = raw_lines[-1]
        err_text = diag[:300] if diag else f"{bk} exited with code {exit_code}"

    ok = (not timed_out) and (exit_code == 0) and (not error_msgs)
    return {
        "ok": ok,
        "backend": bk,
        "model": mod,
        "provider": prov,
        "thinking": think,
        "binary": binary,
        "latency_ms": latency_ms,
        "reply": reply_text or ("OK" if ok else ""),
        "usage": usage,
        "error": err_text,
        "exit_code": exit_code,
    }


def _safe_int(val):
    if isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    return 0


def _usage_from_dict(u):
    if not isinstance(u, dict):
        return None
    out = (
        _safe_int(u.get("output_tokens"))
        or _safe_int(u.get("completion_tokens"))
        or _safe_int(u.get("output"))
    )
    # Include reasoning/thinking output tokens if reported separately and output is 0
    if not out:
        out = _safe_int(u.get("reasoning_output_tokens")) or _safe_int(u.get("thinking_tokens"))
    inp = (
        _safe_int(u.get("input_tokens"))
        or _safe_int(u.get("prompt_tokens"))
        or _safe_int(u.get("input"))
    )
    cache_write = (
        _safe_int(u.get("cache_creation_input_tokens"))
        or _safe_int(u.get("cache_write_input_tokens"))
        or _safe_int(u.get("cacheWrite"))
    )
    # Prompt-cache write tokens (Anthropic / Bedrock / Vertex) are uncached tokens freshly prefilled
    uncached_inp = inp + cache_write
    cache = (
        _safe_int(u.get("cache_read_tokens"))
        or _safe_int(u.get("cache_read_input_tokens"))
        or _safe_int(u.get("cached_input_tokens"))
        or _safe_int(u.get("cacheRead"))
    )
    # OpenAI / Codex reports `input_tokens` inclusive of `cached_input_tokens`
    if "cached_input_tokens" in u and cache and inp >= cache:
        uncached_inp = max(0, inp - cache) + cache_write
    if out or uncached_inp or cache:
        return {"output": out, "input": uncached_inp, "cache": cache}
    return None


def parse_stream_event(raw_line, *, json_only=False):
    """Parse one stdout line (JSONL or plain text) into a structured event dict.

    Returns:
      {
        "kind": "delta" | "usage" | "log" | "turn_start" | "ignore",
        "text": str,           # display text (or incremental delta chunk when kind == 'delta')
        "delta_chars": int,    # incremental assistant-generated chars (ONLY for kind == 'delta')
        "usage": dict | None,  # {"output", "input", "cache"} ONLY on authoritative response events
        "scope": "turn" | "cumulative",
        "msg_id": str | None,
      }
    """
    line = raw_line.rstrip("\r\n")
    if not line:
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if not line.startswith("{"):
        if line.startswith("Reading additional input from stdin.") or line.startswith("WARNING: proceeding, even though we could not create PATH aliases:"):
            return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        if json_only:
            return {"kind": "log", "text": line, "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        return {
            "kind": "delta",
            "text": line + "\n",
            "delta_chars": len(line),
            "usage": None,
            "scope": "turn",
            "msg_id": None,
        }

    try:
        obj = json.loads(line)
    except Exception:
        if json_only:
            return {"kind": "log", "text": line, "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        return {
            "kind": "delta",
            "text": line + "\n",
            "delta_chars": len(line),
            "usage": None,
            "scope": "turn",
            "msg_id": None,
        }
    if not isinstance(obj, dict):
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    ev_type = str(obj.get("type") or obj.get("event") or "")

    # ---------------- Pi (--mode json) events ----------------
    if ev_type == "turn_start":
        # Emitted immediately before the LLM HTTP request (captures full TTFT/prefill even on
        # providers or proxies that hold HTTP headers / message_start until prefill completes).
        return {
            "kind": "turn_start",
            "turn_source": "turn",
            "text": "",
            "delta_chars": 0,
            "usage": None,
            "scope": "turn",
            "msg_id": None,
        }

    if ev_type == "message_start":
        msg = obj.get("message") or {}
        if msg.get("role") == "assistant":
            return {
                "kind": "turn_start",
                "turn_source": "message",
                "text": "",
                "delta_chars": 0,
                "usage": None,
                "scope": "turn",
                "msg_id": None,
            }
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type == "message_update":
        ame = obj.get("assistantMessageEvent")
        if isinstance(ame, dict):
            ame_type = str(ame.get("type") or "")
            if ame_type.endswith("_delta"):
                chunk = ame.get("delta") if isinstance(ame.get("delta"), str) else ""
                if chunk:
                    display = (
                        chunk.replace("\\n", "\n").replace("\\t", "  ")
                        if "toolcall" in ame_type or "arg" in ame_type
                        else chunk
                    )
                    return {
                        "kind": "delta",
                        "text": display,
                        "delta_chars": len(chunk),
                        "usage": None,
                        "scope": "turn",
                        "msg_id": None,
                    }
            if ame_type == "toolcall_start":
                tc = ame.get("partial") or {}
                name = ame.get("toolName") or tc.get("name") or ""
                if name:
                    return {
                        "kind": "log",
                        "text": f"[tool] {name}",
                        "delta_chars": 0,
                        "usage": None,
                        "scope": "turn",
                        "msg_id": None,
                        "first_token": True,
                    }
                return {
                    "kind": "ignore",
                    "text": "",
                    "delta_chars": 0,
                    "usage": None,
                    "scope": "turn",
                    "msg_id": None,
                    "first_token": True,
                }
            if ame_type in ("text_start", "thinking_start"):
                return {
                    "kind": "ignore",
                    "text": "",
                    "delta_chars": 0,
                    "usage": None,
                    "scope": "turn",
                    "msg_id": None,
                    "first_token": True,
                }
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type == "message_end":
        msg = obj.get("message") or {}
        role = msg.get("role")
        if role == "assistant":
            u = _usage_from_dict(msg.get("usage"))
            mid = str(msg.get("id") or msg.get("timestamp") or "") or None
            stop_reason = str(msg.get("stopReason") or msg.get("stop_reason") or "").strip().lower()
            err_raw = msg.get("errorMessage") or msg.get("error") or ""
            if isinstance(err_raw, dict):
                err_msg = str(err_raw.get("message") or err_raw.get("error") or "").strip()
            else:
                err_msg = str(err_raw).strip()
            if stop_reason in ("error", "aborted") or err_msg:
                final_err = err_msg or f"assistant stopped ({stop_reason})"
                return {
                    "kind": "usage",
                    "text": f"[error] {final_err}",
                    "delta_chars": 0,
                    "usage": u,
                    "scope": "turn",
                    "msg_id": mid,
                    "error": final_err,
                    "stop_reason": stop_reason or "error",
                }
            return {
                "kind": "usage",
                "text": "",
                "delta_chars": 0,
                "usage": u,
                "scope": "turn",
                "msg_id": mid,
                "error": "",
                "stop_reason": stop_reason,
            }
        if role == "toolResult":
            tool_name = msg.get("toolName") or "tool"
            status = "error" if msg.get("isError") else "ok"
            return {"kind": "log", "text": f"[tool:{status}] {tool_name}", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type == "error":
        err_raw = obj.get("errorMessage") or obj.get("message") or obj.get("error") or "agent error"
        if isinstance(err_raw, dict):
            err_msg = str(err_raw.get("message") or err_raw.get("error") or "agent error").strip()
        else:
            err_msg = str(err_raw).strip() or "agent error"
        return {
            "kind": "log",
            "text": f"[error] {err_msg}",
            "delta_chars": 0,
            "usage": None,
            "scope": "turn",
            "msg_id": None,
            "error": err_msg,
            "stop_reason": "error",
        }

    if ev_type == "tool_execution_start":
        tool_name = obj.get("toolName") or obj.get("tool") or "tool"
        args = obj.get("args") if isinstance(obj.get("args"), dict) else {}
        hint = args.get("path") or args.get("file_path") or args.get("command") or ""
        hint_s = f" {str(hint)[:90]}" if hint else ""
        return {"kind": "log", "text": f"[tool] {tool_name}{hint_s}", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type in ("turn_end", "agent_end"):
        # Never double-count usage already committed by message_end; only clear stale turn timers
        return {"kind": "turn_end", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type in ("agent_start", "tool_execution_update", "tool_execution_end"):
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    # ---------------- Anthropic / Claude stream-json events ----------------
    if ev_type == "content_block_delta" and isinstance(obj.get("delta"), dict):
        d = obj["delta"]
        chunk = d.get("text") or d.get("thinking") or d.get("partial_json") or ""
        if isinstance(chunk, str) and chunk:
            display = chunk if not d.get("partial_json") else ""
            return {"kind": "delta", "text": display, "delta_chars": len(chunk), "usage": None, "scope": "turn", "msg_id": None}
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type == "assistant" and isinstance(obj.get("message"), dict):
        msg = obj["message"]
        u = _usage_from_dict(msg.get("usage"))
        mid = str(msg.get("id") or "") or None
        text_parts = []
        for item in msg.get("content") or []:
            if isinstance(item, dict):
                if item.get("type") == "text" and item.get("text"):
                    text_parts.append(item["text"])
                elif item.get("type") == "tool_use" and item.get("name"):
                    text_parts.append(f"[tool] {item['name']}")
        return {
            "kind": "usage" if u else "log",
            "text": "\n".join(text_parts),
            "delta_chars": 0,
            "usage": u,
            "scope": "turn",
            "msg_id": mid,
        }

    if ev_type == "result":
        res_obj = obj.get("result") if isinstance(obj.get("result"), dict) else {}
        u = _usage_from_dict(obj.get("usage") or res_obj.get("usage"))
        res_status = str(res_obj.get("status") or "").strip().upper()
        is_err = bool(obj.get("is_error")) or res_status in ("ERROR", "FAILED", "CANCELLED") or bool(res_obj.get("error"))
        if is_err:
            err_raw = res_obj.get("error") or obj.get("error") or (obj.get("result") if isinstance(obj.get("result"), str) else "") or f"agent returned {res_status or 'error'}"
            err_msg = str(err_raw).strip()
            return {
                "kind": "usage" if u else "log",
                "text": f"[error] {err_msg}",
                "delta_chars": 0,
                "usage": u,
                "scope": "cumulative",
                "msg_id": None,
                "error": err_msg,
                "stop_reason": "error",
            }
        return {"kind": "usage" if u else "ignore", "text": "", "delta_chars": 0, "usage": u, "scope": "cumulative", "msg_id": None}

    # ---------------- Antigravity (agy --output-format stream-json) events ----------------
    if ev_type == "init" and isinstance(obj.get("init"), dict):
        init_obj = obj["init"]
        mod = str(init_obj.get("model") or "").strip()
        lbl = f"[agy] session started ({mod})" if mod else "[agy] session started"
        return {"kind": "log", "text": lbl, "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type == "step_update" and isinstance(obj.get("step_update"), dict):
        su = obj["step_update"]
        stype = str(su.get("step_type") or "").strip().lower()
        state = str(su.get("state") or "").strip().upper()
        step_idx = su.get("step_index")
        mid = f"agy-step-{step_idx}" if step_idx is not None else None
        if stype == "user_input":
            return {
                "kind": "turn_start",
                "turn_source": "turn",
                "text": "",
                "delta_chars": 0,
                "usage": None,
                "scope": "turn",
                "msg_id": None,
            }
        if stype in ("agent_response", "planner_response", "assistant"):
            u = _usage_from_dict(su.get("usage"))
            td = su.get("text_delta") if isinstance(su.get("text_delta"), str) else ""
            thd = su.get("thinking_delta") if isinstance(su.get("thinking_delta"), str) else ""
            if state == "DONE" and u:
                return {
                    "kind": "usage",
                    "text": td,
                    "delta_chars": len(td),
                    "usage": u,
                    "scope": "turn",
                    "msg_id": mid,
                    "first_token": True,
                }
            chunk = td or thd
            if chunk:
                return {
                    "kind": "delta",
                    "text": chunk,
                    "delta_chars": len(chunk),
                    "usage": None,
                    "scope": "turn",
                    "msg_id": mid,
                    "first_token": True,
                }
            return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        if stype == "tool" or su.get("tool_name"):
            tinfo = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
            tname = str(su.get("tool_name") or tinfo.get("name") or "tool")
            params = tinfo.get("parameters") if isinstance(tinfo.get("parameters"), dict) else {}
            hint = (
                params.get("CommandLine")
                or params.get("Path")
                or params.get("TargetFile")
                or params.get("FilePath")
                or params.get("path")
                or params.get("command")
                or ""
            )
            if state == "ACTIVE":
                hint_s = f" {str(hint)[:100]}" if hint else ""
                return {
                    "kind": "log",
                    "text": f"[tool] {tname}{hint_s}",
                    "delta_chars": 0,
                    "usage": None,
                    "scope": "turn",
                    "msg_id": None,
                    "first_token": True,
                }
            if state == "DONE":
                status = "error" if tinfo.get("error") else "ok"
                return {
                    "kind": "log",
                    "text": f"[tool:{status}] {tname}",
                    "delta_chars": 0,
                    "usage": None,
                    "scope": "turn",
                    "msg_id": None,
                }
            return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        if su.get("error") or stype == "error":
            err_msg = str(su.get("error") or "agy step error").strip()
            return {
                "kind": "log",
                "text": f"[error] {err_msg}",
                "delta_chars": 0,
                "usage": None,
                "scope": "turn",
                "msg_id": mid,
                "error": err_msg,
                "stop_reason": "error",
            }
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    # ---------------- Codex / OpenAI / Agy JSONL events ----------------
    if ev_type == "thread.started":
        return {"kind": "log", "text": "[codex] session started", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type == "turn.started":
        return {
            "kind": "turn_start",
            "turn_source": "turn",
            "text": "",
            "delta_chars": 0,
            "usage": None,
            "scope": "turn",
            "msg_id": None,
        }

    if ev_type == "turn.failed":
        err_obj = obj.get("error")
        err_msg = (
            str(err_obj.get("message") or err_obj.get("error") or "codex turn failed").strip()
            if isinstance(err_obj, dict)
            else str(err_obj or obj.get("message") or "codex turn failed").strip()
        )
        return {
            "kind": "log",
            "text": f"[error] {err_msg}",
            "delta_chars": 0,
            "usage": None,
            "scope": "turn",
            "msg_id": None,
            "error": err_msg,
            "stop_reason": "error",
        }

    if ev_type in ("item.started", "item.updated", "item.completed") and isinstance(obj.get("item"), dict):
        item = obj["item"]
        itype = str(item.get("type") or "").strip().lower()
        if itype in ("agent_message", "message"):
            txt = str(item.get("text") or "")
            if txt and ev_type in ("item.completed", "item.updated"):
                return {
                    "kind": "delta",
                    "text": txt + ("\n" if not txt.endswith("\n") else ""),
                    "delta_chars": len(txt),
                    "usage": None,
                    "scope": "turn",
                    "msg_id": str(item.get("id") or "") or None,
                    "first_token": True,
                }
            return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        if itype == "reasoning":
            txt = str(item.get("text") or "").strip()
            if txt and ev_type == "item.completed":
                snippet = txt.splitlines()[0][:140]
                return {
                    "kind": "log",
                    "text": f"// {snippet}",
                    "delta_chars": 0,
                    "usage": None,
                    "scope": "turn",
                    "msg_id": None,
                    "first_token": True,
                }
            return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None, "first_token": True}
        if itype == "command_execution":
            cmd_s = str(item.get("command") or "").strip()
            if ev_type == "item.started":
                return {
                    "kind": "log",
                    "text": f"[tool] bash {cmd_s[:110]}",
                    "delta_chars": 0,
                    "usage": None,
                    "scope": "turn",
                    "msg_id": None,
                    "first_token": True,
                }
            if ev_type == "item.completed":
                exit_c = item.get("exit_code")
                st = "ok" if exit_c in (0, None) else f"exit {exit_c}"
                return {
                    "kind": "log",
                    "text": f"[tool:{st}] {cmd_s[:90]}",
                    "delta_chars": 0,
                    "usage": None,
                    "scope": "turn",
                    "msg_id": None,
                }
            return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        if itype == "file_change":
            changes = item.get("changes") if isinstance(item.get("changes"), list) else []
            paths = [str(c.get("path") or "") for c in changes if isinstance(c, dict) and c.get("path")]
            if ev_type == "item.completed" and paths:
                return {
                    "kind": "log",
                    "text": f"[tool] edit {', '.join(paths[:3])}",
                    "delta_chars": 0,
                    "usage": None,
                    "scope": "turn",
                    "msg_id": None,
                    "first_token": True,
                }
            return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        if itype in ("mcp_tool_call", "web_search", "todo_list"):
            lbl = str(item.get("tool") or item.get("query") or itype)[:90]
            if ev_type == "item.started":
                return {
                    "kind": "log",
                    "text": f"[tool] {lbl}",
                    "delta_chars": 0,
                    "usage": None,
                    "scope": "turn",
                    "msg_id": None,
                    "first_token": True,
                }
            return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if isinstance(obj.get("delta"), dict):
        d = obj["delta"]
        chunk = ""
        for k in ("text", "thinking", "partial_json", "content"):
            if isinstance(d.get(k), str) and d[k]:
                chunk = d[k]
                break
        u = _usage_from_dict(obj.get("usage"))
        if chunk:
            return {"kind": "delta", "text": chunk, "delta_chars": len(chunk), "usage": u, "scope": "turn", "msg_id": None}

    if ev_type in ("turn.completed", "response.completed"):
        u = _usage_from_dict(obj.get("usage") or (obj.get("response") or {}).get("usage"))
        return {"kind": "usage" if u else "ignore", "text": "", "delta_chars": 0, "usage": u, "scope": "turn", "msg_id": None}

    # Generic usage dictionary (e.g. Agy step/usage or custom JSONL)
    u = _usage_from_dict(obj.get("usage") or obj.get("token_usage") or obj.get("metrics"))
    if u:
        return {"kind": "usage", "text": "", "delta_chars": 0, "usage": u, "scope": "turn", "msg_id": None}

    # Generic display-only log line (do NOT count arbitrary event text as output tokens)
    tool = obj.get("tool") or obj.get("tool_name") or obj.get("name")
    if tool:
        return {"kind": "log", "text": f"[{ev_type or 'tool'}] {tool}", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
    for k in ("text", "content"):
        if isinstance(obj.get(k), str) and obj[k].strip():
            return {"kind": "delta", "text": obj[k], "delta_chars": len(obj[k]), "usage": None, "scope": "turn", "msg_id": None}
    return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}


def parse_stream_line(raw_line):
    """Legacy wrapper returning (display_text, usage_dict_or_none, est_tokens)."""
    ev = parse_stream_event(raw_line)
    est = (ev["delta_chars"] + 3) // 4 if ev["delta_chars"] else 0
    return ev["text"].rstrip("\n"), ev["usage"], est


class AgentSlot:
    def __init__(self, world):
        self.world = world
        self.id = world["id"]
        self.base_id = world.get("base_id") or world["id"]
        self.seed = world.get("seed")
        self.variant = world.get("variant")
        self.index = world["index"]
        self.title = world["title"]
        self.tag = world.get("tag", "Voxel")
        self.kind = str(world.get("kind") or "art").strip().lower()
        self.custom = bool(world.get("custom"))
        self.prompt = str(world.get("prompt") or "").strip() if self.custom else ""
        self.backend = str(world.get("backend") or "").strip().lower()
        self.model = str(world.get("model") or "").strip()
        self.provider = str(world.get("provider") or "").strip()
        self.thinking = str(world.get("thinking") or "").strip().lower()
        self.role = world.get("role") or "scene"  # scene | engine | coordinator
        self.coordinator_stage = "plan"  # plan | review (used when role == "coordinator")
        self.review_feedback = ""
        self.revision_round = 0
        self.status = "queued"  # queued | coding | paused | done | error | stopped
        self.started_at = None
        self.finished_at = None
        self.started_mono = None
        self.finished_mono = None
        self.paused_total_s = 0.0
        self.paused_since_mono = None
        self.manually_paused = False
        self.holds_slot = False
        self.in_flight = False
        self.slot_idx = 0
        self.resume_count = 0
        self.retry_count = 0
        self.session_gen = 0
        self.demo_step = 0
        self.demo_total_steps = 0
        self.output_tokens = 0
        self.committed_output_tokens = 0
        self.turn_est_tokens = 0
        self.turn_chars = 0
        self.chars_per_token = 4.0
        self.turn_started_mono = None
        self.turn_has_start_ts = False
        self.turn_first_delta_mono = None
        self.model_call_seconds = 0.0
        self.decode_seconds = 0.0
        self.prefill_seconds = 0.0
        self.prefill_input_tokens = 0
        self.prefill_intervals = []
        self.ttft_samples = []
        self.last_ttft_s = 0.0
        self.last_prefill_tok_s = 0.0
        self.call_durations = []
        self.seen_msg_ids = set()
        self.line_buf = ""
        self.input_tokens = 0
        self.cache_read_tokens = 0
        self.calls = 0
        self.passes = 0
        self.rendered_voxels = 0
        self.has_showcase = False
        self.archived_mean_ttft_s = None
        self.exit_code = None
        self.error = ""
        self.last_assistant_error = ""
        self.last_stop_reason = ""
        self.logs = collections.deque(maxlen=MAX_LOG_LINES)
        self.window = collections.deque()  # (mono_ts, delta_tokens)
        self.proc = None
        self.lock = threading.Lock()

    def record_tokens(self, delta_tokens, now_mono):
        if delta_tokens <= 0:
            return
        self.window.append((now_mono, float(delta_tokens)))
        cutoff = now_mono - ROLLING_WINDOW_S
        while self.window and self.window[0][0] < cutoff:
            self.window.popleft()

    def _reconcile_window(self, turn_start, turn_chars, actual_out, now_mono):
        """Reconcile rolling-window samples for a finished turn against authoritative provider tokens.

        Replaces this turn's estimated window entries with its true uniform average over the
        rolling-window overlap slice (distributed in 1s steps so it ages out smoothly without
        amplifying a bursty tail or spiking peak tok/s).
        """
        cutoff = now_mono - ROLLING_WINDOW_S
        while self.window and self.window[0][0] < cutoff:
            self.window.popleft()
        if actual_out <= 0:
            return

        # Calibrate per-agent chars_per_token from authoritative completed turns
        if turn_chars >= 80 and actual_out >= 20:
            obs_cpt = max(1.4, min(6.0, float(turn_chars) / float(actual_out)))
            self.chars_per_token = 0.65 * self.chars_per_token + 0.35 * obs_cpt

        effective_start = turn_start if turn_start is not None else (self.started_mono or now_mono)
        turn_dur = max(1.0, now_mono - effective_start)
        win_start = max(effective_start, cutoff)
        overlap_s = max(0.0, min(ROLLING_WINDOW_S, now_mono - win_start))
        if overlap_s <= 0.0:
            overlap_s = min(ROLLING_WINDOW_S, turn_dur)
            win_start = max(cutoff, now_mono - overlap_s)
        expected_in_window = actual_out * (overlap_s / turn_dur)

        # Strip uncalibrated estimates from this turn and insert smooth uniform slices
        if turn_start is not None:
            other = collections.deque((ts, tok) for ts, tok in self.window if ts < turn_start)
        else:
            other = collections.deque(self.window)
        buckets = max(1, int(round(overlap_s)))
        per_bucket = expected_in_window / float(buckets)
        for i in range(buckets):
            ts = win_start + overlap_s * ((i + 1) / float(buckets))
            if ts >= cutoff:
                other.append((ts, per_bucket))
        self.window = other

    def _bank_in_flight_turn_locked(self, now_mono):
        """Bank already-streamed tokens and model/decode time from an interrupted turn
        so output_tokens and mean_tok_s never drop backwards across pause/resume or aborts.
        """
        if self.turn_est_tokens > 0:
            self.committed_output_tokens += self.turn_est_tokens
        self.output_tokens = self.committed_output_tokens
        if self.turn_started_mono is not None:
            call_dur = max(0.01, now_mono - self.turn_started_mono)
            self.model_call_seconds += call_dur
            dec_dur = max(0.01, now_mono - (self.turn_first_delta_mono or self.turn_started_mono))
            self.decode_seconds += dec_dur
        self.turn_est_tokens = 0
        self.turn_chars = 0
        self.turn_started_mono = None
        self.turn_has_start_ts = False
        self.turn_first_delta_mono = None

    def apply_stream_event(self, ev, now_mono):
        """Update token counters and rolling throughput accurately from a parsed stream event.

        Returns list of complete display lines ready to stream to the UI.
        """
        out_lines = []
        kind = ev["kind"]
        with self.lock:
            if self.status in ("stopped", "paused"):
                return out_lines
            if kind == "turn_start":
                if (
                    ev.get("turn_source") == "message"
                    and self.turn_started_mono is not None
                    and self.turn_first_delta_mono is None
                ):
                    # Preserve the earlier turn_start timestamp so providers that hold HTTP headers
                    # or SSE message_start until prefill completes still measure true TTFT.
                    self.turn_has_start_ts = True
                else:
                    if self.turn_est_tokens > 0:
                        self._bank_in_flight_turn_locked(now_mono)
                    self.turn_started_mono = now_mono
                    self.turn_has_start_ts = True
                    self.turn_first_delta_mono = None
                    self.turn_est_tokens = 0
                    self.turn_chars = 0
            elif kind == "turn_end":
                # Bank any un-committed streamed tokens and clear stale in-flight turn timers
                self._bank_in_flight_turn_locked(now_mono)
            elif kind == "delta":
                if self.turn_started_mono is None:
                    self.turn_started_mono = now_mono
                    self.turn_has_start_ts = False
                if self.turn_first_delta_mono is None:
                    self.turn_first_delta_mono = now_mono
                    if self.turn_has_start_ts:
                        self.last_ttft_s = round(max(0.01, now_mono - self.turn_started_mono), 2)
                chars = ev["delta_chars"]
                if chars > 0:
                    self.turn_chars += chars
                    new_est = int(self.turn_chars / self.chars_per_token)
                    est_delta = new_est - self.turn_est_tokens
                    if est_delta > 0:
                        self.turn_est_tokens = new_est
                        self.output_tokens = self.committed_output_tokens + self.turn_est_tokens
                        self.record_tokens(est_delta, now_mono)
                # Buffer streaming chunks into clean lines
                if ev["text"]:
                    self.line_buf += ev["text"]
                    while "\n" in self.line_buf:
                        ln, self.line_buf = self.line_buf.split("\n", 1)
                        if ln.strip():
                            out_lines.append(ln)
                    if len(self.line_buf) >= 120:
                        out_lines.append(self.line_buf)
                        self.line_buf = ""
            elif kind == "log":
                if ev.get("first_token") and self.turn_started_mono is not None and self.turn_first_delta_mono is None:
                    self.turn_first_delta_mono = now_mono
                    if self.turn_has_start_ts:
                        self.last_ttft_s = round(max(0.01, now_mono - self.turn_started_mono), 2)
                if self.line_buf.strip():
                    out_lines.append(self.line_buf)
                    self.line_buf = ""
                if ev["text"]:
                    out_lines.extend(ln for ln in ev["text"].splitlines() if ln.strip())
            elif ev.get("first_token"):
                if self.turn_started_mono is not None and self.turn_first_delta_mono is None:
                    self.turn_first_delta_mono = now_mono
                    if self.turn_has_start_ts:
                        self.last_ttft_s = round(max(0.01, now_mono - self.turn_started_mono), 2)

            # Track terminal provider/stream errors & stop_reason even when the agent CLI exits 0
            ev_sr = str(ev.get("stop_reason") or "").strip().lower()
            if kind == "usage" and ev_sr:
                self.last_stop_reason = ev_sr
            ev_err = str(ev.get("error") or "").strip()
            if ev_err:
                self.last_assistant_error = ev_err
                if self.line_buf.strip():
                    out_lines.append(self.line_buf)
                    self.line_buf = ""
                if ev.get("text") and kind == "usage":
                    out_lines.extend(ln for ln in ev["text"].splitlines() if ln.strip())
            elif kind == "usage" and ev.get("stop_reason") not in ("error", "aborted"):
                self.last_assistant_error = ""

            # Reconcile authoritative provider usage (per-turn or cumulative)
            u = ev.get("usage")
            if u:
                if self.line_buf.strip():
                    out_lines.append(self.line_buf)
                    self.line_buf = ""
                if ev.get("text") and kind == "usage" and not ev_err:
                    out_lines.extend(ln for ln in ev["text"].splitlines() if ln.strip())
                msg_id = ev.get("msg_id")
                is_dup = bool(msg_id and msg_id in self.seen_msg_ids)
                if msg_id:
                    self.seen_msg_ids.add(msg_id)
                if not is_dup:
                    scope = ev.get("scope", "turn")
                    if scope == "cumulative":
                        turn_chars = self.turn_chars
                        turn_start = self.turn_started_mono
                        turn_out = max(0, u["output"] - self.committed_output_tokens)
                        self.committed_output_tokens = max(self.committed_output_tokens, u["output"])
                        self.turn_est_tokens = 0
                        self.turn_chars = 0
                        self.output_tokens = self.committed_output_tokens
                        self._reconcile_window(turn_start, turn_chars, turn_out, now_mono)
                        if u["input"] > self.input_tokens:
                            self.input_tokens = u["input"]
                        if u["cache"] > self.cache_read_tokens:
                            self.cache_read_tokens = u["cache"]
                    else:
                        self.calls += 1
                        turn_chars = self.turn_chars
                        turn_start = self.turn_started_mono
                        first_delta = self.turn_first_delta_mono
                        turn_out = u["output"]
                        if turn_start is not None:
                            call_dur = max(0.01, now_mono - turn_start)
                            self.model_call_seconds += call_dur
                            self.call_durations.append(round(call_dur, 3))
                            dec_dur = max(0.01, now_mono - (first_delta or turn_start))
                            self.decode_seconds += dec_dur
                            if self.turn_has_start_ts and first_delta is not None:
                                ttft = max(0.01, first_delta - turn_start)
                                self.ttft_samples.append(round(ttft, 3))
                                self.last_ttft_s = round(ttft, 2)
                                if u["input"] > 0:
                                    self.prefill_seconds += ttft
                                    self.prefill_input_tokens += u["input"]
                                    self.prefill_intervals.append((turn_start, turn_start + ttft, u["input"]))
                                    self.last_prefill_tok_s = round(u["input"] / ttft, 1)
                        self.committed_output_tokens += turn_out
                        self.turn_est_tokens = 0
                        self.turn_chars = 0
                        self.output_tokens = self.committed_output_tokens
                        self._reconcile_window(turn_start, turn_chars, turn_out, now_mono)
                        self.input_tokens += u["input"]
                        self.cache_read_tokens += u["cache"]
                    self.turn_started_mono = None
                    self.turn_has_start_ts = False
                    self.turn_first_delta_mono = None
            elif kind == "usage":
                # Turn ended with zero usage (e.g. provider error/abort): preserve already-streamed tokens
                self._bank_in_flight_turn_locked(now_mono)

            for ln in out_lines:
                if (ln.startswith("[tool]") or ln.startswith("[preview]") or ln.startswith("[verify]")) and (
                    "preview.py" in ln or "verify.py" in ln
                ):
                    self.passes += 1
        return out_lines

    def live_tok_s(self, now_mono=None):
        now_mono = now_mono or time.monotonic()
        with self.lock:
            if self.status != "coding":
                return 0.0
            cutoff = now_mono - ROLLING_WINDOW_S
            while self.window and self.window[0][0] < cutoff:
                self.window.popleft()
            if not self.window:
                return 0.0
            if self.turn_started_mono is not None:
                prev_tok = 0.0
                cur_tok = 0.0
                for ts, tok in self.window:
                    if ts < self.turn_started_mono:
                        prev_tok += tok
                    else:
                        cur_tok += tok
                turn_elapsed = max(1.0, now_mono - self.turn_started_mono)
                cur_overlap = min(ROLLING_WINDOW_S, turn_elapsed)
                # Bound in-flight turn tokens to the turn's own average rate so server-buffered
                # toolcall_delta / reasoning flushes cannot spike tok/s before message_end.
                max_cur_tok = self.turn_est_tokens * (cur_overlap / turn_elapsed)
                total = prev_tok + min(cur_tok, max_cur_tok)
            else:
                total = sum(tok for _, tok in self.window)
            span = max(1.0, min(ROLLING_WINDOW_S, now_mono - (self.started_mono or now_mono)))
            return round(total / span, 1)

    def elapsed_s(self, now_mono=None):
        if self.started_mono is None:
            return 0.0
        ref = now_mono or time.monotonic()
        end = self.finished_mono if self.finished_mono is not None else ref
        paused_cur = max(0.0, ref - self.paused_since_mono) if self.paused_since_mono is not None else 0.0
        return round(max(0.0, end - self.started_mono - self.paused_total_s - paused_cur), 1)

    def to_dict(self, include_logs=False, now_mono=None):
        now_mono = now_mono or time.monotonic()
        with self.lock:
            total_prompt = self.input_tokens + self.cache_read_tokens
            cache_hit = round(self.cache_read_tokens / total_prompt, 4) if total_prompt else 0.0
            in_flight_model = (
                max(0.0, now_mono - self.turn_started_mono)
                if (self.status == "coding" and self.turn_started_mono is not None)
                else 0.0
            )
            in_flight_decode = (
                max(0.0, now_mono - self.turn_first_delta_mono)
                if (self.status == "coding" and self.turn_first_delta_mono is not None)
                else 0.0
            )
            model_s = self.model_call_seconds + in_flight_model
            decode_s = self.decode_seconds + in_flight_decode
            is_prefilling = bool(
                self.status == "coding"
                and self.turn_started_mono is not None
                and self.turn_first_delta_mono is None
            )
            live_prefill_s = round(max(0.0, now_mono - self.turn_started_mono), 1) if is_prefilling else 0.0
            mean_ttft_s = (
                round(sum(self.ttft_samples) / len(self.ttft_samples), 2)
                if self.ttft_samples
                else (round(float(self.archived_mean_ttft_s), 2) if self.archived_mean_ttft_s else 0.0)
            )
            prefill_tok_s = (
                round(self.prefill_input_tokens / self.prefill_seconds, 1)
                if (self.prefill_seconds > 0.0 and self.prefill_input_tokens > 0)
                else 0.0
            )
            d = {
                "id": self.id,
                "base_id": self.base_id,
                "seed": self.seed,
                "variant": self.variant,
                "index": self.index,
                "title": self.title,
                "tag": self.tag,
                "kind": self.kind,
                "custom": self.custom,
                "prompt": self.prompt,
                "backend": self.backend,
                "engine_label": ENGINE_LABELS.get(self.backend, self.backend) if self.backend else "",
                "model": self.model,
                "provider": self.provider,
                "thinking": self.thinking,
                "role": self.role,
                "status": self.status,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "elapsed_s": self.elapsed_s(now_mono),
                "model_call_s": round(model_s, 2),
                "decode_s": round(decode_s, 2),
                "model_tok_s": round(self.output_tokens / model_s, 1) if model_s > 0.2 else 0.0,
                "prefilling": is_prefilling,
                "live_prefill_s": live_prefill_s,
                "prefill_s": round(self.prefill_seconds, 2),
                "prefill_input_tokens": self.prefill_input_tokens,
                "prefill_tok_s": prefill_tok_s,
                "last_prefill_tok_s": self.last_prefill_tok_s,
                "mean_ttft_s": mean_ttft_s,
                "last_ttft_s": self.last_ttft_s,
                "output_tokens": self.output_tokens,
                "input_tokens": self.input_tokens,
                "cache_read_tokens": self.cache_read_tokens,
                "cache_hit_ratio": cache_hit,
                "calls": self.calls,
                "passes": self.passes,
                "rendered_voxels": self.rendered_voxels,
                "has_showcase": self.has_showcase,
                "resume_count": self.resume_count,
                "retry_count": self.retry_count,
                "tok_s": 0.0,
                "exit_code": self.exit_code,
                "error": self.error,
            }
            if include_logs:
                d["logs"] = list(self.logs)
        d["tok_s"] = self.live_tok_s(now_mono)
        return d


class ArenaManager:
    def __init__(
        self,
        root=ROOT,
        pi_models_path=None,
        session_id="session-1",
        session_name="Session 1",
        event_sink=None,
        run_dir_lock=None,
        index_lock=None,
    ):
        self.root = Path(root)
        self.pi_models_path = pi_models_path
        self.session_id = str(session_id or "session-1")
        self.session_name = str(session_name or self.session_id)
        self._event_sink = event_sink
        self._run_dir_lock = run_dir_lock
        self._index_lock = index_lock
        self._closed = threading.Event()
        self.lock = threading.RLock()
        self._work_cond = threading.Condition(self.lock)
        self._work_queue = collections.deque()
        self._active_workers = 0
        self._coding_scene_workers = 0
        self._run_seq = 0
        self.run_id = ""
        self.run_dir = None
        self.model = ""
        self.explicit_model = ""
        self.is_multi_engine = False
        self.is_demo_run = False
        self.export_model = ""
        self.provider = ""
        self.thinking = ""
        self.hardware = ""
        self.backend = "pi"
        self.mode = "fixed-engine"
        self.track = catalog.DEFAULT_TRACK
        self.custom_prompt = ""
        self.custom_title = ""
        self.custom_kind = "art"
        self.iso_size = 72
        self.prompt_style = catalog.DEFAULT_PROMPT_STYLE
        self.sampling = {}
        self.max_passes = DEFAULT_MAX_PASSES
        self.max_retries = DEFAULT_MAX_RETRIES
        self.retry_backoff_base_s = RETRY_BACKOFF_BASE_S
        self.retry_backoff_max_s = RETRY_BACKOFF_MAX_S
        self.retry_fresh_session_bytes = RETRY_FRESH_SESSION_BYTES
        self.parallel_agents = DEFAULT_PARALLEL
        self.auto_finalize = True
        self.phase = "idle"  # idle | engine | plan | scenes | review | revisions | done
        self._hybrid_pipeline_active = False
        self.hybrid_revisions_requested = 0
        self.coordinator_model = ""
        self.running = False
        self.paused = False
        self.paused_total_s = 0.0
        self.paused_since_mono = None
        self.stop_event = threading.Event()
        self.started_at = None
        self.started_mono = None
        self.finished_mono = None
        self.peak_tok_s = 0.0
        self.agg_samples = collections.deque(maxlen=PEAK_MEDIAN_WINDOW)
        self._last_peak_sample_mono = 0.0
        self.slots = []
        self.slots_by_id = {}
        self.history = collections.deque(maxlen=180)
        self.archived = False
        self.archived_prefill = None
        self.postproc = self._empty_postproc()
        self.postproc_proc = None
        self.subscribers = set()
        self.sub_lock = threading.Lock()
        self._ticker_thread = threading.Thread(target=self._ticker_loop, daemon=True)
        self._ticker_thread.start()

    @staticmethod
    def _empty_postproc():
        return {
            "status": "idle",  # idle | running | done | error
            "step": "",
            "step_index": 0,
            "step_total": 0,
            "steps": [],
            "log": "",
            "error": "",
            "artifacts": {
                "stats": False,
                "contact_sheet": False,
                "highlight_reel": False,
                "showcases": 0,
            },
        }

    def subscribe(self):
        q = queue.Queue(maxsize=500)
        with self.sub_lock:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q):
        with self.sub_lock:
            self.subscribers.discard(q)

    def broadcast(self, event, data):
        if isinstance(data, dict) and "session_id" not in data:
            data = {**data, "session_id": self.session_id}
        if self._event_sink is not None:
            self._event_sink(self.session_id, event, data)
            return
        payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        with self.sub_lock:
            dead = []
            for q in self.subscribers:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.subscribers.discard(q)

    def close(self, grace_s=1.5):
        self.stop_all(grace_s=grace_s)
        self._closed.set()

    def catalog_worlds(self):
        # Arena supports up to MAX_AGENTS (24) art worlds
        return catalog.load_catalog(self.root).get("worlds", [])[:MAX_AGENTS]

    def catalog_animations(self):
        return catalog.load_catalog(self.root).get("animations", [])[:MAX_AGENTS]

    def catalog_iso_worlds(self):
        return catalog.load_catalog(self.root).get("iso_worlds", [])[:MAX_AGENTS]

    def catalog_graphic_worlds(self):
        return catalog.load_catalog(self.root).get("graphic_worlds", [])[:MAX_AGENTS]

    def catalog_mix_worlds(self):
        cat = catalog.load_catalog(self.root)
        return (cat.get("mix_worlds_resolved") or catalog.resolve_mix_worlds(cat))[:MAX_AGENTS]

    def _is_scratch_target(self):
        if self.mode == "scratch":
            return True
        if self.track in ("poly", "mix") or self.custom_kind == "graphic":
            return True
        if self.run_dir and self.mode == "hybrid" and not (Path(self.run_dir) / "src" / "frame.html").is_file():
            return True
        return False

    def aggregate_snapshot(self, include_logs=False):
        now_mono = time.monotonic()
        with self.lock:
            slots = list(self.slots)
            run_id = self.run_id
            model = self.model
            export_model = self.export_model
            hardware = self.hardware
            backend = self.backend
            mode = self.mode
            prompt_style = self.prompt_style
            sampling = dict(self.sampling)
            running = self.running
            paused = self.paused
            paused_total_s = self.paused_total_s
            paused_since_mono = self.paused_since_mono
            parallel_agents = self.parallel_agents
            started_at = self.started_at
            started_mono = self.started_mono
            finished_mono = self.finished_mono
            history = list(self.history)

        agent_dicts = [s.to_dict(include_logs=include_logs, now_mono=now_mono) for s in slots]
        agg_tok_s = round(sum(a["tok_s"] for a in agent_dicts), 1)
        end_mono = finished_mono if finished_mono is not None else now_mono
        paused_cur = max(0.0, now_mono - paused_since_mono) if (paused and paused_since_mono is not None) else 0.0
        elapsed = (
            round(max(0.0, end_mono - started_mono - paused_total_s - paused_cur), 1)
            if started_mono is not None
            else 0.0
        )
        with self.lock:
            if running and not paused and agg_tok_s > 0.0:
                if backend == "demo":
                    self.agg_samples.append(agg_tok_s)
                    peak_candidate = agg_tok_s
                else:
                    if (now_mono - self._last_peak_sample_mono) >= PEAK_SAMPLE_INTERVAL_S:
                        self._last_peak_sample_mono = now_mono
                        self.agg_samples.append(agg_tok_s)
                    if elapsed >= PEAK_WARMUP_S and len(self.agg_samples) >= 5:
                        ordered = sorted(self.agg_samples)
                        peak_candidate = ordered[len(ordered) // 2]
                    else:
                        peak_candidate = 0.0
                if peak_candidate > self.peak_tok_s:
                    self.peak_tok_s = peak_candidate
            peak = self.peak_tok_s

        total_out = sum(a["output_tokens"] for a in agent_dicts)
        total_in = sum(a["input_tokens"] for a in agent_dicts)
        total_cache = sum(a["cache_read_tokens"] for a in agent_dicts)
        total_prompt = total_in + total_cache
        cache_hit = round(total_cache / total_prompt, 4) if total_prompt else 0.0
        total_prefill_s = 0.0
        total_prefill_in = 0
        all_ttfts = []
        all_prefill_intervals = []
        for s in slots:
            with s.lock:
                total_prefill_s += s.prefill_seconds
                total_prefill_in += s.prefill_input_tokens
                all_ttfts.extend(s.ttft_samples)
                all_prefill_intervals.extend(s.prefill_intervals)
        prefilling_agents = sum(1 for a in agent_dicts if a.get("prefilling"))
        max_live_prefill_s = round(max((a.get("live_prefill_s", 0.0) for a in agent_dicts), default=0.0), 1)
        mean_ttft_s = round(sum(all_ttfts) / len(all_ttfts), 2) if all_ttfts else 0.0
        prefill_tok_s = (
            round(total_prefill_in / total_prefill_s, 1)
            if (total_prefill_s > 0.0 and total_prefill_in > 0)
            else 0.0
        )
        pf_agg = compute_prefill_aggregates(
            all_prefill_intervals,
            now_mono,
            prefilling_agents=prefilling_agents,
            per_agent_prefill_tok_s=prefill_tok_s,
            window_s=ROLLING_WINDOW_S,
            active=bool(running and not paused),
        )
        if not all_prefill_intervals and isinstance(self.archived_prefill, dict):
            ap = self.archived_prefill
            if ap.get("peak_prefill_tok_s"):
                pf_agg["peak_prefill_tok_s"] = round(float(ap["peak_prefill_tok_s"]), 1)
            if ap.get("mean_prefill_tok_s"):
                pf_agg["mean_prefill_tok_s"] = round(float(ap["mean_prefill_tok_s"]), 1)
            if ap.get("prefill_wall_s"):
                pf_agg["prefill_wall_s"] = round(float(ap["prefill_wall_s"]), 2)
            if ap.get("prefill_tok_s") and prefill_tok_s == 0.0:
                prefill_tok_s = round(float(ap["prefill_tok_s"]), 1)
            if ap.get("mean_ttft_s") and mean_ttft_s == 0.0:
                mean_ttft_s = round(float(ap["mean_ttft_s"]), 2)
        scene_dicts = [a for a in agent_dicts if not _is_lead_role(a.get("role"))]
        active = sum(1 for a in agent_dicts if a["status"] == "coding")
        paused_agents = sum(1 for a in agent_dicts if a["status"] == "paused")
        queued = sum(1 for a in agent_dicts if a["status"] == "queued")
        done = sum(1 for a in scene_dicts if a["status"] == "done")
        errors = sum(1 for a in agent_dicts if a["status"] == "error")
        mean_tok_s = round(total_out / elapsed, 1) if elapsed > 0.5 else 0.0
        world_count = len(scene_dicts)
        effective_parallel = min(parallel_agents, world_count) if world_count else parallel_agents

        return {
            "session_id": self.session_id,
            "session_name": self.session_name,
            "run_id": run_id,
            "run_dir": str(self.run_dir) if self.run_dir else "",
            "model": model,
            "export_model": export_model,
            "display_model": export_model or model,
            "provider": self.provider,
            "thinking": self.thinking,
            "hardware": hardware,
            "backend": backend,
            "mode": mode,
            "track": self.track,
            "custom_prompt": self.custom_prompt,
            "custom_title": self.custom_title,
            "custom_kind": self.custom_kind,
            "iso_size": self.iso_size,
            "phase": self.phase,
            "hybrid_revisions_requested": self.hybrid_revisions_requested,
            "coordinator_model": self.coordinator_model,
            "prompt_style": prompt_style,
            "sampling": sampling,
            "max_passes": self.max_passes,
            "running": running,
            "paused": paused,
            "archived": self.archived,
            "read_only": self._is_example_run_dir(),
            "started_at": started_at,
            "elapsed_s": elapsed,
            "world_count": world_count,
            "parallel_agents": effective_parallel,
            "active_agents": active,
            "paused_agents": paused_agents,
            "prefilling_agents": prefilling_agents,
            "queued_agents": queued,
            "done_agents": done,
            "error_agents": errors,
            "agg_tok_s": agg_tok_s,
            "peak_tok_s": round(peak, 1),
            "mean_tok_s": mean_tok_s,
            "prefill_tok_s": prefill_tok_s,
            "agg_prefill_tok_s": pf_agg["agg_prefill_tok_s"],
            "peak_prefill_tok_s": pf_agg["peak_prefill_tok_s"],
            "mean_prefill_tok_s": pf_agg["mean_prefill_tok_s"],
            "prefill_wall_s": pf_agg["prefill_wall_s"],
            "mean_ttft_s": mean_ttft_s,
            "total_prefill_s": round(total_prefill_s, 2),
            "max_live_prefill_s": max_live_prefill_s,
            "total_output_tokens": total_out,
            "total_input_tokens": total_in,
            "total_prefill_tokens": total_prefill_in,
            "total_cache_tokens": total_cache,
            "cache_hit_ratio": cache_hit,
            "auto_finalize": self.auto_finalize,
            "postproc": dict(self.postproc),
            "history": history,
            "agents": agent_dicts,
        }

    def summary_dict(self):
        snap = self.aggregate_snapshot(include_logs=False)
        return {
            "session_id": snap["session_id"],
            "session_name": snap["session_name"],
            "run_id": snap["run_id"],
            "model": snap["model"],
            "export_model": snap["export_model"],
            "display_model": snap["display_model"],
            "provider": snap["provider"],
            "thinking": snap["thinking"],
            "backend": snap["backend"],
            "mode": snap["mode"],
            "track": snap["track"],
            "phase": snap["phase"],
            "prompt_style": snap["prompt_style"],
            "running": snap["running"],
            "paused": snap["paused"],
            "world_count": snap["world_count"],
            "parallel_agents": snap["parallel_agents"],
            "active_agents": snap["active_agents"],
            "paused_agents": snap["paused_agents"],
            "queued_agents": snap["queued_agents"],
            "done_agents": snap["done_agents"],
            "error_agents": snap["error_agents"],
            "agg_tok_s": snap["agg_tok_s"],
            "peak_tok_s": snap["peak_tok_s"],
            "mean_tok_s": snap["mean_tok_s"],
            "total_output_tokens": snap["total_output_tokens"],
            "elapsed_s": snap["elapsed_s"],
            "postproc_status": (snap.get("postproc") or {}).get("status", "idle"),
        }

    def start_run(self, params):
        count = int(params.get("count", DEFAULT_AGENTS))
        if count < 1 or count > MAX_AGENTS:
            raise ValueError(f"Agent count must be between 1 and {MAX_AGENTS}")
        backend = str(params.get("backend", "pi")).strip().lower()
        if backend not in SUPPORTED_BACKENDS and backend != "multi":
            raise ValueError(f"Unsupported backend: {backend!r} (supported: {', '.join(SUPPORTED_BACKENDS)})")
        mode = str(params.get("mode", "fixed-engine")).strip().lower()
        if mode not in catalog.VALID_MODES:
            raise ValueError(f"Unsupported mode: {mode}")
        prompt_style = str(params.get("prompt_style") or catalog.DEFAULT_PROMPT_STYLE).strip().lower()
        if prompt_style == "open":
            prompt_style = "creative"
        elif prompt_style == "directed":
            prompt_style = "standard"
        if prompt_style not in catalog.VALID_PROMPT_STYLES:
            raise ValueError(f"Unsupported prompt_style: {prompt_style}")
        track = str(params.get("track") or catalog.DEFAULT_TRACK).strip().lower()
        if track not in catalog.VALID_TRACKS:
            raise ValueError(f"Unsupported track: {track!r} (supported: {', '.join(catalog.VALID_TRACKS)})")
        iso_size = params.get("iso_size")
        try:
            iso_size = max(32, min(160, int(iso_size))) if iso_size not in (None, "") else 72
        except (TypeError, ValueError):
            iso_size = 72
        iso_city = str(params.get("iso_city") or "").strip()
        poly_style = str(params.get("poly_style") or "").strip()
        custom_prompt = str(params.get("custom_prompt") or "").strip()
        custom_title = str(params.get("custom_title") or "").strip()
        custom_kind = str(
            params.get("custom_kind")
            or (
                "graphic"
                if track in ("poly", "mix")
                else ("animation" if track == "animation" else ("iso" if track == "iso" else ("bitmap" if track == "bitmap" else "art")))
            )
        ).strip().lower()
        if custom_kind not in catalog.VALID_KINDS:
            raise ValueError(f"Unsupported custom_kind: {custom_kind!r}")
        if track == "custom" and not custom_prompt and not params.get("worlds"):
            raise ValueError("Enter a custom prompt before launching")

        explicit_model = str(params.get("model") or "").strip()
        model = explicit_model or ("Demo 16x Voxel Cluster" if backend == "demo" else ("Multi-Engine Race" if backend == "multi" else "Local Model"))
        export_model = str(params.get("export_model") or "").strip()
        provider = str(params.get("provider") or "").strip()
        model_defaults = catalog.resolve_model_defaults(model)
        thinking = str(params.get("thinking") or "").strip().lower()
        if backend == "pi" and not thinking and model_defaults.get("thinking"):
            thinking = str(model_defaults["thinking"]).strip().lower()
        if backend == "pi" and thinking and thinking not in VALID_THINKING:
            raise ValueError(f"Thinking level must be one of {VALID_THINKING}")

        def _parse_opt_float(raw, name, lo, hi):
            if raw in (None, ""):
                return None
            val = float(raw)
            if val < lo or val > hi:
                raise ValueError(f"{name} must be between {lo} and {hi}")
            return round(val, 4)

        def _parse_opt_int(raw, name, lo, hi):
            if raw in (None, ""):
                return None
            val = int(raw)
            if val < lo or val > hi:
                raise ValueError(f"{name} must be between {lo} and {hi}")
            return val

        raw_temp = _parse_opt_float(params.get("temperature"), "temperature", 0.0, 2.0)
        raw_top_p = _parse_opt_float(params.get("top_p"), "top_p", 0.0, 1.0)
        raw_top_k = _parse_opt_int(params.get("top_k"), "top_k", 0, 1000)
        explicit_sampling = any(v is not None for v in (raw_temp, raw_top_p, raw_top_k))
        resolved_effort = thinking or model_defaults.get("effort") or model_defaults.get("thinking") or ""
        sampling_cfg = {
            "preset": model_defaults["id"],
            "label": model_defaults["label"],
            "temperature": raw_temp if raw_temp is not None else model_defaults["temperature"],
            "top_p": raw_top_p if raw_top_p is not None else model_defaults["top_p"],
            "top_k": raw_top_k if raw_top_k is not None else model_defaults["top_k"],
            "thinking": thinking or model_defaults.get("thinking") or "",
            "effort": resolved_effort,
            "provider": provider,
            "source": "explicit" if explicit_sampling else "auto-default",
            "note": model_defaults["note"],
        }
        sampling_cfg = {k: v for k, v in sampling_cfg.items() if v not in (None, "")}
        hardware = str(params.get("hardware") or "").strip()
        if "max_passes" in params:
            raw_mp = params.get("max_passes")
            max_passes = int(raw_mp) if raw_mp not in (None, "", 0) else None
        else:
            max_passes = DEFAULT_MAX_PASSES
        auto_finalize = params.get("auto_finalize", True)
        if isinstance(auto_finalize, str):
            auto_finalize = auto_finalize.lower() not in ("0", "false", "no", "off")
        else:
            auto_finalize = bool(auto_finalize)
        select = params.get("lanes") or params.get("scenarios") or params.get("worlds") or None
        if isinstance(select, str):
            select = [p.strip() for p in select.split(",") if p.strip()] or None
        seeds = params.get("seeds") if isinstance(params.get("seeds"), list) else None

        self.stop_all()

        cat = catalog.load_catalog(self.root)
        combined_w = catalog.all_catalog_worlds(cat)
        if custom_prompt and not select:
            base_custom = catalog.make_custom_world(custom_prompt, title=custom_title, kind=custom_kind)
            select = [dict(base_custom) for _ in range(count)]
            track = "custom"
        elif track == "animation" and not select:
            anims = cat.get("animations") or []
            if not anims:
                raise ValueError("No animation scenarios defined in worlds.json")
            select = [anims[i % len(anims)]["id"] for i in range(count)]
        elif track == "iso" and not select:
            isos = cat.get("iso_worlds") or []
            if isos:
                if iso_city and iso_city != "__all__" and any(w["id"] == iso_city for w in isos):
                    select = [iso_city for _ in range(count)]
                else:
                    select = [isos[i % len(isos)]["id"] for i in range(count)]
        elif track == "poly" and not select:
            gfx = cat.get("graphic_worlds") or []
            if gfx:
                if poly_style and poly_style != "__all__":
                    filtered = [w for w in gfx if w.get("style_id") == poly_style]
                    pool = filtered or gfx
                else:
                    pool = gfx
                select = [pool[i % len(pool)]["id"] for i in range(count)]
        elif track == "mix" and not select:
            mix_pool = cat.get("mix_worlds_resolved") or catalog.resolve_mix_worlds(cat)
            if mix_pool:
                select = [
                    {
                        "id": mix_pool[i % len(mix_pool)]["id"],
                        "base_id": mix_pool[i % len(mix_pool)]["id"],
                        "title": mix_pool[i % len(mix_pool)]["title"],
                        "kind": mix_pool[i % len(mix_pool)].get("kind", "art"),
                        "style_id": mix_pool[i % len(mix_pool)].get("style_id"),
                        "style_name": mix_pool[i % len(mix_pool)].get("style_name"),
                        "render_stack": mix_pool[i % len(mix_pool)].get("render_stack"),
                    }
                    for i in range(count)
                ]

        if select:
            selected = catalog.select_worlds(combined_w, count=count, select=select, allow_duplicates=True, seeds=seeds)
        else:
            selected = catalog.select_worlds(self.catalog_worlds(), count=count, select=None, allow_duplicates=True, seeds=seeds)
        if track == "iso":
            for w in selected:
                w["kind"] = "iso"
        elif track == "bitmap":
            for w in selected:
                w["kind"] = "bitmap"
        elif track == "poly":
            for w in selected:
                w["kind"] = "graphic"
        if catalog.is_poly_or_mix_track(track=track, worlds=selected) or (track == "custom" and custom_kind == "graphic"):
            if mode in ("fixed-engine", "studio"):
                mode = "scratch"
        if len(selected) > MAX_AGENTS:
            selected = selected[:MAX_AGENTS]

        lane_backends = []
        for w in selected:
            raw_sbk = str(w.get("backend") or "").strip().lower()
            if raw_sbk:
                if raw_sbk not in SUPPORTED_BACKENDS:
                    raise ValueError(f"Unsupported per-lane backend: {raw_sbk!r}")
                lbk = raw_sbk
            else:
                lbk = "pi" if backend == "multi" else backend
                w["backend"] = lbk
            lane_backends.append(lbk)

        lead_param = params.get("lead") if isinstance(params.get("lead"), dict) else {}
        default_lead_bk = lane_backends[0] if lane_backends else ("pi" if backend == "multi" else backend)
        lead_backend = str(
            lead_param.get("backend")
            or lead_param.get("engine")
            or params.get("lead_backend")
            or default_lead_bk
        ).strip().lower()
        has_lead = mode in ("studio", "hybrid")
        if has_lead and lead_backend not in SUPPORTED_BACKENDS:
            raise ValueError(f"Unsupported {mode} lead backend: {lead_backend!r} (supported: {', '.join(SUPPORTED_BACKENDS)})")
        lead_model = str(lead_param.get("model") or params.get("lead_model") or "").strip()
        lead_provider = str(lead_param.get("provider") or params.get("lead_provider") or "").strip()
        lead_thinking = str(lead_param.get("thinking") or lead_param.get("effort") or params.get("lead_thinking") or "").strip().lower()

        all_demo = all(lbk == "demo" for lbk in lane_backends) and (not has_lead or lead_backend == "demo")
        distinct_engines = sorted(set(lane_backends) | ({lead_backend} if has_lead else set()))
        is_multi_engine = (backend == "multi") or (len(distinct_engines) > 1)
        slot_models = [str(w.get("model") or "").strip() for w in selected]
        slot_providers = [str(w.get("provider") or "").strip() for w in selected]
        if selected and all(slot_models):
            uniq_models = list(dict.fromkeys(slot_models))
            if len(uniq_models) == 1:
                model = uniq_models[0]
            elif len(uniq_models) <= 3:
                model = " vs ".join(uniq_models)
            else:
                model = f"{uniq_models[0]} vs {uniq_models[1]} (+{len(uniq_models) - 2})"
        elif len(distinct_engines) > 1 and not explicit_model:
            model = " vs ".join(ENGINE_LABELS.get(e, e) for e in distinct_engines)
        elif not explicit_model and len(distinct_engines) == 1 and distinct_engines[0] != "demo":
            non_empty_models = [m for m in slot_models if m]
            if non_empty_models and len(set(non_empty_models)) == 1:
                model = non_empty_models[0]
        if selected and all(slot_providers) and len(set(slot_providers)) == 1:
            sampling_cfg["provider"] = slot_providers[0]
        coord_display_model = lead_model or (ENGINE_LABELS.get(lead_backend, lead_backend) if mode == "hybrid" else "")

        raw_parallel = params.get("parallel")
        if raw_parallel in (None, ""):
            raw_parallel = params.get("parallel_agents")
        if raw_parallel in (None, ""):
            raw_parallel = params.get("max_concurrent")
        if raw_parallel in (None, ""):
            raw_parallel = params.get("concurrency")
        if raw_parallel in (None, "", 0):
            parallel_agents = len(selected) if len(distinct_engines) > 1 else min(DEFAULT_PARALLEL, len(selected))
        else:
            parallel_agents = int(raw_parallel)
            if parallel_agents < 1 or parallel_agents > MAX_AGENTS:
                raise ValueError(f"Concurrent agent count must be between 1 and {MAX_AGENTS}")
            parallel_agents = min(parallel_agents, len(selected))

        ts_slug = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        mode_slug = "fixed" if mode == "fixed-engine" else mode
        track_suffix = "a" if track == "animation" else ("p" if track == "poly" else ("m" if track == "mix" else ("c" if track == "custom" else "w")))
        raw_name = str(params.get("run_name") or f"arena-{len(selected)}{track_suffix}-{mode_slug}-{ts_slug}").strip()
        run_name = "".join(ch if (ch.isalnum() or ch in "-_") else "-" for ch in raw_name)[:79] or f"arena-{ts_slug}"

        run_dir = None
        if not all_demo:
            dest_root = self.root / "runs"
            dir_lock = self._run_dir_lock or contextlib.nullcontext()
            with dir_lock:
                candidate = run_name
                if (dest_root / candidate).exists():
                    candidate = f"{run_name[:60]}-{self.session_id}"
                suffix = 2
                while (dest_root / candidate).exists():
                    candidate = f"{run_name[:54]}-{self.session_id}-{suffix}"
                    suffix += 1
                run_dir = prepare_run.prepare(
                    candidate,
                    model,
                    hardware=hardware,
                    worlds_count=len(selected),
                    select=selected,
                    parallel=parallel_agents,
                    mode=mode,
                    prompt_style=prompt_style,
                    sampling=sampling_cfg,
                    max_passes=max_passes,
                    dest_root=dest_root,
                    export_model=export_model,
                    track=track,
                    custom_prompt=custom_prompt,
                    custom_title=custom_title,
                    custom_kind=custom_kind,
                    iso_size=iso_size if (track == "iso" or custom_kind == "iso") else None,
                    coordinator_model=coord_display_model if mode == "hybrid" else "",
                    coordinator_backend=lead_backend if mode == "hybrid" else "",
                    coordinator_thinking=lead_thinking if mode == "hybrid" else "",
                )
            run_name = candidate
            tl_dir = run_dir / ".captures" / "run"
            tl_dir.mkdir(parents=True, exist_ok=True)
            now_iso = utc_now()
            tl_payload = (
                {
                    "benchmark_started_at": now_iso,
                    "shared_engine_started_at": now_iso,
                    "shared_engine_ready_at": None,
                    "scene_agents_spawned_at": None,
                }
                if mode in ("studio", "hybrid")
                else {
                    "benchmark_started_at": now_iso,
                    "shared_engine_started_at": now_iso,
                    "shared_engine_ready_at": now_iso,
                    "scene_agents_spawned_at": now_iso,
                }
            )
            (tl_dir / "timeline.json").write_text(
                json.dumps(tl_payload, indent=2) + "\n",
                encoding="utf-8",
            )
        else:
            run_dir = self.root

        scene_slots = [AgentSlot(w) for w in selected]
        for i, sc in enumerate(scene_slots):
            sc.slot_idx = i
        lead_slot = None
        if mode == "studio":
            lead_eng_label = ENGINE_LABELS.get(lead_backend, lead_backend)
            lead_slot = AgentSlot(
                {
                    "id": STUDIO_ENGINE_ID,
                    "base_id": STUDIO_ENGINE_ID,
                    "index": "00",
                    "title": f"Lead Engine Architect · {lead_eng_label}" if is_multi_engine and lead_eng_label else "Lead Engine Architect",
                    "tag": "Phase 0 · Shared Engine",
                    "role": "engine",
                    "backend": lead_backend,
                    "model": lead_model,
                    "provider": lead_provider,
                    "thinking": lead_thinking,
                }
            )
            slots = [lead_slot] + scene_slots
        elif mode == "hybrid":
            lead_eng_label = ENGINE_LABELS.get(lead_backend, lead_backend)
            lead_slot = AgentSlot(
                {
                    "id": HYBRID_COORDINATOR_ID,
                    "base_id": HYBRID_COORDINATOR_ID,
                    "index": "00",
                    "title": f"Hybrid Coordinator · {lead_eng_label}" if lead_eng_label else "Hybrid Coordinator",
                    "tag": "Coordinator · Plan & QA",
                    "role": "coordinator",
                    "backend": lead_backend,
                    "model": lead_model,
                    "provider": lead_provider,
                    "thinking": lead_thinking,
                }
            )
            slots = [lead_slot] + scene_slots
        else:
            slots = scene_slots
        with self.lock:
            self.run_id = run_name
            self.run_dir = run_dir
            self.model = model
            self.explicit_model = explicit_model
            self.is_multi_engine = is_multi_engine
            self.is_demo_run = all_demo
            self.export_model = export_model
            self.provider = provider
            self.thinking = thinking
            self.hardware = hardware
            self.backend = backend
            self.mode = mode
            self.track = track
            self.custom_prompt = custom_prompt
            self.custom_title = custom_title
            self.custom_kind = custom_kind
            self.iso_size = iso_size
            self.phase = "engine" if mode == "studio" else ("plan" if mode == "hybrid" else "scenes")
            self._hybrid_pipeline_active = mode == "hybrid"
            self.hybrid_revisions_requested = 0
            self.coordinator_model = coord_display_model if mode == "hybrid" else ""
            self.prompt_style = prompt_style
            self.sampling = sampling_cfg
            self.max_passes = max_passes
            self.parallel_agents = parallel_agents
            self.auto_finalize = auto_finalize
            self.postproc = self._empty_postproc()
            run_stop_event = threading.Event()
            self._run_seq += 1
            run_seq = self._run_seq
            self.stop_event = run_stop_event
            self.running = True
            self.paused = False
            self.paused_total_s = 0.0
            self.paused_since_mono = None
            self._work_queue.clear()
            self._active_workers = 0
            self._coding_scene_workers = 0
            self.started_at = utc_now()
            self.started_mono = time.monotonic()
            self.finished_mono = None
            self.peak_tok_s = 0.0
            self.agg_samples.clear()
            self._last_peak_sample_mono = 0.0
            self.slots = slots
            self.slots_by_id = {s.id: s for s in slots}
            self.history.clear()
            self.archived = False
            self.archived_prefill = None

        self.broadcast("state", self.aggregate_snapshot(include_logs=True))

        if mode == "studio" and lead_slot is not None:
            for sc in scene_slots:
                self._append_log(sc, "// Waiting for Phase 0 Lead Engine Architect (src/engine.js, src/controls.js, src/frame.html, docs/SCENE_GUIDE.md)…")
            t = threading.Thread(
                target=self._run_studio_pipeline,
                args=(lead_slot, scene_slots, run_seq, run_stop_event),
                daemon=True,
            )
            t.start()
        elif mode == "hybrid" and lead_slot is not None:
            for sc in scene_slots:
                self._append_log(sc, f"// Waiting for Phase 0 Hybrid Coordinator to author plan/manifest.json & plan/{sc.id}.md…")
            t = threading.Thread(
                target=self._run_hybrid_pipeline,
                args=(lead_slot, scene_slots, run_seq, run_stop_event),
                daemon=True,
            )
            t.start()
        else:
            self._spawn_scene_workers(scene_slots, run_seq, run_stop_event)

        return self.aggregate_snapshot(include_logs=False)

    def _effective_parallel_locked(self):
        held = sum(
            1
            for s in self.slots
            if not _is_lead_role(s.role) and s.status == "paused" and s.manually_paused and s.holds_slot
        )
        return max(0, self.parallel_agents - held)

    def _ensure_workers_locked(self, run_seq, run_stop_event):
        if self.paused or run_stop_event.is_set() or run_seq != self._run_seq:
            return
        pending_paused = sum(
            1
            for s in self.slots
            if not _is_lead_role(s.role) and s.status == "paused" and not s.manually_paused
        )
        cap = self._effective_parallel_locked()
        needed = min(cap, len(self._work_queue) + self._coding_scene_workers + pending_paused)
        to_spawn = max(0, needed - self._active_workers)
        for _ in range(to_spawn):
            self._active_workers += 1
            t = threading.Thread(
                target=self._worker_loop,
                args=(run_seq, run_stop_event),
                daemon=True,
            )
            t.start()

    def _spawn_scene_workers(self, scene_slots, run_seq, run_stop_event):
        with self._work_cond:
            if run_seq != self._run_seq or run_stop_event.is_set():
                return
            self._work_queue.clear()
            for idx, slot in enumerate(scene_slots):
                self._work_queue.append((idx, slot))
            self._ensure_workers_locked(run_seq, run_stop_event)
            self._work_cond.notify_all()

    def _update_studio_timeline_ready(self, ready_iso):
        if self.is_demo_run or (self.backend == "demo" and not any(s.backend and s.backend != "demo" for s in self.slots)) or not self.run_dir:
            return
        tl_path = Path(self.run_dir) / ".captures" / "run" / "timeline.json"
        try:
            tl = json.loads(tl_path.read_text(encoding="utf-8")) if tl_path.is_file() else {}
        except Exception:
            tl = {}
        tl["shared_engine_ready_at"] = ready_iso
        tl["scene_agents_spawned_at"] = ready_iso
        tl_path.parent.mkdir(parents=True, exist_ok=True)
        tl_path.write_text(json.dumps(tl, indent=2) + "\n", encoding="utf-8")

    def _run_studio_pipeline(self, lead_slot, scene_slots, run_seq, run_stop_event):
        """Two-phase Studio runner: Phase 0 builds shared engine, then Phase 1 fans out scene workers."""
        while not run_stop_event.is_set():
            with self._work_cond:
                while (self.paused or lead_slot.manually_paused) and not run_stop_event.is_set() and run_seq == self._run_seq:
                    self._work_cond.wait(timeout=0.25)
                if run_stop_event.is_set() or run_seq != self._run_seq:
                    return
            self._run_slot(lead_slot, 0, trigger_finish_check=False)
            if lead_slot.status != "paused":
                break

        lead_ok = (lead_slot.status == "done") and not run_stop_event.is_set()
        if not lead_ok:
            now_iso = utc_now()
            now_mono = time.monotonic()
            reason = (
                f"Lead Engine Architect failed ({lead_slot.error})"
                if lead_slot.status == "error"
                else "Lead Engine Architect stopped before shared engine completed"
            )
            target_status = "error" if lead_slot.status == "error" else "stopped"
            for sc in scene_slots:
                with sc.lock:
                    if sc.status in ("queued", "paused"):
                        sc.status = target_status
                        sc.error = reason if target_status == "error" else ""
                        sc.finished_at = now_iso
                        sc.finished_mono = now_mono
                self._append_log(sc, f"[{target_status}] {reason}")
                self.broadcast("agent", sc.to_dict(include_logs=False))
            self._persist_run_telemetry()
            self._check_run_finished()
            return

        ready_iso = utc_now()
        self._update_studio_timeline_ready(ready_iso)
        with self.lock:
            self.phase = "scenes"
        self.broadcast("tick", self.aggregate_snapshot(include_logs=False))
        self._spawn_scene_workers(scene_slots, run_seq, run_stop_event)

    def _wait_for_scene_wave(self, target_slots, run_seq, run_stop_event):
        """Block until all target worker slots finish or the run is stopped/superseded."""
        while not run_stop_event.is_set():
            with self._work_cond:
                if run_seq != self._run_seq:
                    return False
                pending = any(s.status in ("queued", "coding", "paused") or s.in_flight for s in target_slots)
                if not pending:
                    return True
                self._work_cond.wait(timeout=0.2)
        return False

    def _parse_hybrid_review_revisions(self, done_scenes):
        """Read plan/review.json and return [(slot, feedback_str), ...] for scenes marked revise."""
        if not self.run_dir:
            return []
        rev_path = Path(self.run_dir) / "plan" / "review.json"
        if not rev_path.is_file():
            return []
        try:
            data = json.loads(rev_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        worlds_map = data.get("worlds") if isinstance(data, dict) else None
        if not isinstance(worlds_map, dict):
            return []
        to_revise = []
        for sc in done_scenes:
            entry = worlds_map.get(sc.id)
            if not isinstance(entry, dict):
                continue
            status = str(entry.get("status") or "").strip().lower()
            feedback = str(entry.get("feedback") or "").strip()
            if status == "revise" and feedback:
                to_revise.append((sc, feedback))
        return to_revise

    def _run_hybrid_pipeline(self, lead_slot, scene_slots, run_seq, run_stop_event):
        """Three-phase Hybrid AI runner: Phase 0 Coordinator Plan -> Phase 1 Workers -> Phase 2 Visual QA & Revisions."""
        try:
            # Phase 0: Coordinator authors plan/manifest.json & plan/<world-id>.md
            with lead_slot.lock:
                lead_slot.coordinator_stage = "plan"
            while not run_stop_event.is_set():
                with self._work_cond:
                    while (self.paused or lead_slot.manually_paused) and not run_stop_event.is_set() and run_seq == self._run_seq:
                        self._work_cond.wait(timeout=0.25)
                    if run_stop_event.is_set() or run_seq != self._run_seq:
                        return
                self._run_slot(lead_slot, 0, trigger_finish_check=False)
                if lead_slot.status != "paused":
                    break

            lead_ok = (lead_slot.status == "done") and not run_stop_event.is_set()
            if not lead_ok:
                now_iso = utc_now()
                now_mono = time.monotonic()
                reason = (
                    f"Hybrid Coordinator failed during planning ({lead_slot.error})"
                    if lead_slot.status == "error"
                    else "Hybrid Coordinator stopped before blueprints completed"
                )
                target_status = "error" if lead_slot.status == "error" else "stopped"
                for sc in scene_slots:
                    with sc.lock:
                        if sc.status in ("queued", "paused"):
                            sc.status = target_status
                            sc.error = reason if target_status == "error" else ""
                            sc.finished_at = now_iso
                            sc.finished_mono = now_mono
                    self._append_log(sc, f"[{target_status}] {reason}")
                    self.broadcast("agent", sc.to_dict(include_logs=False))
                return

            # Phase 1: Fan out parallel worker models using Coordinator briefs
            ready_iso = utc_now()
            self._update_studio_timeline_ready(ready_iso)
            with self.lock:
                self.phase = "scenes"
            self.broadcast("tick", self.aggregate_snapshot(include_logs=False))
            self._spawn_scene_workers(scene_slots, run_seq, run_stop_event)

            if not self._wait_for_scene_wave(scene_slots, run_seq, run_stop_event):
                return

            done_scenes = [s for s in scene_slots if s.status == "done"]
            if not done_scenes or run_stop_event.is_set():
                return

            # Phase 2: Coordinator wakes up for Visual QA Review (plan/review.json)
            with self.lock:
                self.phase = "review"
            with lead_slot.lock:
                lead_slot.coordinator_stage = "review"
                lead_slot.status = "queued"
                lead_slot.error = ""
                lead_slot.last_assistant_error = ""
                lead_slot.last_stop_reason = ""
                lead_slot.exit_code = None
                lead_slot.finished_at = None
                lead_slot.finished_mono = None
                lead_slot.session_gen += 1
                lead_slot.resume_count = 0
                lead_slot.retry_count = 0
                lead_slot.demo_step = 0
                lead_slot.demo_total_steps = 0
            self._append_log(lead_slot, f"[hybrid-qa] Phase 2: Reviewing {len(done_scenes)} completed worker scene(s) -> plan/review.json…")
            self.broadcast("agent", lead_slot.to_dict(include_logs=False))
            self.broadcast("tick", self.aggregate_snapshot(include_logs=False))

            while not run_stop_event.is_set():
                with self._work_cond:
                    while (self.paused or lead_slot.manually_paused) and not run_stop_event.is_set() and run_seq == self._run_seq:
                        self._work_cond.wait(timeout=0.25)
                    if run_stop_event.is_set() or run_seq != self._run_seq:
                        return
                self._run_slot(lead_slot, 0, trigger_finish_check=False)
                if lead_slot.status != "paused":
                    break

            if run_stop_event.is_set() or lead_slot.status != "done":
                return

            # Phase 2b: Bounded targeted revision pass for any scene marked "revise"
            to_revise = self._parse_hybrid_review_revisions(done_scenes)
            if to_revise and not run_stop_event.is_set():
                with self.lock:
                    self.phase = "revisions"
                    self.hybrid_revisions_requested = len(to_revise)
                rev_slots = []
                for sc, fb in to_revise:
                    with sc.lock:
                        sc.review_feedback = fb
                        sc.revision_round = 1
                        sc.status = "queued"
                        sc.error = ""
                        sc.exit_code = None
                        sc.finished_at = None
                        sc.finished_mono = None
                        sc.session_gen += 1
                        sc.resume_count = 0
                        sc.retry_count = 0
                        sc.demo_step = 0
                        sc.demo_total_steps = 0
                    self._append_log(sc, f"[hybrid-review] Phase 2b revision requested by Coordinator: {fb[:220]}")
                    self.broadcast("agent", sc.to_dict(include_logs=False))
                    rev_slots.append(sc)
                self._append_log(lead_slot, f"[hybrid-qa] Dispatched {len(rev_slots)} targeted worker revision(s) for Phase 2b")
                self.broadcast("tick", self.aggregate_snapshot(include_logs=False))
                self._spawn_scene_workers(rev_slots, run_seq, run_stop_event)
                self._wait_for_scene_wave(rev_slots, run_seq, run_stop_event)
        finally:
            with self.lock:
                if run_seq == self._run_seq:
                    self._hybrid_pipeline_active = False
            self._persist_run_telemetry()
            self._check_run_finished()

    def _worker_loop(self, run_seq, run_stop_event):
        try:
            while True:
                with self._work_cond:
                    while True:
                        if run_stop_event.is_set() or run_seq != self._run_seq:
                            return
                        if self.paused:
                            self._work_cond.wait(timeout=0.25)
                            continue
                        if self._active_workers > self._effective_parallel_locked():
                            return
                        if not self._work_queue:
                            if any(
                                not _is_lead_role(s.role) and s.status == "paused" and not s.manually_paused
                                for s in self.slots
                            ):
                                self._work_cond.wait(timeout=0.1)
                                continue
                            return
                        idx, slot = self._work_queue.popleft()
                        with slot.lock:
                            if slot.manually_paused or slot.status in ("stopped", "done", "error"):
                                continue
                            slot.in_flight = True
                        self._coding_scene_workers += 1
                        break
                try:
                    self._run_slot(slot, idx)
                finally:
                    with self._work_cond:
                        self._coding_scene_workers = max(0, self._coding_scene_workers - 1)
                        with slot.lock:
                            slot.in_flight = False
                            should_requeue = (
                                slot.status == "paused"
                                and not slot.manually_paused
                                and not run_stop_event.is_set()
                                and run_seq == self._run_seq
                            )
                        if should_requeue:
                            if not any(q_slot.id == slot.id for _, q_slot in self._work_queue):
                                self._work_queue.appendleft((idx, slot))
                            if not self.paused:
                                self._ensure_workers_locked(run_seq, run_stop_event)
                            self._work_cond.notify_all()
        finally:
            with self._work_cond:
                if run_seq == self._run_seq:
                    self._active_workers = max(0, self._active_workers - 1)

    def pause_run(self, world_id=None, grace_s=1.5):
        """Pause the whole session or a single agent immediately to free GPU/KV slots."""
        now_mono = time.monotonic()
        procs = []
        paused_slots = []
        with self._work_cond:
            if not self.running:
                return self.aggregate_snapshot(include_logs=False)
            if world_id:
                slot = self.slots_by_id.get(world_id)
                if slot is None:
                    raise KeyError(f"Unknown world in session: {world_id}")
                with slot.lock:
                    if slot.status not in ("coding", "queued"):
                        return self.aggregate_snapshot(include_logs=False)
                    was_coding = slot.status == "coding"
                    slot._bank_in_flight_turn_locked(now_mono)
                    slot.status = "paused"
                    slot.manually_paused = True
                    slot.holds_slot = was_coding
                    slot.paused_since_mono = now_mono
                    slot.window.clear()
                    paused_slots.append(slot)
                    if slot.proc and slot.proc.poll() is None:
                        procs.append(slot.proc)
                self._work_queue = collections.deque(
                    (i, s) for (i, s) in self._work_queue if s.id != slot.id
                )
                self._work_cond.notify_all()
            else:
                if self.paused:
                    return self.aggregate_snapshot(include_logs=False)
                self.paused = True
                self.paused_since_mono = now_mono
                for slot in self.slots:
                    with slot.lock:
                        if slot.status == "coding":
                            slot._bank_in_flight_turn_locked(now_mono)
                            slot.status = "paused"
                            slot.manually_paused = False
                            slot.holds_slot = False
                            slot.paused_since_mono = now_mono
                            slot.window.clear()
                            paused_slots.append(slot)
                            if slot.proc and slot.proc.poll() is None:
                                procs.append(slot.proc)
                self._work_cond.notify_all()

        msg = (
            "[paused] Agent paused individually — releasing inference slot (click ▶ Resume Agent to continue)"
            if world_id
            else "[paused] Session paused — releasing inference slot (will resume from saved session on Play)"
        )
        for slot in paused_slots:
            self._append_log(slot, msg)
            self.broadcast("agent", slot.to_dict(include_logs=False))

        if procs:
            threads = [
                threading.Thread(target=self._kill_proc_group, args=(p, grace_s), daemon=True)
                for p in procs
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=grace_s + 1.5)

        try:
            self._persist_run_telemetry()
        except Exception:
            pass
        snap = self.aggregate_snapshot(include_logs=False)
        self.broadcast("tick", snap)
        return snap

    def resume_run(self, world_id=None):
        """Resume a paused session or a single paused agent from its saved session."""
        now_mono = time.monotonic()
        with self._work_cond:
            if not self.running:
                return self.aggregate_snapshot(include_logs=False)
            if world_id:
                slot = self.slots_by_id.get(world_id)
                if slot is None:
                    raise KeyError(f"Unknown world in session: {world_id}")
                with slot.lock:
                    if slot.status != "paused":
                        return self.aggregate_snapshot(include_logs=False)
                    slot.manually_paused = False
                    slot.holds_slot = False
                    is_lead = _is_lead_role(slot.role)
                    in_flight = slot.in_flight
                if not is_lead and not in_flight:
                    if not any(q_slot.id == slot.id for _, q_slot in self._work_queue):
                        self._work_queue.appendleft((slot.slot_idx, slot))
                if not self.paused and self.phase in ("scenes", "revisions"):
                    self._ensure_workers_locked(self._run_seq, self.stop_event)
                self._work_cond.notify_all()
            else:
                if not self.paused:
                    # Also allow session-level resume to unpause any individually paused agents
                    any_manual = any(s.status == "paused" and s.manually_paused for s in self.slots)
                    if not any_manual:
                        return self.aggregate_snapshot(include_logs=False)
                if self.paused_since_mono is not None:
                    self.paused_total_s += max(0.0, now_mono - self.paused_since_mono)
                    self.paused_since_mono = None
                self.paused = False
                for slot in reversed(self.slots):
                    with slot.lock:
                        if slot.status == "paused":
                            slot.manually_paused = False
                            slot.holds_slot = False
                            requeue = (not _is_lead_role(slot.role)) and not slot.in_flight
                        else:
                            requeue = False
                    if requeue and not any(q_slot.id == slot.id for _, q_slot in self._work_queue):
                        self._work_queue.appendleft((slot.slot_idx, slot))
                if self.phase in ("scenes", "revisions"):
                    self._ensure_workers_locked(self._run_seq, self.stop_event)
                self._work_cond.notify_all()
        snap = self.aggregate_snapshot(include_logs=False)
        self.broadcast("tick", snap)
        return snap

    def set_parallel(self, parallel):
        """Adjust max concurrent scene workers live (scales up immediately, drains down gracefully)."""
        try:
            val = int(parallel)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid parallel count: {parallel!r}") from exc
        with self._work_cond:
            scene_count = sum(1 for s in self.slots if not _is_lead_role(s.role))
            upper = min(MAX_AGENTS, scene_count) if scene_count else MAX_AGENTS
            clamped = max(1, min(upper, val))
            self.parallel_agents = clamped
            if self.running and self.phase in ("scenes", "revisions") and not self.paused:
                self._ensure_workers_locked(self._run_seq, self.stop_event)
            self._work_cond.notify_all()
        snap = self.aggregate_snapshot(include_logs=False)
        self.broadcast("tick", snap)
        return snap

    def _is_example_run_dir(self):
        if not self.run_dir:
            return False
        try:
            ex_dir = (self.root / "examples").resolve()
            return Path(self.run_dir).resolve().is_relative_to(ex_dir)
        except Exception:
            return False

    def _clean_slot_artifacts(self, slot):
        """Remove prior build/preview/verify artifacts for a single world slot (keeps prompt.md and all other worlds)."""
        if not self.run_dir or _is_lead_role(slot.role):
            return
        rdir = Path(self.run_dir)
        files_to_remove = [
            rdir / "src" / f"{slot.id}.js",
            rdir / slot.id / "index.html",
            rdir / slot.id / "showcase.mp4",
            rdir / ".captures" / "run" / "verified" / f"{slot.id}.json",
            rdir / ".captures" / "heroes" / f"{slot.id}.png",
            rdir / ".captures" / "heroes" / f"{slot.id}.jpg",
        ]
        for fp in files_to_remove:
            try:
                if fp.is_file() or fp.is_symlink():
                    fp.unlink()
            except OSError:
                pass
        agent_cap = rdir / ".captures" / "agents" / slot.id
        if agent_cap.exists():
            shutil.rmtree(agent_cap, ignore_errors=True)

    def retry_agent(self, world_id=None, fresh_session=False, rebuild=False):
        """Re-queue an errored/stopped agent to continue, or rebuild a single pane from scratch (rebuild=True)."""
        if rebuild:
            if not world_id:
                raise ValueError("Single-pane rebuild requires a specific world_id")
            if self._is_example_run_dir():
                raise ValueError("Cannot rebuild panes inside read-only examples/ runs")
        with self._work_cond:
            if world_id:
                slot = self.slots_by_id.get(world_id)
                if slot is None:
                    raise KeyError(f"Unknown world in session: {world_id}")
                targets = [slot]
            else:
                targets = [s for s in self.slots if s.status == "error"]
            requeued = []
            engine_retry = None
            allowed_statuses = ("done", "error", "stopped") if rebuild else ("error", "stopped")
            for slot in targets:
                with slot.lock:
                    if slot.in_flight or slot.status not in allowed_statuses:
                        continue
                    if rebuild:
                        self._clean_slot_artifacts(slot)
                        slot.started_at = None
                        slot.started_mono = None
                        slot.paused_total_s = 0.0
                        slot.paused_since_mono = None
                        slot.resume_count = 0
                        slot.session_gen += 1
                        slot.demo_step = 0
                        slot.output_tokens = 0
                        slot.committed_output_tokens = 0
                        slot.turn_est_tokens = 0
                        slot.turn_chars = 0
                        slot.turn_started_mono = None
                        slot.turn_has_start_ts = False
                        slot.turn_first_delta_mono = None
                        slot.model_call_seconds = 0.0
                        slot.decode_seconds = 0.0
                        slot.prefill_seconds = 0.0
                        slot.prefill_input_tokens = 0
                        slot.prefill_intervals.clear()
                        slot.ttft_samples.clear()
                        slot.last_ttft_s = 0.0
                        slot.last_prefill_tok_s = 0.0
                        slot.call_durations.clear()
                        slot.seen_msg_ids.clear()
                        slot.line_buf = ""
                        slot.input_tokens = 0
                        slot.cache_read_tokens = 0
                        slot.calls = 0
                        slot.passes = 0
                        slot.rendered_voxels = 0
                        slot.has_showcase = False
                        slot.archived_mean_ttft_s = None
                        slot.logs.clear()
                        slot.window.clear()
                    elif fresh_session:
                        slot.session_gen += 1
                    else:
                        slot.resume_count += 1
                    slot.status = "queued"
                    slot.error = ""
                    slot.last_assistant_error = ""
                    slot.last_stop_reason = ""
                    slot.exit_code = None
                    slot.finished_at = None
                    slot.finished_mono = None
                    slot.retry_count = 0
                    slot.manually_paused = False
                    slot.holds_slot = False
                    if _is_lead_role(slot.role):
                        engine_retry = slot
                    else:
                        requeued.append(slot)
            if not requeued and engine_retry is None:
                return self.aggregate_snapshot(include_logs=False)

            if not self.running or self.stop_event.is_set():
                self.stop_event = threading.Event()
                self._run_seq += 1
                self.running = True
                self.paused = False
                self.paused_since_mono = None
                self.finished_mono = None
                self.archived = False
                self.archived_prefill = None
            run_seq = self._run_seq
            stop_ev = self.stop_event

            if engine_retry is not None:
                scene_slots = [s for s in self.slots if not _is_lead_role(s.role)]
                if engine_retry.role == "coordinator":
                    self.phase = "plan"
                    self._hybrid_pipeline_active = True
                    target_fn = self._run_hybrid_pipeline
                else:
                    self.phase = "engine"
                    target_fn = self._run_studio_pipeline
                t = threading.Thread(
                    target=target_fn,
                    args=(engine_retry, scene_slots, run_seq, stop_ev),
                    daemon=True,
                )
                t.start()
            else:
                self.phase = "scenes"
                for slot in reversed(requeued):
                    if not any(q_slot.id == slot.id for _, q_slot in self._work_queue):
                        self._work_queue.appendleft((slot.slot_idx, slot))
                if not self.paused:
                    self._ensure_workers_locked(run_seq, stop_ev)
                self._work_cond.notify_all()

        for slot in ([engine_retry] if engine_retry else []) + requeued:
            if rebuild:
                self._append_log(slot, "[rebuild] Rebuilding this pane from scratch (other panes untouched)…")
            else:
                self._append_log(slot, "[retry] Manual retry queued — continuing from existing files on disk…")
            self.broadcast("agent", slot.to_dict(include_logs=False))
        snap = self.aggregate_snapshot(include_logs=False)
        self.broadcast("tick", snap)
        return snap

    def _kill_proc_group(self, proc, grace_s=1.5):
        """Terminate a worker's entire process group and escalate to SIGKILL if it lingers."""
        if not proc or proc.poll() is not None:
            return
        try:
            pgid = os.getpgid(proc.pid)
        except Exception:
            pgid = None
        try:
            if pgid is not None:
                os.killpg(pgid, signal.SIGTERM)
            else:
                proc.terminate()
        except ProcessLookupError:
            return
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass

        deadline = time.monotonic() + grace_s
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return
            time.sleep(0.05)

        if proc.poll() is None:
            try:
                if pgid is not None:
                    os.killpg(pgid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass

    def stop_all(self, world_id=None, grace_s=1.5):
        now_mono = time.monotonic()
        with self._work_cond:
            targets = [self.slots_by_id[world_id]] if (world_id and world_id in self.slots_by_id) else list(self.slots)
            if not world_id:
                self.stop_event.set()
                self.running = False
                if self.paused and self.paused_since_mono is not None:
                    self.paused_total_s += max(0.0, now_mono - self.paused_since_mono)
                self.paused = False
                self.paused_since_mono = None
                self._work_queue.clear()
                if self.started_mono is not None and self.finished_mono is None:
                    self.finished_mono = now_mono
                pp_proc = self.postproc_proc
            else:
                pp_proc = None
            self._work_cond.notify_all()
        procs = []
        if pp_proc and pp_proc.poll() is None:
            procs.append(pp_proc)
        for slot in targets:
            with slot.lock:
                proc = slot.proc
                if slot.status in ("queued", "coding", "paused"):
                    if slot.status == "coding":
                        slot._bank_in_flight_turn_locked(now_mono)
                    if slot.paused_since_mono is not None:
                        slot.paused_total_s += max(0.0, now_mono - slot.paused_since_mono)
                        slot.paused_since_mono = None
                    slot.manually_paused = False
                    slot.holds_slot = False
                    slot.status = "stopped"
                    slot.finished_at = utc_now()
                    slot.finished_mono = now_mono
            if proc and proc.poll() is None:
                procs.append(proc)

        if world_id:
            with self._work_cond:
                still_running = any(s.status in ("queued", "coding", "paused") for s in self.slots)
                if self.slots and not still_running:
                    self.running = False
                    self.paused = False
                    self.paused_since_mono = None
                    if self.started_mono is not None and self.finished_mono is None:
                        self.finished_mono = now_mono
                elif self.running and not self.paused and self.phase == "scenes":
                    self._ensure_workers_locked(self._run_seq, self.stop_event)
                self._work_cond.notify_all()

        # Send SIGTERM to all process groups in parallel, then escalate stragglers to SIGKILL
        threads = [
            threading.Thread(target=self._kill_proc_group, args=(p, grace_s), daemon=True)
            for p in procs
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=grace_s + 1.5)

        try:
            self._persist_run_telemetry()
        except Exception:
            pass
        self.broadcast("tick", self.aggregate_snapshot(include_logs=False))

    def clear_logs(self, world_id=None):
        with self.lock:
            targets = [self.slots_by_id[world_id]] if (world_id and world_id in self.slots_by_id) else list(self.slots)
        for slot in targets:
            with slot.lock:
                slot.logs.clear()
                slot.line_buf = ""
        self.broadcast("clear", {"id": world_id})

    def _append_log(self, slot, text):
        if not text:
            return
        lines = text.splitlines() or [text]
        with slot.lock:
            for ln in lines:
                clipped = ln[:260]
                slot.logs.append(clipped)
        self.broadcast("chunk", {"id": slot.id, "lines": [ln[:260] for ln in lines]})

    def _run_slot(self, slot, slot_idx, trigger_finish_check=True):
        now_mono = time.monotonic()
        with slot.lock:
            if self.stop_event.is_set() or slot.status == "stopped":
                if slot.status != "stopped":
                    slot.status = "stopped"
                if slot.finished_at is None:
                    slot.finished_at = utc_now()
                if slot.finished_mono is None:
                    slot.finished_mono = now_mono
                return
            if self.paused or slot.manually_paused:
                if slot.status == "coding":
                    slot.status = "paused"
                    slot.paused_since_mono = now_mono
                return
            was_paused = slot.status == "paused"
            if was_paused:
                slot.resume_count += 1
                slot.last_assistant_error = ""
                if slot.paused_since_mono is not None:
                    slot.paused_total_s += max(0.0, now_mono - slot.paused_since_mono)
                    slot.paused_since_mono = None
            slot.status = "coding"
            if slot.started_at is None:
                slot.started_at = utc_now()
            if slot.started_mono is None:
                slot.started_mono = now_mono
        self.broadcast("agent", slot.to_dict(include_logs=False))

        try:
            eff_backend = slot.backend or self.backend
            if eff_backend == "demo":
                self._run_demo_slot(slot, slot_idx)
            else:
                self._run_subprocess_slot(slot)
        except Exception as exc:
            with slot.lock:
                if slot.status not in ("stopped", "paused"):
                    slot.status = "error"
                    slot.error = f"{type(exc).__name__}: {exc}"
                if slot.status != "paused":
                    if slot.finished_at is None:
                        slot.finished_at = utc_now()
                    if slot.finished_mono is None:
                        slot.finished_mono = time.monotonic()
            if slot.error:
                self._append_log(slot, f"[error] {slot.error}")

        with slot.lock:
            is_paused = slot.status == "paused"
        if is_paused:
            self.broadcast("agent", slot.to_dict(include_logs=False))
            return

        self._persist_slot_timing(slot)
        self.broadcast("agent", slot.to_dict(include_logs=False))
        if trigger_finish_check:
            self._check_run_finished()

    def _run_demo_slot(self, slot, slot_idx):
        demo_seed = slot.seed if slot.seed is not None else (1000 + slot_idx * 97)
        rng = random.Random(demo_seed + slot.resume_count * 13)
        is_engine = slot.role == "engine"
        is_coord = slot.role == "coordinator"
        is_lead = is_engine or is_coord
        base_rate = rng.uniform(28.0, 42.0) if is_lead else rng.uniform(24.0, 38.0)
        if is_coord:
            snippets = DEMO_HYBRID_REVIEW_SNIPPETS if slot.coordinator_stage == "review" else DEMO_HYBRID_PLAN_SNIPPETS
        elif is_engine:
            snippets = DEMO_STUDIO_SNIPPETS
        else:
            snippets = DEMO_SNIPPETS
        with slot.lock:
            if slot.demo_total_steps <= 0:
                slot.demo_total_steps = len(snippets) if is_lead else rng.randint(24, 34)
            total_steps = slot.demo_total_steps
            start_step = slot.demo_step
            resumed = slot.resume_count > 0
        seed_flag = f" --seed {slot.seed}" if slot.seed is not None else ""
        slot_bk = slot.backend or self.backend
        model_flag = f" --model {slot.model}" if slot.model else ""
        if is_coord:
            role_flag = f" --phase {slot.coordinator_stage}"
        elif is_engine:
            role_flag = " --phase engine"
        else:
            role_flag = f" --world {slot.id}"
        if resumed:
            self._append_log(slot, f"[resume] Resuming demo agent at step {start_step + 1}/{total_steps} (resume #{slot.resume_count})…")
        else:
            self._append_log(slot, f"$ {slot_bk}{role_flag}{model_flag} --mode {self.mode} --prompt-style {self.prompt_style}{seed_flag}")
        offset = 0 if is_lead else (slot_idx % len(snippets))
        for step in range(start_step, total_steps):
            if self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                return
            snippet = snippets[(step + offset) % len(snippets)].replace("{world}", slot.id)
            if slot.seed is not None:
                snippet = snippet.replace("V.seed(4096)", f"V.seed({slot.seed})")
            if "[preview]" in snippet:
                with slot.lock:
                    slot.passes += 1
            # Stream sub-chunks to make rolling tok/s smooth
            sub_ticks = 2 if is_lead else 4
            prefill_in = rng.randint(180, 620) if step > 0 else rng.randint(2400, 4800)
            prefill_dt = rng.uniform(0.06, 0.14)
            with slot.lock:
                slot.turn_started_mono = time.monotonic()
                slot.turn_has_start_ts = True
                slot.turn_first_delta_mono = None
                slot.turn_est_tokens = 0
            time.sleep(prefill_dt)
            pf_end_m = time.monotonic()
            with slot.lock:
                if self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                    return
                pf_start = slot.turn_started_mono or (pf_end_m - prefill_dt)
                ttft = max(0.01, pf_end_m - pf_start)
                slot.turn_first_delta_mono = pf_end_m
                slot.prefill_seconds += ttft
                slot.prefill_input_tokens += prefill_in
                slot.prefill_intervals.append((pf_start, pf_start + ttft, prefill_in))
                slot.ttft_samples.append(round(ttft, 3))
                slot.last_ttft_s = round(ttft, 2)
                slot.last_prefill_tok_s = round(prefill_in / ttft, 1)
                slot.input_tokens += prefill_in
                slot.cache_read_tokens += rng.randint(1800, 4200) if step > 0 else 0
                slot.model_call_seconds += ttft
                slot.calls += 1
            for st in range(sub_ticks):
                if self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                    return
                dt = rng.uniform(0.10, 0.16) if is_lead else rng.uniform(0.16, 0.28)
                time.sleep(dt)
                toks = max(3, int(round(base_rate * dt * rng.uniform(0.75, 1.25))))
                now_m = time.monotonic()
                with slot.lock:
                    if self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                        return
                    slot.turn_est_tokens += toks
                    slot.committed_output_tokens += toks
                    slot.output_tokens = slot.committed_output_tokens
                    slot.model_call_seconds += dt
                    slot.decode_seconds += dt
                    slot.record_tokens(toks, now_m)
                if st == 0:
                    self._append_log(slot, snippet)
            with slot.lock:
                slot.turn_started_mono = None
                slot.turn_has_start_ts = False
                slot.turn_first_delta_mono = None
                slot.turn_est_tokens = 0
                slot.demo_step = step + 1
        with slot.lock:
            if self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                return
            slot.status = "done"
            slot.exit_code = 0
            slot.finished_at = utc_now()
            slot.finished_mono = time.monotonic()
        if is_coord:
            done_msg = (
                f"[done] Hybrid Coordinator QA review complete · {slot.output_tokens:,} output tokens"
                if slot.coordinator_stage == "review"
                else f"[done] Hybrid Coordinator plan ready · {slot.output_tokens:,} output tokens"
            )
        elif is_engine:
            done_msg = f"[done] Shared Studio engine ready · {slot.output_tokens:,} output tokens"
        else:
            done_msg = f"[done] {slot.id} verified · {slot.output_tokens:,} output tokens"
        self._append_log(slot, done_msg)

    def _missing_deliverable(self, slot):
        """Return expected deliverable relative path(s) if missing/empty, else None."""
        slot_backend = (slot.backend or self.backend or "pi").strip().lower()
        if slot_backend == "demo" or not self.run_dir:
            return None
        base = Path(self.run_dir)
        if slot.role == "engine":
            missing = [
                rel
                for rel in STUDIO_ENGINE_FILES
                if not ((base / rel).is_file() and (base / rel).stat().st_size > 0)
            ]
            return ", ".join(missing) if missing else None
        if slot.role == "coordinator":
            if slot.coordinator_stage == "review":
                rev = base / "plan" / "review.json"
                return None if (rev.is_file() and rev.stat().st_size > 0) else "plan/review.json"
            expected = ["plan/manifest.json"] + [
                f"plan/{s.id}.md" for s in self.slots if not _is_lead_role(s.role)
            ]
            missing = [
                rel for rel in expected if not ((base / rel).is_file() and (base / rel).stat().st_size > 0)
            ]
            return ", ".join(missing) if missing else None
        html_path = base / slot.id / "index.html"
        if self._is_scratch_target():
            if html_path.is_file() and html_path.stat().st_size > 0:
                return None
            return f"{slot.id}/index.html"
        src_path = base / "src" / f"{slot.id}.js"
        if (src_path.is_file() and src_path.stat().st_size > 0) or (
            html_path.is_file() and html_path.stat().st_size > 0
        ):
            return None
        return f"src/{slot.id}.js"

    def _session_jsonl_bytes(self, sess_dir, sess_id):
        """Return size in bytes of the saved Pi JSONL session matching sess_id (or largest in sess_dir)."""
        if not sess_dir or not Path(sess_dir).is_dir():
            return 0
        try:
            files = [p for p in Path(sess_dir).glob("*.jsonl") if p.is_file()]
        except OSError:
            return 0
        if not files:
            return 0
        matched = [p for p in files if sess_id and sess_id in p.name]
        cands = matched or files
        try:
            return max(p.stat().st_size for p in cands)
        except OSError:
            return 0

    def _sleep_interruptible(self, slot, seconds):
        deadline = time.monotonic() + max(0.0, float(seconds))
        while time.monotonic() < deadline:
            if self.stop_event.is_set():
                return False
            with slot.lock:
                if slot.status in ("stopped", "paused"):
                    return False
            rem = deadline - time.monotonic()
            self.stop_event.wait(min(0.25, max(0.01, rem)))
        return not self.stop_event.is_set()

    def _resolve_slot_cli_model(self, slot):
        """Return the real CLI model flag for a slot, or '' to use that CLI's own default.

        Never leaks synthetic run labels (like 'Agy vs Codex' or 'Local Model') into CLI flags.
        """
        if slot.model:
            return slot.model
        slot_backend = (slot.backend or self.backend or "pi").strip().lower()
        if self.explicit_model and not self.is_multi_engine and slot_backend == self.backend:
            return self.explicit_model
        return ""

    def _run_subprocess_slot(self, slot):
        eff_backend = (slot.backend or self.backend or "pi").strip().lower()
        eff_model = self._resolve_slot_cli_model(slot)
        eff_provider = slot.provider or (self.provider if eff_backend == "pi" else "")
        eff_thinking = slot.thinking or self.thinking
        effort = (
            eff_thinking
            or str(self.sampling.get("effort") or "").strip()
            or str(self.sampling.get("thinking") or "").strip()
        )
        sess_dir = None
        if eff_backend == "pi" and self.run_dir:
            sess_dir = Path(self.run_dir) / ".captures" / "agents" / slot.id / "pi-sessions"
            sess_dir.mkdir(parents=True, exist_ok=True)

        consecutive_timeouts = 0
        consecutive_length_stops = 0
        last_retry_reason = ""
        last_retry_kind = ""  # "" | "transient" | "length"
        rotated_fresh = False
        active_thinking = eff_thinking

        while True:
            with slot.lock:
                if self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                    return
                resume_count = slot.resume_count
                retry_count = slot.retry_count
                session_gen = slot.session_gen
                slot.last_assistant_error = ""
                slot.last_stop_reason = ""

            sess_id = None
            has_saved_session = False
            if eff_backend == "pi" and sess_dir is not None:
                raw_sid = f"{slot.id}-r{session_gen}" if session_gen > 0 else slot.id
                sess_id = sanitize_pi_session_id(raw_sid)
                matching_jsonls = [p for p in sess_dir.glob("*.jsonl") if sess_id in p.name]
                if not matching_jsonls and session_gen == 0:
                    matching_jsonls = list(sess_dir.glob("*.jsonl"))
                has_saved_session = (resume_count > 0 or retry_count > 0) and bool(matching_jsonls)

            target_file = f"{slot.id}/index.html" if self.mode == "scratch" else f"src/{slot.id}.js"
            existing_work = bool(
                self.run_dir
                and (
                    (Path(self.run_dir) / target_file).is_file()
                    or (Path(self.run_dir) / slot.id / "index.html").is_file()
                    or (slot.role == "engine" and (Path(self.run_dir) / "src" / "engine.js").is_file())
                    or (slot.role == "coordinator" and (Path(self.run_dir) / "plan" / "manifest.json").is_file())
                )
            )
            if last_retry_kind == "length":
                if slot.role == "coordinator":
                    target_desc = "plan/review.json" if slot.coordinator_stage == "review" else "plan/manifest.json and all plan/<world-id>.md files"
                    prompt = (
                        f"Your previous turn hit the per-turn max_tokens limit (stopReason=length) before finishing {target_desc}. "
                        "Keep reasoning brief and immediately write the remaining plan file(s) cleanly now."
                    )
                elif slot.role == "engine":
                    prompt = (
                        f"Your previous turn hit the per-turn max_tokens limit (stopReason=length) mid-thought before finishing "
                        f"all shared engine files ({last_retry_reason or 'src/engine.js, src/controls.js, src/frame.html, docs/SCENE_GUIDE.md'}). "
                        "Keep your reasoning brief (a few concise lines) and immediately write the remaining file(s) cleanly now."
                    )
                else:
                    prompt = (
                        f"Your previous turn hit the per-turn max_tokens limit (stopReason=length) mid-thought before creating `{target_file}`. "
                        f"Do NOT spend a long thinking block planning coordinates — keep reasoning concise (a few short bullet points) and "
                        f"immediately call write to create `{target_file}` cleanly now. Then preview via `python3 tools/preview.py {slot.id}` "
                        f"(compact `strip.jpg`/`hero.jpg`), verify with `python3 tools/verify.py {slot.id}`, and save `.captures/agents/{slot.id}/timing.json`."
                    )
                rotated_fresh = False
                last_retry_kind = ""
            elif rotated_fresh or (
                session_gen > 0
                and not has_saved_session
                and existing_work
                and not (slot.role == "coordinator" and slot.coordinator_stage == "review")
                and not slot.review_feedback
            ):
                reason_txt = f" ({last_retry_reason[:120]})" if last_retry_reason else ""
                if slot.role == "coordinator":
                    prompt = (
                        f"Previous planning attempt timed out or stopped{reason_txt}. "
                        "Inspect existing files in `plan/` and finish writing `plan/manifest.json` and any remaining `plan/<world-id>.md` blueprints cleanly."
                    )
                elif slot.role == "engine":
                    prompt = (
                        f"Previous attempt timed out or stopped{reason_txt}. "
                        "Inspect existing files in `src/` and `docs/` on disk and continue right where it left off "
                        "to finish `src/engine.js`, `src/controls.js`, `src/frame.html`, and `docs/SCENE_GUIDE.md` cleanly. "
                        "Avoid reading large PNGs; stop once all 4 files are verified."
                    )
                else:
                    prompt = (
                        f"Previous attempt timed out or stopped{reason_txt}. "
                        f"Inspect your existing files on disk (`{target_file}`, `{slot.id}/index.html`, and `.captures/agents/{slot.id}/preview-passes.json`) "
                        f"and continue right where it left off without re-reading old screenshots. "
                        f"If another visual preview is needed and budget allows, inspect only compact `strip.jpg`/`hero.jpg` (never `hero.png`). "
                        f"Verify with `python3 tools/verify.py {slot.id}` until zero browser errors, save `.captures/agents/{slot.id}/timing.json`, and finish."
                    )
                rotated_fresh = False
            elif has_saved_session:
                if retry_count > 0 and last_retry_reason:
                    if slot.role == "coordinator":
                        target_desc = "`plan/review.json`" if slot.coordinator_stage == "review" else "`plan/manifest.json` and all `plan/<world-id>.md` files"
                        prompt = f"Previous API request hit a transient error ({last_retry_reason[:120]}). Continue right where you left off to finish {target_desc}."
                    elif slot.role == "engine":
                        prompt = (
                            f"Previous API request hit a transient error ({last_retry_reason[:120]}). "
                            "Continue right where you left off to finish `src/engine.js`, `src/controls.js`, `src/frame.html`, and `docs/SCENE_GUIDE.md`."
                        )
                    else:
                        prompt = (
                            f"Previous API request hit a transient error ({last_retry_reason[:120]}). "
                            f"Continue right where you left off for world `{slot.id}`, inspect only compact `strip.jpg`/`hero.jpg` if needed, "
                            f"verify with `python3 tools/verify.py {slot.id}` until zero browser errors, and save `.captures/agents/{slot.id}/timing.json`."
                        )
                elif slot.role == "coordinator":
                    target_desc = "`plan/review.json`" if slot.coordinator_stage == "review" else "`plan/manifest.json` and all `plan/<world-id>.md` files"
                    prompt = f"Session resumed after pause. Inspect `plan/` and continue right where you left off to complete {target_desc}."
                elif slot.role == "engine":
                    prompt = (
                        "Session resumed after pause. Inspect existing files in `src/` and `docs/`, continue right where you left off "
                        "to complete `src/engine.js`, `src/controls.js`, `src/frame.html`, and `docs/SCENE_GUIDE.md`, and stop once all 4 are verified."
                    )
                else:
                    prompt = (
                        f"Session resumed after pause. Inspect your existing files for world `{slot.id}`, continue right where you left off, "
                        f"verify with `python3 tools/verify.py {slot.id}` until zero browser errors, and save `.captures/agents/{slot.id}/timing.json`."
                    )
                if retry_count == 0:
                    self._append_log(slot, f"[resume] Resuming saved Pi session (resume #{resume_count})…")
            elif slot.role == "coordinator":
                scene_worlds = [s.world for s in self.slots if not _is_lead_role(s.role)]
                display_model = eff_model or self.export_model or ENGINE_LABELS.get(eff_backend, eff_backend)
                eff_kind = self.custom_kind if self.track in ("animation", "bitmap", "iso", "poly", "mix", "custom") else "art"
                scratch_t = self._is_scratch_target()
                if slot.coordinator_stage == "review":
                    done_worlds = [s.world for s in self.slots if not _is_lead_role(s.role) and s.status == "done"]
                    prompt = build_hybrid_coordinator_review_prompt(done_worlds or scene_worlds, kind=eff_kind, scratch_target=scratch_t)
                else:
                    prompt = build_hybrid_coordinator_plan_prompt(
                        scene_worlds,
                        prompt_style=self.prompt_style,
                        model=display_model,
                        effort=effort,
                        kind=eff_kind,
                        iso_size=self.iso_size if (self.track == "iso" or self.custom_kind == "iso") else None,
                        scratch_target=scratch_t,
                    )
            elif slot.role == "engine":
                scene_worlds = [s.world for s in self.slots if not _is_lead_role(s.role)]
                display_model = self.export_model or eff_model or ENGINE_LABELS.get(eff_backend, eff_backend)
                prompt = build_studio_engine_prompt(
                    scene_worlds,
                    prompt_style=self.prompt_style,
                    model=display_model,
                    effort=effort,
                    kind=self.custom_kind if self.track in ("animation", "bitmap", "iso", "custom") else "art",
                )
            else:
                display_model = self.export_model or eff_model or ENGINE_LABELS.get(eff_backend, eff_backend)
                prompt = build_worker_prompt(
                    slot.world,
                    self.mode,
                    self.max_passes,
                    prompt_style=self.prompt_style,
                    model=display_model,
                    effort=effort,
                    iso_size=self.iso_size if (self.track == "iso" or self.custom_kind == "iso") else None,
                    review_feedback=slot.review_feedback,
                    scratch_target=self._is_scratch_target(),
                )

            cmd = build_command(
                eff_backend,
                prompt,
                slot.world,
                self.run_dir,
                eff_model,
                provider=eff_provider,
                thinking=active_thinking,
                sampling=self.sampling,
                session_dir=sess_dir,
                session_id=sess_id,
            )
            self._append_log(slot, f"$ {' '.join(shlex.quote(c) for c in cmd[:4])} ...")

            env = dict(os.environ)
            env["PATH"] = _cli_search_path()
            env["VOXEL_MODEL"] = eff_model
            if self.export_model:
                env["VOXEL_EXPORT_MODEL"] = self.export_model
            env["VOXEL_TRACE"] = self.run_id
            env["VOXEL_SOURCE"] = "1"
            env["VOXEL_DIFF"] = "1"
            env["VOXEL_WORLD"] = slot.id
            env["VOXEL_BASE_WORLD"] = slot.base_id
            if slot.seed is not None:
                env["VOXEL_SEED"] = str(slot.seed)
            if self.sampling.get("temperature") is not None:
                env["VOXEL_TEMPERATURE"] = str(self.sampling["temperature"])
            if self.sampling.get("top_p") is not None:
                env["VOXEL_TOP_P"] = str(self.sampling["top_p"])
            if self.sampling.get("top_k") is not None:
                env["VOXEL_TOP_K"] = str(self.sampling["top_k"])
            if eff_thinking:
                env["VOXEL_THINKING"] = eff_thinking
            elif self.thinking:
                env["VOXEL_THINKING"] = self.thinking
            if effort:
                env["VOXEL_EFFORT"] = effort
            if self.max_passes:
                env["VOXEL_MAX_PASSES"] = str(self.max_passes)

            proc = subprocess.Popen(
                cmd,
                cwd=str(self.run_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            aborted_early = False
            with slot.lock:
                slot.proc = proc
                if self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                    aborted_early = True
            if aborted_early:
                self._kill_proc_group(proc, grace_s=0.5)
                return

            json_only = eff_backend in ("pi", "codex", "claude", "agy", "gemini")
            assert proc.stdout is not None
            try:
                for raw_line in proc.stdout:
                    if self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                        break
                    ev = parse_stream_event(raw_line, json_only=json_only)
                    lines = slot.apply_stream_event(ev, time.monotonic())
                    for ln in lines:
                        self._append_log(slot, ln)
            finally:
                try:
                    proc.stdout.close()
                except Exception:
                    pass

            if self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                self._kill_proc_group(proc, grace_s=0.5)

            with slot.lock:
                tail = slot.line_buf.strip()
                slot.line_buf = ""
            if tail:
                self._append_log(slot, tail)

            code = proc.wait()
            with slot.lock:
                slot.proc = None
                slot.exit_code = code
                if slot.status in ("paused", "stopped") or self.stop_event.is_set():
                    return
                err_msg = slot.last_assistant_error or (f"exit code {code}" if code != 0 else "")
                last_stop_reason = slot.last_stop_reason

            missing_rel = self._missing_deliverable(slot) if (code == 0 and not err_msg) else None
            if not err_msg and not missing_rel:
                with slot.lock:
                    slot.status = "done"
                    slot.error = ""
                    if slot.finished_at is None:
                        slot.finished_at = utc_now()
                    if slot.finished_mono is None:
                        slot.finished_mono = time.monotonic()
                return

            # Automatic retry on transient timeout / network / provider-overload errors
            max_retries = max(0, int(getattr(self, "max_retries", DEFAULT_MAX_RETRIES)))
            if eff_backend == "pi" and err_msg and is_transient_agent_error(err_msg) and retry_count < max_retries:
                next_retry = retry_count + 1
                is_to = is_timeout_agent_error(err_msg)
                consecutive_timeouts = (consecutive_timeouts + 1) if is_to else 0
                consecutive_length_stops = 0
                sess_bytes = self._session_jsonl_bytes(sess_dir, sess_id)
                use_fresh = bool(
                    is_to
                    and (
                        sess_bytes >= int(getattr(self, "retry_fresh_session_bytes", RETRY_FRESH_SESSION_BYTES))
                        or consecutive_timeouts >= 2
                    )
                )
                base_delay = float(getattr(self, "retry_backoff_base_s", RETRY_BACKOFF_BASE_S))
                max_delay = float(getattr(self, "retry_backoff_max_s", RETRY_BACKOFF_MAX_S))
                delay_s = min(max_delay, base_delay * (2 ** (next_retry - 1))) if base_delay > 0 else 0.0
                if delay_s >= 1.0:
                    delay_s = round(delay_s * random.uniform(0.85, 1.15), 1)
                with slot.lock:
                    slot.retry_count = next_retry
                    if use_fresh:
                        slot.session_gen += 1
                    else:
                        slot.resume_count += 1
                last_retry_reason = err_msg
                last_retry_kind = "transient"
                rotated_fresh = use_fresh
                size_note = f" (session {sess_bytes / (1024 * 1024):.1f} MB -> fresh compact context)" if use_fresh else " (resuming saved session)"
                self._append_log(
                    slot,
                    f"[retry {next_retry}/{max_retries}] Transient error: {err_msg[:140]}{size_note} — retrying in {delay_s:.1f}s…",
                )
                self.broadcast("agent", slot.to_dict(include_logs=False))
                if not self._sleep_interruptible(slot, delay_s):
                    return
                continue

            # Auto-continue when a reasoning turn was truncated at max_tokens (stopReason="length")
            # before emitting a tool call to create the deliverable.
            if eff_backend == "pi" and not err_msg and missing_rel and last_stop_reason == "length" and retry_count < max_retries:
                next_retry = retry_count + 1
                consecutive_length_stops += 1
                consecutive_timeouts = 0
                sess_bytes = self._session_jsonl_bytes(sess_dir, sess_id)
                use_fresh = bool(
                    sess_bytes >= int(getattr(self, "retry_fresh_session_bytes", RETRY_FRESH_SESSION_BYTES))
                    or consecutive_length_stops >= 2
                )
                prev_thinking = active_thinking
                if active_thinking in _THINKING_STEP_DOWN:
                    active_thinking = _THINKING_STEP_DOWN[active_thinking]
                base_delay = float(getattr(self, "retry_backoff_base_s", RETRY_BACKOFF_BASE_S))
                delay_s = min(3.0, base_delay) if base_delay > 0 else 0.0
                with slot.lock:
                    slot.retry_count = next_retry
                    if use_fresh:
                        slot.session_gen += 1
                    else:
                        slot.resume_count += 1
                last_retry_reason = missing_rel
                last_retry_kind = "length"
                rotated_fresh = use_fresh
                th_note = f", thinking {prev_thinking}->{active_thinking}" if active_thinking != prev_thinking else ""
                ctx_note = "fresh context" if use_fresh else "resuming session"
                self._append_log(
                    slot,
                    f"[retry {next_retry}/{max_retries}] Turn truncated at max_tokens (stopReason=length) before creating {missing_rel} ({ctx_note}{th_note}) — nudging agent to write deliverable in {delay_s:.1f}s…",
                )
                self.broadcast("agent", slot.to_dict(include_logs=False))
                if not self._sleep_interruptible(slot, delay_s):
                    return
                continue

            extra_err_log = ""
            with slot.lock:
                if slot.finished_at is None:
                    slot.finished_at = utc_now()
                if slot.finished_mono is None:
                    slot.finished_mono = time.monotonic()
                if slot.status != "stopped":
                    if err_msg:
                        slot.status = "error"
                        slot.error = err_msg
                    elif missing_rel:
                        slot.status = "error"
                        if last_stop_reason == "length":
                            slot.error = f"truncated at max_tokens (stopReason=length) before creating {missing_rel}"
                            extra_err_log = f"[error] Agent hit max_tokens (stopReason=length) without creating {missing_rel}"
                        else:
                            slot.error = f"missing deliverable ({missing_rel})"
                            extra_err_log = f"[error] Agent exited 0 without creating {missing_rel}"
                    else:
                        slot.status = "done"
            if extra_err_log:
                self._append_log(slot, extra_err_log)
            return

    def _persist_slot_timing(self, slot):
        if self.is_demo_run or (self.backend == "demo" and not any(s.backend and s.backend != "demo" for s in self.slots)) or not self.run_dir:
            return
        agent_dir = self.run_dir / ".captures" / "agents" / slot.id
        agent_dir.mkdir(parents=True, exist_ok=True)
        timing_path = agent_dir / "timing.json"
        slot_bk = slot.backend or self.backend
        if not timing_path.exists():
            timing_path.write_text(
                json.dumps(
                    {
                        "scene": slot.id,
                        "backend": slot_bk,
                        "model": slot.model or "",
                        "started_at": slot.started_at,
                        "finished_at": slot.finished_at,
                        "iterations": max(1, slot.passes),
                        "notes": f"Recorded by tools/arena.py ({slot_bk})",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        self._persist_run_telemetry()

    def _persist_run_telemetry(self):
        if self.is_demo_run or (self.backend == "demo" and not any(s.backend and s.backend != "demo" for s in self.slots)) or not self.run_dir:
            return
        tel_path = self.run_dir / ".captures" / "run" / "agent-telemetry.json"
        tel_path.parent.mkdir(parents=True, exist_ok=True)
        agents = []
        lead_engine = None
        scene_pf_intervals = []
        scene_pf_in = 0
        scene_pf_s = 0.0
        for s in self.slots:
            d = s.to_dict(include_logs=False)
            wall = max(0.1, d["elapsed_s"])
            with s.lock:
                steps = list(s.call_durations)
                committed_model_s = s.model_call_seconds
                committed_decode_s = s.decode_seconds
                pf_s = s.prefill_seconds
                pf_in = s.prefill_input_tokens
                ttft_samples = list(s.ttft_samples)
                if not _is_lead_role(s.role):
                    scene_pf_intervals.extend(s.prefill_intervals)
                    scene_pf_in += pf_in
                    scene_pf_s += pf_s
            # Pure model generation time (turn_start/message_start -> message_end), excluding tool execution time
            step_sum = committed_model_s if committed_model_s > 0 else (d["model_call_s"] if d["model_call_s"] > 0 else wall)
            decode_sum = committed_decode_s if committed_decode_s > 0 else (d["decode_s"] if d["decode_s"] > 0 else step_sum)
            sorted_steps = sorted(steps)
            med_call = round(sorted_steps[len(sorted_steps) // 2], 2) if sorted_steps else 0.0
            max_call = round(sorted_steps[-1], 2) if sorted_steps else 0.0
            p95_idx = min(len(sorted_steps) - 1, int(round(0.95 * (len(sorted_steps) - 1)))) if sorted_steps else 0
            p95_call = round(sorted_steps[p95_idx], 2) if sorted_steps else 0.0
            ttft_sum = round(sum(ttft_samples), 3)
            entry = {
                "scene": s.id,
                "calls": d["calls"],
                "output": d["output_tokens"],
                "input": d["input_tokens"],
                "cache": d["cache_read_tokens"],
                "step_sum": round(step_sum, 3),
                "decode_sum": round(decode_sum, 3),
                "prefill_sum": round(pf_s, 3),
                "prefill_input": pf_in,
                "prefill_tok_s": d["prefill_tok_s"],
                "ttft_sum": ttft_sum,
                "ttft_calls": len(ttft_samples),
                "mean_ttft_s": d["mean_ttft_s"],
                "active_wall": round(wall, 3),
                "steps": steps,
                "median_call_s": med_call,
                "p95_call_s": p95_call,
                "max_call_s": max_call,
                "started": d["started_at"],
                "finished": d["finished_at"],
                "iterations": max(1, d["passes"]),
            }
            if _is_lead_role(s.role):
                entry["role"] = s.role
                entry["backend"] = s.backend or self.backend
                entry["model"] = s.model or self.coordinator_model or ""
                lead_engine = entry
            else:
                agents.append(entry)
        scene_pf_per_agent = round(scene_pf_in / scene_pf_s, 1) if (scene_pf_s > 0.0 and scene_pf_in > 0) else 0.0
        scene_pf_agg = compute_prefill_aggregates(scene_pf_intervals, time.monotonic(), active=False)
        payload = {
            "generated_at": utc_now(),
            "source": f"tools/arena.py live stream telemetry ({self.backend}); step_sum excludes tool execution time",
            "prefill": {
                "prefill_input_tokens": scene_pf_in,
                "prefill_seconds": round(scene_pf_s, 3),
                "prefill_wall_seconds": scene_pf_agg["prefill_wall_s"],
                "prefill_tok_s_per_agent": scene_pf_per_agent,
                "mean_prefill_tok_s": scene_pf_agg["mean_prefill_tok_s"],
                "peak_prefill_tok_s": scene_pf_agg["peak_prefill_tok_s"],
            },
            "agents": agents,
        }
        if lead_engine is not None:
            payload["lead_engine"] = lead_engine
            if self.mode == "hybrid" or lead_engine.get("role") == "coordinator":
                payload["coordinator"] = lead_engine
                worker_tok = sum(int(a.get("output") or 0) for a in agents)
                coord_tok = int(lead_engine.get("output") or 0)
                tot_tok = worker_tok + coord_tok
                payload["hybrid"] = {
                    "coordinator_model": self.coordinator_model or lead_engine.get("model") or "",
                    "coordinator_backend": lead_engine.get("backend") or "",
                    "coordinator_tokens": coord_tok,
                    "worker_tokens": worker_tok,
                    "coordinator_share_pct": round(100.0 * coord_tok / tot_tok, 1) if tot_tok > 0 else 0.0,
                    "coordinator_seconds": round(float(lead_engine.get("active_wall") or 0.0), 2),
                    "worker_seconds": round(sum(float(a.get("active_wall") or 0.0) for a in agents), 2),
                    "revisions_requested": int(self.hybrid_revisions_requested or 0),
                }
        tel_path.write_text(
            json.dumps(payload, indent=2) + "\n",
            encoding="utf-8",
        )

    def _scan_artifacts(self, run_dir):
        return _scan_run_artifacts(run_dir)

    def load_local_run(self, raw_path):
        """Load an existing local run directory from runs/ or examples/ into this session for review."""
        run_dir = resolve_local_run_dir(self.root, raw_path)
        run_cfg = _safe_read_json(run_dir / "tools" / "run.json") or {}
        stats_obj = _safe_read_json(run_dir / "benchmark-stats.json") or {}
        tel_obj = _safe_read_json(run_dir / ".captures" / "run" / "agent-telemetry.json") or {}
        cat_worlds = catalog.all_catalog_worlds(catalog.load_catalog(run_dir)) or self.catalog_worlds()
        cat_by_id = {w["id"]: w for w in cat_worlds}
        scenes_by_id = {s["id"]: s for s in (stats_obj.get("scenes") or []) if s.get("id")}
        tel_by_id = {a["scene"]: a for a in (tel_obj.get("agents") or []) if a.get("scene")}
        specs_by_id = {sp["id"]: sp for sp in (run_cfg.get("world_specs") or []) if sp.get("id")}

        world_ids = list(run_cfg.get("worlds") or [])
        if not world_ids:
            world_ids = [s["id"] for s in (stats_obj.get("scenes") or []) if s.get("id")]
        if not world_ids:
            world_ids = [a["scene"] for a in (tel_obj.get("agents") or []) if a.get("scene")]
        if not world_ids:
            world_ids = sorted(
                p.parent.name
                for p in run_dir.glob("*/index.html")
                if p.parent.name not in ("tools", "src", "docs", ".captures")
            )

        self.stop_all()
        now_mono = time.monotonic()
        totals = stats_obj.get("totals") or {}
        tel_pf = tel_obj.get("prefill") if isinstance(tel_obj.get("prefill"), dict) else {}
        mode = str(run_cfg.get("mode") or stats_obj.get("mode") or "scratch")
        prompt_style = str(run_cfg.get("prompt_style") or stats_obj.get("prompt_style") or catalog.DEFAULT_PROMPT_STYLE)
        sampling = dict(run_cfg.get("sampling") or stats_obj.get("sampling") or {})
        model = catalog.resolve_effective_run_model(run_cfg, stats_obj, fallback="Archived Run")
        export_model = str(run_cfg.get("export_model") or stats_obj.get("export_model") or "").strip()
        hardware = str(run_cfg.get("hardware") or stats_obj.get("hardware") or "")
        run_id = str(run_cfg.get("run") or stats_obj.get("run") or run_dir.name)
        parallel_agents = int(run_cfg.get("parallel_agents") or stats_obj.get("parallel_agents") or len(world_ids) or 1)
        verified_dir = run_dir / ".captures" / "run" / "verified"

        slots = []
        # Include Lead Engine Architect (studio) or Hybrid Coordinator (hybrid) slot if recorded
        lead_tel = tel_obj.get("coordinator") or tel_obj.get("lead_engine")
        if mode in ("studio", "hybrid") and isinstance(lead_tel, dict):
            is_hyb = mode == "hybrid"
            lead_slot = AgentSlot(
                {
                    "id": HYBRID_COORDINATOR_ID if is_hyb else STUDIO_ENGINE_ID,
                    "base_id": HYBRID_COORDINATOR_ID if is_hyb else STUDIO_ENGINE_ID,
                    "index": "00",
                    "title": "Hybrid Coordinator" if is_hyb else "Lead Engine Architect",
                    "tag": "Coordinator · Plan & QA" if is_hyb else "Phase 0 · Shared Engine",
                    "role": "coordinator" if is_hyb else "engine",
                    "backend": str(lead_tel.get("backend") or run_cfg.get("coordinator_backend") or ""),
                    "model": str(lead_tel.get("model") or run_cfg.get("coordinator_model") or ""),
                    "thinking": str(run_cfg.get("coordinator_thinking") or ""),
                }
            )
            ready_file = (run_dir / "plan" / "manifest.json") if is_hyb else (run_dir / "src" / "engine.js")
            lead_slot.status = "done" if ready_file.is_file() else "stopped"
            lead_slot.output_tokens = int(lead_tel.get("output") or 0)
            lead_slot.committed_output_tokens = lead_slot.output_tokens
            lead_slot.input_tokens = int(lead_tel.get("input") or 0)
            lead_slot.cache_read_tokens = int(lead_tel.get("cache") or 0)
            lead_slot.calls = int(lead_tel.get("calls") or 0)
            lead_slot.passes = int(lead_tel.get("iterations") or 0)
            lead_slot.model_call_seconds = float(lead_tel.get("step_sum") or 0.0)
            lead_slot.decode_seconds = float(lead_tel.get("decode_sum") or 0.0)
            lead_slot.prefill_seconds = float(lead_tel.get("prefill_sum") or 0.0)
            lead_slot.prefill_input_tokens = int(lead_tel.get("prefill_input") or 0)
            lead_slot.archived_mean_ttft_s = float(lead_tel.get("mean_ttft_s") or 0.0) or None
            lead_slot.started_at = lead_tel.get("started")
            lead_slot.finished_at = lead_tel.get("finished")
            wall_l = float(lead_tel.get("active_wall") or 0.0)
            lead_slot.started_mono = now_mono - wall_l
            lead_slot.finished_mono = now_mono
            lead_label = "Hybrid Coordinator" if is_hyb else "Phase 0 Lead Engine Architect"
            lead_slot.logs.append(f"[archived] {lead_label} · {lead_slot.output_tokens:,} output tokens · {lead_slot.calls} calls")
            slots.append(lead_slot)

        for idx, wid in enumerate(world_ids):
            sp = specs_by_id.get(wid) or {}
            base_id = sp.get("base_id") or wid
            cw = cat_by_id.get(wid) or cat_by_id.get(base_id) or {}
            sc = scenes_by_id.get(wid) or {}
            tel = tel_by_id.get(wid) or {}
            ver = _safe_read_json(verified_dir / f"{wid}.json") or {}

            is_custom_slot = bool(sp.get("custom")) or (str(run_cfg.get("track") or "") == "custom")
            slot_prompt = str(sp.get("prompt") or (run_cfg.get("custom_prompt") if is_custom_slot else "") or "").strip()
            if is_custom_slot and not slot_prompt:
                pfile = run_dir / wid / "prompt.md"
                if pfile.is_file():
                    try:
                        raw_md = pfile.read_text(encoding="utf-8").strip()
                        lines = raw_md.splitlines()
                        if lines and lines[0].lstrip().startswith("#"):
                            raw_md = "\n".join(lines[1:]).strip()
                        raw_md = re.sub(r"\n+---\n+\*\*Variant Seed:.*$", "", raw_md, flags=re.S).strip()
                        slot_prompt = raw_md
                    except Exception:
                        pass

            world_meta = {
                "id": wid,
                "base_id": base_id,
                "index": str(sc.get("index") or cw.get("index") or f"{idx + 1:02d}"),
                "title": str(sc.get("title") or sp.get("title") or cw.get("title") or wid.replace("-", " ").title()),
                "tag": str(cw.get("tag") or "Voxel"),
                "kind": str(
                    sp.get("kind")
                    or cw.get("kind")
                    or (
                        "animation" if run_cfg.get("track") == "animation"
                        else ("iso" if run_cfg.get("track") == "iso" else ("bitmap" if run_cfg.get("track") == "bitmap" else "art"))
                    )
                ),
                "custom": is_custom_slot,
                "prompt": slot_prompt,
                "backend": str(sp.get("backend") or sc.get("backend") or ""),
                "model": str(sp.get("model") or sc.get("model") or ""),
                "provider": str(sp.get("provider") or sc.get("provider") or ""),
                "thinking": str(sp.get("thinking") or sc.get("thinking") or ""),
                "seed": sc.get("seed", sp.get("seed")),
                "variant": sc.get("variant", sp.get("variant")),
            }
            slot = AgentSlot(world_meta)
            slot.slot_idx = idx
            has_html = (run_dir / wid / "index.html").is_file()
            has_src = (run_dir / "src" / f"{wid}.js").is_file()
            slot.has_showcase = (run_dir / wid / "showcase.mp4").is_file()
            browser_errs = int(ver.get("browser_errors") or sc.get("browser_errors") or 0)
            if has_html or has_src:
                slot.status = "error" if browser_errs > 0 else "done"
                if browser_errs > 0:
                    slot.error = f"{browser_errs} browser error(s)"
            else:
                slot.status = "stopped"

            slot.rendered_voxels = int(ver.get("rendered_voxels") or sc.get("rendered_voxels") or 0)
            slot.output_tokens = int(sc.get("output_tokens") or tel.get("output") or 0)
            slot.committed_output_tokens = slot.output_tokens
            slot.input_tokens = int(sc.get("input_tokens") or tel.get("input") or 0)
            slot.cache_read_tokens = int(sc.get("cache_read_tokens") or tel.get("cache") or 0)
            slot.calls = int(sc.get("model_calls") or tel.get("calls") or 0)
            slot.passes = int(sc.get("iterations") or tel.get("iterations") or 0)
            slot.model_call_seconds = float(tel.get("step_sum") or sc.get("model_call_seconds") or 0.0)
            slot.decode_seconds = float(tel.get("decode_sum") or sc.get("decode_seconds") or 0.0)
            pf_s = float(tel.get("prefill_sum") or sc.get("prefill_seconds") or 0.0)
            pf_in = int(tel.get("prefill_input") or sc.get("prefill_input_tokens") or (slot.input_tokens if pf_s > 0 else 0))
            if pf_s <= 0.0 and slot.model_call_seconds > slot.decode_seconds > 0.0:
                pf_s = slot.model_call_seconds - slot.decode_seconds
                pf_in = slot.input_tokens
            slot.prefill_seconds = pf_s
            slot.prefill_input_tokens = pf_in
            slot.archived_mean_ttft_s = float(tel.get("mean_ttft_s") or sc.get("mean_ttft_seconds") or 0.0) or None
            slot.started_at = sc.get("started_at") or tel.get("started")
            slot.finished_at = sc.get("finished_at") or tel.get("finished")
            wall_s = float(sc.get("agent_active_seconds") or tel.get("active_wall") or sc.get("duration_seconds") or 0.0)
            slot.started_mono = now_mono - wall_s
            slot.finished_mono = now_mono

            # Populate clean review log lines for the pane & modal Stream view
            slot_eff_model = slot.model or model
            slot_eff_think = f" · effort={slot.thinking}" if slot.thinking else ""
            slot.logs.append(f"[archived] {run_id} · mode={mode} · prompts={prompt_style} · model={slot_eff_model}{slot_eff_think}")
            if has_html or has_src:
                fps_txt = f" · {ver.get('fps_median') or sc.get('fps_median')} fps" if (ver.get("fps_median") or sc.get("fps_median")) else ""
                vox_txt = f"{slot.rendered_voxels:,} voxels" if slot.rendered_voxels else "built"
                slot.logs.append(f"[scene] {vox_txt}{fps_txt} · {browser_errs} browser errors · showcase.mp4={'YES' if slot.has_showcase else 'missing'}")
            else:
                slot.logs.append("[scene] Deliverable not built in this archived run")
            if slot.output_tokens or slot.calls:
                rate_txt = f" · {round(slot.output_tokens / slot.model_call_seconds, 1)} tok/s" if slot.model_call_seconds > 0.2 else ""
                slot.logs.append(
                    f"[tokens] {slot.output_tokens:,} out · {slot.input_tokens:,} uncached in · {slot.cache_read_tokens:,} cache read · {slot.calls} calls{rate_txt}"
                )
            if slot.archived_mean_ttft_s or (slot.prefill_seconds > 0 and slot.prefill_input_tokens > 0):
                pf_rate = round(slot.prefill_input_tokens / slot.prefill_seconds, 1) if slot.prefill_seconds > 0 else 0.0
                slot.logs.append(
                    f"[prefill] {pf_rate} tok/s · mean TTFT {slot.archived_mean_ttft_s or 0:.2f}s · {slot.prefill_seconds:.1f}s prefill"
                )
            checks = ver.get("checks") or []
            if checks:
                slot.logs.append(f"[verify] PASS · {', '.join(str(c) for c in checks)}")
            slot.logs.append("// Click this pane -> 3D Preview to explore interactively, or Save PNG / Showcase MP4")
            slots.append(slot)

        wall_total = float(totals.get("agent_team_wall_seconds") or totals.get("duration_seconds") or 0.0)
        if wall_total <= 0.0:
            starts = [t for t in (_parse_iso_epoch(s.started_at) for s in slots) if t is not None]
            ends = [t for t in (_parse_iso_epoch(s.finished_at) for s in slots) if t is not None]
            if starts and ends and max(ends) > min(starts):
                wall_total = max(ends) - min(starts)
            else:
                wall_total = max((s.elapsed_s(now_mono) for s in slots), default=0.0)

        artifacts = self._scan_artifacts(run_dir)
        has_any_art = bool(artifacts["stats"] or artifacts["contact_sheet"] or artifacts["highlight_reel"] or artifacts["showcases"])
        pp_steps = [
            {"name": "stats", "status": "done" if artifacts["stats"] else "pending", "elapsed_s": 0.0},
            {"name": "sheet", "status": "done" if artifacts["contact_sheet"] else "pending", "elapsed_s": 0.0},
            {"name": "film", "status": "done" if (artifacts["highlight_reel"] or artifacts["showcases"] > 0) else "pending", "elapsed_s": 0.0},
        ]
        pp_state = {
            "status": "done" if has_any_art else "idle",
            "run_id": run_id,
            "step": "",
            "step_index": len(pp_steps) if has_any_art else 0,
            "step_total": len(pp_steps),
            "steps": pp_steps if has_any_art else [],
            "log": (
                f"Reviewing local run {run_id} · contact-sheet={'OK' if artifacts['contact_sheet'] else 'missing'} · "
                f"highlight-reel={'OK' if artifacts['highlight_reel'] else 'missing'} · {artifacts['showcases']} showcase MP4s"
                if has_any_art
                else ""
            ),
            "error": "",
            "artifacts": artifacts,
        }

        archived_pf = {
            "peak_prefill_tok_s": float(totals.get("peak_prefill_tok_s") or tel_pf.get("peak_prefill_tok_s") or 0.0),
            "mean_prefill_tok_s": float(totals.get("mean_prefill_tok_s") or tel_pf.get("mean_prefill_tok_s") or 0.0),
            "prefill_wall_s": float(
                (stats_obj.get("telemetry") or {}).get("totals", {}).get("prefill_wall_seconds")
                or tel_pf.get("prefill_wall_seconds")
                or 0.0
            ),
            "prefill_tok_s": float(totals.get("prefill_tok_s_per_agent") or tel_pf.get("prefill_tok_s_per_agent") or 0.0),
            "mean_ttft_s": float(totals.get("mean_ttft_seconds") or 0.0),
        }

        slot_backends = sorted({s.backend for s in slots if s.backend})
        archived_backend = "multi" if len(slot_backends) > 1 else (slot_backends[0] if slot_backends else "pi")
        with self.lock:
            self._run_seq += 1
            self.run_id = run_id
            self.run_dir = run_dir
            self.model = model
            self.explicit_model = model
            self.is_multi_engine = len(slot_backends) > 1
            self.is_demo_run = False
            self.export_model = export_model
            self.provider = str(sampling.get("provider") or "")
            self.thinking = str(sampling.get("thinking") or sampling.get("effort") or "")
            self.hardware = hardware
            self.backend = archived_backend
            self.mode = mode
            first_custom_slot = next((s for s in slots if s.custom and s.prompt), None)
            self.track = str(run_cfg.get("track") or ("animation" if any(s.kind == "animation" for s in slots) else catalog.DEFAULT_TRACK))
            self.custom_prompt = str(run_cfg.get("custom_prompt") or (first_custom_slot.prompt if first_custom_slot else "") or "").strip()
            self.custom_title = str(
                run_cfg.get("custom_title")
                or (re.sub(r"\s+#\d+$", "", re.sub(r"\s+·\s+[^·]+$", "", first_custom_slot.title)) if first_custom_slot else "")
                or ""
            ).strip()
            self.custom_kind = str(
                run_cfg.get("custom_kind")
                or run_cfg.get("kind")
                or (first_custom_slot.kind if first_custom_slot else ("animation" if self.track == "animation" else "art"))
            ).strip().lower()
            try:
                self.iso_size = int(run_cfg.get("iso_size") or 72)
            except Exception:
                self.iso_size = 72
            self.prompt_style = prompt_style
            self.sampling = sampling
            self.parallel_agents = parallel_agents
            self.phase = "done"
            self.running = False
            self.paused = False
            self.paused_total_s = 0.0
            self.paused_since_mono = None
            self.started_at = stats_obj.get("generated_at") or (slots[0].started_at if slots else None)
            self.started_mono = now_mono - max(0.0, wall_total)
            self.finished_mono = now_mono
            self.peak_tok_s = float(totals.get("peak_parallel_tok_s") or totals.get("parallel_tok_s") or 0.0)
            self.agg_samples.clear()
            self.slots = slots
            self.slots_by_id = {s.id: s for s in slots}
            self.history.clear()
            self.archived = True
            self.archived_prefill = archived_pf
            self.postproc = pp_state

        snap = self.aggregate_snapshot(include_logs=True)
        self.broadcast("state", snap)
        return snap

    def _build_postproc_plan(self, run_dir, include_film=True, film_jobs=2):
        run_dir = Path(run_dir)
        film_jobs = max(1, min(2, int(film_jobs or 2)))
        py = sys.executable
        plan = []
        if (run_dir / "tools" / "build.py").is_file() and (run_dir / "src" / "frame.html").is_file():
            plan.append(("build", [py, "tools/build.py"], run_dir))
        if (run_dir / "tools" / "verify.py").is_file():
            plan.append(("verify", [py, "tools/verify.py", "--no-build"], run_dir))
        if (run_dir / "tools" / "capture.py").is_file():
            plan.append(("capture", [py, "tools/capture.py", "--shots"], run_dir))
        elif (self.root / "tools" / "capture.py").is_file():
            plan.append(("capture", [py, str(self.root / "tools" / "capture.py"), "--shots", "--root", str(run_dir)], run_dir))
        if (run_dir / "tools" / "stats.py").is_file():
            plan.append(("stats", [py, "tools/stats.py"], run_dir))
        if (run_dir / "tools" / "sheet.py").is_file():
            plan.append(("sheet", [py, "tools/sheet.py"], run_dir))
        if include_film:
            if (run_dir / "tools" / "film.py").is_file():
                plan.append(("film", [py, "tools/film.py", "--reel", "--jobs", str(film_jobs)], run_dir))
            elif (self.root / "tools" / "film.py").is_file():
                plan.append(("film", [py, str(self.root / "tools" / "film.py"), "--reel", "--jobs", str(film_jobs), "--root", str(run_dir)], run_dir))
        if (run_dir / "tools" / "verify.py").is_file():
            plan.append(("gallery", [py, "tools/verify.py", "--gallery"], run_dir))
        if (self.root / "tools" / "judge.py").is_file():
            plan.append(("index", [py, "tools/judge.py", "index"], self.root))
        return plan

    def _upgrade_run_tools(self, target_dir):
        """Refresh copied post-production scripts in an existing run dir whenever the repo version differs."""
        if not target_dir:
            return
        run_dir = Path(target_dir).resolve()
        if run_dir == self.root.resolve() or not run_dir.is_dir():
            return
        tools_dir = run_dir / "tools"
        if not tools_dir.is_dir():
            return
        for rel_name in ("catalog.py", "build.py", "stats.py", "sheet.py", "film.py", "film_overlay.js"):
            src_f = self.root / "tools" / rel_name
            dst_f = tools_dir / rel_name
            if not src_f.is_file():
                continue
            if not dst_f.is_file() and rel_name != "film_overlay.js":
                continue
            try:
                if (not dst_f.is_file()) or (src_f.read_bytes() != dst_f.read_bytes()):
                    shutil.copyfile(src_f, dst_f)
            except Exception:
                pass
        # Also upgrade untouched fixed-engine HD-2D bitmap engine copy if it lacks present()
        cfg_path = tools_dir / "run.json"
        eng_dst = run_dir / "src" / "engine.js"
        eng_src = self.root / "src-bitmap" / "engine.js"
        if cfg_path.is_file() and eng_dst.is_file() and eng_src.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                if cfg.get("mode") == "fixed-engine" and catalog.is_bitmap_world(run_cfg=cfg):
                    txt = eng_dst.read_text(encoding="utf-8", errors="ignore")
                    if "pixel-forge-hd2d" in txt and "present(" not in txt:
                        shutil.copyfile(eng_src, eng_dst)
            except Exception:
                pass

    def _sync_export_model_to_run_dir(self, target_dir, export_model, upgrade_tools=False):
        """Persist `export_model` to <target_dir>/tools/run.json (and upgrade legacy run scripts if needed)."""
        if not target_dir:
            return
        run_dir = Path(target_dir).resolve()
        if run_dir == self.root.resolve() or not run_dir.is_dir():
            return
        cfg_path = run_dir / "tools" / "run.json"
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(cfg, dict):
                    if export_model:
                        cfg["export_model"] = export_model
                    else:
                        cfg.pop("export_model", None)
                    tmp = cfg_path.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    os.replace(tmp, cfg_path)
            except Exception:
                pass
        if upgrade_tools:
            self._upgrade_run_tools(run_dir)

    def set_export_model(self, export_model):
        clean = str(export_model or "").strip()
        with self.lock:
            self.export_model = clean
            target_dir = self.run_dir
        self._sync_export_model_to_run_dir(target_dir, clean, upgrade_tools=False)
        snap = self.aggregate_snapshot(include_logs=False)
        self.broadcast("tick", snap)
        return snap

    def start_finalize(self, run_dir=None, include_film=True, film_jobs=2, blocking=False, export_model=None):
        target_dir = Path(run_dir).resolve() if run_dir else (Path(self.run_dir).resolve() if self.run_dir else None)
        if not target_dir or not target_dir.is_dir():
            raise ValueError("No active run directory to finalize")
        if self.backend == "demo" and not any((s.backend and s.backend != "demo") for s in self.slots) and run_dir is None:
            raise ValueError("Demo mode does not generate real scenes to finalize")
        with self.lock:
            if export_model is not None:
                self.export_model = str(export_model or "").strip()
            active_export_model = self.export_model
        if export_model is not None or active_export_model:
            self._sync_export_model_to_run_dir(target_dir, active_export_model, upgrade_tools=True)
        else:
            self._upgrade_run_tools(target_dir)
        with self.lock:
            if self.postproc.get("status") == "running":
                return dict(self.postproc)
            self.run_dir = target_dir
            if not self.run_id:
                self.run_id = target_dir.name
            plan = self._build_postproc_plan(target_dir, include_film=include_film, film_jobs=film_jobs)
            self.postproc = {
                "status": "running",
                "run_id": target_dir.name,
                "step": plan[0][0] if plan else "",
                "step_index": 0,
                "step_total": len(plan),
                "steps": [{"name": name, "status": "pending", "elapsed_s": 0.0} for name, _, _ in plan],
                "log": f"Starting post-production in {target_dir.name}…",
                "error": "",
                "artifacts": self._scan_artifacts(target_dir),
            }
        self.broadcast("tick", self.aggregate_snapshot(include_logs=False))
        if blocking:
            self._run_postproc(target_dir, plan)
            return dict(self.postproc)
        t = threading.Thread(target=self._run_postproc, args=(target_dir, plan), daemon=True)
        t.start()
        return dict(self.postproc)

    def _run_postproc(self, run_dir, plan):
        try:
            try:
                if self.slots:
                    self._persist_run_telemetry()
            except Exception:
                pass

            for idx, (name, cmd, cwd) in enumerate(plan):
                t0 = time.monotonic()
                with self.lock:
                    self.postproc["step"] = name
                    self.postproc["step_index"] = idx + 1
                    self.postproc["steps"][idx]["status"] = "running"
                    self.postproc["log"] = f"[{idx+1}/{len(plan)}] Running {name}…"
                self.broadcast("tick", self.aggregate_snapshot(include_logs=False))

                step_lock = (self._index_lock if (name == "index" and self._index_lock is not None) else contextlib.nullcontext())
                with step_lock:
                    proc = subprocess.Popen(
                        cmd,
                        cwd=str(cwd),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        bufsize=1,
                        start_new_session=True,
                    )
                    with self.lock:
                        self.postproc_proc = proc
                    last_lines = collections.deque(maxlen=12)
                    assert proc.stdout is not None
                    for ln in proc.stdout:
                        s = ln.strip()
                        if s:
                            last_lines.append(s)
                            with self.lock:
                                self.postproc["log"] = f"[{name}] {s[:200]}"
                                self.postproc["artifacts"] = self._scan_artifacts(run_dir)
                            self.broadcast("tick", self.aggregate_snapshot(include_logs=False))
                    code = proc.wait()
                elapsed = round(time.monotonic() - t0, 1)
                failed = False
                with self.lock:
                    self.postproc_proc = None
                    self.postproc["steps"][idx]["elapsed_s"] = elapsed
                    self.postproc["artifacts"] = self._scan_artifacts(run_dir)
                    if code != 0:
                        self.postproc["steps"][idx]["status"] = "error"
                        tail = " | ".join(last_lines)[-320:]
                        if name in ("verify", "gallery", "index"):
                            self.postproc["log"] = f"[{name}] warning (exit {code}): {tail}"
                        else:
                            self.postproc["status"] = "error"
                            self.postproc["error"] = f"{name} exited {code}: {tail}"
                            self.postproc["log"] = self.postproc["error"]
                            failed = True
                    else:
                        self.postproc["steps"][idx]["status"] = "done"
                self.broadcast("tick", self.aggregate_snapshot(include_logs=False))
                if failed:
                    return

            with self.lock:
                self.postproc["status"] = "done"
                self.postproc["artifacts"] = self._scan_artifacts(run_dir)
                art = self.postproc["artifacts"]
                self.postproc["log"] = (
                    f"Post-production complete · contact-sheet.png={'OK' if art['contact_sheet'] else 'missing'} · "
                    f"contact-sheet.gif={'OK' if art.get('contact_sheet_gif') else 'missing'} · "
                    f"highlight-reel.mp4={'OK' if art['highlight_reel'] else 'missing'} · {art['showcases']} showcase MP4s"
                )
            self.broadcast("tick", self.aggregate_snapshot(include_logs=False))
        except Exception as exc:
            with self.lock:
                self.postproc_proc = None
                self.postproc["status"] = "error"
                self.postproc["error"] = f"{type(exc).__name__}: {exc}"
                self.postproc["log"] = self.postproc["error"]
            self.broadcast("tick", self.aggregate_snapshot(include_logs=False))

    def _check_run_finished(self):
        should_finalize = False
        with self.lock:
            if not self.slots or self._hybrid_pipeline_active:
                return
            still_running = any(s.status in ("queued", "coding", "paused") for s in self.slots)
            if not still_running:
                was_running = self.running
                if self.running:
                    self.running = False
                self.paused = False
                self.paused_since_mono = None
                self.phase = "done"
                if self.started_mono is not None and self.finished_mono is None:
                    self.finished_mono = time.monotonic()
                done_count = sum(1 for s in self.slots if not _is_lead_role(s.role) and s.status == "done")
                if (
                    was_running
                    and self.auto_finalize
                    and self.backend != "demo"
                    and not self.stop_event.is_set()
                    and done_count > 0
                    and self.run_dir
                ):
                    should_finalize = True
        if not still_running:
            self.broadcast("tick", self.aggregate_snapshot(include_logs=False))
        if should_finalize:
            try:
                self.start_finalize()
            except Exception:
                pass

    def _ticker_loop(self):
        last_hist = 0.0
        last_persist = 0.0
        while not self._closed.is_set():
            self._closed.wait(0.25)
            if self._closed.is_set():
                break
            snap = self.aggregate_snapshot(include_logs=False)
            now = time.monotonic()
            if snap["running"] and not snap.get("paused") and now - last_hist >= 1.0:
                last_hist = now
                with self.lock:
                    self.history.append(
                        {
                            "t": round(snap["elapsed_s"], 1),
                            "tok_s": snap["agg_tok_s"],
                            "active": snap["active_agents"],
                        }
                    )
            if snap["running"] and not snap.get("paused") and now - last_persist >= 10.0:
                last_persist = now
                try:
                    self._persist_run_telemetry()
                except Exception:
                    pass
            if (self._event_sink is not None or self.subscribers) and snap["running"]:
                self.broadcast("tick", snap)


class ArenaHub:
    """Manages multiple concurrent ArenaManager sessions inside one Mission Control server."""

    def __init__(self, root=ROOT, pi_models_path=None, initial_manager=None):
        self.root = Path(root)
        self.pi_models_path = pi_models_path
        self.lock = threading.Lock()
        self.run_dir_lock = threading.Lock()
        self.index_lock = threading.Lock()
        self.subscribers = set()
        self.sub_lock = threading.Lock()
        self.sessions = {}
        self._seq = 0
        self.active_session_id = None
        self._last_sessions_push = 0.0
        self._comparison_lock = threading.Lock()
        self._comparison_cancel = threading.Event()
        self._comparison_job = {
            "id": "",
            "status": "idle",
            "progress": 0,
            "layout": "",
            "preset": compare_video.DEFAULT_PRESET,
            "runs": [],
            "models": [],
            "output_name": "",
            "output_url": "",
            "download_url": "",
            "width": 0,
            "height": 0,
            "duration_s": 0.0,
            "size_bytes": 0,
            "size_label": "",
            "elapsed_s": 0.0,
            "started_at": 0.0,
            "message": "",
            "error": "",
        }

        if initial_manager is not None:
            initial_manager._event_sink = self._on_session_event
            initial_manager._run_dir_lock = self.run_dir_lock
            initial_manager._index_lock = self.index_lock
            sid = initial_manager.session_id or "session-1"
            initial_manager.session_id = sid
            if not initial_manager.session_name:
                initial_manager.session_name = "Session 1"
            self.sessions[sid] = initial_manager
            self.active_session_id = sid
            self._seq = 1
        else:
            self.create_session(name="Session 1", broadcast_update=False)

    def subscribe(self):
        q = queue.Queue(maxsize=1000)
        with self.sub_lock:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q):
        with self.sub_lock:
            self.subscribers.discard(q)

    def broadcast(self, event, data):
        payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        with self.sub_lock:
            dead = []
            for q in self.subscribers:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.subscribers.discard(q)

    def _on_session_event(self, session_id, event, data):
        self.broadcast(event, data)
        now = time.monotonic()
        force_summary = event in ("state", "agent") or (
            event == "tick" and isinstance(data, dict) and not data.get("running")
        )
        if force_summary or (event == "tick" and now - self._last_sessions_push >= 0.5):
            self._last_sessions_push = now
            self.broadcast("sessions", self.list_sessions())

    def create_session(self, name=None, broadcast_update=True):
        with self.lock:
            if len(self.sessions) >= MAX_SESSIONS:
                raise ValueError(f"Maximum of {MAX_SESSIONS} concurrent sessions reached")
            self._seq += 1
            sid = f"session-{self._seq}"
            while sid in self.sessions:
                self._seq += 1
                sid = f"session-{self._seq}"
            clean_name = str(name or "").strip()[:48] or f"Session {self._seq}"
            mgr = ArenaManager(
                self.root,
                pi_models_path=self.pi_models_path,
                session_id=sid,
                session_name=clean_name,
                event_sink=self._on_session_event,
                run_dir_lock=self.run_dir_lock,
                index_lock=self.index_lock,
            )
            self.sessions[sid] = mgr
            if not self.active_session_id:
                self.active_session_id = sid
        snap = mgr.aggregate_snapshot(include_logs=True)
        if broadcast_update:
            self.broadcast("sessions", self.list_sessions())
        return snap

    def get_session(self, session_id=None):
        with self.lock:
            sid = session_id or self.active_session_id
            if sid and sid in self.sessions:
                return self.sessions[sid]
            if not session_id and self.sessions:
                first_id = next(iter(self.sessions))
                self.active_session_id = first_id
                return self.sessions[first_id]
        raise KeyError(f"Unknown session: {session_id}")

    def rename_session(self, session_id, name):
        clean_name = str(name or "").strip()[:48]
        if not clean_name:
            raise ValueError("Session name cannot be empty")
        sess = self.get_session(session_id)
        with sess.lock:
            sess.session_name = clean_name
        summary = self.list_sessions()
        self.broadcast("sessions", summary)
        return summary

    def delete_session(self, session_id, grace_s=1.5):
        with self.lock:
            if session_id not in self.sessions:
                raise KeyError(f"Unknown session: {session_id}")
            if len(self.sessions) <= 1:
                raise ValueError("Cannot delete the last remaining session")
            sess = self.sessions.pop(session_id)
            if self.active_session_id == session_id:
                self.active_session_id = next(iter(self.sessions))
        sess.close(grace_s=grace_s)
        summary = self.list_sessions()
        self.broadcast("sessions", summary)
        return summary

    def list_sessions(self):
        with self.lock:
            ordered = list(self.sessions.values())
            active_id = self.active_session_id
        summaries = [s.summary_dict() for s in ordered]
        return {
            "sessions": summaries,
            "active_session_id": active_id,
            "max_sessions": MAX_SESSIONS,
            "totals": {
                "total_sessions": len(summaries),
                "running_sessions": sum(1 for s in summaries if s["running"]),
                "paused_sessions": sum(1 for s in summaries if s["running"] and s.get("paused")),
                "total_active_agents": sum(s["active_agents"] for s in summaries),
                "total_agents": sum(s["world_count"] for s in summaries),
                "total_done_agents": sum(s["done_agents"] for s in summaries),
                "total_agg_tok_s": round(sum(s["agg_tok_s"] for s in summaries), 1),
                "total_output_tokens": sum(s["total_output_tokens"] for s in summaries),
            },
        }

    def catalog_worlds(self):
        return self.get_session().catalog_worlds()

    def catalog_animations(self):
        return self.get_session().catalog_animations()

    def catalog_iso_worlds(self):
        return self.get_session().catalog_iso_worlds()

    def catalog_graphic_worlds(self):
        return self.get_session().catalog_graphic_worlds()

    def catalog_mix_worlds(self):
        return self.get_session().catalog_mix_worlds()

    def list_custom_prompts(self):
        return catalog.load_saved_custom_prompts(self.root)

    def save_custom_prompt(self, prompt_text, *, title="", prompt_id="", kind="art"):
        with self.lock:
            saved = catalog.save_custom_prompt(
                prompt_text,
                title=title,
                prompt_id=prompt_id,
                kind=kind,
                root=self.root,
            )
            prompts = catalog.load_saved_custom_prompts(self.root)
        self.broadcast("custom_prompts", {"prompts": prompts})
        return {"ok": True, "prompt": saved, "prompts": prompts}

    def delete_custom_prompt(self, prompt_id):
        pid = str(prompt_id or "").strip()
        if not pid:
            raise ValueError("Custom prompt id is required")
        with self.lock:
            removed = catalog.delete_saved_custom_prompt(pid, root=self.root)
            if not removed:
                raise FileNotFoundError(f"Saved custom prompt not found: {pid!r}")
            prompts = catalog.load_saved_custom_prompts(self.root)
        self.broadcast("custom_prompts", {"prompts": prompts})
        return {"ok": True, "id": pid, "prompts": prompts}

    def start_run(self, params, session_id=None):
        sid = session_id or (params.get("session_id") if isinstance(params, dict) else None)
        sess = self.get_session(sid)
        return sess.start_run(params)

    def stop_all_sessions(self, grace_s=1.5):
        with self.lock:
            all_sess = list(self.sessions.values())
        threads = [
            threading.Thread(target=s.stop_all, kwargs={"grace_s": grace_s}, daemon=True)
            for s in all_sess
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=grace_s + 2.0)
        summary = self.list_sessions()
        self.broadcast("sessions", summary)
        return summary

    def stop_all(self, world_id=None, session_id=None, all_sessions=False, grace_s=1.5):
        if all_sessions or (session_id is None and world_id is None):
            self.stop_all_sessions(grace_s=grace_s)
            return
        self.get_session(session_id).stop_all(world_id=world_id, grace_s=grace_s)

    def pause_session(self, session_id=None, world_id=None, grace_s=1.5):
        snap = self.get_session(session_id).pause_run(world_id=world_id, grace_s=grace_s)
        self.broadcast("sessions", self.list_sessions())
        return snap

    def resume_session(self, session_id=None, world_id=None):
        snap = self.get_session(session_id).resume_run(world_id=world_id)
        self.broadcast("sessions", self.list_sessions())
        return snap

    def retry_agent(self, session_id=None, world_id=None, fresh_session=False, rebuild=False):
        snap = self.get_session(session_id).retry_agent(
            world_id=world_id,
            fresh_session=fresh_session,
            rebuild=rebuild,
        )
        self.broadcast("sessions", self.list_sessions())
        return snap

    def set_parallel(self, parallel, session_id=None):
        snap = self.get_session(session_id).set_parallel(parallel)
        self.broadcast("sessions", self.list_sessions())
        return snap

    def set_export_model(self, export_model, session_id=None):
        snap = self.get_session(session_id).set_export_model(export_model)
        self.broadcast("sessions", self.list_sessions())
        return snap

    def clear_logs(self, world_id=None, session_id=None):
        self.get_session(session_id).clear_logs(world_id=world_id)

    def aggregate_snapshot(self, include_logs=False, session_id=None):
        return self.get_session(session_id).aggregate_snapshot(include_logs=include_logs)

    def start_finalize(self, run_dir=None, include_film=True, film_jobs=2, blocking=False, session_id=None, export_model=None):
        resolved_dir = resolve_local_run_dir(self.root, run_dir) if (run_dir and not Path(run_dir).is_absolute()) else run_dir
        return self.get_session(session_id).start_finalize(
            run_dir=resolved_dir,
            include_film=include_film,
            film_jobs=film_jobs,
            blocking=blocking,
            export_model=export_model,
        )

    def list_local_runs(self):
        runs = scan_local_runs(self.root)
        return {"runs": runs, "total": len(runs)}

    def comparison_job_snapshot(self):
        with self._comparison_lock:
            snap = dict(self._comparison_job)
            if snap.get("status") == "running" and snap.get("started_at"):
                snap["elapsed_s"] = round(max(0.0, time.monotonic() - float(snap["started_at"])), 1)
            snap.pop("started_at", None)
            return snap

    def list_comparisons(self):
        return {
            "files": compare_video.list_comparisons(self.root),
            "presets": compare_video.presets_public(),
            "default_preset": compare_video.DEFAULT_PRESET,
            "job": self.comparison_job_snapshot(),
        }

    def start_comparison(self, run_paths, preset=compare_video.DEFAULT_PRESET, filename="", blocking=False):
        if not isinstance(run_paths, list) or len(run_paths) not in (2, 4):
            raise ValueError("Select 2 runs (top/bottom) or 4 runs (2x2 grid) to build a comparison video")
        preset_id = str(preset or compare_video.DEFAULT_PRESET).strip().lower()
        geom = compare_video.resolve_geometry(len(run_paths), preset_id=preset_id)

        resolved_videos = []
        rel_runs = []
        model_labels = []
        root_resolved = self.root.resolve()
        for raw_p in run_paths:
            run_dir = resolve_local_run_dir(root_resolved, raw_p)
            reel_path = run_dir / "highlight-reel.mp4"
            if not reel_path.is_file():
                raise FileNotFoundError(
                    f"Run {run_dir.name!r} does not have highlight-reel.mp4 yet (run Finalize first)"
                )
            resolved_videos.append(reel_path)
            rel_runs.append(run_dir.relative_to(root_resolved).as_posix())
            stats_obj = _safe_read_json(run_dir / "benchmark-stats.json") or {}
            run_cfg = _safe_read_json(run_dir / "tools" / "run.json") or {}
            model_name = catalog.resolve_export_model(
                stats_obj,
                fallback=catalog.resolve_export_model(run_cfg, fallback=run_dir.name),
            )
            model_labels.append(model_name)

        comp_dir = (root_resolved / "comparisons").resolve()
        comp_dir.mkdir(parents=True, exist_ok=True)
        custom_name = compare_video.sanitize_filename(filename) if str(filename or "").strip() else ""
        out_name = custom_name or compare_video.default_output_filename(model_labels, geom["layout"], preset_id)
        out_path = (comp_dir / out_name).resolve()
        try:
            out_path.relative_to(comp_dir)
        except ValueError:
            raise ValueError("Invalid output filename")
        if out_path.exists():
            stem = out_path.stem
            idx = 2
            while out_path.exists():
                out_name = f"{stem}-{idx}.mp4"
                out_path = (comp_dir / out_name).resolve()
                idx += 1

        job_id = f"cmp-{int(time.time() * 1000)}"
        with self._comparison_lock:
            if self._comparison_job.get("status") == "running":
                raise RuntimeError("A comparison video render is already in progress")
            self._comparison_cancel = threading.Event()
            cancel_ev = self._comparison_cancel
            self._comparison_job = {
                "id": job_id,
                "status": "running",
                "progress": 0,
                "layout": geom["layout"],
                "preset": geom["preset"],
                "runs": list(rel_runs),
                "models": list(model_labels),
                "output_name": out_name,
                "output_url": f"/comparisons/{out_name}",
                "download_url": f"/comparisons/{out_name}?download=1",
                "width": geom["out_w"],
                "height": geom["out_h"],
                "duration_s": 0.0,
                "size_bytes": 0,
                "size_label": "",
                "elapsed_s": 0.0,
                "started_at": time.monotonic(),
                "message": f"Encoding {geom['layout']} ({geom['out_w']}x{geom['out_h']}, CRF {geom['crf']})…",
                "error": "",
            }

        self.broadcast("comparison", self.list_comparisons())

        def _worker():
            last_push = [0.0]

            def _on_progress(pct, out_s, total_s):
                now = time.monotonic()
                with self._comparison_lock:
                    self._comparison_job["progress"] = int(pct)
                    self._comparison_job["message"] = (
                        f"Encoding {geom['layout']} ({geom['out_w']}x{geom['out_h']}) · "
                        f"{out_s:.1f}s / {total_s:.1f}s ({pct}%)"
                    )
                if now - last_push[0] >= 0.4 or pct >= 100:
                    last_push[0] = now
                    self.broadcast("comparison", {"job": self.comparison_job_snapshot()})

            try:
                result = compare_video.compose_comparison_video(
                    resolved_videos,
                    out_path,
                    preset_id=geom["preset"],
                    on_progress=_on_progress,
                    cancel_event=cancel_ev,
                )
                created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                compare_video.record_comparison_meta(
                    root_resolved,
                    out_name,
                    {
                        "layout": result["layout"],
                        "preset": result["preset"],
                        "runs": list(rel_runs),
                        "models": list(model_labels),
                        "width": result["width"],
                        "height": result["height"],
                        "duration_s": result["duration_s"],
                        "created_at": created_at,
                    },
                )
                with self._comparison_lock:
                    self._comparison_job.update(
                        {
                            "status": "done",
                            "progress": 100,
                            "width": result["width"],
                            "height": result["height"],
                            "duration_s": result["duration_s"],
                            "size_bytes": result["size_bytes"],
                            "size_label": result["size_label"],
                            "elapsed_s": result["elapsed_s"],
                            "message": (
                                f"Ready · {result['width']}x{result['height']} · "
                                f"{result['size_label']} in {result['elapsed_s']:.1f}s"
                            ),
                            "error": "",
                        }
                    )
            except Exception as exc:
                with self._comparison_lock:
                    self._comparison_job.update(
                        {
                            "status": "error",
                            "elapsed_s": round(
                                max(0.0, time.monotonic() - float(self._comparison_job.get("started_at") or time.monotonic())),
                                1,
                            ),
                            "error": str(exc),
                            "message": f"Render failed: {exc}",
                        }
                    )
            finally:
                self.broadcast("comparison", self.list_comparisons())

        if blocking:
            _worker()
        else:
            t = threading.Thread(target=_worker, name=f"compare-{job_id}", daemon=True)
            t.start()
        return self.comparison_job_snapshot()

    def cancel_comparison(self):
        with self._comparison_lock:
            if self._comparison_job.get("status") == "running":
                self._comparison_cancel.set()
                self._comparison_job["message"] = "Cancelling comparison render…"
        return self.comparison_job_snapshot()

    def delete_comparison(self, filename):
        deleted = compare_video.delete_comparison(self.root, filename)
        payload = self.list_comparisons()
        self.broadcast("comparison", payload)
        return {"ok": True, "deleted": deleted, **payload}

    def load_local_run(self, raw_path, session_id=None, new_session=False):
        target_sess = None
        if not new_session:
            try:
                cand = self.get_session(session_id)
                if not cand.running:
                    target_sess = cand
            except KeyError:
                target_sess = None
        if target_sess is None:
            run_dir = resolve_local_run_dir(self.root, raw_path)
            created = self.create_session(name=run_dir.name[:32], broadcast_update=False)
            target_sess = self.get_session(created["session_id"])
        snap = target_sess.load_local_run(raw_path)
        self.broadcast("sessions", self.list_sessions())
        return snap

    def delete_local_run(self, raw_path):
        root_res = Path(self.root).resolve()
        runs_dir = (root_res / "runs").resolve()
        raw = str(raw_path or "").strip().strip("/")
        if not raw or ".." in Path(raw).parts:
            raise ValueError(f"Invalid run path: {raw_path!r}")
        if raw.startswith("examples/"):
            raise ValueError("Cannot delete curated example runs under examples/")
        target = ((root_res / raw) if raw.startswith("runs/") else (runs_dir / raw)).resolve()
        try:
            rel = target.relative_to(runs_dir)
        except ValueError:
            raise ValueError(f"Run path must be inside runs/: {raw_path!r}")
        if len(rel.parts) != 1 or not target.is_dir():
            raise FileNotFoundError(f"Local run not found in runs/: {raw_path!r}")

        with self.lock:
            all_sess = list(self.sessions.values())
        for sess in all_sess:
            with sess.lock:
                s_dir = Path(sess.run_dir).resolve() if sess.run_dir else None
                in_use = s_dir == target and (
                    sess.running or (sess.postproc or {}).get("status") == "running"
                )
            if in_use:
                raise RuntimeError(f"Cannot delete {target.name!r} while it is actively running or finalizing")

        deleted_rel = delete_local_run_dir(self.root, f"runs/{target.name}")

        # Clear any idle session that was reviewing the deleted run
        cleared_sessions = []
        for sess in all_sess:
            cleared = False
            with sess.lock:
                s_dir = Path(sess.run_dir).resolve() if sess.run_dir else None
                if s_dir == target and not sess.running:
                    sess.run_dir = None
                    sess.run_id = ""
                    sess.slots = []
                    sess.slots_by_id = {}
                    sess.archived = False
                    sess.phase = "idle"
                    sess.postproc = sess._empty_postproc()
                    cleared = True
            if cleared:
                cleared_sessions.append(sess.session_id)
                sess.broadcast("state", sess.aggregate_snapshot(include_logs=True))

        sessions_info = self.list_sessions()
        if cleared_sessions:
            self.broadcast("sessions", sessions_info)
        return {
            "ok": True,
            "deleted": deleted_rel,
            "run_id": target.name,
            "cleared_sessions": cleared_sessions,
            **self.list_local_runs(),
            "sessions": sessions_info,
        }

    def close_all(self, grace_s=1.5):
        stop_watch = getattr(self, "_ui_watch_stop", None)
        if stop_watch is not None:
            stop_watch.set()
        with self.sub_lock:
            for q in list(self.subscribers):
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass
        with self.lock:
            all_sess = list(self.sessions.values())
        threads = [
            threading.Thread(target=s.close, kwargs={"grace_s": grace_s}, daemon=True)
            for s in all_sess
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=grace_s + 2.0)

    def start_ui_watcher(self, interval_s=0.6):
        """Watch arena.html / xr.js and notify connected browsers on edit without restarting Python."""
        if getattr(self, "_ui_watch_thread", None) is not None:
            return
        stop_ev = threading.Event()
        self._ui_watch_stop = stop_ev

        def _loop():
            last_mtime = _ui_asset_mtime()
            while not stop_ev.wait(interval_s):
                cur = _ui_asset_mtime()
                if cur != last_mtime:
                    last_mtime = cur
                    self.broadcast("ui_updated", {"ui_mtime": cur, "server_boot_id": SERVER_BOOT_ID})

        t = threading.Thread(target=_loop, name="arena-ui-watcher", daemon=True)
        self._ui_watch_thread = t
        t.start()


def make_handler(manager, read_only_xr=False):
    hub = (
        manager
        if isinstance(manager, ArenaHub)
        else ArenaHub(manager.root, pi_models_path=manager.pi_models_path, initial_manager=manager)
    )

    class ArenaHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send_json(self, payload, status=HTTPStatus.OK):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _query_session_id(self, parsed):
            qs = parse_qs(parsed.query)
            vals = qs.get("session_id") or qs.get("session") or []
            return vals[0].strip() if vals and vals[0].strip() else None

        def _try_assemble_scene_preview(self, sess, base, wid):
            """Assemble <wid>/index.html in memory when src/<wid>.js exists before build.py runs."""
            src_dir = base / "src"
            art_path = src_dir / f"{wid}.js"
            frame_path = src_dir / "frame.html"
            engine_path = src_dir / "engine.js"
            controls_path = src_dir / "controls.js"
            if not (art_path.is_file() and frame_path.is_file() and engine_path.is_file() and controls_path.is_file()):
                return None
            slot = sess.slots_by_id.get(wid)
            title = slot.title if slot else wid.replace("-", " ").title()
            index = str(slot.index) if slot else "00"
            run_cfg = catalog.load_run_config(base)
            real_model = str(run_cfg.get("model") or getattr(sess, "model", "") or "").strip()
            display_model = (
                str(getattr(sess, "export_model", "") or "").strip()
                or catalog.resolve_export_model(run_cfg, fallback=real_model)
            )
            effort_level = (
                str(getattr(sess, "thinking", "") or "").strip()
                or catalog.resolve_run_effort(run_cfg, fallback_model=real_model)
            )
            model_badge = catalog.format_model_badge_html(display_model, effort_level)
            try:
                assembled = (
                    frame_path.read_text(encoding="utf-8")
                    .replace("%%TITLE%%", title)
                    .replace("%%INDEX%%", index)
                    .replace("%%MODEL_BADGE%%", model_badge)
                    .replace("%%ENGINE%%", engine_path.read_text(encoding="utf-8"))
                    .replace("%%ART%%", art_path.read_text(encoding="utf-8"))
                    .replace("%%CONTROLS%%", controls_path.read_text(encoding="utf-8"))
                )
                return assembled.encode("utf-8")
            except Exception:
                return None

        def _send_preview_unavailable(self, sess, wid, rel):
            slot = sess.slots_by_id.get(wid) if wid else None
            title = html_lib.escape(slot.title if slot else (wid or rel))
            status = (slot.status if slot else "missing").upper()
            err = html_lib.escape(slot.error) if (slot and slot.error) else ""
            if slot and slot.status == "error":
                detail = err or "Agent exited with an error before producing this scene."
                badge_color = "#fda4af"
                badge_bg = "rgba(251, 113, 133, 0.14)"
                badge_bd = "rgba(251, 113, 133, 0.45)"
            elif slot and slot.status in ("coding", "queued"):
                detail = f"Scene has not been built yet ({html_lib.escape(rel)} does not exist). Check back once the agent writes the scene."
                badge_color = "#7dd3fc"
                badge_bg = "rgba(56, 189, 248, 0.14)"
                badge_bd = "rgba(56, 189, 248, 0.45)"
            elif slot and slot.status == "stopped":
                detail = "Agent was stopped before building this scene."
                badge_color = "#f5cd7e"
                badge_bg = "rgba(245, 205, 126, 0.14)"
                badge_bd = "rgba(245, 205, 126, 0.45)"
            else:
                detail = f"Scene preview file not found ({html_lib.escape(rel)})."
                badge_color = "#cbd5e1"
                badge_bg = "rgba(148, 163, 184, 0.14)"
                badge_bd = "rgba(148, 163, 184, 0.35)"

            page = (
                "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
                f"<title>3D Preview Unavailable — {title}</title>"
                "<style>"
                "html,body{height:100%;margin:0;background:#06080d;color:#eef3fb;"
                "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Inter,Roboto,sans-serif;"
                "display:flex;align-items:center;justify-content:center;padding:24px;box-sizing:border-box;}"
                ".card{max-width:560px;width:100%;background:#0d121c;border:1px solid rgba(255,255,255,0.1);"
                "border-radius:12px;padding:22px 24px;box-shadow:0 18px 48px rgba(0,0,0,0.45);}"
                f".badge{{display:inline-block;font-size:11px;font-weight:700;letter-spacing:0.06em;"
                f"padding:3px 9px;border-radius:999px;color:{badge_color};background:{badge_bg};"
                f"border:1px solid {badge_bd};margin-bottom:12px;}}"
                "h1{margin:0 0 8px;font-size:18px;font-weight:600;color:#eef3fb;}"
                "p{margin:0 0 10px;font-size:13.5px;line-height:1.55;color:#9fb0c9;word-break:break-word;}"
                ".hint{margin-top:14px;font-size:12px;color:#6f82a0;}"
                "</style></head><body><div class='card'>"
                f"<div class='badge'>{html_lib.escape(status)}</div>"
                f"<h1>3D Preview Unavailable · {title}</h1>"
                f"<p>{detail}</p>"
                "<p class='hint'>Switch back to <strong>Live Stream</strong> to inspect the agent log.</p>"
                "</div></body></html>"
            ).encode("utf-8")
            self.send_response(HTTPStatus.NOT_FOUND)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(page)

        def _serve_preview(self, sess, rel, xr=False, capture=False):
            base = sess.run_dir or hub.root
            target = (base / rel).resolve()
            try:
                target.relative_to(base.resolve())
            except ValueError:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if not target.is_file():
                parts = [p for p in rel.split("/") if p]
                if len(parts) == 2 and parts[1] == "index.html":
                    wid = parts[0]
                    assembled = self._try_assemble_scene_preview(sess, base, wid)
                    if assembled is not None:
                        if xr:
                            assembled = inject_webxr_html(assembled)
                        elif not capture:
                            assembled = inject_walk_html(assembled)
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(assembled)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(assembled)
                        return
                    self._send_preview_unavailable(sess, wid, rel)
                    return
                if target.suffix.lower() == ".html":
                    self._send_preview_unavailable(sess, None, rel)
                    return
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ext = target.suffix.lower()
            if ext == ".html" and (xr or not capture):
                body = inject_webxr_html(target.read_bytes()) if xr else inject_walk_html(target.read_bytes())
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            ctype = {
                ".html": "text/html; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
                ".mp4": "video/mp4",
                ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".md": "text/plain; charset=utf-8",
            }.get(ext, "application/octet-stream")
            self._send_file_bytes(target, ctype)

        def _send_file_bytes(self, target, ctype, head_only=False, download_name=None):
            size = target.stat().st_size
            range_hdr = self.headers.get("Range")
            if range_hdr and range_hdr.startswith("bytes=") and size > 0 and not download_name:
                spec = range_hdr[6:].split(",", 1)[0].strip()
                parts = spec.split("-", 1)
                try:
                    if parts[0] == "":
                        length = int(parts[1])
                        start = max(0, size - length)
                        end = size - 1
                    else:
                        start = int(parts[0])
                        end = int(parts[1]) if parts[1] else size - 1
                    if start < 0 or start >= size or end < start:
                        self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.end_headers()
                        return
                    end = min(end, size - 1)
                    chunk_len = end - start + 1
                    self.send_response(HTTPStatus.PARTIAL_CONTENT)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    self.send_header("Content-Length", str(chunk_len))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    if not head_only:
                        with target.open("rb") as fh:
                            fh.seek(start)
                            remaining = chunk_len
                            while remaining > 0:
                                buf = fh.read(min(262144, remaining))
                                if not buf:
                                    break
                                self.wfile.write(buf)
                                remaining -= len(buf)
                    return
                except ValueError:
                    pass
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(size))
            if download_name:
                safe_dl = re.sub(r'[^A-Za-z0-9._-]+', '_', str(download_name))
                self.send_header("Content-Disposition", f'attachment; filename="{safe_dl}"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if not head_only:
                with target.open("rb") as fh:
                    while True:
                        buf = fh.read(262144)
                        if not buf:
                            break
                        self.wfile.write(buf)

        def _serve_comparison_asset(self, rel, head_only=False, download=False):
            rel = (rel or "").lstrip("/")
            if not rel or "/" in rel or "\\" in rel or ".." in rel:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            comp_dir = (hub.root / "comparisons").resolve()
            target = (comp_dir / rel).resolve()
            try:
                target.relative_to(comp_dir)
            except ValueError:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if not target.is_file() or target.suffix.lower() != ".mp4":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self._send_file_bytes(
                target,
                "video/mp4",
                head_only=head_only,
                download_name=target.name if download else None,
            )

        def _serve_gallery_asset(self, rel, head_only=False, xr=False, capture=False):
            rel = (rel or "index.html").lstrip("/")
            if not rel:
                rel = "index.html"
            first = rel.split("/", 1)[0]
            if first not in ("index.html", "worlds.json", "runs", "examples", "docs", "comparisons") and not (hub.root / first / "index.html").is_file():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            base = hub.root.resolve()
            target = (base / rel).resolve()
            try:
                target.relative_to(base)
            except ValueError:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ext = target.suffix.lower()
            if ext == ".html" and rel != "index.html" and (xr or not capture):
                body = inject_webxr_html(target.read_bytes()) if xr else inject_walk_html(target.read_bytes())
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if not head_only:
                    self.wfile.write(body)
                return
            ctype = {
                ".html": "text/html; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
                ".mp4": "video/mp4",
                ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".md": "text/plain; charset=utf-8",
            }.get(ext, "application/octet-stream")
            self._send_file_bytes(target, ctype, head_only=head_only)

        def do_HEAD(self):
            parsed = urlparse(self.path)
            path = parsed.path
            if path.startswith("/gallery/"):
                rel = unquote(path[len("/gallery/") :])
                self._serve_gallery_asset(rel, head_only=True)
                return
            if path.startswith("/comparisons/"):
                rel = unquote(path[len("/comparisons/") :])
                self._serve_comparison_asset(rel, head_only=True)
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path

            if read_only_xr:
                if path in ("/", "/index.html"):
                    self.send_response(HTTPStatus.FOUND)
                    self.send_header("Location", "/gallery/")
                    self.end_headers()
                    return
                allowed = (
                    path == "/gallery"
                    or path.startswith("/gallery/")
                    or path == "/xr/voxel-xr.js"
                    or path == "/walk/voxel-walk.js"
                    or path == "/api/xr-info"
                    or path.startswith("/preview/")
                    or path.startswith("/comparisons/")
                )
                if not allowed:
                    self.send_error(HTTPStatus.FORBIDDEN, "Read-only WebXR gallery endpoint")
                    return

            if path in ("/", "/index.html"):
                body = ARENA_HTML.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/api/config":
                sid = self._query_session_id(parsed)
                try:
                    sess = hub.get_session(sid)
                except KeyError:
                    sess = hub.get_session()
                sessions_info = hub.list_sessions()
                self._send_json(
                    {
                        "max_agents": MAX_AGENTS,
                        "default_agents": DEFAULT_AGENTS,
                        "default_parallel": DEFAULT_PARALLEL,
                        "default_max_passes": DEFAULT_MAX_PASSES,
                        "max_sessions": MAX_SESSIONS,
                        "backends": detect_backends(),
                        "modes": list(catalog.VALID_MODES),
                        "tracks": list(catalog.VALID_TRACKS),
                        "prompt_styles": list(catalog.VALID_PROMPT_STYLES),
                        "model_defaults": catalog.MODEL_SAMPLING_DEFAULTS,
                        "fallback_default": catalog.FALLBACK_SAMPLING_DEFAULT,
                        "thinking_levels": list(VALID_THINKING),
                        "pi_models": load_pi_models(hub.root, hub.pi_models_path),
                        "engine_models": load_engine_models(hub.root, hub.pi_models_path, fast_only=True),
                        "worlds": hub.catalog_worlds(),
                        "animations": hub.catalog_animations(),
                        "iso_worlds": hub.catalog_iso_worlds(),
                        "graphic_worlds": hub.catalog_graphic_worlds(),
                        "mix_worlds": hub.catalog_mix_worlds(),
                        "custom_prompts": hub.list_custom_prompts(),
                        "has_anim_engine": (ROOT / "src-anim" / "frame.html").is_file(),
                        "has_bitmap_engine": (ROOT / "src-bitmap" / "frame.html").is_file(),
                        "has_iso_engine": (ROOT / "src-iso" / "frame.html").is_file(),
                        "active_session_id": sess.session_id,
                        "sessions": sessions_info,
                        "state": sess.aggregate_snapshot(include_logs=True),
                        "server_boot_id": SERVER_BOOT_ID,
                        "ui_mtime": _ui_asset_mtime(),
                    }
                )
                return

            if path == "/api/sessions":
                self._send_json(hub.list_sessions())
                return

            if path == "/api/runs":
                self._send_json(hub.list_local_runs())
                return

            if path == "/api/comparisons":
                self._send_json(hub.list_comparisons())
                return

            if path == "/api/custom-prompts":
                self._send_json(
                    {
                        "prompts": hub.list_custom_prompts(),
                        "path": str(catalog.custom_prompts_path(hub.root)),
                    }
                )
                return

            if path.startswith("/comparisons/"):
                rel = unquote(path[len("/comparisons/") :])
                qs = parse_qs(parsed.query)
                dl = (qs.get("download") or ["0"])[0] in ("1", "true", "yes")
                self._serve_comparison_asset(rel, head_only=False, download=dl)
                return

            if path == "/xr/voxel-xr.js":
                if not XR_JS.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self._send_file_bytes(XR_JS, "application/javascript; charset=utf-8")
                return

            if path == "/walk/voxel-walk.js":
                if not WALK_JS.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self._send_file_bytes(WALK_JS, "application/javascript; charset=utf-8")
                return

            if path == "/api/xr-info":
                info = getattr(self.server, "xr_info", None)
                if not info:
                    lan_ip = detect_lan_ip()
                    port = self.server.server_port
                    info = {
                        "https": False,
                        "host": self.server.server_address[0],
                        "port": port,
                        "lan_ip": lan_ip,
                        "lan_gallery_url": f"https://{lan_ip}:{port}/gallery/",
                        "lan_mission_control_url": f"https://{lan_ip}:{port}/",
                        "ready_for_headset": False,
                        "launch_cmd": f"./start.sh --lan --port {port}",
                    }
                self._send_json(info)
                return

            if path == "/gallery":
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", "/gallery/")
                self.end_headers()
                return

            if path.startswith("/gallery/"):
                rel = unquote(path[len("/gallery/") :])
                qs = parse_qs(parsed.query)
                xr_mode = (qs.get("xr") or ["0"])[0].lower() in ("1", "true", "yes")
                cap_mode = "capture" in qs
                self._serve_gallery_asset(rel, xr=xr_mode, capture=cap_mode)
                return

            if path == "/api/pi-models":
                self._send_json(load_pi_models(hub.root, hub.pi_models_path))
                return

            if path == "/api/engine-models":
                qs = parse_qs(parsed.query)
                refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
                self._send_json(load_engine_models(hub.root, hub.pi_models_path, force_refresh=refresh))
                return

            if path == "/api/state":
                sid = self._query_session_id(parsed)
                try:
                    snap = hub.aggregate_snapshot(include_logs=True, session_id=sid)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                    return
                self._send_json(snap)
                return

            if path == "/api/stream":
                sid = self._query_session_id(parsed)
                try:
                    init_sess = hub.get_session(sid)
                except KeyError:
                    init_sess = hub.get_session()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = hub.subscribe()
                try:
                    hello_msg = f"event: hello\ndata: {json.dumps({'server_boot_id': SERVER_BOOT_ID, 'ui_mtime': _ui_asset_mtime()}, ensure_ascii=False)}\n\n"
                    self.wfile.write(hello_msg.encode("utf-8"))
                    sessions_msg = f"event: sessions\ndata: {json.dumps(hub.list_sessions(), ensure_ascii=False)}\n\n"
                    self.wfile.write(sessions_msg.encode("utf-8"))
                    init_msg = f"event: state\ndata: {json.dumps(init_sess.aggregate_snapshot(include_logs=True), ensure_ascii=False)}\n\n"
                    self.wfile.write(init_msg.encode("utf-8"))
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=15.0)
                        except queue.Empty:
                            msg = ": keepalive\n\n"
                        if msg is None:
                            break
                        self.wfile.write(msg.encode("utf-8"))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    hub.unsubscribe(q)
                return

            if path.startswith("/preview/s/"):
                rest = path[len("/preview/s/") :]
                parts = rest.split("/", 1)
                if len(parts) != 2 or not parts[0] or not parts[1]:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                sid, rel = unquote(parts[0]), unquote(parts[1]).lstrip("/")
                try:
                    sess = hub.get_session(sid)
                except KeyError:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                qs = parse_qs(parsed.query)
                xr_mode = (qs.get("xr") or ["0"])[0].lower() in ("1", "true", "yes")
                cap_mode = "capture" in qs
                self._serve_preview(sess, rel, xr=xr_mode, capture=cap_mode)
                return

            if path.startswith("/preview/"):
                rel = unquote(path[len("/preview/") :]).lstrip("/")
                sid = self._query_session_id(parsed)
                try:
                    sess = hub.get_session(sid)
                except KeyError:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                qs = parse_qs(parsed.query)
                xr_mode = (qs.get("xr") or ["0"])[0].lower() in ("1", "true", "yes")
                cap_mode = "capture" in qs
                self._serve_preview(sess, rel, xr=xr_mode, capture=cap_mode)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_DELETE(self):
            if read_only_xr:
                self.send_error(HTTPStatus.FORBIDDEN, "Read-only WebXR gallery endpoint")
                return
            parsed = urlparse(self.path)
            path = parsed.path
            if path.startswith("/api/sessions/"):
                sid = unquote(path[len("/api/sessions/") :]).strip("/")
                try:
                    sessions_info = hub.delete_session(sid)
                    self._send_json({"ok": True, "deleted": sid, "sessions": sessions_info})
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            if path.startswith("/api/comparisons/"):
                name = unquote(path[len("/api/comparisons/") :]).strip("/")
                try:
                    res = hub.delete_comparison(name)
                    self._send_json(res)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self):
            if read_only_xr:
                self.send_error(HTTPStatus.FORBIDDEN, "Read-only WebXR gallery endpoint")
                return
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                self._send_json({"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/sessions":
                try:
                    snap = hub.create_session(name=body.get("name"))
                    self._send_json({"session": snap, "sessions": hub.list_sessions()})
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/sessions/rename":
                sid = body.get("session_id")
                try:
                    sessions_info = hub.rename_session(sid, body.get("name"))
                    self._send_json({"ok": True, "session_id": sid, "sessions": sessions_info})
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/sessions/delete":
                sid = body.get("session_id")
                try:
                    sessions_info = hub.delete_session(sid)
                    self._send_json({"ok": True, "deleted": sid, "sessions": sessions_info})
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/test-connection":
                try:
                    sampling = {}
                    for k in ("temperature", "top_p", "top_k"):
                        if body.get(k) is not None and body.get(k) != "":
                            sampling[k] = body.get(k)
                    res = test_engine_connection(
                        backend=body.get("backend") or body.get("engine") or "",
                        model=body.get("model") or "",
                        provider=body.get("provider") or "",
                        thinking=body.get("thinking") or body.get("effort") or "",
                        sampling=sampling or None,
                        timeout_s=body.get("timeout_s") or 45.0,
                    )
                    self._send_json(res)
                except ValueError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    self._send_json(
                        {"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                        status=HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                return

            if parsed.path == "/api/start":
                sid = body.get("session_id")
                try:
                    state = hub.start_run(body, session_id=sid)
                    self._send_json(state)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/pause":
                sid = body.get("session_id")
                try:
                    snap = hub.pause_session(session_id=sid, world_id=body.get("world_id"))
                    self._send_json(snap)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/resume":
                sid = body.get("session_id")
                try:
                    snap = hub.resume_session(session_id=sid, world_id=body.get("world_id"))
                    self._send_json(snap)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/retry":
                sid = body.get("session_id")
                try:
                    snap = hub.retry_agent(
                        session_id=sid,
                        world_id=body.get("world_id"),
                        fresh_session=bool(body.get("fresh_session", False)),
                        rebuild=bool(body.get("rebuild", False)),
                    )
                    self._send_json(snap)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/parallel":
                sid = body.get("session_id")
                try:
                    snap = hub.set_parallel(body.get("parallel"), session_id=sid)
                    self._send_json(snap)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/export-model":
                sid = body.get("session_id")
                try:
                    snap = hub.set_export_model(body.get("export_model", ""), session_id=sid)
                    self._send_json(snap)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/stop":
                if body.get("all_sessions"):
                    sessions_info = hub.stop_all_sessions()
                    self._send_json({"ok": True, "all_sessions": True, "sessions": sessions_info})
                    return
                sid = body.get("session_id")
                try:
                    sess = hub.get_session(sid)
                    sess.stop_all(world_id=body.get("world_id"))
                    self._send_json(sess.aggregate_snapshot(include_logs=False))
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                return

            if parsed.path == "/api/clear":
                sid = body.get("session_id")
                try:
                    sess = hub.get_session(sid)
                    sess.clear_logs(world_id=body.get("world_id"))
                    self._send_json({"ok": True, "session_id": sess.session_id, "id": body.get("world_id")})
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                return

            if parsed.path == "/api/runs/load":
                raw_path = body.get("path") or body.get("run_id") or ""
                try:
                    snap = hub.load_local_run(
                        raw_path,
                        session_id=body.get("session_id"),
                        new_session=bool(body.get("new_session", False)),
                    )
                    self._send_json({"session": snap, "sessions": hub.list_sessions()})
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/runs/delete":
                raw_path = body.get("path") or body.get("run_id") or ""
                try:
                    res = hub.delete_local_run(raw_path)
                    self._send_json(res)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except RuntimeError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.CONFLICT)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/comparisons/create":
                try:
                    job = hub.start_comparison(
                        body.get("runs"),
                        preset=body.get("preset") or compare_video.DEFAULT_PRESET,
                        filename=body.get("filename") or "",
                    )
                    self._send_json({"ok": True, "job": job})
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except RuntimeError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.CONFLICT)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/comparisons/cancel":
                self._send_json({"ok": True, "job": hub.cancel_comparison()})
                return

            if parsed.path == "/api/comparisons/delete":
                try:
                    res = hub.delete_comparison(body.get("name") or "")
                    self._send_json(res)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/custom-prompts/save":
                try:
                    res = hub.save_custom_prompt(
                        body.get("prompt") or "",
                        title=body.get("title") or "",
                        prompt_id=body.get("id") or "",
                        kind=body.get("kind") or "art",
                    )
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/custom-prompts/delete":
                try:
                    res = hub.delete_custom_prompt(body.get("id") or "")
                    self._send_json(res)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/finalize":
                sid = body.get("session_id")
                try:
                    pp = hub.start_finalize(
                        run_dir=body.get("run_dir"),
                        include_film=bool(body.get("include_film", True)),
                        film_jobs=max(1, min(2, int(body.get("film_jobs", 2)))),
                        session_id=sid,
                        export_model=body.get("export_model") if "export_model" in body else None,
                    )
                    self._send_json(pp)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return ArenaHandler


_VOXEL_FORGE_XR_HOOK = """
  let _xrEyeFbo = null, _xrCommon = null, _xrPrevCap = false, _xrOn = false;
  function _freeXrFbo() {
    if (!_xrEyeFbo || !gl) return;
    gl.deleteFramebuffer(_xrEyeFbo.fbo);
    gl.deleteTexture(_xrEyeFbo.tex);
    if (_xrEyeFbo.depth) gl.deleteRenderbuffer(_xrEyeFbo.depth);
    _xrEyeFbo = null;
  }
  api._xr = {
    engine: 'voxel-forge-injected',
    gl,
    canvas,
    bounds,
    hero: stage.hero,
    shots: stage.shots,
    staticBytes,
    staticCount,
    waterLevel: stage.settings.water ? (stage.settings.water.level || 0) : null,
    setActive(on) {
      const next = !!on;
      if (_xrOn === next) return;
      _xrOn = next;
      if (next) {
        _xrPrevCap = !!rig.capture;
        rig.capture = true;
      } else {
        _freeXrFbo();
        rig.capture = _xrPrevCap;
        frameLoop.last = 0;
        if (!rig.capture && rendererReady) requestAnimationFrame(frameLoop);
      }
    },
    step(dt) {
      if (!rendererReady) return;
      const d = Math.min(0.1, Math.max(0, dt || 0));
      if (rig.playing) {
        rig.time += d * stage.settings.timeSpeed;
        applyUpdate(rig.time, d * stage.settings.timeSpeed);
        if (typeof updateParticles === 'function') updateParticles(rig.time);
      }
      syncDynamic();
    },
    beginFrame() {
      if (!rendererReady || !gl) return null;
      _xrCommon = uploadCommon();
      renderShadow(_xrCommon.light);
      return _xrCommon;
    },
    renderEye(opts) {
      if (!rendererReady || !gl) return;
      const common = _xrCommon || uploadCommon();
      const s = stage.settings;
      const vp = opts.viewport;
      const ew = Math.max(1, vp.width | 0);
      const eh = Math.max(1, vp.height | 0);
      const maxDim = 1536;
      const scaleDown = Math.max(ew, eh) > maxDim ? maxDim / Math.max(ew, eh) : 1;
      const fw = Math.max(1, Math.round(ew * scaleDown));
      const fh = Math.max(1, Math.round(eh * scaleDown));
      if (!_xrEyeFbo || _xrEyeFbo.w !== fw || _xrEyeFbo.h !== fh) {
        _freeXrFbo();
        try {
          _xrEyeFbo = makeTarget(fw, fh, true, hdr);
        } catch (_) {
          _xrEyeFbo = makeTarget(fw, fh, true, false);
        }
      }
      gl.bindFramebuffer(gl.FRAMEBUFFER, _xrEyeFbo.fbo);
      gl.disable(gl.SCISSOR_TEST);
      gl.viewport(0, 0, fw, fh);
      gl.colorMask(true, true, true, true);
      gl.disable(gl.BLEND);
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.depthMask(true);
      gl.clearColor(0, 0, 0, 1);
      gl.clearDepth(1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      const sky = s.sky;
      gl.disable(gl.DEPTH_TEST);
      gl.depthMask(false);
      gl.useProgram(progSky.p);
      const su = progSky.u;
      gl.uniform3fv(su.uCamPos, opts.eye);
      gl.uniform3fv(su.uCamRight, opts.right);
      gl.uniform3fv(su.uCamUp, opts.up);
      gl.uniform3fv(su.uCamFwd, opts.skyFwd || opts.fwd);
      gl.uniform3fv(su.uSunDir, common.skyOpts.sunDir);
      gl.uniform3fv(su.uZenith, common.skyOpts.zenith);
      gl.uniform3fv(su.uHorizon, common.skyOpts.horizon);
      gl.uniform3fv(su.uGround, common.skyOpts.ground);
      gl.uniform3fv(su.uSunColor, common.skyOpts.sunColor);
      gl.uniform3fv(su.uCloudColor, common.skyOpts.cloudColor);
      gl.uniform1f(su.uTanHalf, opts.tanHalf);
      gl.uniform1f(su.uAspect, opts.aspect);
      gl.uniform1f(su.uSunSize, sky.sunSize);
      gl.uniform1f(su.uSunGlow, sky.sunGlow);
      gl.uniform1f(su.uStars, sky.stars);
      gl.uniform1f(su.uClouds, sky.clouds);
      gl.uniform1f(su.uTime, rig.time);
      gl.uniform1f(su.uCloudSpeed, sky.cloudSpeed);
      gl.bindVertexArray(quadVao);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.bindVertexArray(null);
      gl.enable(gl.DEPTH_TEST);
      gl.depthMask(true);
      const mats = { eye: opts.eye, vp: opts.vp };
      drawScenePass(mats, common, -1e9);
      if (s.water) {
        const prevRefl = s.water.reflect;
        s.water.reflect = false;
        drawWaterPass(mats, common, common.light);
        s.water.reflect = prevRefl;
      }
      gl.bindFramebuffer(gl.FRAMEBUFFER, opts.targetFbo || null);
      gl.viewport(vp.x | 0, vp.y | 0, ew, eh);
      gl.enable(gl.SCISSOR_TEST);
      gl.scissor(vp.x | 0, vp.y | 0, ew, eh);
      gl.colorMask(true, true, true, true);
      gl.disable(gl.CULL_FACE);
      gl.disable(gl.DEPTH_TEST);
      gl.depthMask(false);
      gl.disable(gl.BLEND);
      gl.bindVertexArray(quadVao);
      gl.useProgram(progComposite.p);
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, _xrEyeFbo.tex);
      gl.uniform1i(progComposite.u.uScene, 2);
      gl.activeTexture(gl.TEXTURE3);
      gl.bindTexture(gl.TEXTURE_2D, bloomA ? bloomA.tex : _xrEyeFbo.tex);
      gl.uniform1i(progComposite.u.uBloom, 3);
      gl.uniform1f(progComposite.u.uBloomStrength, 0.0);
      gl.uniform1f(progComposite.u.uExposure, s.exposure);
      gl.uniform1f(progComposite.u.uContrast, s.grade.contrast);
      gl.uniform1f(progComposite.u.uSaturation, s.grade.saturation);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.bindVertexArray(null);
      gl.disable(gl.SCISSOR_TEST);
      gl.depthMask(true);
    },
    dispose: _freeXrFbo,
  };
"""

_THREE_XR_HOOK = """
  window.__XR_THREE__ = {
    THREE,
    renderer,
    scene,
    camera,
    controls: typeof controls !== 'undefined' ? controls : null,
    dome: typeof dome !== 'undefined' ? dome : null,
    ups: typeof ups !== 'undefined' ? ups : [],
    views: typeof views !== 'undefined' ? views : [],
    UT: typeof UT !== 'undefined' ? UT : null,
    stopTour: () => { if (typeof tour !== 'undefined') tour = null; if (typeof fly !== 'undefined') fly = null; if (typeof controls !== 'undefined' && controls) controls.autoRotate = false; },
    setManual: v => { if (typeof manual !== 'undefined') manual = !!v; },
    resumeLoop: () => { if (typeof manual !== 'undefined') manual = false; if (typeof loop === 'function') requestAnimationFrame(loop); },
  };
"""


def inject_webxr_html(raw_bytes: bytes) -> bytes:
    """Return an in-memory WebXR-augmented copy of a voxel world HTML without modifying disk."""
    text = raw_bytes.decode("utf-8", errors="replace")
    if "drawScenePass" in text and "function buildPublicAPI()" in text:
        # Vision Pro / WebKit XRWebGLLayer requires depth: true, alpha: true, xrCompatible: true on the WebGL2 context
        text = re.sub(
            r"const\s+glOpts\s*=\s*\{([^}]*)\};",
            lambda m: (
                "const glOpts = { "
                + re.sub(r"\bdepth\s*:\s*false\b", "depth: true", re.sub(r"\balpha\s*:\s*false\b", "alpha: true", m.group(1)))
                + (", xrCompatible: true" if "xrCompatible" not in m.group(1) else "")
                + " };"
            ),
            text,
            count=1,
        )
        if "api._xr =" not in text:
            idx = text.find("function buildPublicAPI()")
            ret_idx = text.find("return api;", idx)
            if ret_idx != -1:
                text = text[:ret_idx] + _VOXEL_FORGE_XR_HOOK + "\n  " + text[ret_idx:]
    elif "WebGLRenderer" in text and "window.__XR_THREE__" not in text:
        if "composer.render();" in text:
            text = text.replace(
                "composer.render();",
                "(renderer.xr && renderer.xr.isPresenting ? renderer.render(scene, camera) : composer.render());",
                1,
            )
        if "const start = () => {" in text:
            text = text.replace("const start = () => {", _THREE_XR_HOOK + "\n  const start = () => {", 1)

    if "/xr/voxel-xr.js" not in text:
        tag = '\n<script src="/xr/voxel-xr.js"></script>\n'
        lower = text.lower()
        body_end = lower.rfind("</body>")
        if body_end != -1:
            text = text[:body_end] + tag + text[body_end:]
        else:
            text = text + tag
    return text.encode("utf-8")


def inject_walk_html(raw_bytes: bytes) -> bytes:
    """Return an in-memory First-Person Walk-augmented copy of a voxel world HTML without modifying disk."""
    text = raw_bytes.decode("utf-8", errors="replace")
    if "drawScenePass" in text and "function buildPublicAPI()" in text:
        if "api._xr =" not in text:
            idx = text.find("function buildPublicAPI()")
            ret_idx = text.find("return api;", idx)
            if ret_idx != -1:
                text = text[:ret_idx] + _VOXEL_FORGE_XR_HOOK + "\n  " + text[ret_idx:]
        elif "staticBytes," not in text and "shots: stage.shots," in text:
            text = text.replace(
                "shots: stage.shots,",
                "shots: stage.shots,\n    staticBytes,\n    staticCount,\n    waterLevel: stage.settings.water ? (stage.settings.water.level || 0) : null,",
                1,
            )
    elif "window.__VOXEL_ANIM__" in text and "_walk:" not in text:
        # Patch archived Voxel Animation HTMLs in memory so Walk Mode works on older animation runs too
        text = text.replace(
            "return {\n      upload() {",
            "return {\n      data,\n      get count() { return count; },\n      upload() {",
            1,
        )
        text = text.replace(
            "function draw(cam) {\n    resize();\n    const {w,h}=main;\n    const dist=cam[3], fov=cam[6]*RAD;\n    const back=direction(cam[4],clamp(cam[5],-89.99,89.99));\n    const eye=back.map((v,i)=>cam[i]+v*dist);\n    const view=m4LookAt(eye,cam,[0,1,0]);\n    const near=s.camera.near || clamp(dist*.008,.02,2);\n    const far=Math.max(s.camera.far,dist*3);",
            "function draw(cam, fp) {\n    resize();\n    const {w,h}=main;\n    let eye, back, view, fov, near, far;\n    if (fp && fp.eye) {\n      const cp=Math.cos(fp.pitch), sp=Math.sin(fp.pitch), cy=Math.cos(fp.yaw), sy=Math.sin(fp.yaw);\n      const fwd=[-sy*cp, sp, -cy*cp];\n      eye=fp.eye; back=[-fwd[0], -fwd[1], -fwd[2]];\n      view=m4LookAt(eye, [eye[0]+fwd[0], eye[1]+fwd[1], eye[2]+fwd[2]], [0,1,0]);\n      fov=(fp.fov || 72)*RAD; near=0.08; far=Math.max(s.camera.far, 800);\n    } else {\n      const dist=cam[3]; fov=cam[6]*RAD;\n      back=direction(cam[4],clamp(cam[5],-89.99,89.99));\n      eye=back.map((v,i)=>cam[i]+v*dist);\n      view=m4LookAt(eye,cam,[0,1,0]);\n      near=s.camera.near || clamp(dist*.008,.02,2);\n      far=Math.max(s.camera.far,dist*3);\n    }",
            1,
        )
        text = text.replace(
            "return {draw,upload};",
            "return {draw,upload,fixedData:stadium.data,get fixedCount(){ return stadium.count; }};",
            1,
        )
        text = text.replace(
            "let live=!capture, autoOrbit=false, error=0, t=0, last=null;",
            "let live=!capture, autoOrbit=false, error=0, t=0, last=null, fpPose=null;",
            1,
        )
        text = text.replace("gpu.draw(cam);", "gpu.draw(cam, fpPose);", 1)
        text = text.replace(
            "webglError:()=>gl.getError()",
            "webglError:()=>gl.getError(),\n    _walk:{engine:'voxel-anim',canvas,hero,shots,meta,stride:STRIDE,get fixedData(){return gpu.fixedData;},get fixedCount(){return gpu.fixedCount;},setFirstPerson(pose){fpPose=pose?{eye:pose.eye.slice(),yaw:pose.yaw,pitch:pose.pitch,fov:pose.fov||72}:null;if(live)schedule();else render(0,false,false);}}",
            1,
        )
    elif "WebGLRenderer" in text and "window.__XR_THREE__" not in text:
        if "const start = () => {" in text:
            text = text.replace("const start = () => {", _THREE_XR_HOOK + "\n  const start = () => {", 1)

    if "/walk/voxel-walk.js" not in text:
        tag = '\n<script src="/walk/voxel-walk.js"></script>\n'
        lower = text.lower()
        body_end = lower.rfind("</body>")
        if body_end != -1:
            text = text[:body_end] + tag + text[body_end:]
        else:
            text = text + tag
    return text.encode("utf-8")


def detect_lan_ip() -> str:
    """Return this machine's active LAN IPv4 address without sending network traffic."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def ensure_dev_tls_cert(root: Path, lan_ip: str | None = None) -> tuple[Path, Path]:
    """Generate or reuse a local self-signed SAN TLS cert for WebXR over LAN HTTPS."""
    certs_dir = Path(root) / ".captures" / "certs"
    certs_dir.mkdir(parents=True, exist_ok=True)
    cert_path = certs_dir / "arena-dev-cert.pem"
    key_path = certs_dir / "arena-dev-key.pem"
    ip_stamp = certs_dir / "arena-dev-ip.txt"
    ip = lan_ip or detect_lan_ip()

    if cert_path.is_file() and key_path.is_file() and ip_stamp.is_file():
        age_s = time.time() - cert_path.stat().st_mtime
        if age_s < 30 * 86400 and ip_stamp.read_text(encoding="utf-8").strip() == ip:
            return cert_path, key_path

    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError("openssl is required to generate a local HTTPS certificate for --https / --lan")

    hostname = socket.gethostname().split(".")[0]
    san_entries = ["DNS:localhost", "IP:127.0.0.1"]
    if hostname:
        san_entries.append(f"DNS:{hostname}.local")
    if ip and ip != "127.0.0.1":
        san_entries.append(f"IP:{ip}")
    san = ",".join(san_entries)

    cmd = [
        openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", str(key_path),
        "-out", str(cert_path),
        "-days", "365",
        "-subj", f"/CN={hostname or 'localhost'} Voxel XR Dev",
        "-addext", f"subjectAltName={san}",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"openssl cert generation failed: {proc.stderr.strip() or proc.stdout.strip()}")
    ip_stamp.write_text(ip + "\n", encoding="utf-8")
    return cert_path, key_path


def _ui_asset_mtime() -> int:
    """Return max mtime_ns of live-served UI assets (arena.html, xr.js, walk.js)."""
    best = 0
    for p in (ARENA_HTML, XR_JS, WALK_JS):
        try:
            st = p.stat()
            if st.st_mtime_ns > best:
                best = st.st_mtime_ns
        except OSError:
            pass
    return best


def _collect_reload_watch_snapshot(root: Path) -> dict[str, int]:
    """Return {rel_path: mtime_ns} for backend Python files and world catalog."""
    snap: dict[str, int] = {}
    tools_dir = Path(root) / "tools"
    if tools_dir.is_dir():
        for p in sorted(tools_dir.glob("*.py")):
            if p.name.startswith("test_"):
                continue
            try:
                snap[str(p.relative_to(root))] = p.stat().st_mtime_ns
            except OSError:
                pass
    for rel in ("worlds.json",):
        p = Path(root) / rel
        if p.is_file():
            try:
                snap[rel] = p.stat().st_mtime_ns
            except OSError:
                pass
    return snap


def _validate_changed_python_files(root: Path, changed_rels: list[str]) -> str | None:
    """Syntax-check changed Python files before restarting; return error text or None."""
    for rel in changed_rels:
        if not rel.endswith(".py"):
            continue
        p = Path(root) / rel
        if not p.is_file():
            continue
        try:
            py_compile.compile(str(p), doraise=True)
        except py_compile.PyCompileError as exc:
            return f"{rel}: {exc.msg}"
    return None


def _query_running_sessions_count(host: str, port: int, use_https: bool) -> int:
    """Ask the running child Arena server how many sessions are active, finalizing, or holding completed runs."""
    scheme = "https" if use_https else "http"
    local_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    url = f"{scheme}://{local_host}:{port}/api/sessions"
    ctx = None
    if use_https:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(url, timeout=1.2, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        sessions = data.get("sessions") if isinstance(data.get("sessions"), list) else []
        protected = sum(
            1
            for s in sessions
            if isinstance(s, dict)
            and (
                s.get("running")
                or str(s.get("postproc_status") or "").lower() == "running"
                or int(s.get("world_count") or 0) > 0
            )
        )
        return max(int(((data.get("totals") or {}).get("running_sessions")) or 0), protected)
    except Exception:
        return 0


def _strip_open_flag(argv: list[str]) -> list[str]:
    return [a for a in argv if a != "--open"]


def _terminate_child(proc: subprocess.Popen, grace_s: float = 4.0) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        return
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.05)
    try:
        proc.kill()
        proc.wait(timeout=1.5)
    except Exception:
        pass


def run_with_reloader(raw_argv: list[str], host: str, port: int, use_https: bool, poll_s: float = 0.6) -> int:
    """Supervise tools/arena.py and auto-restart safely when tools/*.py or worlds.json change."""
    script = str(Path(__file__).resolve())
    child_env = dict(os.environ)
    child_env["VOXEL_ARENA_RELOAD_CHILD"] = "1"
    stop_requested = False

    def _on_sig(signum, _frame):
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _on_sig)
    signal.signal(signal.SIGTERM, _on_sig)

    print("🔄 Auto-reload enabled (watching tools/*.py, tools/arena.html, worlds.json — active runs are never interrupted)", flush=True)
    snap = _collect_reload_watch_snapshot(ROOT)
    launch_idx = 0
    proc: subprocess.Popen | None = None
    pending_reload = False
    deferred_logged = False
    last_syntax_err = ""

    def _spawn():
        nonlocal launch_idx
        launch_idx += 1
        args = raw_argv if launch_idx == 1 else _strip_open_flag(raw_argv)
        return subprocess.Popen([sys.executable, script, *args], env=child_env)

    try:
        proc = _spawn()
        while not stop_requested:
            time.sleep(poll_s)
            if stop_requested:
                break

            cur_snap = _collect_reload_watch_snapshot(ROOT)
            changed = sorted(
                k for k in (set(snap) | set(cur_snap))
                if snap.get(k) != cur_snap.get(k)
            )
            if changed:
                snap = cur_snap
                err = _validate_changed_python_files(ROOT, changed)
                if err:
                    if err != last_syntax_err:
                        print(f"[reload] Waiting to restart — syntax error in {err}", flush=True)
                        last_syntax_err = err
                    continue
                last_syntax_err = ""
                pending_reload = True
                deferred_logged = False
                changed_label = ", ".join(changed[:3]) + ("…" if len(changed) > 3 else "")
                print(f"[reload] Detected change in {changed_label}", flush=True)

            if proc.poll() is not None:
                code = proc.returncode
                if stop_requested:
                    return code
                if pending_reload:
                    pending_reload = False
                    proc = _spawn()
                    continue
                if code == 0:
                    return 0
                if not deferred_logged:
                    print(f"[reload] Server exited with code {code}; waiting for file changes to restart…", flush=True)
                    deferred_logged = True
                continue

            if pending_reload:
                running = _query_running_sessions_count(host, port, use_https)
                if running > 0:
                    if not deferred_logged:
                        print(f"[reload] Deferring server restart while {running} session(s) are active, finalizing, or holding results…", flush=True)
                        deferred_logged = True
                    continue
                print("[reload] Restarting Mission Control server…", flush=True)
                _terminate_child(proc)
                pending_reload = False
                deferred_logged = False
                if not stop_requested:
                    proc = _spawn()
        return 0
    finally:
        if proc is not None and proc.poll() is None:
            _terminate_child(proc, grace_s=3.0)


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, ssl.SSLError)):
            return
        super().handle_error(request, client_address)


def start_server(host="127.0.0.1", port=8765, manager=None, pi_models_path=None, use_https=False, ssl_cert=None, ssl_key=None):
    if isinstance(manager, ArenaHub):
        hub = manager
    elif manager is not None:
        hub = ArenaHub(manager.root, pi_models_path=manager.pi_models_path, initial_manager=manager)
    else:
        hub = ArenaHub(ROOT, pi_models_path=pi_models_path)
    server = _QuietThreadingHTTPServer((host, port), make_handler(hub))
    lan_ip = detect_lan_ip()
    if use_https:
        if ssl_cert and ssl_key:
            cert_path, key_path = Path(ssl_cert), Path(ssl_key)
        else:
            cert_path, key_path = ensure_dev_tls_cert(hub.root, lan_ip=lan_ip)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
    is_lan_bound = host in ("0.0.0.0", "::", "") or host == lan_ip
    actual_port = server.server_port
    server.xr_info = {
        "https": bool(use_https),
        "host": host,
        "port": actual_port,
        "lan_ip": lan_ip,
        "lan_gallery_url": f"https://{lan_ip}:{actual_port}/gallery/",
        "lan_mission_control_url": f"https://{lan_ip}:{actual_port}/",
        "ready_for_headset": bool(use_https and is_lan_bound),
        "launch_cmd": f"./start.sh --lan" + (f" --port {actual_port}" if actual_port != 8765 else ""),
    }
    return server, hub


def start_xr_sidecar(hub, port=8766, host="0.0.0.0", ssl_cert=None, ssl_key=None):
    """Start a read-only HTTPS LAN server exposing only Gallery, WebXR runtime, and world previews."""
    lan_ip = detect_lan_ip()
    if ssl_cert and ssl_key:
        cert_path, key_path = Path(ssl_cert), Path(ssl_key)
    else:
        cert_path, key_path = ensure_dev_tls_cert(hub.root, lan_ip=lan_ip)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

    ports_to_try = [0] if port == 0 else list(range(port, port + 6))
    last_err = None
    xr_server = None
    for candidate in ports_to_try:
        try:
            srv = _QuietThreadingHTTPServer((host, candidate), make_handler(hub, read_only_xr=True))
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
            xr_server = srv
            break
        except OSError as exc:
            last_err = exc
    if xr_server is None:
        raise last_err or OSError(f"Unable to bind read-only WebXR HTTPS server near port {port}")

    actual_port = xr_server.server_port
    xr_server.xr_info = {
        "https": True,
        "host": host,
        "port": actual_port,
        "xr_port": actual_port,
        "lan_ip": lan_ip,
        "lan_gallery_url": f"https://{lan_ip}:{actual_port}/gallery/",
        "lan_mission_control_url": None,
        "ready_for_headset": True,
        "read_only_sidecar": True,
        "launch_cmd": "./start.sh",
    }
    thread = threading.Thread(target=xr_server.serve_forever, name="voxel-xr-sidecar", daemon=True)
    thread.start()
    return xr_server, thread


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--https", action="store_true", help="Serve Mission Control itself over HTTPS (auto-generates local dev TLS cert)")
    ap.add_argument("--lan", action="store_true", help="Bind Mission Control itself to 0.0.0.0 with HTTPS")
    ap.add_argument("--xr-port", type=int, default=None, help="Port for the automatic read-only HTTPS WebXR Gallery sidecar on 0.0.0.0 (defaults to port + 1, e.g. 8766)")
    ap.add_argument("--no-xr-server", action="store_true", help="Disable the automatic read-only HTTPS WebXR Gallery sidecar")
    ap.add_argument("--ssl-cert", default=None, help="Path to custom TLS certificate PEM (implies --https)")
    ap.add_argument("--ssl-key", default=None, help="Path to custom TLS private key PEM (implies --https)")
    ap.add_argument("--open", action="store_true", help="Open browser automatically")
    ap.add_argument("--demo", type=int, default=0, help=f"Auto-start a demo stream with N agents (1..{MAX_AGENTS})")
    ap.add_argument("--parallel", type=int, default=0, help=f"Max concurrent agents for --demo (1..{MAX_AGENTS}; defaults to {DEFAULT_PARALLEL})")
    ap.add_argument("--pi-models", default=None, help="Explicit path to Pi models.json (defaults to ~/.pi/agent/models.json)")
    ap.add_argument("--finalize", default=None, help="Run post-production (build, verify, capture, stats, sheet, MP4s) on an existing run directory and exit")
    ap.add_argument("--film-jobs", type=int, default=2, help="Parallel Chromium/ffmpeg workers for showcase MP4 rendering (max 2)")
    ap.add_argument("--reload", action="store_true", help="Auto-restart server when tools/*.py or worlds.json change (defers while runs are active)")
    ap.add_argument("--no-reload", action="store_true", help="Disable auto-reload even when --reload is set")
    args = ap.parse_args()

    if args.finalize:
        mgr = ArenaManager(ROOT, pi_models_path=args.pi_models)
        pp = mgr.start_finalize(run_dir=args.finalize, include_film=True, film_jobs=args.film_jobs, blocking=True)
        print(json.dumps(pp, indent=2), flush=True)
        sys.exit(0 if pp.get("status") == "done" else 1)

    use_https = bool(args.https or args.lan or (args.ssl_cert and args.ssl_key))
    host = "0.0.0.0" if (args.lan and args.host == "127.0.0.1") else args.host
    if args.reload and not args.no_reload and os.environ.get("VOXEL_ARENA_RELOAD_CHILD") != "1":
        sys.exit(run_with_reloader(sys.argv[1:], host=host, port=args.port, use_https=use_https))

    server, hub = start_server(
        host,
        args.port,
        pi_models_path=args.pi_models,
        use_https=use_https,
        ssl_cert=args.ssl_cert,
        ssl_key=args.ssl_key,
    )
    if os.environ.get("VOXEL_ARENA_RELOAD_CHILD") == "1" or (args.reload and not args.no_reload):
        hub.start_ui_watcher()
    xr_server = None
    if not args.no_xr_server and not server.xr_info.get("ready_for_headset"):
        xr_port = args.xr_port if args.xr_port is not None else (server.server_port + 1)
        try:
            xr_server, _ = start_xr_sidecar(
                hub,
                port=xr_port,
                host="0.0.0.0",
                ssl_cert=args.ssl_cert,
                ssl_key=args.ssl_key,
            )
            server.xr_info = dict(xr_server.xr_info)
        except Exception as exc:
            print(f"[warn] Read-only HTTPS WebXR sidecar unavailable: {exc}", flush=True)

    scheme = "https" if use_https else "http"
    local_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    url = f"{scheme}://{local_host}:{server.server_port}/"
    print(f"PolyArt Arena Mission Control running at {url} (max {MAX_AGENTS} parallel agents/session, up to {MAX_SESSIONS} sessions)", flush=True)
    if server.xr_info.get("ready_for_headset"):
        mode_tag = "Read-only WebXR Gallery (Vision Pro / Quest / VR)" if server.xr_info.get("read_only_sidecar") else "WebXR / Vision Pro / Quest LAN Gallery"
        print(f"🥽 {mode_tag}: {server.xr_info['lan_gallery_url']}", flush=True)
        print("   (Accept the local self-signed certificate once in Vision Pro Safari / Quest Browser)", flush=True)
    if args.demo:
        n = max(1, min(MAX_AGENTS, args.demo))
        par = max(1, min(n, args.parallel)) if args.parallel else min(DEFAULT_PARALLEL, n)
        hub.start_run({"count": n, "parallel": par, "backend": "demo", "mode": "fixed-engine", "model": f"Demo {par}x Parallel Cluster"})
    if args.open:
        webbrowser.open(url)

    shutdown_started = threading.Event()

    def _request_shutdown(_signum=None, _frame=None):
        if shutdown_started.is_set():
            return
        shutdown_started.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _request_shutdown)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if os.environ.get("VOXEL_ARENA_RELOAD_CHILD") != "1":
            print("\nShutting down Arena...", flush=True)
        hub.close_all()
        server.server_close()
        if xr_server is not None:
            xr_server.shutdown()
            xr_server.server_close()
        server.shutdown()


if __name__ == "__main__":
    main()

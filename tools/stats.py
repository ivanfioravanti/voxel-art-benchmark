"""Compile benchmark-stats.json from captures, verifications, timings, telemetry and source tokens.

Supports any world count N, benchmark modes (scratch/studio/fixed-engine), and parallel-scaling
telemetry (effective & steady-state peak tok/s, concurrency curve, KV-cache hit rate, TTFT, and
p50/p95/max call latencies).

Usage: .venv/bin/python tools/stats.py
"""

import argparse
import hashlib
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path

try:
    import tiktoken
except Exception:
    tiktoken = None

import catalog


def load_token_counter():
    if tiktoken is not None:
        try:
            enc = tiktoken.get_encoding("cl100k_base")
            return lambda text: len(enc.encode(text)), "tiktoken/cl100k_base"
        except Exception:
            pass
    # Offline fallback (~4 chars/token approximation) when tiktoken BPE cache isn't available
    return lambda text: (len(text) + 3) // 4, "offline-char4-estimate"

ROOT = Path(__file__).resolve().parents[1]


def parse_ts(text):
    if not text:
        return None
    if isinstance(text, str) and text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def label(seconds):
    seconds = int(round(max(0.0, seconds)))
    m, s = divmod(seconds, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}h {m:02d}m"
    return f"{m}m {s:02d}s" if m else f"{s}s"


def percentile(values, pct):
    if not values:
        return 0.0
    xs = sorted(float(v) for v in values)
    if len(xs) == 1:
        return xs[0]
    k = (len(xs) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return xs[int(k)]
    return xs[f] * (c - k) + xs[c] * (k - f)


def load_timing(root, name, timeline):
    path = root / ".captures" / "agents" / name / "timing.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            started = parse_ts(data.get("started_at") or data.get("startedAt"))
            finished = parse_ts(data.get("finished_at") or data.get("finishedAt"))
            if started and finished and finished > started:
                return started, finished, int(data.get("iterations") or 0), "timing.json"
        except Exception:
            pass
    src = root / "src" / f"{name}.js"
    html = root / name / "index.html"
    spawned = parse_ts(timeline.get("scene_agents_spawned_at"))
    target = src if src.exists() else html
    if target.exists():
        mtime = datetime.fromtimestamp(target.stat().st_mtime, timezone.utc)
        if spawned and mtime > spawned:
            return spawned, mtime, 0, "fallback-mtime"
        return spawned, spawned, 0, "fallback"
    return None, None, 0, "missing"


def compute_concurrency_metrics(scene_rows, bucket_seconds=60):
    """Compute steady-state overlap peak tok/s, concurrency curve, and straggler stats."""
    intervals = []
    for s in scene_rows:
        st = parse_ts(s.get("started_at"))
        fi = parse_ts(s.get("finished_at"))
        if st and fi and fi > st:
            intervals.append((st.timestamp(), fi.timestamp(), float(s.get("wall_tok_s") or 0.0), s["id"]))
    if not intervals:
        return {
            "peak_parallel_tok_s": 0.0,
            "full_concurrency_overlap_seconds": 0,
            "full_concurrency_overlap_label": "0s",
            "max_concurrent_agents": 0,
            "mean_concurrent_agents": 0.0,
            "concurrency_efficiency": 0.0,
            "straggler_ratio": 0.0,
            "concurrency_curve": [],
        }

    t_min = min(a for a, _, _, _ in intervals)
    t_max = max(b for _, b, _, _ in intervals)
    team_wall = max(1e-6, t_max - t_min)

    overlap_start = max(a for a, _, _, _ in intervals)
    overlap_end = min(b for _, b, _, _ in intervals)
    overlap_sec = max(0.0, overlap_end - overlap_start)

    durations = [b - a for a, b, _, _ in intervals]
    mean_conc = sum(durations) / team_wall
    straggler = max(durations) / min(durations) if min(durations) > 0 else 0.0

    # Sample active agents and aggregate rate per minute bucket
    curve = []
    peak_conc = 0
    peak_rate = 0.0
    n_buckets = max(1, int(math.ceil(team_wall / bucket_seconds)))
    for bi in range(n_buckets):
        mid = t_min + (bi + 0.5) * bucket_seconds
        active = 0
        rate = 0.0
        for a, b, r, _ in intervals:
            if a <= mid <= b:
                active += 1
                rate += r
        if active > peak_conc:
            peak_conc = active
        if rate > peak_rate:
            peak_rate = rate
        curve.append(
            {
                "minute": bi,
                "active_agents": active,
                "est_tok_s": round(rate, 2),
            }
        )

    # Full-concurrency overlap rate = sum of per-agent wall rates when all agents overlap
    if overlap_sec > 0:
        steady_peak = sum(r for _, _, r, _ in intervals)
    else:
        steady_peak = peak_rate

    return {
        "peak_parallel_tok_s": round(steady_peak, 2),
        "full_concurrency_overlap_seconds": round(overlap_sec),
        "full_concurrency_overlap_label": label(overlap_sec),
        "max_concurrent_agents": peak_conc,
        "mean_concurrent_agents": round(mean_conc, 2),
        "concurrency_efficiency": round(mean_conc / len(intervals), 4),
        "straggler_ratio": round(straggler, 3),
        "concurrency_curve": curve,
    }


def compile_stats(root=ROOT):
    root = Path(root)
    run_cfg = catalog.load_run_config(root)
    world_list = catalog.active_worlds(root)
    n = len(world_list)
    if n == 0:
        raise ValueError("No active worlds found")

    timeline_path = root / ".captures" / "run" / "timeline.json"
    timeline = json.loads(timeline_path.read_text(encoding="utf-8")) if timeline_path.exists() else {}
    meta_path = root / ".captures" / "run" / "scene_meta.json"
    meta_all = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    telem_path = root / ".captures" / "run" / "agent-telemetry.json"
    telem_raw = json.loads(telem_path.read_text(encoding="utf-8")) if telem_path.exists() else {}
    telem_by_scene = {a["scene"]: a for a in telem_raw.get("agents", []) if "scene" in a}
    verified_dir = root / ".captures" / "run" / "verified"

    count_tokens, tokenizer_name = load_token_counter()
    shared_files = ["frame.html", "engine.js", "controls.js"]
    shared_tokens = sum(
        count_tokens((root / "src" / f).read_text(encoding="utf-8"))
        for f in shared_files
        if (root / "src" / f).is_file()
    )

    timings = {}
    for w in world_list:
        name = w["id"]
        started, finished, iterations, timing_source = load_timing(root, name, timeline)
        tel = telem_by_scene.get(name, {})
        tel_started = parse_ts(tel.get("started"))
        tel_finished = parse_ts(tel.get("finished"))
        step_sum = float(tel.get("step_sum") or 0.0)
        timing_wall = (
            (finished - started).total_seconds()
            if (started and finished and finished > started)
            else 0.0
        )
        if tel_started and tel_finished and tel_finished > tel_started:
            if not started or not finished or (step_sum > 0 and timing_wall < step_sum):
                started = tel_started
                finished = tel_finished
                timing_source = "agent-telemetry.json"
        if not started and tel.get("timing_started"):
            started = parse_ts(tel["timing_started"])
        if not started and tel_started:
            started = tel_started
        if not finished and tel.get("timing_finished"):
            finished = parse_ts(tel["timing_finished"])
        if not finished and tel_finished:
            finished = tel_finished
        if not iterations and tel.get("iterations"):
            iterations = int(tel["iterations"])
        timings[name] = {
            "started": started,
            "finished": finished,
            "iterations": iterations,
            "source": timing_source,
        }

    starts = [t["started"] for t in timings.values() if t["started"]]
    finishes = [t["finished"] for t in timings.values() if t["finished"]]
    mode = run_cfg.get("mode") or ("studio" if shared_tokens and timeline.get("shared_engine_started_at") else "scratch")
    prompt_style = run_cfg.get("prompt_style") or catalog.DEFAULT_PROMPT_STYLE
    parallel_agents = int(run_cfg.get("parallel_agents") or n)

    shared_start = parse_ts(timeline.get("shared_engine_started_at"))
    first_start = min(starts) if starts else parse_ts(timeline.get("shared_engine_ready_at"))
    shared_seconds = (
        max(0.0, (first_start - shared_start).total_seconds())
        if (mode == "studio" and shared_start and first_start)
        else 0.0
    )
    share = shared_seconds / n
    benchmark_start = parse_ts(timeline.get("benchmark_started_at")) or (min(starts) if starts else None)
    last_finish = max(finishes) if finishes else datetime.now(timezone.utc)
    agent_team_wall = (max(finishes) - min(starts)).total_seconds() if starts and finishes else 0.0

    scenes = []
    active_sum = 0.0
    estimate_sum = 0
    all_step_durations = []

    for w in world_list:
        index, name, title = w["index"], w["id"], w["title"]
        info = meta_all.get(name, {})
        meta = info.get("meta", {})
        ver_path = verified_dir / f"{name}.json"
        ver = json.loads(ver_path.read_text(encoding="utf-8")) if ver_path.exists() else {}
        src = root / "src" / f"{name}.js"
        html_path = root / name / "index.html"
        html_bytes = html_path.read_bytes() if html_path.exists() else b""
        html_sha = hashlib.sha256(html_bytes).hexdigest() if html_bytes else None
        scene_tokens = count_tokens(src.read_text(encoding="utf-8")) if src.exists() else 0
        html_tokens = count_tokens(html_bytes.decode("utf-8", errors="replace")) if html_bytes else 0
        authored_estimate = (scene_tokens + round(shared_tokens / n)) if scene_tokens else html_tokens
        estimate_sum += authored_estimate

        tel = telem_by_scene.get(name, {})
        has_provider_usage = "output" in tel
        output_tokens = int(tel.get("output", authored_estimate))
        input_tokens = int(tel.get("input", 0))
        cache_tokens = int(tel.get("cache", 0))
        total_prompt = input_tokens + cache_tokens
        cache_hit_ratio = round(cache_tokens / total_prompt, 4) if total_prompt > 0 else 0.0

        t = timings[name]
        active = max(0.0, (t["finished"] - t["started"]).total_seconds()) if t["started"] and t["finished"] else 0.0
        if not active and tel.get("active_wall"):
            active = float(tel["active_wall"])
        active_sum += active
        seconds = active + share

        count = ver.get("rendered_voxels", info.get("count", 0))
        model_seconds = float(tel.get("step_sum", 0.0))
        decode_seconds = float(tel.get("decode_sum", 0.0))
        calls = int(tel.get("calls", 0))
        if "ttft_sum" in tel:
            ttft_total = max(0.0, float(tel.get("ttft_sum") or 0.0))
            ttft_calls = int(tel.get("ttft_calls") or 0)
        else:
            ttft_total = max(0.0, model_seconds - decode_seconds) if (model_seconds and decode_seconds) else 0.0
            ttft_calls = calls if ttft_total > 0 else 0
        mean_ttft = round(ttft_total / ttft_calls, 2) if (ttft_calls > 0 and ttft_total > 0) else 0.0
        if "prefill_sum" in tel:
            prefill_seconds = max(0.0, float(tel.get("prefill_sum") or 0.0))
            prefill_input = int(tel.get("prefill_input") or 0)
        else:
            prefill_seconds = ttft_total if input_tokens > 0 else 0.0
            prefill_input = input_tokens if ttft_total > 0 else 0
        prefill_tok_s = (
            round(prefill_input / prefill_seconds, 2)
            if (prefill_seconds > 0.0 and prefill_input > 0)
            else 0.0
        )

        steps = tel.get("steps") or []
        all_step_durations.extend(steps)
        median_call = (
            round(statistics.median(steps), 1)
            if steps
            else round(float(tel.get("median_call_s") or 0.0), 1)
        )
        p95_call = (
            round(percentile(steps, 95), 1)
            if steps
            else round(float(tel.get("p95_call_s") or 0.0), 1)
        )
        max_call = (
            round(max(steps), 1)
            if steps
            else round(float(tel.get("max_call_s") or 0.0), 1)
        )

        scene_entry = {
            "id": name,
            "index": index,
            "title": title,
            "model": run_cfg.get("model", "unknown"),
            "rendered_voxels": count,
            "output_tokens": output_tokens,
            "output_tokens_source": (
                "provider-reported session usage across all assistant turns"
                if has_provider_usage
                else "cl100k_base authored source estimate"
            ),
            "authored_tokens_estimate": authored_estimate,
            "scene_tokens": scene_tokens,
            "html_tokens": html_tokens,
            "html_sha256": html_sha,
            "model_calls": calls,
            "input_tokens": input_tokens,
            "cache_read_tokens": cache_tokens,
            "cache_hit_ratio": cache_hit_ratio,
            "model_call_seconds": round(model_seconds),
            "decode_seconds": round(decode_seconds),
            "prefill_seconds": round(prefill_seconds, 2),
            "prefill_input_tokens": prefill_input,
            "prefill_tok_s": prefill_tok_s,
            "ttft_seconds_total": round(ttft_total, 2),
            "ttft_calls": ttft_calls,
            "mean_ttft_seconds": mean_ttft,
            "model_tok_s": round(output_tokens / model_seconds, 2) if model_seconds else 0.0,
            "decode_tok_s": round(output_tokens / decode_seconds, 2) if decode_seconds else 0.0,
            "wall_tok_s": round(output_tokens / active, 2) if active else 0.0,
            "median_call_seconds": median_call,
            "p95_call_seconds": p95_call,
            "max_call_seconds": max_call,
            "duration_seconds": round(seconds),
            "duration_label": label(seconds),
            "agent_active_seconds": round(active),
            "agent_active_label": label(active),
            "iterations": t["iterations"],
            "started_at": t["started"].strftime("%Y-%m-%dT%H:%M:%SZ") if t["started"] else None,
            "finished_at": t["finished"].strftime("%Y-%m-%dT%H:%M:%SZ") if t["finished"] else None,
            "file_size_bytes": len(html_bytes),
            "console_errors": ver.get("console_errors", 0),
            "page_errors": ver.get("page_errors", 0),
            "browser_errors": ver.get("browser_errors", 0),
            "verified": bool(ver),
            "load_ms": ver.get("load_ms"),
            "fps_median": ver.get("fps_median"),
            "frame_ms_p95": ver.get("frame_ms_p95"),
            "features": meta.get("features", []),
            "subtitle": meta.get("subtitle", ""),
            "accent": meta.get("accent", "#f2c777"),
            "shot_labels": meta.get("shotLabels", []),
        }
        if w.get("base_id") and w["base_id"] != name:
            scene_entry["base_id"] = w["base_id"]
        if w.get("variant") is not None:
            scene_entry["variant"] = w["variant"]
        if w.get("seed") is not None:
            scene_entry["seed"] = w["seed"]
        if w.get("kind"):
            scene_entry["kind"] = w["kind"]
        if w.get("style_id"):
            scene_entry["style_id"] = w["style_id"]
        if w.get("style_name"):
            scene_entry["style_name"] = w["style_name"]
            if not scene_entry.get("subtitle"):
                scene_entry["subtitle"] = w["style_name"]
        if w.get("render_stack"):
            scene_entry["render_stack"] = w["render_stack"]
        scenes.append(scene_entry)

    total_wall = max(0.0, (last_finish - benchmark_start).total_seconds()) if benchmark_start else 0.0
    total_output = sum(s["output_tokens"] for s in scenes)
    total_model_seconds = sum(s["model_call_seconds"] for s in scenes)
    total_decode_seconds = sum(s["decode_seconds"] for s in scenes)
    total_prefill_seconds = sum(s["prefill_seconds"] for s in scenes)
    total_prefill_input = sum(s["prefill_input_tokens"] for s in scenes)
    total_ttft_seconds = sum(s["ttft_seconds_total"] for s in scenes)
    total_ttft_calls = sum(s["ttft_calls"] for s in scenes)
    total_calls = sum(s["model_calls"] for s in scenes)
    total_input = sum(s["input_tokens"] for s in scenes)
    total_cache = sum(s["cache_read_tokens"] for s in scenes)
    total_prompt_all = total_input + total_cache
    overall_cache_hit = round(total_cache / total_prompt_all, 4) if total_prompt_all > 0 else 0.0

    per_agent_rates = [s["model_tok_s"] for s in scenes if s["model_tok_s"]]
    aggregate_model_rate = total_output / total_model_seconds if total_model_seconds else 0.0
    aggregate_decode_rate = total_output / total_decode_seconds if total_decode_seconds else 0.0
    aggregate_prefill_per_agent = (
        round(total_prefill_input / total_prefill_seconds, 2)
        if (total_prefill_seconds > 0.0 and total_prefill_input > 0)
        else 0.0
    )
    telem_prefill = telem_raw.get("prefill") if isinstance(telem_raw.get("prefill"), dict) else {}
    prefill_wall_seconds = round(float(telem_prefill.get("prefill_wall_seconds") or 0.0), 2)
    mean_prefill_tok_s = round(float(telem_prefill.get("mean_prefill_tok_s") or 0.0), 2)
    peak_prefill_tok_s = round(float(telem_prefill.get("peak_prefill_tok_s") or 0.0), 2)
    parallel_rate = total_output / agent_team_wall if agent_team_wall else 0.0
    full_run_rate = total_output / total_wall if total_wall else 0.0

    conc = compute_concurrency_metrics(scenes)
    agent_medians = [s["median_call_seconds"] for s in scenes if s["median_call_seconds"] > 0]
    agent_maxes = [s["max_call_seconds"] for s in scenes if s["max_call_seconds"] > 0]
    overall_median_call = (
        round(statistics.median(all_step_durations), 1)
        if all_step_durations
        else (round(statistics.median(agent_medians), 1) if agent_medians else 0.0)
    )
    overall_p95_call = (
        round(percentile(all_step_durations, 95), 1)
        if all_step_durations
        else (round(percentile(agent_maxes, 95), 1) if agent_maxes else 0.0)
    )
    overall_max_call = (
        round(max(all_step_durations), 1)
        if all_step_durations
        else (round(max(agent_maxes), 1) if agent_maxes else 0.0)
    )
    mean_ttft_all = (
        round(total_ttft_seconds / total_ttft_calls, 2)
        if (total_ttft_calls > 0 and total_ttft_seconds > 0)
        else (round(total_ttft_seconds / total_calls, 2) if (total_calls and total_ttft_seconds) else 0.0)
    )

    track = catalog.run_track(run_cfg, world_list)
    is_mix = track == "mix"
    is_poly = track == "poly" or catalog.is_graphic_world(run_cfg=run_cfg) or (n > 0 and all(catalog.is_graphic_world(w) for w in world_list))
    is_anim = (not is_mix and not is_poly) and (
        catalog.is_animation_world(run_cfg=run_cfg) or track == "animation" or (n > 0 and all(catalog.is_animation_world(w) for w in world_list))
    )
    is_iso = (not is_mix and not is_poly and not is_anim) and (
        catalog.is_iso_world(run_cfg=run_cfg)
        or track == "iso"
        or (n > 0 and all(catalog.is_iso_world(w) for w in world_list))
    )
    is_bitmap = (not is_mix and not is_poly and not is_anim and not is_iso) and (
        catalog.is_bitmap_world(run_cfg=run_cfg)
        or track == "bitmap"
        or (n > 0 and all(catalog.is_bitmap_world(w) for w in world_list))
    )
    run_kind = "graphic" if (is_mix or is_poly) else ("animation" if is_anim else ("iso" if is_iso else ("bitmap" if is_bitmap else "art")))
    bench_name = run_cfg.get("benchmark") or catalog.benchmark_title(n, track=track, kind=run_kind)
    rate_lo = min(per_agent_rates) if per_agent_rates else 0.0
    rate_hi = max(per_agent_rates) if per_agent_rates else 0.0

    telemetry = {
        "source": telem_raw.get("source") or f"Session usage logs + timing records for {n} scene-author agents",
        "excluded": "lead/orchestration session and media tooling are not included in scene-author totals",
        "definitions": {
            "output_tokens": "Provider-reported output tokens summed over every assistant message (reasoning, tool calls, revisions), or cl100k_base estimate if unavailable.",
            "input_tokens": "Provider-reported non-cached input tokens; prompt cache reads are reported separately.",
            "cache_read_tokens": "Provider-reported prompt-cache read tokens.",
            "cache_hit_ratio": "cache_read_tokens / (input_tokens + cache_read_tokens).",
            "model_call_seconds": "Sum of step/start -> assistant/message durations (includes TTFT and decode).",
            "decode_seconds": "Sum of first-stream-event -> last-stream-event durations (excludes TTFT).",
            "model_tok_s": "output_tokens / model_call_seconds for one agent; aggregate = total output / total model-call time.",
            "parallel_tok_s": "total output tokens / agent-team wall clock (first author start -> last author finish).",
            "peak_parallel_tok_s": "Estimated steady-state aggregate tok/s while agents overlap at full concurrency.",
            "concurrency_efficiency": "mean_concurrent_agents / active_agents (1.0 = zero straggler skew).",
            "full_run_tok_s": "total output tokens / full benchmark wall clock (includes setup and lead work).",
        },
        "agents": [
            {
                "scene": s["id"],
                "title": s["title"],
                "calls": s["model_calls"],
                "output_tokens": s["output_tokens"],
                "input_tokens": s["input_tokens"],
                "cache_read_tokens": s["cache_read_tokens"],
                "cache_hit_ratio": s["cache_hit_ratio"],
                "model_call_seconds": s["model_call_seconds"],
                "decode_seconds": s["decode_seconds"],
                "prefill_seconds": s["prefill_seconds"],
                "prefill_tok_s": s["prefill_tok_s"],
                "mean_ttft_seconds": s["mean_ttft_seconds"],
                "model_tok_s": s["model_tok_s"],
                "decode_tok_s": s["decode_tok_s"],
                "wall_tok_s": s["wall_tok_s"],
                "median_call_seconds": s["median_call_seconds"],
                "p95_call_seconds": s["p95_call_seconds"],
                "max_call_seconds": s["max_call_seconds"],
                "active_wall_seconds": s["agent_active_seconds"],
                "iterations": s["iterations"],
                "started_at": s["started_at"],
                "finished_at": s["finished_at"],
            }
            for s in scenes
        ],
        "concurrency_curve": conc["concurrency_curve"],
        "totals": {
            "calls": total_calls,
            "output_tokens": total_output,
            "input_tokens": total_input,
            "cache_read_tokens": total_cache,
            "cache_hit_ratio": overall_cache_hit,
            "model_call_seconds": round(total_model_seconds),
            "model_call_label": label(total_model_seconds),
            "decode_seconds": round(total_decode_seconds),
            "decode_label": label(total_decode_seconds),
            "prefill_seconds": round(total_prefill_seconds, 2),
            "prefill_wall_seconds": prefill_wall_seconds,
            "prefill_tok_s_per_agent": aggregate_prefill_per_agent,
            "mean_prefill_tok_s": mean_prefill_tok_s,
            "peak_prefill_tok_s": peak_prefill_tok_s,
            "mean_ttft_seconds": mean_ttft_all,
            "median_call_seconds": overall_median_call,
            "p95_call_seconds": overall_p95_call,
            "max_call_seconds": overall_max_call,
            "model_tok_s_aggregate": round(aggregate_model_rate, 2),
            "model_tok_s_mean_per_agent": round(statistics.mean(per_agent_rates), 2) if per_agent_rates else 0.0,
            "model_tok_s_range": [rate_lo, rate_hi] if per_agent_rates else [],
            "decode_tok_s_aggregate": round(aggregate_decode_rate, 2),
            "agent_team_wall_seconds": round(agent_team_wall),
            "agent_team_wall_label": label(agent_team_wall),
            "parallel_tok_s": round(parallel_rate, 2),
            "peak_parallel_tok_s": conc["peak_parallel_tok_s"],
            "full_concurrency_overlap_seconds": conc["full_concurrency_overlap_seconds"],
            "full_concurrency_overlap_label": conc["full_concurrency_overlap_label"],
            "max_concurrent_agents": conc["max_concurrent_agents"],
            "mean_concurrent_agents": conc["mean_concurrent_agents"],
            "concurrency_efficiency": conc["concurrency_efficiency"],
            "straggler_ratio": conc["straggler_ratio"],
            "full_run_wall_seconds": round(total_wall),
            "full_run_wall_label": label(total_wall),
            "full_run_tok_s": round(full_run_rate, 2),
        },
    }

    export_model = str(run_cfg.get("export_model") or "").strip()
    renderer_desc = run_cfg.get("renderer") or (
        "IsoForge 2000 · 2:1 orthographic isometric pixel-art canvas · 90° rotation · Day/Golden/Night"
        if is_iso
        else (
            "WebGL 2 · HD-2D pixel-art bitmaps · 2.5D billboards · 9-tap PCF shadows · tilt-shift DOF"
            if is_bitmap
            else ""
        )
    )
    voxels_method = (
        "Total isometric pixel-art tiles, building blocks, and sprite texels authored in each SimCity 2000-style world (world.count / __ISO_WORLD__.count)."
        if is_iso
        else (
            "Total procedural pixel-art bitmap texels authored across textures and animation frames in each HD-2D world (world.count / __BITMAP_WORLD__.texelCount)."
            if is_bitmap
            else "Instanced voxel cuboids submitted to the renderer in each final world (world.count / __VOXEL_BENCH__.count), counted once across shadow/reflection passes."
        )
    )
    hybrid_summary = None
    if mode == "hybrid":
        tel_coord = telem_raw.get("coordinator") or telem_raw.get("lead_engine") or {}
        tel_hyb = telem_raw.get("hybrid") if isinstance(telem_raw.get("hybrid"), dict) else {}
        coord_tok = int(tel_hyb.get("coordinator_tokens") or tel_coord.get("output") or 0)
        worker_tok = int(tel_hyb.get("worker_tokens") or total_output)
        tot_hyb_tok = coord_tok + worker_tok
        coord_s = float(tel_hyb.get("coordinator_seconds") or tel_coord.get("active_wall") or shared_seconds or 0.0)
        rev_count = int(tel_hyb.get("revisions_requested") or 0)
        rev_path = root / "plan" / "review.json"
        if rev_count == 0 and rev_path.is_file():
            try:
                rev_obj = json.loads(rev_path.read_text(encoding="utf-8"))
                wmap = rev_obj.get("worlds") if isinstance(rev_obj, dict) else {}
                if isinstance(wmap, dict):
                    rev_count = sum(
                        1 for v in wmap.values()
                        if isinstance(v, dict) and str(v.get("status") or "").strip().lower() == "revise"
                    )
            except Exception:
                pass
        hybrid_summary = {
            "coordinator_model": str(
                run_cfg.get("coordinator_model")
                or tel_hyb.get("coordinator_model")
                or tel_coord.get("model")
                or ""
            ).strip(),
            "coordinator_backend": str(
                run_cfg.get("coordinator_backend")
                or tel_hyb.get("coordinator_backend")
                or tel_coord.get("backend")
                or ""
            ).strip(),
            "coordinator_tokens": coord_tok,
            "worker_tokens": worker_tok,
            "coordinator_share_pct": round(100.0 * coord_tok / tot_hyb_tok, 1) if tot_hyb_tok > 0 else 0.0,
            "coordinator_seconds": round(coord_s, 1),
            "revisions_requested": rev_count,
        }

    stats = {
        "benchmark": bench_name,
        "run": run_cfg.get("run", root.name),
        "model": catalog.resolve_effective_run_model(run_cfg, fallback="unknown"),
        **({"export_model": export_model} if export_model else {}),
        "hardware": run_cfg.get("hardware", ""),
        "runtime_model_alias": run_cfg.get("runtime_model_alias", ""),
        "mode": mode,
        **({"hybrid": hybrid_summary} if hybrid_summary is not None else {}),
        "prompt_style": prompt_style,
        **({"track": track} if track != catalog.DEFAULT_TRACK else {}),
        **({"kind": run_kind} if run_kind != "art" else {}),
        **({"renderer": renderer_desc} if renderer_desc else {}),
        "sampling": run_cfg.get("sampling", {}),
        "world_count": n,
        "parallel_agents": parallel_agents,
        "budget": run_cfg.get("budget", {}),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_finished_at": last_finish.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tokenizer": tokenizer_name,
        "token_measurement": "output_tokens = provider-reported session usage when available, else cl100k_base authored estimate",
        "shared_source_tokens": shared_tokens,
        "shared_engine_seconds": round(shared_seconds),
        "shared_engine_label": label(shared_seconds),
        "duration_source": "per-scene duration = author active wall time + equal share of shared engine time (studio mode); totals.duration_seconds is end-to-end wall clock",
        "contact_sheet": "contact-sheet.png",
        "highlight_reel": "highlight-reel.mp4",
        "methodology": {
            "voxels": voxels_method,
            "output_tokens": (
                f"Summed across all {n} scene-author agents ({total_calls} model calls, {total_output:,} total output tokens; "
                f"authored source estimate {estimate_sum:,} tokens)."
            ),
            "throughput": (
                f"Per-agent aggregate {aggregate_model_rate:.1f} tok/s (range {rate_lo:.1f}-{rate_hi:.1f}); "
                f"effective parallel throughput {parallel_rate:.1f} tok/s over {label(agent_team_wall)} team wall; "
                f"steady-state peak {conc['peak_parallel_tok_s']:.1f} tok/s (overlap {conc['full_concurrency_overlap_label']}, "
                f"efficiency {conc['concurrency_efficiency']*100:.1f}%); KV-cache hit ratio {overall_cache_hit*100:.1f}%."
            ),
            "html_tokens": "cl100k_base token count of each standalone index.html.",
            "duration": f"Mode={mode}, prompts={prompt_style}, {n} worlds, {parallel_agents} parallel agents. Agent team wall {label(agent_team_wall)}; end-to-end {label(total_wall)}.",
            "errors": "Headless Chromium/Playwright verification over HTTP, file URL, portrait, controls, multi-shot framing, FPS, HUD toggle, and capture mode.",
        },
        "telemetry": telemetry,
        "scenes": scenes,
        "totals": {
            "rendered_voxels": sum(s["rendered_voxels"] for s in scenes),
            "output_tokens": total_output,
            "output_tokens_estimate": estimate_sum,
            "html_tokens": sum(s["html_tokens"] for s in scenes),
            "file_size_bytes": sum(s["file_size_bytes"] for s in scenes),
            "model_calls": total_calls,
            "input_tokens": total_input,
            "cache_read_tokens": total_cache,
            "cache_hit_ratio": overall_cache_hit,
            "model_call_seconds_total": round(total_model_seconds),
            "model_call_label": label(total_model_seconds),
            "agent_team_wall_seconds": round(agent_team_wall),
            "agent_team_wall_label": label(agent_team_wall),
            "parallel_agents": parallel_agents,
            "parallel_tok_s": round(parallel_rate, 2),
            "peak_parallel_tok_s": conc["peak_parallel_tok_s"],
            "concurrency_efficiency": conc["concurrency_efficiency"],
            "straggler_ratio": conc["straggler_ratio"],
            "model_tok_s_per_agent": round(aggregate_model_rate, 2),
            "decode_tok_s_per_agent": round(aggregate_decode_rate, 2),
            "prefill_tok_s_per_agent": aggregate_prefill_per_agent,
            "mean_prefill_tok_s": mean_prefill_tok_s,
            "peak_prefill_tok_s": peak_prefill_tok_s,
            "mean_ttft_seconds": mean_ttft_all,
            "median_call_seconds": overall_median_call,
            "p95_call_seconds": overall_p95_call,
            "max_call_seconds": overall_max_call,
            "full_run_tok_s": round(full_run_rate, 2),
            "duration_seconds": round(total_wall),
            "duration_label": label(total_wall),
            "agent_active_seconds_sum": round(active_sum),
            "agent_active_label": label(active_sum),
            "console_errors": sum(s["console_errors"] for s in scenes),
            "page_errors": sum(s["page_errors"] for s in scenes),
            "browser_errors": sum(s["browser_errors"] for s in scenes),
            "scenes": n,
        },
    }
    (root / "benchmark-stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    unit_label = "bitmap px" if (is_bitmap or is_iso) else "voxels"
    print(
        f"Wrote benchmark-stats.json · {n} worlds ({parallel_agents} parallel, mode={mode}) · "
        f"{stats['totals']['rendered_voxels']:,} {unit_label} · {total_output:,} tok · "
        f"{stats['totals']['model_tok_s_per_agent']} tok/s/agent · "
        f"{stats['totals']['parallel_tok_s']} tok/s parallel (peak {stats['totals']['peak_parallel_tok_s']}) · "
        f"KV hit {overall_cache_hit*100:.1f}% · eff {conc['concurrency_efficiency']*100:.1f}%"
    )
    return stats


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    args = ap.parse_args()
    compile_stats(args.root)


if __name__ == "__main__":
    main()

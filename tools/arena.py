"""Live 1-to-24 Parallel Agent Mission Control server for the Voxel Art Benchmark.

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
import json
import os
import queue
import random
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import catalog
import prepare_run

ROOT = catalog.ROOT
MAX_AGENTS = 24
DEFAULT_AGENTS = 16
ARENA_HTML = Path(__file__).resolve().parent / "arena.html"
ROLLING_WINDOW_S = 15.0
PEAK_WARMUP_S = 5.0
MAX_LOG_LINES = 240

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


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


VALID_THINKING = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
VALID_AGY_EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")

DEFAULT_AGY_MODELS = [
    "Gemini 4 Neon (High)",
    "Gemini 4 Neon (XHigh)",
    "Gemini 4 Neon (Medium)",
    "Gemini 4 Neon (Low)",
    "Gemini 4 Carbon (Medium)",
    "Gemini 4 Carbon (High)",
    "Gemini 4 Carbon (Low)",
    "Gemini 4 Hydrogen (High)",
    "Gemini 4 Hydrogen (XHigh)",
    "Gemini 4 Hydrogen (Medium)",
    "Gemini 4 Hydrogen (Low)",
    "Orchestrator (Neon)",
    "Orchestrator (Carbon)",
    "Claude Opus 5.5 (Low)",
    "Claude Opus 5.5 (Medium)",
    "Claude Opus 5.5 (High)",
    "Claude Sonnet 5.5 (Low)",
    "Claude Sonnet 5.5 (Medium)",
    "Claude Sonnet 5.5 (High)",
]


def _parse_agy_models_output(stdout_text):
    """Parse stdout of `agy models` (often tab-separated `slug\\tDisplay Name`) into [{slug, label}]."""
    import re

    entries = []
    for raw in (stdout_text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith(("available models", "models:", "error:", "warning:", "usage:", "i1", "e1", "w1", "slug\t", "id\t", "model\t")):
            continue
        if line.startswith(("-", "*", "•")):
            line = line.lstrip("-*• ").strip()
        if not line or line.startswith("|") or len(line) > 160:
            continue
        if "\t" in line:
            parts = [p.strip() for p in line.split("\t") if p.strip()]
            slug = parts[0]
            label = parts[1] if len(parts) > 1 else parts[0]
        else:
            parts = [p.strip() for p in re.split(r"\s{2,}", line) if p.strip()]
            slug = parts[0]
            label = parts[1] if len(parts) > 1 else parts[0]
        for suffix in (" (default)", " [default]", " *"):
            if label.endswith(suffix):
                label = label[: -len(suffix)].strip()
            if slug.endswith(suffix):
                slug = slug[: -len(suffix)].strip()
        if slug:
            entries.append({"slug": slug, "label": label})
    return entries


def _group_agy_models(raw_entries):
    """Group agy model entries into base models with per-effort exact slugs."""
    import re

    effort_re = re.compile(r"^(.*?)\s*\((none|low|medium|high|xhigh|max)\)$", re.IGNORECASE)
    slug_effort_re = re.compile(r"[-_](none|low|medium|high|xhigh|max)$", re.IGNORECASE)
    grouped = {}
    order = []
    for item in raw_entries:
        if isinstance(item, dict):
            slug = str(item.get("slug") or item.get("label") or "").strip()
            label = str(item.get("label") or slug).strip()
        else:
            slug = str(item).strip()
            label = slug
        if not slug:
            continue
        m = effort_re.match(label)
        if m:
            base = m.group(1).strip()
            eff = m.group(2).lower()
        else:
            base = label
            sm = slug_effort_re.search(slug)
            eff = sm.group(1).lower() if sm else ""
        if base not in grouped:
            grouped[base] = {
                "id": base,
                "name": base,
                "efforts": [],
                "effort_slugs": {},
                "default_slug": slug,
                "variants": [],
            }
            order.append(base)
        if eff:
            if eff not in grouped[base]["efforts"]:
                grouped[base]["efforts"].append(eff)
            grouped[base]["effort_slugs"][eff] = slug
        else:
            grouped[base]["default_slug"] = slug
        if slug not in grouped[base]["variants"]:
            grouped[base]["variants"].append(slug)
    return [grouped[k] for k in order]


def _load_agy_custom_models(settings_path=None):
    """Extract custom model IDs from ~/.gemini/antigravity-cli/settings.json without exposing keys."""
    p = Path(settings_path).expanduser() if settings_path else Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    found = []
    if isinstance(data, dict):
        for key in ("customModels", "custom_models", "models"):
            val = data.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and item.strip():
                        found.append(item.strip())
                    elif isinstance(item, dict):
                        mid = item.get("name") or item.get("id") or item.get("model")
                        if isinstance(mid, str) and mid.strip():
                            found.append(mid.strip())
            elif isinstance(val, dict):
                for k in val.keys():
                    if isinstance(k, str) and k.strip():
                        found.append(k.strip())
    return found


def load_agy_models(settings_path=None):
    """Discover available Antigravity CLI models (live `agy models` + custom settings + built-in fallback)."""
    discovered = []
    source = "builtin"
    agy_bin = shutil.which("agy")
    if agy_bin:
        try:
            res = subprocess.run(
                [agy_bin, "models"],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            if res.returncode == 0:
                parsed = _parse_agy_models_output(res.stdout)
                if parsed:
                    discovered = parsed
                    source = "agy models"
        except Exception:
            pass

    custom = _load_agy_custom_models(settings_path)
    combined = list(discovered or [{"slug": m, "label": m} for m in DEFAULT_AGY_MODELS])
    existing_slugs = {e["slug"] for e in combined}
    for c in custom:
        if c not in existing_slugs:
            combined.append({"slug": c, "label": c})
            existing_slugs.add(c)
    if custom and source == "builtin":
        source = "builtin + settings.json"
    elif custom:
        source = f"{source} + settings.json"

    return {
        "installed": agy_bin is not None,
        "source": source,
        "efforts": list(VALID_AGY_EFFORTS),
        "models": _group_agy_models(combined),
        "raw_models": [e["slug"] for e in combined],
    }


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
        if candidate.is_file():
            chosen = candidate
            break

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
    found = {}
    for name in ("agy", "codex", "pi", "claude"):
        found[name] = shutil.which(name) is not None
    found["custom"] = True
    found["demo"] = True
    return found


def build_worker_prompt(world, mode, max_passes=None, prompt_style=catalog.DEFAULT_PROMPT_STYLE):
    wid = world["id"]
    target_file = f"{wid}/index.html" if mode == "scratch" else f"src/{wid}.js"
    pass_note = f" Limit yourself to at most {max_passes} visual review passes." if max_passes else ""
    creative_note = (
        " This run uses Creative prompt mode: embrace full artistic freedom over composition, mood, time of day, and original world-building details."
        if prompt_style == "creative"
        else ""
    )
    extra = (
        f"Build a completely self-contained single-file HTML voxel scene at `{target_file}`."
        if mode == "scratch"
        else f"Read `docs/SCENE_GUIDE.md` and author `{target_file}` for the shared engine. Build and preview via `python3 tools/preview.py {wid}`."
    )
    return (
        f"You are one parallel scene-author agent in the Voxel Art Benchmark, assigned strictly to world `{wid}` ({world['title']}). "
        f"Read `{wid}/prompt.md` and `AGENTS.md`. {extra}{creative_note} "
        f"Do NOT edit any other world's files, shared engine files, `index.html`, `worlds.json`, or any `prompt.md`.{pass_note} "
        f"Verify with `python3 tools/verify.py {wid}` until zero browser errors, and save `.captures/agents/{wid}/timing.json`."
    )


def build_command(
    backend,
    prompt,
    world,
    run_dir,
    model="",
    custom_cmd="",
    provider="",
    thinking="",
    effort="",
    sampling=None,
):
    wid = world["id"]
    if backend == "agy":
        cmd = ["agy", "-p", prompt, "--output-format", "stream-json"]
        clean_model = (model or "").strip()
        if "\t" in clean_model:
            clean_model = clean_model.split("\t", 1)[0].strip()
        if clean_model:
            cmd.extend(["--model", clean_model])
        eff = (effort or thinking or "").strip().lower()
        if eff:
            if eff not in VALID_AGY_EFFORTS:
                raise ValueError(f"Unsupported agy effort level: {eff!r}")
            low_m = clean_model.lower()
            # Avoid --effort when the selected model slug/name already encodes the effort level
            already_encoded = (
                low_m.endswith(f"({eff})")
                or low_m.endswith(f"-{eff}")
                or low_m.endswith(f"_{eff}")
            )
            if not already_encoded:
                cmd.extend(["--effort", eff])
        return cmd
    if backend == "codex":
        cmd = ["codex", "exec", "--json"]
        if model:
            cmd.extend(["-m", model])
        cmd.append(prompt)
        return cmd
    if backend == "pi":
        cmd = ["pi", "--mode", "json"]
        if provider:
            cmd.extend(["--provider", provider])
        if model:
            cmd.extend(["--model", model])
        if thinking:
            if thinking not in VALID_THINKING:
                raise ValueError(f"Unsupported thinking level: {thinking!r}")
            cmd.extend(["--thinking", thinking])
        cmd.append(prompt)
        return cmd
    if backend == "claude":
        cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose"]
        if model:
            cmd.extend(["--model", model])
        return cmd
    if backend == "custom":
        if not custom_cmd or not custom_cmd.strip():
            raise ValueError("Custom backend requires a command template (e.g. 'my-agent --prompt {prompt}')")
        samp = sampling if isinstance(sampling, dict) else {}
        tokens = shlex.split(custom_cmd)
        return [
            tok.replace("{prompt}", prompt)
            .replace("{world}", wid)
            .replace("{dir}", str(run_dir))
            .replace("{model}", model or "")
            .replace("{provider}", provider or "")
            .replace("{thinking}", thinking or "")
            .replace("{effort}", effort or "")
            .replace("{temperature}", "" if samp.get("temperature") is None else str(samp["temperature"]))
            .replace("{top_p}", "" if samp.get("top_p") is None else str(samp["top_p"]))
            .replace("{top_k}", "" if samp.get("top_k") is None else str(samp["top_k"]))
            for tok in tokens
        ]
    raise ValueError(f"Unsupported backend: {backend!r}")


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
    cache = (
        _safe_int(u.get("cache_read_tokens"))
        or _safe_int(u.get("cache_read_input_tokens"))
        or _safe_int(u.get("cached_input_tokens"))
        or _safe_int(u.get("cacheRead"))
    )
    if out or inp or cache:
        return {"output": out, "input": inp, "cache": cache}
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
    if ev_type == "message_start":
        msg = obj.get("message") or {}
        if msg.get("role") == "assistant":
            return {"kind": "turn_start", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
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
                    return {"kind": "log", "text": f"[tool] {name}", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type == "message_end":
        msg = obj.get("message") or {}
        role = msg.get("role")
        if role == "assistant":
            u = _usage_from_dict(msg.get("usage"))
            mid = str(msg.get("id") or msg.get("timestamp") or "") or None
            return {"kind": "usage", "text": "", "delta_chars": 0, "usage": u, "scope": "turn", "msg_id": mid}
        if role == "toolResult":
            tool_name = msg.get("toolName") or "tool"
            status = "error" if msg.get("isError") else "ok"
            return {"kind": "log", "text": f"[tool:{status}] {tool_name}", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}
        return {"kind": "ignore", "text": "", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type == "tool_execution_start":
        tool_name = obj.get("toolName") or obj.get("tool") or "tool"
        args = obj.get("args") if isinstance(obj.get("args"), dict) else {}
        hint = args.get("path") or args.get("file_path") or args.get("command") or ""
        hint_s = f" {str(hint)[:90]}" if hint else ""
        return {"kind": "log", "text": f"[tool] {tool_name}{hint_s}", "delta_chars": 0, "usage": None, "scope": "turn", "msg_id": None}

    if ev_type in ("turn_end", "agent_end", "turn_start", "agent_start", "tool_execution_update", "tool_execution_end"):
        # Avoid double-counting usage already committed by message_end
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
        u = _usage_from_dict(obj.get("usage"))
        return {"kind": "usage" if u else "ignore", "text": "", "delta_chars": 0, "usage": u, "scope": "cumulative", "msg_id": None}

    # ---------------- Codex / OpenAI / Agy generic JSONL events ----------------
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
        self.index = world["index"]
        self.title = world["title"]
        self.tag = world.get("tag", "Voxel")
        self.status = "queued"  # queued | coding | done | error | stopped
        self.started_at = None
        self.finished_at = None
        self.started_mono = None
        self.finished_mono = None
        self.output_tokens = 0
        self.committed_output_tokens = 0
        self.turn_est_tokens = 0
        self.turn_chars = 0
        self.chars_per_token = 4.0
        self.turn_started_mono = None
        self.turn_first_delta_mono = None
        self.model_call_seconds = 0.0
        self.decode_seconds = 0.0
        self.call_durations = []
        self.seen_msg_ids = set()
        self.line_buf = ""
        self.input_tokens = 0
        self.cache_read_tokens = 0
        self.calls = 0
        self.passes = 0
        self.exit_code = None
        self.error = ""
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

    def apply_stream_event(self, ev, now_mono):
        """Update token counters and rolling throughput accurately from a parsed stream event.

        Returns list of complete display lines ready to stream to the UI.
        """
        out_lines = []
        kind = ev["kind"]
        with self.lock:
            if self.status == "stopped":
                return out_lines
            if kind == "turn_start":
                self.turn_started_mono = now_mono
                self.turn_first_delta_mono = None
                self.turn_est_tokens = 0
                self.turn_chars = 0
            elif kind == "delta":
                if self.turn_started_mono is None:
                    self.turn_started_mono = now_mono
                if self.turn_first_delta_mono is None:
                    self.turn_first_delta_mono = now_mono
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
                if self.line_buf.strip():
                    out_lines.append(self.line_buf)
                    self.line_buf = ""
                if ev["text"]:
                    out_lines.extend(ln for ln in ev["text"].splitlines() if ln.strip())

            # Reconcile authoritative provider usage (per-turn or cumulative)
            u = ev.get("usage")
            if u:
                if self.line_buf.strip():
                    out_lines.append(self.line_buf)
                    self.line_buf = ""
                if ev.get("text") and kind == "usage":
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
                        self.committed_output_tokens += turn_out
                        self.turn_est_tokens = 0
                        self.turn_chars = 0
                        self.output_tokens = self.committed_output_tokens
                        self._reconcile_window(turn_start, turn_chars, turn_out, now_mono)
                        self.input_tokens += u["input"]
                        self.cache_read_tokens += u["cache"]
                    self.turn_started_mono = None
                    self.turn_first_delta_mono = None

            for ln in out_lines:
                if "preview.py" in ln or "verify.py" in ln:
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
            total = sum(tok for _, tok in self.window)
            span = max(1.0, min(ROLLING_WINDOW_S, now_mono - (self.started_mono or now_mono)))
            return round(total / span, 1)

    def elapsed_s(self, now_mono=None):
        if self.started_mono is None:
            return 0.0
        end = self.finished_mono if self.finished_mono is not None else (now_mono or time.monotonic())
        return round(max(0.0, end - self.started_mono), 1)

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
            d = {
                "id": self.id,
                "index": self.index,
                "title": self.title,
                "tag": self.tag,
                "status": self.status,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "elapsed_s": self.elapsed_s(now_mono),
                "model_call_s": round(model_s, 2),
                "decode_s": round(decode_s, 2),
                "model_tok_s": round(self.output_tokens / model_s, 1) if model_s > 0.2 else 0.0,
                "output_tokens": self.output_tokens,
                "input_tokens": self.input_tokens,
                "cache_read_tokens": self.cache_read_tokens,
                "cache_hit_ratio": cache_hit,
                "calls": self.calls,
                "passes": self.passes,
                "tok_s": 0.0,
                "exit_code": self.exit_code,
                "error": self.error,
            }
            if include_logs:
                d["logs"] = list(self.logs)
        d["tok_s"] = self.live_tok_s(now_mono)
        return d


class ArenaManager:
    def __init__(self, root=ROOT, pi_models_path=None):
        self.root = Path(root)
        self.pi_models_path = pi_models_path
        self.lock = threading.Lock()
        self.run_id = ""
        self.run_dir = None
        self.model = ""
        self.provider = ""
        self.thinking = ""
        self.effort = ""
        self.hardware = ""
        self.backend = "demo"
        self.mode = "fixed-engine"
        self.prompt_style = catalog.DEFAULT_PROMPT_STYLE
        self.sampling = {}
        self.max_passes = None
        self.custom_cmd = ""
        self.auto_finalize = True
        self.running = False
        self.stop_event = threading.Event()
        self.started_at = None
        self.started_mono = None
        self.finished_mono = None
        self.peak_tok_s = 0.0
        self.agg_samples = collections.deque(maxlen=5)
        self.slots = []
        self.slots_by_id = {}
        self.history = collections.deque(maxlen=180)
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

    def catalog_worlds(self):
        # Arena supports up to MAX_AGENTS (24) worlds
        return catalog.load_catalog(self.root).get("worlds", [])[:MAX_AGENTS]

    def aggregate_snapshot(self, include_logs=False):
        now_mono = time.monotonic()
        with self.lock:
            slots = list(self.slots)
            run_id = self.run_id
            model = self.model
            hardware = self.hardware
            backend = self.backend
            mode = self.mode
            prompt_style = self.prompt_style
            sampling = dict(self.sampling)
            running = self.running
            started_at = self.started_at
            started_mono = self.started_mono
            finished_mono = self.finished_mono
            history = list(self.history)

        agent_dicts = [s.to_dict(include_logs=include_logs, now_mono=now_mono) for s in slots]
        agg_tok_s = round(sum(a["tok_s"] for a in agent_dicts), 1)
        end_mono = finished_mono if finished_mono is not None else now_mono
        elapsed = round(max(0.0, end_mono - started_mono), 1) if started_mono is not None else 0.0
        with self.lock:
            if running and agg_tok_s > 0.0:
                self.agg_samples.append(agg_tok_s)
                if backend == "demo":
                    peak_candidate = agg_tok_s
                elif elapsed >= PEAK_WARMUP_S and len(self.agg_samples) >= 3:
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
        active = sum(1 for a in agent_dicts if a["status"] == "coding")
        done = sum(1 for a in agent_dicts if a["status"] == "done")
        errors = sum(1 for a in agent_dicts if a["status"] == "error")
        mean_tok_s = round(total_out / elapsed, 1) if elapsed > 0.5 else 0.0

        return {
            "run_id": run_id,
            "run_dir": str(self.run_dir) if self.run_dir else "",
            "model": model,
            "provider": self.provider,
            "thinking": self.thinking,
            "effort": self.effort,
            "hardware": hardware,
            "backend": backend,
            "mode": mode,
            "prompt_style": prompt_style,
            "sampling": sampling,
            "running": running,
            "started_at": started_at,
            "elapsed_s": elapsed,
            "world_count": len(agent_dicts),
            "active_agents": active,
            "done_agents": done,
            "error_agents": errors,
            "agg_tok_s": agg_tok_s,
            "peak_tok_s": round(peak, 1),
            "mean_tok_s": mean_tok_s,
            "total_output_tokens": total_out,
            "total_input_tokens": total_in,
            "total_cache_tokens": total_cache,
            "cache_hit_ratio": cache_hit,
            "auto_finalize": self.auto_finalize,
            "postproc": dict(self.postproc),
            "history": history,
            "agents": agent_dicts,
        }

    def start_run(self, params):
        count = int(params.get("count", DEFAULT_AGENTS))
        if count < 1 or count > MAX_AGENTS:
            raise ValueError(f"Agent count must be between 1 and {MAX_AGENTS}")
        backend = str(params.get("backend", "demo")).strip().lower()
        if backend not in ("agy", "codex", "pi", "claude", "custom", "demo"):
            raise ValueError(f"Unsupported backend: {backend}")
        mode = str(params.get("mode", "fixed-engine")).strip().lower()
        if mode not in catalog.VALID_MODES:
            raise ValueError(f"Unsupported mode: {mode}")
        prompt_style = str(params.get("prompt_style") or catalog.DEFAULT_PROMPT_STYLE).strip().lower()
        if prompt_style not in catalog.VALID_PROMPT_STYLES:
            raise ValueError(f"Unsupported prompt_style: {prompt_style}")

        model = str(params.get("model") or ("Demo 16x Voxel Cluster" if backend == "demo" else ("Gemini 4 Neon" if backend == "agy" else "Local Model"))).strip()
        provider = str(params.get("provider") or "").strip()
        model_defaults = catalog.resolve_model_defaults(model)
        thinking = str(params.get("thinking") or "").strip().lower()
        if backend == "pi" and not thinking and model_defaults.get("thinking"):
            thinking = str(model_defaults["thinking"]).strip().lower()
        effort = str(params.get("effort") or "").strip().lower()
        if backend == "pi" and thinking and thinking not in VALID_THINKING:
            raise ValueError(f"Thinking level must be one of {VALID_THINKING}")
        if backend == "agy" and effort and effort not in VALID_AGY_EFFORTS:
            raise ValueError(f"Agy effort must be one of {VALID_AGY_EFFORTS}")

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
        sampling_cfg = {
            "preset": model_defaults["id"],
            "label": model_defaults["label"],
            "temperature": raw_temp if raw_temp is not None else model_defaults["temperature"],
            "top_p": raw_top_p if raw_top_p is not None else model_defaults["top_p"],
            "top_k": raw_top_k if raw_top_k is not None else model_defaults["top_k"],
            "thinking": thinking or model_defaults.get("thinking") or "",
            "effort": effort or model_defaults.get("effort") or "",
            "provider": provider,
            "source": "explicit" if explicit_sampling else "auto-default",
            "note": model_defaults["note"],
        }
        sampling_cfg = {k: v for k, v in sampling_cfg.items() if v not in (None, "")}
        hardware = str(params.get("hardware") or "").strip()
        custom_cmd = str(params.get("custom_cmd") or "").strip()
        max_passes = params.get("max_passes")
        max_passes = int(max_passes) if max_passes not in (None, "", 0) else None
        auto_finalize = params.get("auto_finalize", True)
        if isinstance(auto_finalize, str):
            auto_finalize = auto_finalize.lower() not in ("0", "false", "no", "off")
        else:
            auto_finalize = bool(auto_finalize)
        select = params.get("worlds") or None
        if isinstance(select, str):
            select = [p.strip() for p in select.split(",") if p.strip()] or None

        self.stop_all()

        all_w = self.catalog_worlds()
        selected = catalog.select_worlds(all_w, count=count, select=select)
        if len(selected) > MAX_AGENTS:
            selected = selected[:MAX_AGENTS]

        ts_slug = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        raw_name = str(params.get("run_name") or f"arena-{len(selected)}w-{ts_slug}").strip()
        run_name = "".join(ch if (ch.isalnum() or ch in "-_") else "-" for ch in raw_name)[:79] or f"arena-{ts_slug}"

        run_dir = None
        if backend != "demo":
            dest_root = self.root / "runs"
            candidate = run_name
            if (dest_root / candidate).exists():
                candidate = f"{run_name[:60]}-{ts_slug[-6:]}"
            run_dir = prepare_run.prepare(
                candidate,
                model,
                hardware=hardware,
                worlds_count=len(selected),
                select=[w["id"] for w in selected],
                parallel=len(selected),
                mode=mode,
                prompt_style=prompt_style,
                sampling=sampling_cfg,
                max_passes=max_passes,
                dest_root=dest_root,
            )
            run_name = candidate
            tl_dir = run_dir / ".captures" / "run"
            tl_dir.mkdir(parents=True, exist_ok=True)
            now_iso = utc_now()
            (tl_dir / "timeline.json").write_text(
                json.dumps(
                    {
                        "benchmark_started_at": now_iso,
                        "shared_engine_started_at": now_iso,
                        "shared_engine_ready_at": now_iso,
                        "scene_agents_spawned_at": now_iso,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        else:
            run_dir = self.root

        slots = [AgentSlot(w) for w in selected]
        with self.lock:
            self.run_id = run_name
            self.run_dir = run_dir
            self.model = model
            self.provider = provider
            self.thinking = thinking
            self.effort = effort
            self.hardware = hardware
            self.backend = backend
            self.mode = mode
            self.prompt_style = prompt_style
            self.sampling = sampling_cfg
            self.max_passes = max_passes
            self.custom_cmd = custom_cmd
            self.auto_finalize = auto_finalize
            self.postproc = self._empty_postproc()
            self.stop_event = threading.Event()
            self.running = True
            self.started_at = utc_now()
            self.started_mono = time.monotonic()
            self.finished_mono = None
            self.peak_tok_s = 0.0
            self.agg_samples.clear()
            self.slots = slots
            self.slots_by_id = {s.id: s for s in slots}
            self.history.clear()

        self.broadcast("state", self.aggregate_snapshot(include_logs=True))

        for idx, slot in enumerate(slots):
            t = threading.Thread(target=self._run_slot, args=(slot, idx), daemon=True)
            t.start()

        return self.aggregate_snapshot(include_logs=False)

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
        with self.lock:
            targets = [self.slots_by_id[world_id]] if (world_id and world_id in self.slots_by_id) else list(self.slots)
            if not world_id:
                self.stop_event.set()
                self.running = False
                if self.started_mono is not None and self.finished_mono is None:
                    self.finished_mono = now_mono
                pp_proc = self.postproc_proc
            else:
                pp_proc = None
        procs = []
        if pp_proc and pp_proc.poll() is None:
            procs.append(pp_proc)
        for slot in targets:
            with slot.lock:
                proc = slot.proc
                if slot.status in ("queued", "coding"):
                    slot.status = "stopped"
                    slot.finished_at = utc_now()
                    slot.finished_mono = now_mono
            if proc and proc.poll() is None:
                procs.append(proc)

        if world_id:
            with self.lock:
                still_running = any(s.status in ("queued", "coding") for s in self.slots)
                if self.slots and not still_running:
                    self.running = False
                    if self.started_mono is not None and self.finished_mono is None:
                        self.finished_mono = now_mono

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

    def _run_slot(self, slot, slot_idx):
        with slot.lock:
            if self.stop_event.is_set() or slot.status == "stopped":
                if slot.status != "stopped":
                    slot.status = "stopped"
                if slot.finished_at is None:
                    slot.finished_at = utc_now()
                if slot.finished_mono is None:
                    slot.finished_mono = time.monotonic()
                return
            slot.status = "coding"
            slot.started_at = utc_now()
            slot.started_mono = time.monotonic()
        self.broadcast("agent", slot.to_dict(include_logs=False))

        try:
            if self.backend == "demo":
                self._run_demo_slot(slot, slot_idx)
            else:
                self._run_subprocess_slot(slot)
        except Exception as exc:
            with slot.lock:
                if slot.status != "stopped":
                    slot.status = "error"
                    slot.error = f"{type(exc).__name__}: {exc}"
                if slot.finished_at is None:
                    slot.finished_at = utc_now()
                if slot.finished_mono is None:
                    slot.finished_mono = time.monotonic()
            if slot.error:
                self._append_log(slot, f"[error] {slot.error}")

        self._persist_slot_timing(slot)
        self.broadcast("agent", slot.to_dict(include_logs=False))
        self._check_run_finished()

    def _run_demo_slot(self, slot, slot_idx):
        rng = random.Random(1000 + slot_idx * 97)
        base_rate = rng.uniform(24.0, 38.0)  # realistic per-agent tok/s on 16-way cluster
        total_steps = rng.randint(24, 34)
        self._append_log(slot, f"$ {self.backend} --world {slot.id} --mode {self.mode} --prompt-style {self.prompt_style}")
        offset = slot_idx % len(DEMO_SNIPPETS)
        for step in range(total_steps):
            if self.stop_event.is_set() or slot.status == "stopped":
                return
            snippet = DEMO_SNIPPETS[(step + offset) % len(DEMO_SNIPPETS)].replace("{world}", slot.id)
            if "[preview]" in snippet:
                with slot.lock:
                    slot.passes += 1
            # Stream sub-chunks to make rolling tok/s smooth
            sub_ticks = 4
            for st in range(sub_ticks):
                if self.stop_event.is_set() or slot.status == "stopped":
                    return
                dt = rng.uniform(0.16, 0.28)
                time.sleep(dt)
                toks = max(3, int(round(base_rate * dt * rng.uniform(0.75, 1.25))))
                now_m = time.monotonic()
                with slot.lock:
                    if self.stop_event.is_set() or slot.status == "stopped":
                        return
                    slot.committed_output_tokens += toks
                    slot.output_tokens = slot.committed_output_tokens
                    slot.model_call_seconds += dt
                    slot.decode_seconds += dt * 0.96
                    slot.input_tokens += rng.randint(15, 45)
                    slot.cache_read_tokens += rng.randint(1800, 4200)
                    if st == 0:
                        slot.calls += 1
                    slot.record_tokens(toks, now_m)
                if st == 0:
                    self._append_log(slot, snippet)
        with slot.lock:
            if self.stop_event.is_set() or slot.status == "stopped":
                return
            slot.status = "done"
            slot.exit_code = 0
            slot.finished_at = utc_now()
            slot.finished_mono = time.monotonic()
        self._append_log(slot, f"[done] {slot.id} verified · {slot.output_tokens:,} output tokens")

    def _run_subprocess_slot(self, slot):
        with slot.lock:
            if self.stop_event.is_set() or slot.status == "stopped":
                return
        prompt = build_worker_prompt(slot.world, self.mode, self.max_passes, prompt_style=self.prompt_style)
        cmd = build_command(
            self.backend,
            prompt,
            slot.world,
            self.run_dir,
            self.model,
            self.custom_cmd,
            provider=self.provider,
            thinking=self.thinking,
            effort=self.effort,
            sampling=self.sampling,
        )
        self._append_log(slot, f"$ {' '.join(shlex.quote(c) for c in cmd[:4])} ...")

        env = dict(os.environ)
        env["VOXEL_MODEL"] = self.model
        env["VOXEL_TRACE"] = self.run_id
        env["VOXEL_SOURCE"] = "1"
        env["VOXEL_DIFF"] = "1"
        if self.sampling.get("temperature") is not None:
            env["VOXEL_TEMPERATURE"] = str(self.sampling["temperature"])
        if self.sampling.get("top_p") is not None:
            env["VOXEL_TOP_P"] = str(self.sampling["top_p"])
        if self.sampling.get("top_k") is not None:
            env["VOXEL_TOP_K"] = str(self.sampling["top_k"])
        if self.thinking:
            env["VOXEL_THINKING"] = self.thinking

        proc = subprocess.Popen(
            cmd,
            cwd=str(self.run_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        aborted_early = False
        with slot.lock:
            slot.proc = proc
            if self.stop_event.is_set() or slot.status == "stopped":
                aborted_early = True
        if aborted_early:
            self._kill_proc_group(proc, grace_s=0.5)
            return

        json_only = self.backend in ("pi", "agy", "codex", "claude")
        assert proc.stdout is not None
        try:
            for raw_line in proc.stdout:
                if self.stop_event.is_set() or slot.status == "stopped":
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

        if self.stop_event.is_set() or slot.status == "stopped":
            self._kill_proc_group(proc, grace_s=0.5)

        with slot.lock:
            tail = slot.line_buf.strip()
            slot.line_buf = ""
        if tail:
            self._append_log(slot, tail)

        code = proc.wait()
        with slot.lock:
            slot.exit_code = code
            if slot.finished_at is None:
                slot.finished_at = utc_now()
            if slot.finished_mono is None:
                slot.finished_mono = time.monotonic()
            if slot.status != "stopped":
                slot.status = "done" if code == 0 else "error"
                if code != 0:
                    slot.error = f"exit code {code}"

    def _persist_slot_timing(self, slot):
        if self.backend == "demo" or not self.run_dir:
            return
        agent_dir = self.run_dir / ".captures" / "agents" / slot.id
        agent_dir.mkdir(parents=True, exist_ok=True)
        timing_path = agent_dir / "timing.json"
        if not timing_path.exists():
            timing_path.write_text(
                json.dumps(
                    {
                        "scene": slot.id,
                        "started_at": slot.started_at,
                        "finished_at": slot.finished_at,
                        "iterations": max(1, slot.passes),
                        "notes": f"Recorded by tools/arena.py ({self.backend})",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        self._persist_run_telemetry()

    def _persist_run_telemetry(self):
        if self.backend == "demo" or not self.run_dir:
            return
        tel_path = self.run_dir / ".captures" / "run" / "agent-telemetry.json"
        tel_path.parent.mkdir(parents=True, exist_ok=True)
        agents = []
        for s in self.slots:
            d = s.to_dict(include_logs=False)
            wall = max(0.1, d["elapsed_s"])
            with s.lock:
                steps = list(s.call_durations)
            # Pure model generation time (message_start -> message_end), excluding tool execution time
            step_sum = d["model_call_s"] if d["model_call_s"] > 0 else wall
            decode_sum = d["decode_s"] if d["decode_s"] > 0 else step_sum
            sorted_steps = sorted(steps)
            med_call = round(sorted_steps[len(sorted_steps) // 2], 2) if sorted_steps else 0.0
            max_call = round(sorted_steps[-1], 2) if sorted_steps else 0.0
            p95_idx = min(len(sorted_steps) - 1, int(round(0.95 * (len(sorted_steps) - 1)))) if sorted_steps else 0
            p95_call = round(sorted_steps[p95_idx], 2) if sorted_steps else 0.0
            agents.append(
                {
                    "scene": s.id,
                    "calls": d["calls"],
                    "output": d["output_tokens"],
                    "input": d["input_tokens"],
                    "cache": d["cache_read_tokens"],
                    "step_sum": round(step_sum, 3),
                    "decode_sum": round(decode_sum, 3),
                    "active_wall": round(wall, 3),
                    "steps": steps,
                    "median_call_s": med_call,
                    "p95_call_s": p95_call,
                    "max_call_s": max_call,
                    "started": d["started_at"],
                    "finished": d["finished_at"],
                    "iterations": max(1, d["passes"]),
                }
            )
        tel_path.write_text(
            json.dumps(
                {
                    "generated_at": utc_now(),
                    "source": f"tools/arena.py live stream telemetry ({self.backend}); step_sum excludes tool execution time",
                    "agents": agents,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    def _scan_artifacts(self, run_dir):
        run_dir = Path(run_dir)
        showcases = sum(1 for p in run_dir.glob("*/showcase.mp4") if p.is_file())
        return {
            "stats": (run_dir / "benchmark-stats.json").is_file(),
            "contact_sheet": (run_dir / "contact-sheet.png").is_file(),
            "highlight_reel": (run_dir / "highlight-reel.mp4").is_file(),
            "showcases": showcases,
        }

    def _build_postproc_plan(self, run_dir, include_film=True, film_jobs=4):
        run_dir = Path(run_dir)
        py = sys.executable
        plan = []
        if (run_dir / "tools" / "build.py").is_file() and (run_dir / "src" / "frame.html").is_file():
            plan.append(("build", [py, "tools/build.py"], run_dir))
        if (run_dir / "tools" / "verify.py").is_file():
            plan.append(("verify", [py, "tools/verify.py", "--no-build"], run_dir))
        if (run_dir / "tools" / "capture.py").is_file() and (run_dir / "src" / "frame.html").is_file():
            plan.append(("capture", [py, "tools/capture.py", "--shots"], run_dir))
        if (run_dir / "tools" / "stats.py").is_file():
            plan.append(("stats", [py, "tools/stats.py"], run_dir))
        if (run_dir / "tools" / "sheet.py").is_file():
            plan.append(("sheet", [py, "tools/sheet.py"], run_dir))
        if include_film and (run_dir / "tools" / "film.py").is_file():
            plan.append(("film", [py, "tools/film.py", "--reel", "--jobs", str(film_jobs)], run_dir))
        if (run_dir / "tools" / "verify.py").is_file():
            plan.append(("gallery", [py, "tools/verify.py", "--gallery"], run_dir))
        if (self.root / "tools" / "judge.py").is_file():
            plan.append(("index", [py, "tools/judge.py", "index"], self.root))
        return plan

    def start_finalize(self, run_dir=None, include_film=True, film_jobs=4, blocking=False):
        target_dir = Path(run_dir).resolve() if run_dir else (Path(self.run_dir).resolve() if self.run_dir else None)
        if not target_dir or not target_dir.is_dir():
            raise ValueError("No active run directory to finalize")
        if self.backend == "demo" and run_dir is None:
            raise ValueError("Demo mode does not generate real scenes to finalize")
        with self.lock:
            if self.postproc.get("status") == "running":
                return dict(self.postproc)
            self.run_dir = target_dir
            plan = self._build_postproc_plan(target_dir, include_film=include_film, film_jobs=film_jobs)
            self.postproc = {
                "status": "running",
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
                            self.broadcast("tick", self.aggregate_snapshot(include_logs=False))
                            return
                    else:
                        self.postproc["steps"][idx]["status"] = "done"
                self.broadcast("tick", self.aggregate_snapshot(include_logs=False))

            with self.lock:
                self.postproc["status"] = "done"
                self.postproc["artifacts"] = self._scan_artifacts(run_dir)
                art = self.postproc["artifacts"]
                self.postproc["log"] = (
                    f"Post-production complete · contact-sheet.png={'OK' if art['contact_sheet'] else 'missing'} · "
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
            if not self.slots:
                return
            still_running = any(s.status in ("queued", "coding") for s in self.slots)
            if not still_running:
                was_running = self.running
                if self.running:
                    self.running = False
                if self.started_mono is not None and self.finished_mono is None:
                    self.finished_mono = time.monotonic()
                done_count = sum(1 for s in self.slots if s.status == "done")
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
        while True:
            time.sleep(0.25)
            snap = self.aggregate_snapshot(include_logs=False)
            now = time.monotonic()
            if snap["running"] and now - last_hist >= 1.0:
                last_hist = now
                with self.lock:
                    self.history.append(
                        {
                            "t": round(snap["elapsed_s"], 1),
                            "tok_s": snap["agg_tok_s"],
                            "active": snap["active_agents"],
                        }
                    )
            if snap["running"] and now - last_persist >= 10.0:
                last_persist = now
                try:
                    self._persist_run_telemetry()
                except Exception:
                    pass
            if self.subscribers and snap["running"]:
                self.broadcast("tick", snap)


def make_handler(manager):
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

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path

            if path in ("/", "/index.html"):
                body = ARENA_HTML.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/api/config":
                self._send_json(
                    {
                        "max_agents": MAX_AGENTS,
                        "default_agents": DEFAULT_AGENTS,
                        "backends": detect_backends(),
                        "modes": list(catalog.VALID_MODES),
                        "prompt_styles": list(catalog.VALID_PROMPT_STYLES),
                        "model_defaults": catalog.MODEL_SAMPLING_DEFAULTS,
                        "fallback_default": catalog.FALLBACK_SAMPLING_DEFAULT,
                        "thinking_levels": list(VALID_THINKING),
                        "agy_efforts": list(VALID_AGY_EFFORTS),
                        "pi_models": load_pi_models(manager.root, manager.pi_models_path),
                        "agy_models": load_agy_models(),
                        "worlds": manager.catalog_worlds(),
                        "state": manager.aggregate_snapshot(include_logs=True),
                    }
                )
                return

            if path == "/api/pi-models":
                self._send_json(load_pi_models(manager.root, manager.pi_models_path))
                return

            if path == "/api/agy-models":
                self._send_json(load_agy_models())
                return

            if path == "/api/state":
                self._send_json(manager.aggregate_snapshot(include_logs=True))
                return

            if path == "/api/stream":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = manager.subscribe()
                try:
                    init_msg = f"event: state\ndata: {json.dumps(manager.aggregate_snapshot(include_logs=True))}\n\n"
                    self.wfile.write(init_msg.encode("utf-8"))
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=15.0)
                        except queue.Empty:
                            msg = ": keepalive\n\n"
                        self.wfile.write(msg.encode("utf-8"))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    manager.unsubscribe(q)
                return

            if path.startswith("/preview/"):
                rel = path[len("/preview/") :].lstrip("/")
                base = manager.run_dir or manager.root
                target = (base / rel).resolve()
                try:
                    target.relative_to(base.resolve())
                except ValueError:
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                if not target.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                ext = target.suffix.lower()
                ctype = {
                    ".html": "text/html; charset=utf-8",
                    ".json": "application/json; charset=utf-8",
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".mp4": "video/mp4",
                    ".js": "application/javascript; charset=utf-8",
                    ".css": "text/css; charset=utf-8",
                    ".md": "text/plain; charset=utf-8",
                }.get(ext, "application/octet-stream")
                data = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self):
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                self._send_json({"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/start":
                try:
                    state = manager.start_run(body)
                    self._send_json(state)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/stop":
                manager.stop_all(world_id=body.get("world_id"))
                self._send_json(manager.aggregate_snapshot(include_logs=False))
                return

            if parsed.path == "/api/clear":
                manager.clear_logs(world_id=body.get("world_id"))
                self._send_json({"ok": True, "id": body.get("world_id")})
                return

            if parsed.path == "/api/finalize":
                try:
                    pp = manager.start_finalize(
                        run_dir=body.get("run_dir"),
                        include_film=bool(body.get("include_film", True)),
                        film_jobs=int(body.get("film_jobs", 4)),
                    )
                    self._send_json(pp)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return ArenaHandler


def start_server(host="127.0.0.1", port=8765, manager=None, pi_models_path=None):
    manager = manager or ArenaManager(ROOT, pi_models_path=pi_models_path)
    server = ThreadingHTTPServer((host, port), make_handler(manager))
    return server, manager


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="Open browser automatically")
    ap.add_argument("--demo", type=int, default=0, help=f"Auto-start a demo stream with N agents (1..{MAX_AGENTS})")
    ap.add_argument("--pi-models", default=None, help="Explicit path to Pi models.json (defaults to ~/.pi/agent/models.json)")
    ap.add_argument("--finalize", default=None, help="Run post-production (build, verify, capture, stats, sheet, MP4s) on an existing run directory and exit")
    ap.add_argument("--film-jobs", type=int, default=4, help="Parallel Chromium/ffmpeg workers for showcase MP4 rendering")
    args = ap.parse_args()

    if args.finalize:
        mgr = ArenaManager(ROOT, pi_models_path=args.pi_models)
        pp = mgr.start_finalize(run_dir=args.finalize, include_film=True, film_jobs=args.film_jobs, blocking=True)
        print(json.dumps(pp, indent=2), flush=True)
        sys.exit(0 if pp.get("status") == "done" else 1)

    server, manager = start_server(args.host, args.port, pi_models_path=args.pi_models)
    url = f"http://{args.host}:{server.server_port}/"
    print(f"Voxel Arena Mission Control running at {url} (max {MAX_AGENTS} parallel agents)", flush=True)
    if args.demo:
        n = max(1, min(MAX_AGENTS, args.demo))
        manager.start_run({"count": n, "backend": "demo", "mode": "fixed-engine", "model": f"Demo {n}x Parallel Cluster"})
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Arena...", flush=True)
        manager.stop_all()
        server.shutdown()


if __name__ == "__main__":
    main()

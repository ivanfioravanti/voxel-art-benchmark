"""Shared world catalog, run configuration, and layout helpers for N-world benchmark runs."""

import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORLDS = 16
DEFAULT_PARALLEL = 16
VALID_MODES = ("scratch", "studio", "fixed-engine")
VALID_PROMPT_STYLES = ("standard", "creative")
DEFAULT_PROMPT_STYLE = "standard"

# Author-recommended sampling & reasoning defaults for known model families.
# Avoids temp=0 greedy collapse/loops on creative & reasoning voxel workloads.
MODEL_SAMPLING_DEFAULTS = [
    {
        "id": "deepseek-v4",
        "label": "DeepSeek v4 / v4.1",
        "patterns": ["deepseek-v4", "deepseek v4", "deepseek_v4", "v4.1", "v41"],
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": None,
        "thinking": "high",
        "effort": "high",
        "note": "DeepSeek v4/v4.1 official baseline (temp=1.0, top_p=0.95; thinking enabled)",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek (R1 / V3)",
        "patterns": ["deepseek"],
        "temperature": 0.6,
        "top_p": 0.95,
        "top_k": None,
        "thinking": "high",
        "effort": "high",
        "note": "DeepSeek reasoning recommended default (temp=0.6, top_p=0.95)",
    },
    {
        "id": "qwen",
        "label": "Qwen 3 / 4",
        "patterns": ["qwen"],
        "temperature": 0.6,
        "top_p": 0.95,
        "top_k": 20,
        "thinking": "high",
        "effort": "high",
        "note": "Qwen3/4 coding-with-thinking default (temp=0.6, top_p=0.95, top_k=20)",
    },
    {
        "id": "gemini",
        "label": "Gemini 4",
        "patterns": ["gemini", "orchestrator"],
        "temperature": 1.0,
        "top_p": None,
        "top_k": None,
        "thinking": "high",
        "effort": "high",
        "note": "Gemini 4 recommended default (temp=1.0, reasoning effort=high)",
    },
    {
        "id": "claude",
        "label": "Claude",
        "patterns": ["claude", "opus", "sonnet"],
        "temperature": 1.0,
        "top_p": None,
        "top_k": None,
        "thinking": "high",
        "effort": "high",
        "note": "Claude thinking default (temp=1.0 locked when thinking is active)",
    },
    {
        "id": "openai",
        "label": "GPT / Codex",
        "patterns": ["gpt-", "gpt ", "codex", "o3", "o4"],
        "temperature": 1.0,
        "top_p": None,
        "top_k": None,
        "thinking": "high",
        "effort": "high",
        "note": "OpenAI reasoning default (temp=1.0, reasoning effort=high)",
    },
]

FALLBACK_SAMPLING_DEFAULT = {
    "id": "default",
    "label": "Default",
    "temperature": 0.7,
    "top_p": 0.95,
    "top_k": None,
    "thinking": "",
    "effort": "",
    "note": "General voxel-benchmark default (temp=0.7, top_p=0.95; avoids temp=0 collapse)",
}


def resolve_model_defaults(model_name=""):
    """Return author-recommended sampling/reasoning defaults for a model name/slug."""
    low = (model_name or "").strip().lower()
    for preset in MODEL_SAMPLING_DEFAULTS:
        if any(pat in low for pat in preset["patterns"]):
            return {k: v for k, v in preset.items() if k != "patterns"}
    return dict(FALLBACK_SAMPLING_DEFAULT)


def load_catalog(root=ROOT):
    root = Path(root)
    path = root / "worlds.json"
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        worlds = data.get("worlds", [])
        if worlds:
            return data
    # Legacy fallback for older runs without worlds.json
    index_html = root / "index.html"
    worlds = []
    if index_html.is_file():
        matches = re.findall(
            r'index:\s*"(\d+)",\s*id:\s*"([\w-]+)",\s*title:\s*"([^"]+)"',
            index_html.read_text(encoding="utf-8"),
        )
        for idx, wid, title in matches:
            worlds.append(
                {
                    "index": idx,
                    "id": wid,
                    "title": title,
                    "prompt_heading": f"{title} — Voxel Art Benchmark Prompt",
                    "tier": 1,
                    "tag": "Voxel World",
                    "video_tag": "VOXEL STUDY",
                    "desc": "",
                    "prompt": "",
                    "prompt_creative": "",
                }
            )
    return {
        "schema_version": 1,
        "default_worlds": len(worlds) or DEFAULT_WORLDS,
        "default_parallel": len(worlds) or DEFAULT_PARALLEL,
        "worlds": worlds,
    }


def load_run_config(root=ROOT):
    root = Path(root)
    path = root / "tools" / "run.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def select_worlds(catalog_worlds, count=None, select=None):
    """Select an ordered subset of worlds by explicit IDs/numbers or count."""
    by_id = {w["id"]: w for w in catalog_worlds}
    by_num = {int(w["index"]): w for w in catalog_worlds if str(w.get("index", "")).isdigit()}
    if select:
        chosen = []
        seen = set()
        for item in select:
            token = str(item).strip()
            if not token:
                continue
            if token.isdigit() and int(token) in by_num:
                w = by_num[int(token)]
            elif token in by_id:
                w = by_id[token]
            else:
                raise ValueError(f"Unknown world selector: {token!r}")
            if w["id"] not in seen:
                chosen.append(dict(w))
                seen.add(w["id"])
        if not chosen:
            raise ValueError("Selection produced zero worlds")
    else:
        n = DEFAULT_WORLDS if count is None else int(count)
        if n < 1:
            raise ValueError("World count must be at least 1")
        if n > len(catalog_worlds):
            raise ValueError(
                f"Requested {n} worlds, but catalog contains {len(catalog_worlds)}"
            )
        chosen = [dict(w) for w in catalog_worlds[:n]]

    # Re-index sequentially for clean 01..NN numbering in the run
    width = 2 if len(chosen) < 100 else 3
    for i, w in enumerate(chosen, 1):
        w["index"] = f"{i:0{width}d}"
    return chosen


def active_worlds(root=ROOT):
    """Return the active list of world dicts for a benchmark directory."""
    root = Path(root)
    cat = load_catalog(root)
    catalog_worlds = cat.get("worlds", [])
    by_id = {w["id"]: w for w in catalog_worlds}
    run_cfg = load_run_config(root)

    if isinstance(run_cfg.get("worlds"), list) and run_cfg["worlds"]:
        return select_worlds(catalog_worlds, select=run_cfg["worlds"])

    if isinstance(run_cfg.get("world_count"), int) and run_cfg["world_count"] > 0:
        return select_worlds(catalog_worlds, count=run_cfg["world_count"])

    # If this directory has existing benchmark-stats.json (e.g., archived 8-world run), match its scenes
    stats_path = root / "benchmark-stats.json"
    if stats_path.is_file():
        try:
            stats = json.loads(stats_path.read_text(encoding="utf-8"))
            scene_ids = [s["id"] for s in stats.get("scenes", []) if s.get("id") in by_id]
            if scene_ids:
                return select_worlds(catalog_worlds, select=scene_ids)
        except Exception:
            pass

    # Otherwise check how many catalog worlds actually have prompt.md on disk
    on_disk = [w["id"] for w in catalog_worlds if (root / w["id"] / "prompt.md").is_file()]
    if on_disk:
        return select_worlds(catalog_worlds, select=on_disk)

    if not catalog_worlds:
        return []

    default_n = min(cat.get("default_worlds", DEFAULT_WORLDS), len(catalog_worlds))
    return select_worlds(catalog_worlds, count=default_n)


def world_tuples(root=ROOT):
    """Return [(index, id, title), ...] matching legacy WORLDS format."""
    return [(w["index"], w["id"], w["title"]) for w in active_worlds(root)]


def world_prompt(world, prompt_style=DEFAULT_PROMPT_STYLE):
    style = (prompt_style or DEFAULT_PROMPT_STYLE).strip().lower()
    if style not in VALID_PROMPT_STYLES:
        raise ValueError(f"Prompt style must be one of {VALID_PROMPT_STYLES}, got {prompt_style!r}")
    if style == "creative":
        text = (world.get("prompt_creative") or "").strip()
        if text:
            return text
    return (world.get("prompt") or "").strip()


def prompt_markdown(world, prompt_style=DEFAULT_PROMPT_STYLE):
    style = (prompt_style or DEFAULT_PROMPT_STYLE).strip().lower()
    text = world_prompt(world, style)
    heading = world.get("prompt_heading") or f"{world['title']} — Voxel Art Benchmark Prompt"
    if style == "creative":
        heading = f"{heading} (Creative)"
    return f"# {heading}\n\n> {text}\n"


def benchmark_title(world_count):
    return f"{world_count}-World Voxel Art Benchmark"


def grid_layout(n):
    """Return (cols, rows) for a balanced landscape contact sheet of N 16:9 tiles."""
    if n <= 1:
        return (1, 1)
    if n == 2:
        return (2, 1)
    if n == 3:
        return (3, 1)
    if n == 4:
        return (2, 2)
    if n <= 6:
        return (3, 2)
    if n <= 8:
        return (4, 2)
    if n == 9:
        return (3, 3)
    if n <= 12:
        return (4, 3)
    if n <= 16:
        return (4, 4)
    if n <= 20:
        return (5, 4)
    if n <= 24:
        return (6, 4)
    if n <= 32:
        return (8, 4)
    cols = max(1, math.ceil(math.sqrt(n * 1.4)))
    rows = math.ceil(n / cols)
    return (cols, rows)

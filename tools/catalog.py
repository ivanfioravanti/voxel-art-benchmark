"""Shared world catalog, run configuration, and layout helpers for N-world benchmark runs."""

import html as _html
import json
import math
import os
import random
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CUSTOM_PROMPTS_FILENAME = "custom-prompts.json"
DEFAULT_WORLDS = 24
DEFAULT_PARALLEL = 4
DEFAULT_MAX_PASSES = 3
VALID_MODES = ("scratch", "studio", "fixed-engine", "hybrid")
VALID_PROMPT_STYLES = ("creative", "standard")
DEFAULT_PROMPT_STYLE = "creative"
VALID_TRACKS = ("art", "animation", "bitmap", "iso", "poly", "mix", "custom")
DEFAULT_TRACK = "art"
VALID_KINDS = ("art", "animation", "bitmap", "iso", "graphic")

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
    {
        "id": "muse-glimmer",
        "label": "Muse Glimmer",
        "patterns": ["muse-glimmer", "muse glimmer", "glimmer-1.5", "glimmer 1.5"],
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": None,
        "thinking": "xhigh",
        "effort": "xhigh",
        "note": "Muse Glimmer reasoning default (temp=1.0, top_p=0.95, reasoning effort=xhigh)",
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


def slugify_prompt_id(text, fallback="custom-prompt"):
    """Create a filesystem-safe kebab-case folder slug from a custom prompt or title."""
    raw = str(text or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    if len(slug) > 42:
        slug = slug[:42].rstrip("-")
    if not slug or not slug[0].isalnum():
        return fallback
    return slug


def make_custom_world(prompt_text, *, title="", world_id="", kind="art", index="01"):
    """Build a synthetic catalog world/scenario entry for an ad-hoc custom prompt."""
    clean_prompt = str(prompt_text or "").strip()
    if not clean_prompt:
        raise ValueError("Custom prompt cannot be empty")
    norm_kind = str(kind or "art").strip().lower()
    if norm_kind not in VALID_KINDS:
        raise ValueError(f"Kind must be one of {VALID_KINDS}, got {kind!r}")
    clean_title = str(title or "").strip()
    if not clean_title:
        words = re.findall(r"[A-Za-z0-9']+", clean_prompt)
        clean_title = " ".join(words[:5]).strip()
        if clean_title:
            clean_title = clean_title[0].upper() + clean_title[1:]
        else:
            clean_title = (
                "Custom Animation" if norm_kind == "animation"
                else ("Custom Bitmap World" if norm_kind == "bitmap"
                else ("Custom Iso City" if norm_kind == "iso"
                else ("Custom Graphic Scenario" if norm_kind == "graphic" else "Custom Prompt")))
            )
    fallback_slug = (
        "custom-animation" if norm_kind == "animation"
        else ("custom-bitmap" if norm_kind == "bitmap"
        else ("custom-iso" if norm_kind == "iso"
        else ("custom-graphic" if norm_kind == "graphic" else "custom-prompt")))
    )
    clean_id = slugify_prompt_id(world_id or clean_title or clean_prompt, fallback=fallback_slug)
    is_anim = norm_kind == "animation"
    is_bmp = norm_kind == "bitmap"
    is_iso = norm_kind == "iso"
    is_gfx = norm_kind == "graphic"
    kind_label = (
        "Voxel Animation" if is_anim
        else ("HD-2D Bitmap" if is_bmp
        else ("SimCity 2000 Iso" if is_iso
        else ("Poly-Graphic" if is_gfx else "Custom Voxel")))
    )
    return {
        "index": str(index).zfill(2),
        "id": clean_id,
        "base_id": clean_id,
        "title": clean_title,
        "prompt_heading": f"{clean_title} — {kind_label} Prompt",
        "kind": norm_kind,
        "custom": True,
        "tier": 1,
        "tag": (
            "Custom Animation" if is_anim
            else ("Custom Bitmap" if is_bmp
            else ("Custom Iso" if is_iso
            else ("Custom Graphic" if is_gfx else "Custom Prompt")))
        ),
        "video_tag": (
            "CUSTOM ANIMATION" if is_anim
            else ("CUSTOM BITMAP" if is_bmp
            else ("CUSTOM ISO" if is_iso
            else ("CUSTOM GRAPHIC" if is_gfx else "CUSTOM PROMPT")))
        ),
        "desc": clean_prompt[:140],
        "prompt": clean_prompt,
        "prompt_creative": clean_prompt,
    }


def _normalize_catalog_entry(entry, default_kind="art"):
    item = dict(entry)
    kind = str(item.get("kind") or default_kind).strip().lower()
    if kind not in VALID_KINDS:
        kind = default_kind
    item["kind"] = kind
    return item


def custom_prompts_path(root=ROOT):
    """Return path to the local saved custom prompts library JSON file."""
    return Path(root) / CUSTOM_PROMPTS_FILENAME


def _builtin_catalog_ids(root=ROOT):
    root = Path(root)
    ids = set()
    path = root / "worlds.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for key in ("worlds", "animations", "iso_worlds", "graphic_worlds"):
                for item in data.get(key) or []:
                    if isinstance(item, dict) and item.get("id"):
                        ids.add(str(item["id"]).strip())
        except Exception:
            pass
    return ids


def _normalize_saved_prompt_entry(raw, index_num=1):
    if not isinstance(raw, dict):
        return None
    prompt_text = str(raw.get("prompt") or raw.get("prompt_creative") or "").strip()
    if not prompt_text:
        return None
    kind = str(raw.get("kind") or "art").strip().lower()
    if kind not in VALID_KINDS:
        kind = "art"
    entry = make_custom_world(
        prompt_text,
        title=str(raw.get("title") or "").strip(),
        world_id=str(raw.get("id") or "").strip(),
        kind=kind,
        index=f"C{index_num:02d}",
    )
    entry["saved"] = True
    entry["created_at"] = str(raw.get("created_at") or "").strip() or None
    entry["updated_at"] = str(raw.get("updated_at") or entry["created_at"] or "").strip() or None
    return entry


def load_saved_custom_prompts(root=ROOT):
    """Load locally saved custom prompts from custom-prompts.json (never fails if absent)."""
    path = custom_prompts_path(root)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    raw_list = data.get("prompts") if isinstance(data, dict) else data
    if not isinstance(raw_list, list):
        return []
    out = []
    seen = set()
    for raw in raw_list:
        entry = _normalize_saved_prompt_entry(raw, index_num=len(out) + 1)
        if not entry or entry["id"] in seen:
            continue
        seen.add(entry["id"])
        out.append(entry)
    return out


def _write_saved_custom_prompts(entries, root=ROOT):
    path = custom_prompts_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    serial = []
    for item in entries:
        serial.append(
            {
                "id": item["id"],
                "title": item["title"],
                "kind": item["kind"],
                "prompt": item["prompt"],
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
            }
        )
    payload = {
        "schema_version": 1,
        "prompts": serial,
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def save_custom_prompt(prompt_text, *, title="", prompt_id="", kind="art", root=ROOT):
    """Save (or update) a local custom prompt in custom-prompts.json for future reuse."""
    base = make_custom_world(prompt_text, title=title, world_id=prompt_id, kind=kind, index="C01")
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    existing = load_saved_custom_prompts(root)
    builtin_ids = _builtin_catalog_ids(root)
    explicit_id = slugify_prompt_id(prompt_id, fallback="") if str(prompt_id or "").strip() else ""

    match_idx = None
    if explicit_id:
        for idx, item in enumerate(existing):
            if item["id"] == explicit_id:
                match_idx = idx
                break
    if match_idx is None:
        for idx, item in enumerate(existing):
            if item["kind"] == base["kind"] and item["prompt"].strip() == base["prompt"].strip():
                match_idx = idx
                break
    if match_idx is None:
        for idx, item in enumerate(existing):
            if item["id"] == base["id"]:
                match_idx = idx
                break

    if match_idx is not None:
        prev = existing[match_idx]
        target_id = prev["id"]
        created_at = prev.get("created_at") or now_iso
        updated = _normalize_saved_prompt_entry(
            {
                "id": target_id,
                "title": base["title"],
                "kind": base["kind"],
                "prompt": base["prompt"],
                "created_at": created_at,
                "updated_at": now_iso,
            },
            index_num=match_idx + 1,
        )
        existing[match_idx] = updated
    else:
        target_id = base["id"]
        used_ids = {item["id"] for item in existing} | builtin_ids
        if target_id in used_ids:
            cand = f"{target_id}-custom"
            suffix = 2
            while cand in used_ids:
                cand = f"{target_id}-custom-{suffix}"
                suffix += 1
            target_id = cand
        updated = _normalize_saved_prompt_entry(
            {
                "id": target_id,
                "title": base["title"],
                "kind": base["kind"],
                "prompt": base["prompt"],
                "created_at": now_iso,
                "updated_at": now_iso,
            },
            index_num=1,
        )
        existing.insert(0, updated)

    # Re-index cleanly
    reindexed = []
    for idx, item in enumerate(existing, 1):
        norm = _normalize_saved_prompt_entry(item, index_num=idx)
        if norm:
            reindexed.append(norm)
    _write_saved_custom_prompts(reindexed, root=root)
    for item in reindexed:
        if item["id"] == updated["id"]:
            return item
    return updated


def delete_saved_custom_prompt(prompt_id, root=ROOT):
    """Delete a saved local custom prompt by ID. Returns True if removed."""
    pid = str(prompt_id or "").strip()
    if not pid:
        return False
    existing = load_saved_custom_prompts(root)
    kept = [item for item in existing if item["id"] != pid]
    if len(kept) == len(existing):
        return False
    reindexed = []
    for idx, item in enumerate(kept, 1):
        norm = _normalize_saved_prompt_entry(item, index_num=idx)
        if norm:
            reindexed.append(norm)
    _write_saved_custom_prompts(reindexed, root=root)
    return True


def all_catalog_worlds(cat):
    """Return combined catalog list: canonical art worlds, animation scenarios, and saved custom prompts."""
    if not isinstance(cat, dict):
        return []
    out = []
    seen = set()
    for raw in cat.get("worlds") or []:
        item = _normalize_catalog_entry(raw, default_kind="art")
        if item["id"] not in seen:
            seen.add(item["id"])
            out.append(item)
    for raw in cat.get("animations") or []:
        item = _normalize_catalog_entry(raw, default_kind="animation")
        if item["id"] not in seen:
            seen.add(item["id"])
            out.append(item)
    for raw in cat.get("iso_worlds") or []:
        item = _normalize_catalog_entry(raw, default_kind="iso")
        if item["id"] not in seen:
            seen.add(item["id"])
            out.append(item)
    for raw in cat.get("graphic_worlds") or []:
        item = _normalize_catalog_entry(raw, default_kind="graphic")
        if item["id"] not in seen:
            seen.add(item["id"])
            out.append(item)
    for raw in cat.get("custom_prompts") or []:
        item = _normalize_catalog_entry(raw, default_kind=raw.get("kind") or "art")
        item["custom"] = True
        item["saved"] = True
        if item["id"] not in seen:
            seen.add(item["id"])
            out.append(item)
    return out


def resolve_mix_worlds(cat):
    """Resolve the curated all-styles mix playlist into full catalog world dicts."""
    if not isinstance(cat, dict):
        return []
    by_id = {w["id"]: w for w in all_catalog_worlds(cat)}
    raw_mix = cat.get("mix_worlds") or []
    out = []
    for idx, ref in enumerate(raw_mix, 1):
        if isinstance(ref, str):
            wid = ref.strip()
            ref_dict = {}
        elif isinstance(ref, dict):
            wid = str(ref.get("id") or "").strip()
            ref_dict = ref
        else:
            continue
        base = by_id.get(wid)
        if not base:
            continue
        item = dict(base)
        kind_override = str(ref_dict.get("kind") or "").strip().lower()
        if kind_override in VALID_KINDS:
            item["kind"] = kind_override
        if ref_dict.get("style_name"):
            item["style_name"] = str(ref_dict["style_name"]).strip()
        elif not item.get("style_name"):
            k = item.get("kind", "art")
            item["style_name"] = (
                "SimCity 2000 Iso" if k == "iso"
                else ("HD-2D Bitmap" if k == "bitmap"
                else ("Voxel Animation" if k == "animation" else "Voxel Art"))
            )
        if item["kind"] == "bitmap" and "HD-2D" not in str(item.get("title") or ""):
            item["title"] = f"{item['title']} (HD-2D Bitmap)"
            item["tag"] = "HD-2D Bitmap"
            item["video_tag"] = "HD-2D BITMAP"
        elif item["kind"] == "art" and not item.get("render_stack"):
            item["render_stack"] = "Three.js InstancedMesh 3D voxel diorama"
        elif item["kind"] == "animation" and not item.get("render_stack"):
            item["render_stack"] = "Three.js articulated 3D voxel animation"
        elif item["kind"] == "iso" and not item.get("render_stack"):
            item["render_stack"] = "SimCity 2000 2:1 isometric 2D pixel-art canvas"
        elif item["kind"] == "bitmap" and not item.get("render_stack"):
            item["render_stack"] = "Three.js HD-2D nearest-neighbor pixel-art bitmap 3D"
        item["index"] = f"{idx:02d}"
        out.append(item)
    return out


def load_catalog(root=ROOT):
    root = Path(root)
    saved_custom = load_saved_custom_prompts(root)
    path = root / "worlds.json"
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        worlds = [_normalize_catalog_entry(w, default_kind="art") for w in (data.get("worlds") or [])]
        animations = [_normalize_catalog_entry(a, default_kind="animation") for a in (data.get("animations") or [])]
        iso_worlds = [_normalize_catalog_entry(iw, default_kind="iso") for iw in (data.get("iso_worlds") or [])]
        graphic_worlds = [_normalize_catalog_entry(gw, default_kind="graphic") for gw in (data.get("graphic_worlds") or [])]
        if worlds or animations or iso_worlds or graphic_worlds:
            data = dict(data)
            data["worlds"] = worlds
            data["animations"] = animations
            data["iso_worlds"] = iso_worlds
            data["graphic_worlds"] = graphic_worlds
            data["custom_prompts"] = saved_custom
            data["mix_worlds_resolved"] = resolve_mix_worlds(data)
            return data
    # Support runs imported from voxel-animation-benchmark (scenarios.json)
    scen_path = root / "scenarios.json"
    if scen_path.is_file():
        sdata = json.loads(scen_path.read_text(encoding="utf-8"))
        anims = [_normalize_catalog_entry(s, default_kind="animation") for s in (sdata.get("scenarios") or [])]
        if anims:
            return {
                "schema_version": sdata.get("schema_version", 1),
                "default_worlds": sdata.get("default_scenarios", len(anims)),
                "default_parallel": sdata.get("default_parallel", DEFAULT_PARALLEL),
                "worlds": anims,
                "animations": anims,
                "custom_prompts": saved_custom,
            }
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
                    "kind": "art",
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
        "default_parallel": min(len(worlds), DEFAULT_PARALLEL) if worlds else DEFAULT_PARALLEL,
        "worlds": worlds,
        "animations": [],
        "custom_prompts": saved_custom,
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


def _parse_seed(val):
    if val in (None, "", False):
        return None
    if isinstance(val, bool):
        return None
    return int(val)


def _fresh_seed(used_seeds):
    rng = random.SystemRandom()
    for _ in range(1000):
        cand = rng.randint(10000, 999999)
        if cand not in used_seeds:
            used_seeds.add(cand)
            return cand
    cand = max(used_seeds, default=10000) + 1
    used_seeds.add(cand)
    return cand


def select_worlds(catalog_worlds, count=None, select=None, allow_duplicates=True, seeds=None):
    """Select an ordered list of worlds by explicit IDs/numbers/specs or count.

    When allow_duplicates is True and the same catalog world is selected multiple times,
    each copy gets a unique instance id (`<base>-1`, `<base>-2`, ...), display title
    (`<Title> #1`, `<Title> #2`, ...), `base_id`, `variant`, and a distinct integer `seed`.
    """
    by_id = {w["id"]: w for w in catalog_worlds}
    by_num = {}
    for w in catalog_worlds:
        if str(w.get("index", "")).isdigit():
            num = int(w["index"])
            if num not in by_num:
                by_num[num] = w

    raw_entries = []
    if select:
        seen_unique = set()
        for idx, item in enumerate(select):
            explicit_id = None
            explicit_title = None
            explicit_variant = None
            explicit_seed = None
            custom_inline = None
            extra_fields = {}
            if isinstance(item, dict):
                token = str(item.get("base_id") or item.get("world") or item.get("scenario") or item.get("id") or "").strip()
                raw_item_id = str(item.get("id") or "").strip()
                if raw_item_id and raw_item_id != token:
                    explicit_id = raw_item_id
                if item.get("title"):
                    explicit_title = str(item["title"]).strip()
                if item.get("variant") is not None:
                    explicit_variant = int(item["variant"])
                explicit_seed = _parse_seed(item.get("seed"))
                for ek in ("backend", "model", "provider", "thinking", "kind", "style_id", "style_name", "render_stack"):
                    if item.get(ek):
                        val = str(item[ek]).strip()
                        if ek == "kind":
                            val = val.lower()
                            if val not in VALID_KINDS:
                                continue
                        extra_fields[ek] = val
                if item.get("custom") or (item.get("prompt") and token not in by_id):
                    custom_inline = make_custom_world(
                        item.get("prompt") or item.get("prompt_creative") or "",
                        title=explicit_title or "",
                        world_id=token or "",
                        kind=item.get("kind") or "art",
                        index=f"{idx + 1:02d}",
                    )
                    token = custom_inline["id"]
            else:
                token = str(item).strip()
            if not token:
                continue
            if seeds and idx < len(seeds) and explicit_seed is None:
                explicit_seed = _parse_seed(seeds[idx])

            if custom_inline is not None:
                base_w = custom_inline
            elif token.isdigit() and int(token) in by_num:
                base_w = by_num[int(token)]
            elif token in by_id:
                base_w = by_id[token]
            else:
                # Support suffixed instance IDs like "medieval-castle-1" or "soccer-super-goal-codex"
                m = re.fullmatch(r"(.+)-(\d+)", token)
                if m and m.group(1) in by_id:
                    base_w = by_id[m.group(1)]
                    explicit_id = explicit_id or token
                    if explicit_variant is None:
                        explicit_variant = int(m.group(2))
                else:
                    matched_prefix = None
                    for cid in sorted(by_id.keys(), key=len, reverse=True):
                        if token.startswith(cid + "-"):
                            matched_prefix = by_id[cid]
                            break
                    if matched_prefix is not None:
                        base_w = matched_prefix
                        explicit_id = explicit_id or token
                    else:
                        raise ValueError(f"Unknown world selector: {token!r}")

            if not allow_duplicates:
                if base_w["id"] in seen_unique:
                    continue
                seen_unique.add(base_w["id"])

            raw_entries.append(
                {
                    "base": base_w,
                    "explicit_id": explicit_id,
                    "explicit_title": explicit_title,
                    "explicit_variant": explicit_variant,
                    "explicit_seed": explicit_seed,
                    "extra_fields": extra_fields,
                }
            )
        if not raw_entries:
            raise ValueError("Selection produced zero worlds")
    else:
        n = DEFAULT_WORLDS if count is None else int(count)
        if n < 1:
            raise ValueError("World count must be at least 1")
        if n > len(catalog_worlds):
            raise ValueError(
                f"Requested {n} worlds, but catalog contains {len(catalog_worlds)}"
            )
        for idx, base_w in enumerate(catalog_worlds[:n]):
            explicit_seed = _parse_seed(seeds[idx]) if (seeds and idx < len(seeds)) else None
            raw_entries.append(
                {
                    "base": base_w,
                    "explicit_id": None,
                    "explicit_title": None,
                    "explicit_variant": None,
                    "explicit_seed": explicit_seed,
                }
            )

    base_counts = {}
    base_backends = {}
    bk_counts = {}
    for entry in raw_entries:
        bid = entry["base"]["id"]
        base_counts[bid] = base_counts.get(bid, 0) + 1
        bk = (entry.get("extra_fields") or {}).get("backend", "").strip().lower()
        base_backends.setdefault(bid, set()).add(bk)
        if bk:
            bk_counts[(bid, bk)] = bk_counts.get((bid, bk), 0) + 1

    eng_display = {
        "pi": "Pi",
        "codex": "Codex",
        "agy": "Agy",
        "gemini": "Gemini",
        "claude": "Claude",
        "demo": "Demo",
    }

    used_seeds = {entry["explicit_seed"] for entry in raw_entries if entry["explicit_seed"] is not None}
    assigned_seeds = set()
    used_ids = set()
    occ = {}
    occ_bk = {}
    chosen = []
    for entry in raw_entries:
        base_w = entry["base"]
        bid = base_w["id"]
        total_for_base = base_counts[bid]
        occ[bid] = occ.get(bid, 0) + 1
        bk = (entry.get("extra_fields") or {}).get("backend", "").strip().lower()
        distinct_bk = {b for b in base_backends.get(bid, set()) if b}
        w = dict(base_w)
        w["base_id"] = bid
        w["duplicate_count"] = total_for_base

        if total_for_base > 1:
            variant = entry["explicit_variant"] if entry["explicit_variant"] is not None else occ[bid]
            if len(distinct_bk) > 1 and bk:
                bk_key = (bid, bk)
                occ_bk[bk_key] = occ_bk.get(bk_key, 0) + 1
                same_bk_total = bk_counts.get(bk_key, 1)
                default_inst_id = f"{bid}-{bk}-{occ_bk[bk_key]}" if same_bk_total > 1 else f"{bid}-{bk}"
                inst_id = entry["explicit_id"] or default_inst_id
                while inst_id in used_ids:
                    occ_bk[bk_key] += 1
                    inst_id = f"{bid}-{bk}-{occ_bk[bk_key]}"
                eng_lbl = eng_display.get(bk, bk)
                raw_title = entry["explicit_title"] or base_w["title"]
                if entry["explicit_title"] and "·" in entry["explicit_title"]:
                    inst_title = entry["explicit_title"]
                elif same_bk_total > 1:
                    inst_title = f"{raw_title} · {eng_lbl} #{occ_bk[bk_key]}"
                else:
                    inst_title = f"{raw_title} · {eng_lbl}"
            else:
                inst_id = entry["explicit_id"] or f"{bid}-{variant}"
                while inst_id in used_ids:
                    variant += 1
                    inst_id = f"{bid}-{variant}"
                raw_title = entry["explicit_title"]
                if raw_title and not re.search(r"#\d+$", raw_title):
                    inst_title = f"{raw_title} #{variant}"
                else:
                    inst_title = raw_title or f"{base_w['title']} #{variant}"
            if entry["explicit_seed"] is not None:
                seed = entry["explicit_seed"]
            else:
                seed = _fresh_seed(used_seeds | assigned_seeds)
            assigned_seeds.add(seed)
            used_seeds.add(seed)
            w["id"] = inst_id
            w["title"] = inst_title
            w["variant"] = variant
            w["seed"] = seed
        else:
            inst_id = entry["explicit_id"] or bid
            if inst_id in used_ids:
                suffix = 2
                while f"{bid}-{suffix}" in used_ids:
                    suffix += 1
                inst_id = f"{bid}-{suffix}"
            seed = entry["explicit_seed"]
            if seed is not None:
                assigned_seeds.add(seed)
            w["id"] = inst_id
            w["title"] = entry["explicit_title"] or base_w["title"]
            w["variant"] = entry["explicit_variant"]
            w["seed"] = seed

        used_ids.add(w["id"])
        for ek, ev in (entry.get("extra_fields") or {}).items():
            w[ek] = ev
        chosen.append(w)

    # Re-index sequentially for clean 01..NN numbering in the run
    width = 2 if len(chosen) < 100 else 3
    for i, w in enumerate(chosen, 1):
        w["index"] = f"{i:0{width}d}"
    return chosen


def active_worlds(root=ROOT):
    """Return the active list of world/scenario dicts for a benchmark directory."""
    root = Path(root)
    cat = load_catalog(root)
    art_worlds = cat.get("worlds", [])
    combined_worlds = all_catalog_worlds(cat)
    by_id = {w["id"]: w for w in combined_worlds}
    run_cfg = load_run_config(root)

    specs = run_cfg.get("world_specs") or run_cfg.get("scenario_specs")
    if isinstance(specs, list) and specs:
        return select_worlds(combined_worlds, select=specs, allow_duplicates=True)

    listed = run_cfg.get("worlds") or run_cfg.get("scenarios")
    if isinstance(listed, list) and listed:
        # Support custom prompt folders that exist on disk with prompt.md even if not in catalog
        resolved_sel = []
        custom_prompt_text = str(run_cfg.get("custom_prompt") or "").strip()
        custom_title = str(run_cfg.get("custom_title") or "").strip()
        run_kind = str(run_cfg.get("kind") or ("animation" if run_cfg.get("track") == "animation" else "art")).strip().lower()
        for item in listed:
            if isinstance(item, dict):
                resolved_sel.append(item)
                continue
            sid = str(item).strip()
            if sid in by_id or any(sid.startswith(cid + "-") for cid in by_id):
                resolved_sel.append(sid)
            else:
                ptxt = custom_prompt_text
                pfile = root / sid / "prompt.md"
                if not ptxt and pfile.is_file():
                    ptxt = pfile.read_text(encoding="utf-8").strip()
                if ptxt:
                    resolved_sel.append(
                        {
                            "id": sid,
                            "base_id": re.sub(r"-\d+$", "", sid),
                            "title": custom_title or sid.replace("-", " ").title(),
                            "prompt": ptxt,
                            "kind": run_kind,
                            "custom": True,
                        }
                    )
                else:
                    resolved_sel.append(sid)
        return select_worlds(combined_worlds, select=resolved_sel, allow_duplicates=True)

    count_cfg = run_cfg.get("world_count") or run_cfg.get("scenario_count")
    if isinstance(count_cfg, int) and count_cfg > 0:
        tr = str(run_cfg.get("track") or "").strip().lower()
        if tr == "animation":
            pool = cat.get("animations", [])
        elif tr == "iso":
            pool = cat.get("iso_worlds", [])
        elif tr == "poly":
            pool = cat.get("graphic_worlds", [])
        elif tr == "mix":
            pool = cat.get("mix_worlds_resolved") or resolve_mix_worlds(cat)
        else:
            pool = art_worlds
        if pool:
            return select_worlds(pool, count=min(count_cfg, len(pool)))

    # If this directory has existing benchmark-stats.json (e.g., archived 8-world run), match its scenes
    stats_path = root / "benchmark-stats.json"
    if stats_path.is_file():
        try:
            stats = json.loads(stats_path.read_text(encoding="utf-8"))
            scene_ids = [s["id"] for s in stats.get("scenes", []) if s.get("id") in by_id]
            if scene_ids:
                return select_worlds(combined_worlds, select=scene_ids)
        except Exception:
            pass

    # Otherwise check how many catalog worlds actually have prompt.md on disk
    on_disk = [w["id"] for w in combined_worlds if (root / w["id"] / "prompt.md").is_file()]
    if on_disk:
        return select_worlds(combined_worlds, select=on_disk)

    if not art_worlds:
        return []

    default_n = min(cat.get("default_worlds", DEFAULT_WORLDS), len(art_worlds))
    return select_worlds(art_worlds, count=default_n)


def world_tuples(root=ROOT):
    """Return [(index, id, title), ...] matching legacy WORLDS format."""
    return [(w["index"], w["id"], w["title"]) for w in active_worlds(root)]


def is_animation_world(world=None, run_cfg=None):
    """Return True when a world/scenario or its run is an animation benchmark."""
    if isinstance(world, dict) and str(world.get("kind") or "").strip().lower() == "animation":
        return True
    if isinstance(run_cfg, dict):
        if str(run_cfg.get("kind") or "").strip().lower() == "animation":
            return True
        if str(run_cfg.get("track") or "").strip().lower() == "animation":
            return True
    return False


def is_bitmap_world(world=None, run_cfg=None):
    """Return True when a world or its run is an HD-2D pixel-art bitmap world."""
    if isinstance(world, dict) and str(world.get("kind") or "").strip().lower() == "bitmap":
        return True
    if isinstance(run_cfg, dict):
        if str(run_cfg.get("kind") or "").strip().lower() == "bitmap":
            return True
        if str(run_cfg.get("track") or "").strip().lower() == "bitmap":
            return True
    return False


def is_iso_world(world=None, run_cfg=None):
    """Return True when a world or its run is a SimCity 2000-style Isometric 2D Bitmap world."""
    if isinstance(world, dict) and str(world.get("kind") or "").strip().lower() == "iso":
        return True
    if isinstance(run_cfg, dict):
        if str(run_cfg.get("kind") or "").strip().lower() == "iso":
            return True
        if str(run_cfg.get("track") or "").strip().lower() == "iso":
            return True
    return False


def is_graphic_world(world=None, run_cfg=None):
    """Return True when a world or its run is a Poly-Graphic multi-stack scenario."""
    if isinstance(world, dict) and str(world.get("kind") or "").strip().lower() == "graphic":
        return True
    if isinstance(run_cfg, dict):
        if str(run_cfg.get("kind") or "").strip().lower() == "graphic":
            return True
        if str(run_cfg.get("track") or "").strip().lower() == "poly":
            return True
    return False


def is_poly_or_mix_track(track=None, run_cfg=None, worlds=None):
    """Return True when a run uses heterogeneous/multi-stack graphic scenarios (poly or mix)."""
    t = str(track or (run_cfg.get("track") if isinstance(run_cfg, dict) else "") or "").strip().lower()
    if t in ("poly", "mix"):
        return True
    if isinstance(run_cfg, dict) and str(run_cfg.get("kind") or "").strip().lower() == "graphic":
        return True
    wlist = list(worlds or [])
    if wlist:
        kinds = {str(w.get("kind") or "art").strip().lower() for w in wlist if isinstance(w, dict)}
        if "graphic" in kinds or len(kinds) > 1:
            return True
    return False


def run_track(run_cfg=None, worlds=None):
    """Resolve the track ('art' | 'animation' | 'bitmap' | 'iso' | 'poly' | 'mix' | 'custom') for a run."""
    cfg = run_cfg if isinstance(run_cfg, dict) else {}
    t = str(cfg.get("track") or "").strip().lower()
    if t in VALID_TRACKS:
        return t
    wlist = list(worlds or [])
    if cfg.get("custom_prompt") or any(isinstance(w, dict) and w.get("custom") for w in wlist):
        return "custom"
    kinds = {str(w.get("kind") or "art").strip().lower() for w in wlist if isinstance(w, dict)}
    if len(kinds) > 1:
        return "mix"
    if str(cfg.get("kind") or "").strip().lower() == "graphic" or (wlist and all(is_graphic_world(w) for w in wlist)):
        return "poly"
    if str(cfg.get("kind") or "").strip().lower() == "animation" or (wlist and all(is_animation_world(w) for w in wlist)):
        return "animation"
    if str(cfg.get("kind") or "").strip().lower() == "iso" or (wlist and all(is_iso_world(w) for w in wlist)):
        return "iso"
    if str(cfg.get("kind") or "").strip().lower() == "bitmap" or (wlist and all(is_bitmap_world(w) for w in wlist)):
        return "bitmap"
    return DEFAULT_TRACK


def world_prompt(world, prompt_style=DEFAULT_PROMPT_STYLE):
    style = (prompt_style or DEFAULT_PROMPT_STYLE).strip().lower()
    if style == "open":
        style = "creative"
    elif style == "directed":
        style = "standard"
    if style not in VALID_PROMPT_STYLES:
        raise ValueError(f"Prompt style must be one of {VALID_PROMPT_STYLES}, got {prompt_style!r}")
    if style == "creative":
        text = (world.get("prompt_creative") or "").strip()
        if text:
            return text
    return (world.get("prompt") or "").strip()


def prompt_markdown(world, prompt_style=DEFAULT_PROMPT_STYLE):
    style = (prompt_style or DEFAULT_PROMPT_STYLE).strip().lower()
    if style == "open":
        style = "creative"
    elif style == "directed":
        style = "standard"
    text = world_prompt(world, style)
    is_anim = is_animation_world(world)
    is_bmp = is_bitmap_world(world)
    is_iso = is_iso_world(world)
    is_gfx = is_graphic_world(world)
    if is_bmp and not world.get("custom"):
        text = re.sub(r"\bvoxel\s+art\b", "HD-2D pixel-art bitmap 3D", text, flags=re.I)
        text = re.sub(r"\bvoxel\s+world\b", "HD-2D pixel-art bitmap world", text, flags=re.I)
        text = re.sub(r"\bvoxel\b", "HD-2D pixel-art bitmap", text, flags=re.I)
    elif is_iso and not world.get("custom") and "simcity" not in text.lower() and "isometric" not in text.lower():
        text = re.sub(r"\bvoxel\s+art\b", "SimCity 2000-style isometric 2D pixel-art bitmap", text, flags=re.I)
        text = re.sub(r"\bvoxel\s+world\b", "SimCity 2000-style isometric 2D pixel-art world", text, flags=re.I)
        text = re.sub(r"\bvoxel\b", "isometric 2D pixel-art bitmap", text, flags=re.I)
    if is_anim:
        default_suffix = "Voxel Animation Benchmark Prompt"
    elif is_bmp:
        default_suffix = "HD-2D Bitmap World Benchmark Prompt"
    elif is_iso:
        default_suffix = "SimCity 2000 Isometric 2D Bitmap Prompt"
    elif is_gfx:
        style_lbl = str(world.get("style_name") or "Poly-Graphic").strip()
        default_suffix = f"{style_lbl} Prompt"
    else:
        default_suffix = "Voxel Art Benchmark Prompt"
    heading = (
        f"{world['title']} — {default_suffix}"
        if (is_bmp or is_iso) and not world.get("custom") and not world.get("prompt_heading", "").lower().find("isometric") >= 0
        else (world.get("prompt_heading") or f"{world['title']} — {default_suffix}")
    )
    if style == "creative" and not world.get("custom") and not is_anim:
        heading = f"{heading} (Creative)"
    stack_line = ""
    if is_gfx and world.get("render_stack"):
        stack_line = f"\n- **Rendering Stack**: {world['render_stack']}\n"
    return f"# {heading}\n{stack_line}\n> {text}\n"


def benchmark_title(world_count, track=DEFAULT_TRACK, kind="art"):
    t = str(track or DEFAULT_TRACK).strip().lower()
    k = str(kind or "art").strip().lower()
    if t == "mix":
        noun = "Scenario" if world_count == 1 else "Scenarios"
        return f"PolyArt Benchmark — All-Styles Graphic Mix ({world_count} {noun})"
    if t == "poly" or (t == "custom" and k == "graphic"):
        noun = "Scenario" if world_count == 1 else "Scenarios"
        return f"PolyArt Benchmark — Poly-Graphic ({world_count} {noun})"
    if t == "animation" or (t == "custom" and k == "animation"):
        noun = "Scenario" if world_count == 1 else "Scenarios"
        return f"Voxel Animation Benchmark ({world_count} {noun})"
    if t == "iso" or (t == "custom" and k == "iso"):
        noun = "City" if world_count == 1 else "Cities"
        return f"SimCity 2000 Isometric Benchmark ({world_count} {noun})"
    if t == "bitmap" or (t == "custom" and k == "bitmap"):
        noun = "World" if world_count == 1 else "Worlds"
        return f"HD-2D Bitmap Benchmark ({world_count} {noun})"
    if t == "custom":
        noun = "Run" if world_count == 1 else "Runs"
        return f"Custom Voxel Benchmark ({world_count} {noun})"
    return f"{world_count}-World Voxel Art Benchmark"


def resolve_effective_run_model(run_cfg=None, stats_obj=None, fallback=""):
    """Resolve the true model display label for a run.

    When every pane in `world_specs` explicitly specifies its own `model`
    (for example, per-pane overrides or multi-model battles), derive the run's
    model name from those actual pane models instead of an unused top-bar default.
    For `hybrid` mode with a distinct coordinator model, format as `<coordinator> -> <worker>`.
    """
    cfg = run_cfg if isinstance(run_cfg, dict) else {}
    st = stats_obj if isinstance(stats_obj, dict) else {}
    worker_label = ""
    specs = cfg.get("world_specs") or cfg.get("scenario_specs") or []
    if isinstance(specs, list) and specs:
        spec_models = [str(sp.get("model") or "").strip() for sp in specs if isinstance(sp, dict)]
        if len(spec_models) == len(specs) and all(spec_models):
            uniq = list(dict.fromkeys(spec_models))
            if len(uniq) == 1:
                worker_label = uniq[0]
            elif len(uniq) <= 3:
                worker_label = " vs ".join(uniq)
            else:
                worker_label = f"{uniq[0]} vs {uniq[1]} (+{len(uniq) - 2})"
    if not worker_label:
        for d in (cfg, st):
            val = str(d.get("model") or "").strip()
            if val:
                worker_label = val
                break
    if not worker_label:
        worker_label = str(fallback or "").strip()

    run_mode = str(cfg.get("mode") or st.get("mode") or "").strip().lower()
    if run_mode == "hybrid":
        lead = cfg.get("lead_spec") if isinstance(cfg.get("lead_spec"), dict) else {}
        hyb = st.get("hybrid") if isinstance(st.get("hybrid"), dict) else {}
        coord_model = str(
            cfg.get("coordinator_model")
            or lead.get("model")
            or hyb.get("coordinator_model")
            or ""
        ).strip()
        if coord_model and worker_label and coord_model != worker_label and "->" not in worker_label:
            return f"{coord_model} -> {worker_label}"
    return worker_label


def resolve_export_model(cfg=None, fallback=""):
    """Return the model display name for exported images, videos, and scene badges.

    Prefers `export_model` (stealth/public alias) when set, falling back to
    `resolve_effective_run_model(cfg)` and then `fallback`.
    """
    d = cfg if isinstance(cfg, dict) else {}
    alias = str(d.get("export_model") or "").strip()
    if alias:
        return alias
    eff = resolve_effective_run_model(d, fallback=fallback)
    if eff:
        return eff
    return str(fallback or "").strip()


def resolve_run_effort(run_cfg=None, fallback_model=""):
    """Extract the configured effort/thinking level from a run config dict."""
    cfg = run_cfg if isinstance(run_cfg, dict) else {}
    sampling = cfg.get("sampling") if isinstance(cfg.get("sampling"), dict) else {}
    for val in (
        sampling.get("effort"),
        sampling.get("thinking"),
        cfg.get("effort"),
        cfg.get("thinking"),
    ):
        if isinstance(val, str) and val.strip():
            return val.strip()
    model = str(cfg.get("model") or fallback_model or "").strip()
    if model:
        defaults = resolve_model_defaults(model)
        return str(defaults.get("effort") or defaults.get("thinking") or "").strip()
    return ""


def format_model_badge_html(model="", effort=""):
    """Format a compact, HTML-escaped label showing model name and effort level."""
    model_str = str(model or "").strip()
    effort_str = str(effort or "").strip()
    if model_str and effort_str:
        return (
            f"<b>{_html.escape(model_str)}</b> "
            f'<span style="opacity:.45">·</span> effort: <b>{_html.escape(effort_str)}</b>'
        )
    if model_str:
        return (
            f"<b>{_html.escape(model_str)}</b> "
            f'<span style="opacity:.45">·</span> effort: <b>default</b>'
        )
    if effort_str:
        return f"effort: <b>{_html.escape(effort_str)}</b>"
    return "single-file standalone"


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

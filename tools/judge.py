"""Multi-run indexer and blind pairwise A/B evaluation harness.

Subcommands:
  index     Scan runs/ and write runs/index.json for the multi-run gallery viewer
  manifest  Generate a randomized, label-stripped A/B comparison manifest between two runs
  score     Aggregate one or more ballot JSON files against a manifest and print win-rate / rubric scores

Examples:
  .venv/bin/python tools/judge.py index
  .venv/bin/python tools/judge.py manifest runs/astra-02 runs/gemini-4-neon-01 --out .captures/blind-ab.json
  .venv/bin/python tools/judge.py score .captures/blind-ab.json .captures/ballots/*.json
"""

import argparse
import hashlib
import json
import random
import re
from datetime import datetime, timezone
from pathlib import Path

import catalog

ROOT = catalog.ROOT

RUBRIC = [
    ("prompt_fidelity", "Prompt Fidelity", "All requested elements present and clearly readable"),
    ("composition", "Silhouette & Composition", "Strong focal hierarchy, framing, and depth layers"),
    ("lighting_color", "Color & Lighting", "Palette harmony, atmosphere, shadows, and emissive contrast"),
    ("voxel_craft", "Voxel Detail & Craft", "Architectural variety, stepped forms, and clean geometry"),
    ("animation", "Animation & Life", "Smooth, believable motion appropriate to the scene"),
]

RUBRIC_CREATIVE = [
    ("originality", "Originality & Vision", "Inventive interpretation, storytelling, mood, and memorable surprises"),
    ("composition", "Silhouette & Composition", "Strong focal hierarchy, framing, and depth layers"),
    ("lighting_color", "Color & Lighting", "Palette harmony, atmosphere, shadows, and emissive contrast"),
    ("voxel_craft", "Voxel Detail & Craft", "Architectural variety, stepped forms, and clean geometry"),
    ("animation", "Animation & Life", "Smooth, believable motion appropriate to the scene"),
]


def _parse_iso_ts(val):
    if not val or not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _resolve_run_timestamp(run_dir, stats, run_cfg, built_worlds):
    """Return (mtime_epoch_float, iso_utc_str) for deterministic newest-first ordering."""
    for candidate in (
        stats.get("generated_at"),
        run_cfg.get("generated_at"),
        run_cfg.get("created_at"),
        run_cfg.get("started_at"),
    ):
        ts = _parse_iso_ts(candidate)
        if ts is not None:
            iso = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return round(ts, 3), iso

    mtimes = []
    try:
        mtimes.append(run_dir.stat().st_mtime)
    except OSError:
        pass
    for rel in ("benchmark-stats.json", "tools/run.json"):
        p = run_dir / rel
        if p.is_file():
            try:
                mtimes.append(p.stat().st_mtime)
            except OSError:
                pass
    for wid in built_worlds:
        p = run_dir / wid / "index.html"
        if p.is_file():
            try:
                mtimes.append(p.stat().st_mtime)
            except OSError:
                pass
    if mtimes:
        ts = max(mtimes)
        iso = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return round(ts, 3), iso

    m = re.search(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})", run_dir.name)
    if m:
        dt = datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4)), int(m.group(5)), int(m.group(6)),
            tzinfo=timezone.utc,
        )
        return round(dt.timestamp(), 3), dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return 0.0, ""


def _base_task_slug(wid):
    s = str(wid or "").strip().lower()
    s = re.sub(r"-(?:codex|agy|pi|claude|demo)(?:-\d+)?$", "", s)
    s = re.sub(r"-\d+$", "", s)
    return s


def _clean_task_title(raw_title):
    t = str(raw_title or "").strip()
    t = re.sub(r"\s*\(SimCity\s*2000\)\s*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+#\d+$", "", t)
    t = re.sub(r"\s+·\s+[^·]+$", "", t)
    return t.strip()


def _detect_iso_map_sizes(run_dir, run_cfg, built_worlds):
    """Detect per-world and summary isometric map dimensions (e.g. '96×96') from scene code or run.json."""
    per_world = {}
    if run_dir is not None:
        rdir = Path(run_dir)
        wlist = list(built_worlds or []) or [str(w) for w in (run_cfg.get("worlds") or []) if isinstance(w, str)]
        for wid in wlist:
            for cand in (rdir / "src" / f"{wid}.js", rdir / wid / "index.html"):
                if not cand.is_file():
                    continue
                try:
                    txt = cand.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                mw = re.search(r"gridW\s*:\s*(\d+)", txt)
                if mw:
                    w = int(mw.group(1))
                    md = re.search(r"gridD\s*:\s*(\d+)", txt)
                    d = int(md.group(1)) if md else w
                    if 16 <= w <= 256 and 16 <= d <= 256:
                        per_world[wid] = f"{w}×{d}"
                        break
                mt = re.search(r"I\.terrain\(\s*(\d+)\s*,\s*(\d+)", txt)
                if mt:
                    w, d = int(mt.group(1)), int(mt.group(2))
                    if 16 <= w <= 256 and 16 <= d <= 256:
                        per_world[wid] = f"{w}×{d}"
                        break
    if per_world:
        uniq = list(dict.fromkeys(per_world.values()))
        if len(uniq) == 1:
            return uniq[0], per_world
        dims = []
        for s in uniq:
            parts = s.split("×")
            try:
                dims.append((int(parts[0]) * int(parts[1]), s))
            except Exception:
                pass
        if dims:
            dims.sort(key=lambda x: x[0])
            return f"{dims[0][1]}–{dims[-1][1]}", per_world
        return uniq[0], per_world
    cfg_sz = run_cfg.get("iso_size") if isinstance(run_cfg, dict) else None
    if cfg_sz:
        try:
            n = int(cfg_sz)
            if 16 <= n <= 256:
                return f"{n}×{n}", per_world
        except Exception:
            pass
    return "", per_world


def _extract_run_tags(stats, run_cfg, built_worlds, cat_data, run_dir=None):
    """Derive concise track & task tags for a run (used by Gallery badges & task filter dropdown)."""
    art_by_id = {w["id"]: w for w in (cat_data.get("worlds") or []) if isinstance(w, dict) and w.get("id")}
    anim_by_id = {w["id"]: w for w in (cat_data.get("animations") or cat_data.get("animation_worlds") or []) if isinstance(w, dict) and w.get("id")}
    iso_by_id = {w["id"]: w for w in (cat_data.get("iso_worlds") or []) if isinstance(w, dict) and w.get("id")}
    graphic_by_id = {w["id"]: w for w in (cat_data.get("graphic_worlds") or []) if isinstance(w, dict) and w.get("id")}

    specs = [s for s in (run_cfg.get("world_specs") or []) if isinstance(s, dict)]
    spec_by_id = {str(s.get("id") or ""): s for s in specs if s.get("id")}
    raw_worlds = built_worlds or [str(w) for w in (run_cfg.get("worlds") or []) if isinstance(w, str)]
    if not raw_worlds:
        raw_worlds = [str(s.get("id")) for s in (stats.get("scenes") or []) if isinstance(s, dict) and s.get("id")]

    base_slugs = []
    seen_slugs = set()
    for wid in raw_worlds:
        bs = _base_task_slug(wid)
        if bs and bs not in seen_slugs:
            seen_slugs.add(bs)
            base_slugs.append(bs)

    raw_track = str(run_cfg.get("track") or stats.get("track") or "").strip().lower()
    raw_kind = str(run_cfg.get("custom_kind") or run_cfg.get("kind") or stats.get("kind") or "").strip().lower()
    is_custom = bool(
        raw_track == "custom"
        or str(run_cfg.get("custom_title") or "").strip()
        or any(s.get("custom") for s in specs)
    )
    has_graphic = any(bs in graphic_by_id for bs in base_slugs)
    has_non_graphic = any((bs in art_by_id or bs in iso_by_id or bs in anim_by_id) for bs in base_slugs)

    if raw_track == "mix" or (has_graphic and has_non_graphic):
        track_key = "mix"
        track_label = "All-Styles Mix"
    elif raw_track == "poly" or raw_kind == "graphic" or has_graphic:
        track_key = "poly"
        track_label = "Poly-Graphic"
    elif raw_track == "iso" or raw_kind == "iso" or any(bs in iso_by_id for bs in base_slugs):
        track_key = "iso"
        track_label = "SimCity Iso"
    elif raw_track == "bitmap" or raw_kind == "bitmap":
        track_key = "bitmap"
        track_label = "HD-2D Bitmap"
    elif raw_track == "animation" or raw_kind == "animation" or any(bs in anim_by_id for bs in base_slugs):
        track_key = "animation"
        track_label = "Animation"
    else:
        track_key = "custom" if is_custom else "art"
        track_label = "Voxel Art"

    tags = [track_label]
    if track_key == "iso":
        iso_map_size, _ = _detect_iso_map_sizes(run_dir, run_cfg, raw_worlds)
        if iso_map_size:
            tags.append(iso_map_size)
    if is_custom:
        tags.append("Custom")

    if track_key in ("poly", "mix"):
        style_tags = []
        for wid in raw_worlds:
            bs = _base_task_slug(wid)
            sp = spec_by_id.get(wid) or {}
            gmeta = graphic_by_id.get(bs) or {}
            st = str(sp.get("style_name") or gmeta.get("style_name") or "").strip()
            if not st:
                k = str(sp.get("kind") or "").strip().lower()
                if k == "iso" or bs in iso_by_id:
                    st = "SimCity Iso"
                elif k == "bitmap":
                    st = "HD-2D Bitmap"
                elif k == "animation" or bs in anim_by_id:
                    st = "Animation"
                elif bs in art_by_id:
                    st = "Voxel Art"
            if st and st not in style_tags:
                style_tags.append(st)
        if len(style_tags) > 6:
            tags.append(f"{len(style_tags)} Styles")
            for st in style_tags[:4]:
                if st not in tags:
                    tags.append(st)
        else:
            for st in style_tags:
                if st not in tags:
                    tags.append(st)
        return track_key, list(dict.fromkeys(tags))

    all_standard_art = bool(base_slugs) and all(bs in art_by_id for bs in base_slugs)
    all_standard_iso = bool(base_slugs) and all(bs in iso_by_id for bs in base_slugs)
    if all_standard_art and len(base_slugs) >= 4:
        tags.append(f"{len(base_slugs)} Worlds")
    elif all_standard_iso and len(base_slugs) > 6:
        tags.append(f"{len(base_slugs)} Cities")
    else:
        custom_title = _clean_task_title(run_cfg.get("custom_title") or "")
        if custom_title and len(base_slugs) <= 1:
            tags.append(custom_title)
        else:
            for bs in base_slugs[:6]:
                meta = graphic_by_id.get(bs) or iso_by_id.get(bs) or anim_by_id.get(bs) or art_by_id.get(bs)
                if meta and meta.get("title"):
                    title = _clean_task_title(meta["title"])
                else:
                    match_spec = next(
                        (s for wid, s in spec_by_id.items() if _base_task_slug(wid) == bs and s.get("title")),
                        None,
                    )
                    if match_spec:
                        title = _clean_task_title(match_spec.get("title"))
                    else:
                        title = bs.replace("-", " ").title()
                if title and title not in tags:
                    tags.append(title)

    # Deduplicate preserving order
    return track_key, list(dict.fromkeys(tags))


def inspect_run_dir(run_dir, rel_prefix):
    run_dir = Path(run_dir)
    stats_path = run_dir / "benchmark-stats.json"
    run_cfg_path = run_dir / "tools" / "run.json"
    stats = {}
    run_cfg = {}
    if stats_path.is_file():
        try:
            stats = json.loads(stats_path.read_text(encoding="utf-8"))
        except Exception:
            stats = {}
    if run_cfg_path.is_file():
        try:
            run_cfg = json.loads(run_cfg_path.read_text(encoding="utf-8"))
        except Exception:
            run_cfg = {}

    cat_data = catalog.load_catalog(ROOT)
    cat_ids = [w["id"] for w in catalog.all_catalog_worlds(cat_data)]
    cfg_ids = [str(w) for w in (run_cfg.get("worlds") or []) if isinstance(w, str)]
    stat_ids = [
        str(s.get("id"))
        for s in (stats.get("scenes") or [])
        if isinstance(s, dict) and s.get("id")
    ]
    cand_ids = list(dict.fromkeys(cfg_ids + stat_ids + cat_ids))
    built_worlds = [wid for wid in cand_ids if (run_dir / wid / "index.html").is_file()]
    if not built_worlds and not stats:
        return None

    mtime, generated_at = _resolve_run_timestamp(run_dir, stats, run_cfg, built_worlds)
    track_key, tags = _extract_run_tags(stats, run_cfg, built_worlds, cat_data, run_dir=run_dir)
    iso_map_size, iso_map_sizes = _detect_iso_map_sizes(run_dir, run_cfg, built_worlds) if track_key == "iso" else ("", {})
    world_styles = {}
    if track_key in ("poly", "mix"):
        graphic_by_id = {w["id"]: w for w in (cat_data.get("graphic_worlds") or []) if isinstance(w, dict) and w.get("id")}
        iso_by_id = {w["id"]: w for w in (cat_data.get("iso_worlds") or []) if isinstance(w, dict) and w.get("id")}
        anim_by_id = {w["id"]: w for w in (cat_data.get("animations") or []) if isinstance(w, dict) and w.get("id")}
        spec_by_id = {str(s.get("id") or ""): s for s in (run_cfg.get("world_specs") or []) if isinstance(s, dict) and s.get("id")}
        for wid in built_worlds:
            bs = _base_task_slug(wid)
            sp = spec_by_id.get(wid) or {}
            st = str(sp.get("style_name") or (graphic_by_id.get(bs) or {}).get("style_name") or "").strip()
            if not st:
                k = str(sp.get("kind") or "").strip().lower()
                if k == "iso" or bs in iso_by_id:
                    st = "SimCity 2000 Iso"
                elif k == "bitmap":
                    st = "HD-2D Bitmap"
                elif k == "animation" or bs in anim_by_id:
                    st = "Voxel Animation"
                else:
                    st = "Voxel Art"
            world_styles[wid] = st
    totals = stats.get("totals", {})
    return {
        "id": stats.get("run") or run_cfg.get("run") or run_dir.name,
        "label": catalog.resolve_export_model(stats, fallback=catalog.resolve_export_model(run_cfg, fallback=run_dir.name)),
        "path": rel_prefix,
        "generated_at": generated_at,
        "mtime": mtime,
        "track": track_key,
        "tags": tags,
        **({"iso_map_size": iso_map_size} if iso_map_size else {}),
        **({"iso_map_sizes": iso_map_sizes} if iso_map_sizes else {}),
        **({"world_styles": world_styles} if world_styles else {}),
        "hardware": stats.get("hardware") or run_cfg.get("hardware") or "",
        "mode": stats.get("mode") or run_cfg.get("mode") or ("studio" if (run_dir / "src").is_dir() else "scratch"),
        "prompt_style": stats.get("prompt_style") or run_cfg.get("prompt_style") or catalog.DEFAULT_PROMPT_STYLE,
        "world_count": len(built_worlds) or len(stats.get("scenes", [])),
        "parallel_agents": stats.get("parallel_agents") or run_cfg.get("parallel_agents") or len(built_worlds),
        "worlds": built_worlds,
        "has_stats": stats_path.is_file(),
        "has_contact_sheet": (run_dir / "contact-sheet.png").is_file() or (run_dir / "contact-sheet.webp").is_file(),
        "has_contact_sheet_gif": (run_dir / "contact-sheet.gif").is_file(),
        "contact_sheet": stats.get("contact_sheet") or (
            "contact-sheet.png"
            if (run_dir / "contact-sheet.png").is_file()
            else ("contact-sheet.webp" if (run_dir / "contact-sheet.webp").is_file() else "")
        ),
        "has_highlight_reel": (run_dir / "highlight-reel.mp4").is_file(),
        "rendered_voxels": totals.get("rendered_voxels", 0),
        "output_tokens": totals.get("output_tokens", 0),
        "parallel_tok_s": totals.get("parallel_tok_s", 0.0),
        "duration_label": totals.get("duration_label", ""),
    }


def _run_sort_key(entry):
    return (
        float(entry.get("mtime") or 0.0),
        str(entry.get("generated_at") or ""),
        str(entry.get("id") or ""),
    )


def build_runs_index(root=ROOT):
    root = Path(root)
    entries = []
    root_entry = inspect_run_dir(root, ".")
    if root_entry:
        root_entry["is_root"] = True
        entries.append(root_entry)

    runs_dir = root / "runs"
    if runs_dir.is_dir():
        for child in sorted(runs_dir.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            info = inspect_run_dir(child, f"runs/{child.name}")
            if info:
                info["is_root"] = False
                entries.append(info)

    examples_dir = root / "examples"
    example_entries = []
    if examples_dir.is_dir():
        for child in sorted(examples_dir.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            info = inspect_run_dir(child, f"examples/{child.name}")
            if info:
                info["is_root"] = False
                info["is_example"] = True
                example_entries.append(info)
                entries.append(info)

    entries.sort(key=_run_sort_key, reverse=True)
    example_entries.sort(key=_run_sort_key, reverse=True)

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "generated_at": now_iso,
        "runs": entries,
    }
    runs_dir.mkdir(parents=True, exist_ok=True)
    out = runs_dir / "index.json"
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if example_entries:
        (examples_dir / "index.json").write_text(
            json.dumps({"generated_at": now_iso, "runs": example_entries}, indent=2) + "\n",
            encoding="utf-8",
        )
    return out, payload


def create_manifest(run_a, run_b, seed=42, out_path=None):
    dir_a = Path(run_a).resolve()
    dir_b = Path(run_b).resolve()
    info_a = inspect_run_dir(dir_a, str(dir_a))
    info_b = inspect_run_dir(dir_b, str(dir_b))
    if not info_a or not info_b:
        raise ValueError("Both run directories must contain built voxel scenes")

    shared = [w for w in info_a["worlds"] if w in set(info_b["worlds"])]
    if not shared:
        raise ValueError("No overlapping built worlds between the two runs")

    rng = random.Random(seed)
    cat_by_id = {w["id"]: w for w in catalog.load_catalog(ROOT).get("worlds", [])}
    style_a = info_a.get("prompt_style", catalog.DEFAULT_PROMPT_STYLE)
    style_b = info_b.get("prompt_style", catalog.DEFAULT_PROMPT_STYLE)
    manifest_style = style_a if style_a == style_b else "mixed"
    rubric = RUBRIC_CREATIVE if manifest_style == "creative" else RUBRIC
    prompt_lookup_style = "creative" if manifest_style == "creative" else "standard"
    pairs = []
    for i, wid in enumerate(shared, 1):
        flip = rng.choice([False, True])
        left_dir, right_dir = (dir_b, dir_a) if flip else (dir_a, dir_b)
        left_id, right_id = (info_b["id"], info_a["id"]) if flip else (info_a["id"], info_b["id"])
        pair_id = hashlib.sha256(f"{seed}:{wid}:{left_id}:{right_id}".encode()).hexdigest()[:10]
        w = cat_by_id.get(wid, {"title": wid, "prompt": "", "prompt_creative": ""})
        pairs.append(
            {
                "pair_id": pair_id,
                "order": i,
                "world_id": wid,
                "title": w.get("title", wid),
                "prompt": catalog.world_prompt(w, prompt_lookup_style),
                "left_html": str(left_dir / wid / "index.html"),
                "right_html": str(right_dir / wid / "index.html"),
                "key": {"left": left_id, "right": right_id},
            }
        )

    manifest = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seed": seed,
        "prompt_style": manifest_style,
        "runs": {
            info_a["id"]: {
                "label": info_a["label"],
                "path": str(dir_a),
                "mode": info_a["mode"],
                "prompt_style": style_a,
            },
            info_b["id"]: {
                "label": info_b["label"],
                "path": str(dir_b),
                "mode": info_b["mode"],
                "prompt_style": style_b,
            },
        },
        "rubric": [{"id": k, "title": t, "desc": d} for k, t, d in rubric],
        "pairs": pairs,
    }
    if out_path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def score_ballots(manifest, ballots):
    """Aggregate blind ballots (each with votes: [{pair_id, winner: 'left'|'right'|'tie', scores?: {...}}])."""
    pair_by_id = {p["pair_id"]: p for p in manifest["pairs"]}
    run_ids = list(manifest["runs"].keys())
    wins = {rid: 0 for rid in run_ids}
    ties = 0
    rubric_totals = {rid: {r["id"]: [] for r in manifest["rubric"]} for rid in run_ids}
    per_world = {}

    for ballot in ballots:
        for v in ballot.get("votes", []):
            pair = pair_by_id.get(v.get("pair_id"))
            if not pair:
                continue
            wid = pair["world_id"]
            per_world.setdefault(wid, {rid: 0 for rid in run_ids} | {"tie": 0})
            w_side = v.get("winner")
            if w_side in ("left", "right"):
                rid = pair["key"][w_side]
                wins[rid] = wins.get(rid, 0) + 1
                per_world[wid][rid] = per_world[wid].get(rid, 0) + 1
            elif w_side == "tie":
                ties += 1
                per_world[wid]["tie"] += 1

            # Optional per-criterion 1..5 scores: {left: {criterion: num}, right: {criterion: num}}
            side_scores = v.get("scores") or {}
            for side in ("left", "right"):
                rid = pair["key"][side]
                for crit, val in (side_scores.get(side) or {}).items():
                    if crit in rubric_totals.get(rid, {}) and isinstance(val, (int, float)):
                        rubric_totals[rid][crit].append(float(val))

    total_votes = sum(wins.values()) + ties
    summary = {
        "total_votes": total_votes,
        "ties": ties,
        "runs": {},
        "per_world": per_world,
    }
    for rid in run_ids:
        w = wins.get(rid, 0)
        win_rate = round((w + 0.5 * ties) / total_votes, 4) if total_votes else 0.0
        crit_avg = {
            crit: round(sum(vals) / len(vals), 2) if vals else None
            for crit, vals in rubric_totals[rid].items()
        }
        summary["runs"][rid] = {
            "label": manifest["runs"][rid]["label"],
            "wins": w,
            "win_rate": win_rate,
            "rubric_mean": crit_avg,
        }
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_idx = sub.add_parser("index", help="Build runs/index.json for the gallery viewer")
    p_idx.add_argument("--root", default=str(ROOT))

    p_man = sub.add_parser("manifest", help="Generate a blind A/B pairwise manifest")
    p_man.add_argument("run_a")
    p_man.add_argument("run_b")
    p_man.add_argument("--seed", type=int, default=42)
    p_man.add_argument("--out", required=True)

    p_score = sub.add_parser("score", help="Score ballot JSON files against a manifest")
    p_score.add_argument("manifest")
    p_score.add_argument("ballots", nargs="+")

    args = ap.parse_args()
    if args.cmd == "index":
        out, payload = build_runs_index(args.root)
        print(f"Wrote {out} ({len(payload['runs'])} runs indexed)")
        for r in payload["runs"]:
            ps = r.get("prompt_style", "standard")
            ps_part = f" · prompts={ps}" if ps != "standard" else ""
            print(f"  - {r['id']} ({r['label']}) · {r['world_count']} worlds · mode={r['mode']}{ps_part} · {r['path']}")
    elif args.cmd == "manifest":
        m = create_manifest(args.run_a, args.run_b, seed=args.seed, out_path=args.out)
        print(f"Wrote blind manifest {args.out} ({len(m['pairs'])} randomized pairs, seed={args.seed})")
    elif args.cmd == "score":
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        ballots = [json.loads(Path(b).read_text(encoding="utf-8")) for b in args.ballots]
        summary = score_ballots(manifest, ballots)
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

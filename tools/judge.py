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

    cat_ids = [w["id"] for w in catalog.load_catalog(ROOT).get("worlds", [])]
    built_worlds = [wid for wid in cat_ids if (run_dir / wid / "index.html").is_file()]
    if not built_worlds and not stats:
        return None

    totals = stats.get("totals", {})
    return {
        "id": stats.get("run") or run_cfg.get("run") or run_dir.name,
        "label": catalog.resolve_export_model(stats, fallback=catalog.resolve_export_model(run_cfg, fallback=run_dir.name)),
        "path": rel_prefix,
        "hardware": stats.get("hardware") or run_cfg.get("hardware") or "",
        "mode": stats.get("mode") or run_cfg.get("mode") or ("studio" if (run_dir / "src").is_dir() else "scratch"),
        "prompt_style": stats.get("prompt_style") or run_cfg.get("prompt_style") or catalog.DEFAULT_PROMPT_STYLE,
        "world_count": len(built_worlds) or len(stats.get("scenes", [])),
        "parallel_agents": stats.get("parallel_agents") or run_cfg.get("parallel_agents") or len(built_worlds),
        "worlds": built_worlds,
        "has_stats": stats_path.is_file(),
        "has_contact_sheet": (run_dir / "contact-sheet.png").is_file() or (run_dir / "contact-sheet.webp").is_file(),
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

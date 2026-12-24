"""Assemble authored voxel scenes into self-contained single-file HTML worlds."""

import sys
import time
from pathlib import Path

import build_log
import catalog

ROOT = Path(__file__).resolve().parents[1]
root = ROOT  # Legacy alias used by prepare_run.py and test_build_log.py
SRC = ROOT / "src"
SRC_ANIM = ROOT / "src-anim"
SRC_BITMAP = ROOT / "src-bitmap"
SRC_ISO = ROOT / "src-iso"
RUN = catalog.load_run_config(ROOT)
WORLDS = catalog.world_tuples(ROOT)
worlds = [(wid, title) for _, wid, title in WORLDS]


def _resolve_src_dir(base_root, run_cfg=None):
    candidate = Path(base_root) / "src"
    if (candidate / "frame.html").is_file():
        return candidate
    if catalog.is_animation_world(run_cfg=run_cfg) and (SRC_ANIM / "frame.html").is_file():
        return SRC_ANIM
    if catalog.is_iso_world(run_cfg=run_cfg) and (SRC_ISO / "frame.html").is_file():
        return SRC_ISO
    if catalog.is_bitmap_world(run_cfg=run_cfg) and (SRC_BITMAP / "frame.html").is_file():
        return SRC_BITMAP
    return SRC


def _active_world_tuples(base_root):
    if Path(base_root) == ROOT:
        return catalog.world_tuples(ROOT)
    # In isolated test/temp directories, discover worlds from worlds.json/run.json or existing prompt.md dirs
    found = catalog.world_tuples(base_root)
    if found:
        return found
    return [(f"{i:02d}", wid, title) for i, (wid, title) in enumerate(worlds, 1)]


def build(only=None, quiet=False):
    base_root = Path(root)
    run_cfg = catalog.load_run_config(base_root) or RUN
    src_dir = _resolve_src_dir(base_root, run_cfg=run_cfg)
    world_list = _active_world_tuples(base_root)
    if not world_list:
        raise ValueError("No worlds configured to build")
    template = (src_dir / "frame.html").read_text(encoding="utf-8")
    engine = (src_dir / "engine.js").read_text(encoding="utf-8")
    controls = (src_dir / "controls.js").read_text(encoding="utf-8")
    real_model = catalog.resolve_effective_run_model(run_cfg, fallback=str(run_cfg.get("model") or "").strip())
    explicit_export = str(run_cfg.get("export_model") or "").strip()
    display_model = explicit_export or real_model
    effort_level = catalog.resolve_run_effort(run_cfg, fallback_model=real_model)
    specs_by_id = {
        sp["id"]: sp
        for sp in (run_cfg.get("world_specs") or run_cfg.get("scenario_specs") or [])
        if isinstance(sp, dict) and sp.get("id")
    }
    built = []
    for index, name, title in world_list:
        if only and name not in only:
            continue
        art_path = src_dir / f"{name}.js"
        if not art_path.is_file():
            art_path = SRC / f"{name}.js"
        if not art_path.is_file():
            if not quiet:
                print(f"  skip {name}: src/{name}.js not written yet")
            continue
        t0 = time.time()
        art = art_path.read_text(encoding="utf-8")
        spec = specs_by_id.get(name) or {}
        lane_model = explicit_export or str(spec.get("model") or "").strip() or display_model
        lane_effort = str(spec.get("thinking") or "").strip() or effort_level
        model_badge = catalog.format_model_badge_html(lane_model, lane_effort)
        html = (
            template.replace("%%TITLE%%", title)
            .replace("%%INDEX%%", index)
            .replace("%%MODEL_BADGE%%", model_badge)
            .replace("%%ENGINE%%", engine)
            .replace("%%ART%%", art)
            .replace("%%CONTROLS%%", controls)
        )
        out_dir = base_root / name
        out_dir.mkdir(exist_ok=True)
        target = out_dir / "index.html"
        before = target.read_bytes() if target.is_file() else None
        after = html.encode("utf-8")
        with build_log.step("build", name) as fields:
            target.write_bytes(after)
            if fields is not None and (base_root / name / "prompt.md").is_file():
                fields.update(build_log.build_details(name, before, after, root=base_root))
        built.append(name)
        if not quiet:
            print(f"  built {name}: {len(after):,} bytes in {time.time()-t0:.2f}s")
    if not quiet:
        model_label = catalog.resolve_export_model(run_cfg, fallback="unknown model")
        print(f"Built {len(built)}/{len(world_list)} worlds for {model_label}")
    return built


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    only = set(args) or None
    build(only)

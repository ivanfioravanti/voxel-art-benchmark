"""Render hero + viewpoint previews for one or more worlds in headless Chromium.

Usage:
  .venv/bin/python tools/preview.py medieval-castle
  .venv/bin/python tools/preview.py --t 2.5 --width 1600 --height 900 pirate-cove
Outputs: .captures/agents/<scene>/{hero.png, hero.jpg, shot*.png, strip.jpg, metrics.json}
"""

import argparse
import base64
import io
import json
import os
import sys
import time
from pathlib import Path

from PIL import Image, ImageStat

import browserlib
import catalog
from build import build

ROOT = Path(__file__).resolve().parents[1]


def get_max_passes(root=ROOT):
    """Return configured positive integer max_passes from run.json or VOXEL_MAX_PASSES, else None."""
    try:
        cfg = catalog.load_run_config(root) or {}
        budget = cfg.get("budget") if isinstance(cfg.get("budget"), dict) else {}
        val = budget.get("max_passes")
        if val is not None and int(val) > 0:
            return int(val)
    except Exception:
        pass
    env_val = os.environ.get("VOXEL_MAX_PASSES", "").strip()
    if env_val.isdigit() and int(env_val) > 0:
        return int(env_val)
    return None


def _pass_counter_path(name, root=ROOT, out=None):
    base = Path(out) if out else Path(root) / ".captures" / "agents" / name
    return base / "preview-passes.json"


def read_preview_passes(name, root=ROOT, out=None):
    path = _pass_counter_path(name, root=root, out=out)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return max(0, int(data.get("used", 0)))
    except Exception:
        return 0


def check_and_record_preview_pass(name, root=ROOT, out=None, max_passes=None, ignore_budget=False):
    """Check whether <name> still has preview budget. If allowed, increments and persists count.

    Returns (allowed: bool, used_after: int, limit: int | None).
    """
    limit = None if ignore_budget else (max_passes if max_passes is not None else get_max_passes(root))
    used = read_preview_passes(name, root=root, out=out)
    if limit is not None and used >= limit:
        return False, used, limit
    new_used = used + 1
    path = _pass_counter_path(name, root=root, out=out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"scene": name, "used": new_used, "max_passes": limit}, indent=2) + "\n",
        encoding="utf-8",
    )
    return True, new_used, limit


def decode(data_url):
    return Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGB")


def capture_scene(b, url, name, title, t=2.0, width=1600, height=900, out=None):
    out = Path(out) if out else ROOT / ".captures" / "agents" / name
    out.mkdir(parents=True, exist_ok=True)
    page = browserlib.new_page(b, width, height)
    started = time.time()
    page.goto(f"{url}/{name}/index.html?capture", wait_until="load")
    page.wait_for_function("window.world && window.world.ready === true", timeout=45000)
    page.wait_for_timeout(150)
    load_ms = (time.time() - started) * 1000
    count = page.evaluate("world.count")
    hero = page.evaluate("world.hero")
    shots = page.evaluate("world.shots")
    frames = []
    t0 = time.time()
    hero_img = decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t, hero]))
    render_ms = (time.time() - t0) * 1000
    frames.append(("hero", hero_img))
    for i, cam in enumerate(shots[:3], 1):
        img = decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t, cam]))
        frames.append((f"shot{i}", img))
    errors = list(page._voxel_errors)
    meta = page.evaluate("({title:world.meta.title, subtitle:world.meta.subtitle, features:world.meta.features, accent:world.meta.accent})")
    page.close()

    for label, img in frames:
        img.save(out / f"{label}.png")
    hero_img.resize((1280, 720), Image.Resampling.LANCZOS).save(out / "hero.jpg", quality=93)
    strip = Image.new("RGB", (1920, 1080), "#080b12")
    for j, (_, img) in enumerate(frames[:4]):
        strip.paste(img.resize((960, 540), Image.Resampling.LANCZOS), ((j % 2) * 960, (j // 2) * 540))
    strip.save(out / "strip.jpg", quality=92)

    stats = [round(float(max(ImageStat.Stat(img.convert("RGB")).stddev)), 2) for _, img in frames]
    blank = [label for (label, img), sd in zip(frames, stats) if sd < 9]
    report = {
        "scene": name,
        "title": title,
        "count": count,
        "browser_errors": errors,
        "console_error_count": len(errors),
        "blank_frames": blank,
        "frame_stddev": dict(zip([f[0] for f in frames], stats)),
        "load_ms": round(load_ms),
        "capture_ms": round(render_ms),
        "t": t,
        "frames": [f[0] for f in frames],
        "meta": meta,
        "out": str(out),
    }
    (out / "metrics.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenes", nargs="*")
    ap.add_argument("--t", type=float, default=2.0)
    ap.add_argument("--width", type=int, default=1600)
    ap.add_argument("--height", type=int, default=900)
    ap.add_argument("--out", default=None)
    ap.add_argument("--ignore-budget", action="store_true", help="Bypass budget.max_passes enforcement")
    args = ap.parse_args()
    tuples = catalog.world_tuples(ROOT)
    order = [name for _, name, _ in tuples]
    if args.scenes:
        ids = []
        for s in args.scenes:
            if s.isdigit() and 1 <= int(s) <= len(order):
                ids.append(order[int(s) - 1])
            elif s in order:
                ids.append(s)
            else:
                raise SystemExit(f"Unknown scene: {s}")
    else:
        ids = order

    max_passes = None if args.ignore_budget else get_max_passes(ROOT)
    allowed_ids = []
    pass_info = {}
    for name in ids:
        allowed, used, limit = check_and_record_preview_pass(
            name,
            root=ROOT,
            out=args.out,
            max_passes=max_passes,
            ignore_budget=args.ignore_budget,
        )
        if not allowed:
            print(
                f"[{name}] PREVIEW BUDGET REACHED ({used}/{limit} passes used) — skipping render.\n"
                f"   Do NOT run tools/preview.py again or make further polish loops.\n"
                f"   Run `python3 tools/verify.py {name}`, save `.captures/agents/{name}/timing.json`, and finish immediately.",
                flush=True,
            )
            continue
        allowed_ids.append(name)
        pass_info[name] = (used, limit)

    if not allowed_ids:
        sys.exit(0)

    build(set(allowed_ids))
    titles = {name: title for _, name, title in tuples}
    ok = True
    with browserlib.browser() as (b, url):
        for name in allowed_ids:
            try:
                rep = capture_scene(b, url, name, titles.get(name, name), t=args.t, width=args.width, height=args.height, out=args.out)
            except Exception as exc:
                ok = False
                print(f"[{name}] PREVIEW FAILED: {type(exc).__name__}: {exc}", flush=True)
                continue
            status = "OK" if not rep["browser_errors"] and not rep["blank_frames"] else "ISSUES"
            if status != "OK":
                ok = False
            used, limit = pass_info[name]
            if limit is not None:
                rem = max(0, limit - used)
                budget_tag = (
                    f" · pass {used}/{limit} (FINAL PASS — run tools/verify.py {name} next and finish)"
                    if rem == 0
                    else f" · pass {used}/{limit} ({rem} left)"
                )
            else:
                budget_tag = f" · pass {used}"
            print(
                f"[{name}] {status} · {rep['count']:,} voxels · {len(rep['frames'])} views · load {rep['load_ms']}ms · render {rep['capture_ms']}ms{budget_tag}",
                flush=True,
            )
            for e in rep["browser_errors"][:8]:
                print("   ERROR:", e[:600], flush=True)
            if rep["blank_frames"]:
                print("   BLANK:", rep["blank_frames"], flush=True)
            print(f"   -> {rep['out']}/strip.jpg", flush=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

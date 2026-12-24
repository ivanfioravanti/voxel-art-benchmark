"""Render hero + viewpoint previews for one or more worlds in headless Chromium.

Supports all three benchmark modes (`fixed-engine`, `studio`, and `scratch`).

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


def _maybe_build(scene_ids, root=ROOT):
    root = Path(root)
    if (root / "src" / "frame.html").is_file() and (root / "tools" / "build.py").is_file():
        from build import build
        build(set(scene_ids))


def _screenshot_img(page):
    raw = page.screenshot(type="png")
    return Image.open(io.BytesIO(raw)).convert("RGB")


def capture_scene(b, url, name, title, t=2.0, width=1600, height=900, out=None, root=ROOT):
    out = Path(out) if out else Path(root) / ".captures" / "agents" / name
    out.mkdir(parents=True, exist_ok=True)
    page = browserlib.new_page(b, width, height)
    started = time.time()
    page.goto(f"{url}/{name}/index.html?capture", wait_until="load")
    page.wait_for_function(
        """() => Boolean(
          (window.world && window.world.ready === true) ||
          (window.__VOXEL_ANIM__ && window.__VOXEL_ANIM__.ready === true) ||
          (window.__VOXEL_BENCH__ && window.__VOXEL_BENCH__.ready === true) ||
          (window.__POLY_BENCH__ && window.__POLY_BENCH__.ready === true) ||
          document.querySelector('canvas') ||
          document.querySelector('svg')
        )""",
        timeout=45000,
    )
    page.wait_for_timeout(200)
    load_ms = (time.time() - started) * 1000

    has_engine_capture = page.evaluate(
        "() => Boolean(window.world && window.world.ready === true && typeof window.world.capture === 'function' && Array.isArray(window.world.hero))"
    )
    frames = []
    t0 = time.time()
    if has_engine_capture:
        count = page.evaluate("world.count")
        hero = page.evaluate("world.hero")
        shots = page.evaluate("world.shots") or []
        hero_img = decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t, hero]))
        frames.append(("hero", hero_img))
        for i, cam in enumerate(shots[:3], 1):
            img = decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t, cam]))
            frames.append((f"shot{i}", img))
        meta = page.evaluate(
            "({title:world.meta && world.meta.title, subtitle:world.meta && world.meta.subtitle, features:(world.meta && world.meta.features) || [], accent:(world.meta && world.meta.accent) || '#f5cd7e'})"
        )
    else:
        # Scratch / generic HTML scene: hide HUD if hook exists, capture hero + up to 3 viewpoints
        page.evaluate(
            """() => {
              const vb = window.__VOXEL_BENCH__ || {};
              const pb = window.__POLY_BENCH__ || {};
              const va = window.__VOXEL_ANIM__ || {};
              const w = window.world || {};
              for (const h of [va, vb, pb, w]) {
                try { if (typeof h.setHudVisible === 'function') h.setHudVisible(false); } catch (_) {}
              }
            }"""
        )
        page.wait_for_timeout(180)
        info = page.evaluate(
            """() => {
              const vb = window.__VOXEL_BENCH__ || {};
              const pb = window.__POLY_BENCH__ || {};
              const va = window.__VOXEL_ANIM__ || {};
              const w = window.world || {};
              const m = (va.meta && typeof va.meta === 'object') ? va.meta
                : ((vb.meta && typeof vb.meta === 'object') ? vb.meta
                  : ((pb.meta && typeof pb.meta === 'object') ? pb.meta
                    : ((w.meta && typeof w.meta === 'object') ? w.meta : {})));
              const shots = Array.isArray(vb.shots) ? vb.shots
                : (Array.isArray(pb.shots) ? pb.shots : (Array.isArray(w.shots) ? w.shots : []));
              const hasSetShot = typeof vb.setShot === 'function' || typeof pb.setShot === 'function' || typeof w.setShot === 'function';
              const count = Number(va.count || vb.count || pb.count || w.count || 0) || 0;
              return { count, shotCount: shots.length, hasSetShot, meta: m };
            }"""
        )
        count = int(info.get("count") or 0)
        raw_meta = info.get("meta") or {}
        meta = {
            "title": raw_meta.get("title") or title,
            "subtitle": raw_meta.get("subtitle") or "",
            "features": raw_meta.get("features") or [],
            "accent": raw_meta.get("accent") or "#f5cd7e",
        }
        hero_img = _screenshot_img(page)
        frames.append(("hero", hero_img))
        if info.get("hasSetShot") and info.get("shotCount", 0) > 1:
            for i in range(1, min(4, info["shotCount"])):
                page.evaluate(
                    """(idx) => {
                      const vb = window.__VOXEL_BENCH__ || {};
                      const w = window.world || {};
                      try {
                        if (typeof vb.setShot === 'function') vb.setShot(idx);
                        else if (typeof w.setShot === 'function') w.setShot(idx);
                      } catch (_) {}
                    }""",
                    i,
                )
                page.wait_for_timeout(240)
                frames.append((f"shot{i}", _screenshot_img(page)))
        else:
            # Gentle orbit drags so even hookless scratch scenes get a multi-angle review strip
            cx, cy = width * 0.5, height * 0.5
            for i, (dx, dy) in enumerate(((260, -20), (260, -70), (260, 40)), 1):
                try:
                    page.mouse.move(cx, cy)
                    page.mouse.down()
                    page.mouse.move(cx + dx, cy + dy, steps=8)
                    page.mouse.up()
                    page.wait_for_timeout(200)
                    frames.append((f"shot{i}", _screenshot_img(page)))
                except Exception:
                    break
    render_ms = (time.time() - t0) * 1000
    errors = list(page._voxel_errors)
    page.close()

    for label, img in frames:
        img.save(out / f"{label}.png")
    hero_img.resize((1280, 720), Image.Resampling.LANCZOS).save(out / "hero.jpg", quality=85, optimize=True)
    strip = Image.new("RGB", (1600, 900), "#080b12")
    for j, (_, img) in enumerate(frames[:4]):
        strip.paste(img.resize((800, 450), Image.Resampling.LANCZOS), ((j % 2) * 800, (j // 2) * 450))
    strip.save(out / "strip.jpg", quality=82, optimize=True)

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

    _maybe_build(allowed_ids, root=ROOT)
    titles = {name: title for _, name, title in tuples}
    ok = True
    with browserlib.browser(directory=ROOT) as (b, url):
        for name in allowed_ids:
            if not (ROOT / name / "index.html").is_file():
                ok = False
                print(f"[{name}] PREVIEW FAILED: missing {name}/index.html", flush=True)
                continue
            try:
                rep = capture_scene(b, url, name, titles.get(name, name), t=args.t, width=args.width, height=args.height, out=args.out, root=ROOT)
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
            print(f"   -> {rep['out']}/strip.jpg (compact 4-view strip) and {rep['out']}/hero.jpg (inspect these JPEGs, not hero.png)", flush=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

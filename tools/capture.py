"""Capture clean 1920x1080 hero stills + scene metadata for every configured world.

Supports all three benchmark modes automatically:
  1. Studio / fixed-engine (`window.world.capture`)
  2. Scratch with benchmark hook (`window.__VOXEL_BENCH__`)
  3. Generic scratch fallback (any single-file HTML canvas scene)

Usage:
  .venv/bin/python tools/capture.py [scene_id_or_number ...] [--shots] [--t 2.0] [--root DIR]

Outputs:
  .captures/heroes/<scene>.png        (1920x1080 clean hero)
  .captures/heroes/<scene>.jpg        (quality 94)
  .captures/heroes/<scene>-strip.jpg  (when --shots)
  .captures/run/scene_meta.json       (merged metadata + voxel counts + errors)
"""

import argparse
import base64
import io
import json
import sys
import time
from pathlib import Path

from PIL import Image, ImageStat

import browserlib
import catalog

ROOT = Path(__file__).resolve().parents[1]


def decode(data_url):
    return Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGB")


def resolve_selectors(args, root=ROOT):
    tuples = catalog.world_tuples(root)
    order = [wid for _, wid, _ in tuples]
    if not args:
        return []
    out = []
    for a in args:
        if a.isdigit() and 1 <= int(a) <= len(order):
            out.append(order[int(a) - 1])
        elif a in order:
            out.append(a)
        else:
            raise SystemExit(f"Unknown scene selector: {a}")
    return out


def _available_scene_ids(selected, root):
    root = Path(root)
    has_shared_frame = (root / "src" / "frame.html").is_file() and (root / "tools" / "build.py").is_file()
    if has_shared_frame and root.resolve() == ROOT.resolve():
        try:
            from build import build
            built = build(set(selected) if selected else None, quiet=False)
            return [i for i in selected if i in built] if selected else built
        except Exception:
            pass
    order = [wid for _, wid, _ in catalog.world_tuples(root)]
    targets = [i for i in selected if i in order] if selected else order
    return [wid for wid in targets if (root / wid / "index.html").is_file()]


def _detect_api(page):
    return page.evaluate(
        """() => {
          if (window.world && typeof window.world.capture === 'function') return 'world';
          if (window.__VOXEL_ANIM__) return 'anim';
          if (window.__VOXEL_BENCH__) return 'bench';
          if (window.__POLY_BENCH__) return 'poly';
          return 'generic';
        }"""
    )


def _hide_hud(page):
    page.evaluate(
        """() => {
          for (const h of [window.__VOXEL_ANIM__, window.__VOXEL_BENCH__, window.__POLY_BENCH__, window.world]) {
            try { if (h && typeof h.setHudVisible === 'function') h.setHudVisible(false); } catch (_) {}
          }
        }"""
    )


def _catalog_world_info(root):
    by_id = {}
    for w in catalog.all_catalog_worlds(catalog.load_catalog(root)):
        by_id[w["id"]] = w
    return by_id


def capture(ids, make_strips=False, t=2.0, width=1920, height=1080, root=ROOT):
    root = Path(root).resolve()
    heroes_dir = root / ".captures" / "heroes"
    meta_path = root / ".captures" / "run" / "scene_meta.json"
    selected = resolve_selectors(ids, root=root)
    ids = _available_scene_ids(selected, root=root)
    run_cfg = catalog.load_run_config(root)
    active_by_id = {w["id"]: w for w in catalog.active_worlds(root)}
    titles = {name: title for _, name, title in catalog.world_tuples(root)}
    cat_by_id = _catalog_world_info(root)
    heroes_dir.mkdir(parents=True, exist_ok=True)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    ok = True
    with browserlib.browser(directory=root) as (b, url):
        for name in ids:
            is_anim = catalog.is_animation_world(active_by_id.get(name), run_cfg)
            page = browserlib.new_page(b, width, height)
            try:
                t0 = time.time()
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
                page.wait_for_timeout(300)
                api = _detect_api(page)

                if api == "world":
                    info = page.evaluate(
                        """(t) => ({
                          count: world.count,
                          hero: world.hero,
                          shots: world.shots,
                          meta: {
                            title: world.meta && world.meta.title,
                            subtitle: world.meta && world.meta.subtitle,
                            features: (world.meta && world.meta.features) || [],
                            accent: (world.meta && world.meta.accent) || '#f2c777',
                            shotLabels: (world.meta && world.meta.shotLabels) || [],
                          },
                          settings: { fov: world.settings && world.settings.fov },
                          state: typeof world.state === 'function' ? world.state() : {},
                          webglError: typeof world.webglError === 'function' ? world.webglError() : 0,
                        })""",
                        t,
                    )
                    hero = decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t, info["hero"]]))
                    if hero.size != (width, height):
                        raise AssertionError(f"unexpected capture size {hero.size}")
                    sd = max(ImageStat.Stat(hero).stddev)
                    if sd < 9:
                        raise AssertionError(f"hero frame is blank (stddev {sd:.2f})")
                    hero.save(heroes_dir / f"{name}.png")
                    hero.resize((1600, 900), Image.Resampling.LANCZOS).save(heroes_dir / f"{name}.jpg", quality=94)
                    # Capture 2 additional distinct views for animated 3-frame contact-sheet.gif
                    extra_frames = []
                    if is_anim:
                        for bt in (t + 2.4, t + 5.2):
                            extra_frames.append(decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [bt, info["hero"]])))
                    else:
                        cam_shots = list(info.get("shots") or [])
                        hero_cam = list(info["hero"]) if isinstance(info.get("hero"), list) else None
                        alt_cams = cam_shots[:2]
                        if len(alt_cams) < 2 and hero_cam and len(hero_cam) >= 6:
                            for yaw_off in (45, -45):
                                if len(alt_cams) >= 2:
                                    break
                                rot_cam = list(hero_cam)
                                rot_cam[4] = (float(rot_cam[4]) + yaw_off) % 360.0
                                alt_cams.append(rot_cam)
                        for ci, cam in enumerate(alt_cams[:2], 1):
                            extra_frames.append(
                                decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t + ci * 1.4, cam]))
                            )
                    for fi, fimg in enumerate(extra_frames[:2], 2):
                        fimg.resize((1600, 900), Image.Resampling.LANCZOS).save(heroes_dir / f"{name}-f{fi}.jpg", quality=92)
                    if make_strips:
                        frames = [hero] + extra_frames
                        if len(frames) < 4:
                            if is_anim:
                                frames.append(decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t + 7.5, info["hero"]])))
                            elif len(info.get("shots") or []) >= 3:
                                frames.append(decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t, info["shots"][2]])))
                        strip = Image.new("RGB", (1920, 1080), "#080b12")
                        for j, img in enumerate(frames[:4]):
                            strip.paste(img.resize((960, 540), Image.Resampling.LANCZOS), ((j % 2) * 960, (j // 2) * 540))
                        strip.save(heroes_dir / f"{name}-strip.jpg", quality=92)
                else:
                    _hide_hud(page)
                    page.wait_for_timeout(200)
                    raw_info = page.evaluate(
                        """() => {
                          const va = window.__VOXEL_ANIM__ || {};
                          const vb = window.__VOXEL_BENCH__ || {};
                          const pb = window.__POLY_BENCH__ || {};
                          const w = window.world || {};
                          const m = (va.meta && typeof va.meta === 'object') ? va.meta
                            : ((vb.meta && typeof vb.meta === 'object') ? vb.meta
                              : ((pb.meta && typeof pb.meta === 'object') ? pb.meta
                                : ((w.meta && typeof w.meta === 'object') ? w.meta : {})));
                          const shots = Array.isArray(va.shots) ? va.shots
                            : (Array.isArray(vb.shots) ? vb.shots
                              : (Array.isArray(pb.shots) ? pb.shots
                                : (Array.isArray(w.shots) ? w.shots : [])));
                          const count = Number(va.count || vb.count || pb.count || w.count || 0) || 0;
                          return {
                            count,
                            shots,
                            duration: Number(va.duration || 8) || 8,
                            hasSetTime: typeof va.setTime === 'function',
                            hasSetShot: typeof vb.setShot === 'function' || typeof pb.setShot === 'function' || typeof w.setShot === 'function',
                            meta: {
                              title: m.title || '',
                              subtitle: m.subtitle || '',
                              features: Array.isArray(m.features) ? m.features : [],
                              accent: m.accent || '#f2c777',
                              shotLabels: Array.isArray(m.shotLabels) ? m.shotLabels
                                : shots.map((s) => (typeof s === 'string' ? s : (s && (s.label || s.name)) || '')).filter(Boolean),
                            },
                          };
                        }"""
                    )
                    cw = cat_by_id.get(name, {})
                    meta_obj = raw_info["meta"]
                    if not meta_obj.get("title"):
                        meta_obj["title"] = titles.get(name, name)
                    if not meta_obj.get("subtitle") and cw.get("desc"):
                        meta_obj["subtitle"] = cw["desc"]
                    info = {
                        "count": int(raw_info.get("count") or 0),
                        "hero": None,
                        "shots": raw_info.get("shots") or [],
                        "meta": meta_obj,
                        "settings": {"fov": None},
                        "webglError": 0,
                    }
                    hero = Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB")
                    if hero.size != (width, height):
                        hero = hero.resize((width, height), Image.Resampling.LANCZOS)
                    sd = max(ImageStat.Stat(hero).stddev)
                    if sd < 9:
                        raise AssertionError(f"hero frame is blank (stddev {sd:.2f})")
                    hero.save(heroes_dir / f"{name}.png")
                    hero.resize((1600, 900), Image.Resampling.LANCZOS).save(heroes_dir / f"{name}.jpg", quality=94)
                    # Capture 2 additional distinct views/moments for animated 3-frame contact-sheet.gif
                    extra_frames = []
                    n_shots = len(info["shots"])
                    if is_anim or raw_info.get("hasSetTime"):
                        if raw_info.get("hasSetTime"):
                            dur = float(raw_info.get("duration") or 8.0)
                            for frac in (0.45, 0.80):
                                page.evaluate("(ts) => window.__VOXEL_ANIM__.setTime(ts)", round(dur * frac, 2))
                                page.wait_for_timeout(140)
                                extra_frames.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"))
                        else:
                            for _ in range(2):
                                page.wait_for_timeout(850)
                                extra_frames.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"))
                    elif raw_info.get("hasSetShot") and n_shots > 1:
                        for idx in (1, 2 % n_shots if n_shots >= 2 else 1):
                            page.evaluate(
                                """(i) => {
                                  const vb = window.__VOXEL_BENCH__;
                                  const pb = window.__POLY_BENCH__;
                                  const w = window.world;
                                  if (vb && typeof vb.setShot === 'function') vb.setShot(i);
                                  else if (pb && typeof pb.setShot === 'function') pb.setShot(i);
                                  else if (w && typeof w.setShot === 'function') w.setShot(i);
                                }""",
                                idx,
                            )
                            page.wait_for_timeout(260)
                            extra_frames.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"))
                        page.evaluate(
                            """() => {
                              const vb = window.__VOXEL_BENCH__;
                              const pb = window.__POLY_BENCH__;
                              const w = window.world;
                              if (vb && typeof vb.setShot === 'function') vb.setShot(0);
                              else if (pb && typeof pb.setShot === 'function') pb.setShot(0);
                              else if (w && typeof w.setShot === 'function') w.setShot(0);
                            }"""
                        )
                    else:
                        has_webgl = bool(
                            page.evaluate(
                                """() => {
                                  const c = document.querySelector('canvas');
                                  if (!c) return false;
                                  try {
                                    return Boolean(c.getContext('webgl2') || c.getContext('webgl'));
                                  } catch (_) { return false; }
                                }"""
                            )
                        )
                        canvas_loc = page.locator("canvas")
                        cbox = canvas_loc.first.bounding_box() if (has_webgl and canvas_loc.count() > 0) else None
                        for drag_dx in (190, -360):
                            if cbox:
                                cx = cbox["x"] + cbox["width"] * 0.5
                                cy = cbox["y"] + cbox["height"] * 0.5
                                page.mouse.move(cx, cy)
                                page.mouse.down()
                                page.mouse.move(cx + drag_dx, cy - 18, steps=8)
                                page.mouse.up()
                                page.wait_for_timeout(420)
                            else:
                                page.wait_for_timeout(950)
                            extra_frames.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"))
                    for fi, fimg in enumerate(extra_frames[:2], 2):
                        fimg.resize((1600, 900), Image.Resampling.LANCZOS).save(heroes_dir / f"{name}-f{fi}.jpg", quality=92)
                    if make_strips:
                        frames = [hero] + extra_frames
                        if len(frames) < 4:
                            if raw_info.get("hasSetShot") and n_shots >= 4:
                                page.evaluate(
                                    """() => {
                                      const vb = window.__VOXEL_BENCH__;
                                      const pb = window.__POLY_BENCH__;
                                      const w = window.world;
                                      if (vb && typeof vb.setShot === 'function') vb.setShot(3);
                                      else if (pb && typeof pb.setShot === 'function') pb.setShot(3);
                                      else if (w && typeof w.setShot === 'function') w.setShot(3);
                                    }"""
                                )
                                page.wait_for_timeout(250)
                                frames.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"))
                            else:
                                page.wait_for_timeout(650)
                                frames.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"))
                        strip = Image.new("RGB", (1920, 1080), "#080b12")
                        for j, img in enumerate(frames[:4]):
                            strip.paste(img.resize((960, 540), Image.Resampling.LANCZOS), ((j % 2) * 960, (j // 2) * 540))
                        strip.save(heroes_dir / f"{name}-strip.jpg", quality=92)

                errors = list(page._voxel_errors)
                if errors:
                    raise AssertionError("; ".join(errors[:3]))
                meta[name] = {
                    "name": name,
                    "title": titles.get(name, name),
                    "api": api,
                    "count": info["count"],
                    "meta": info["meta"],
                    "hero": info["hero"],
                    "shots": info["shots"],
                    "fov": (info.get("settings") or {}).get("fov"),
                    "webglError": info.get("webglError", 0),
                    "browser_errors": len(errors),
                    "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "capture_ms": round((time.time() - t0) * 1000),
                }
                meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
                print(
                    f"[{name}] OK ({api}) · {info['count']:,} voxels · {meta[name]['capture_ms']}ms · {heroes_dir / (name + '.jpg')}",
                    flush=True,
                )
            except Exception as exc:
                ok = False
                print(f"[{name}] FAILED: {type(exc).__name__}: {exc}", flush=True)
                for e in getattr(page, "_voxel_errors", [])[:5]:
                    print("   ERROR:", e[:500], flush=True)
            finally:
                page.close()
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scenes", nargs="*", help="scene numbers (1-N) or ids")
    ap.add_argument("--shots", action="store_true", help="also capture 2x2 multi-shot strip")
    ap.add_argument("--t", type=float, default=2.0, help="render timestamp for world.capture")
    ap.add_argument("--root", default=str(ROOT), help="run directory root")
    args = ap.parse_args()
    ok = capture(args.scenes, make_strips=args.shots, t=args.t, root=args.root)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

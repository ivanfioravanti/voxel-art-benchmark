"""Verify every configured world over HTTP & file URLs: controls, multi-shot framing, FPS, load time, offline & portrait.

Supports three scene APIs automatically:
  1. Studio / fixed-engine (`window.world`)
  2. Engine-agnostic benchmark hook (`window.__VOXEL_BENCH__`)
  3. Generic scratch fallback (any Three.js / WebGL / WebGPU / Canvas single-file HTML)

Usage:
  .venv/bin/python tools/verify.py                 # all configured worlds
  .venv/bin/python tools/verify.py medieval-castle # one scene (or 1-based number)
  .venv/bin/python tools/verify.py --gallery       # gallery + cards
  .venv/bin/python tools/verify.py --no-build      # verify existing HTML without rebuilding
  .venv/bin/python tools/verify.py --min-fps 15    # enforce minimum median FPS
"""

import argparse
import base64
import io
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageStat

import browserlib
import catalog

try:
    from build import build
except ImportError:
    build = None

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MIN_PAIR_DELTA = 0.35
DEFAULT_MIN_SPAN_DELTA = 0.65
DEFAULT_MIN_CHANGED_FRACTION = 0.0025
DEFAULT_PIXEL_DIFF_THRESHOLD = 8.0


def decode(data_url):
    return Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGB")


def image_quality_metrics(image):
    arr = np.asarray(image.convert("RGB"), dtype=np.float32)
    sd = float(max(ImageStat.Stat(image.convert("RGB")).stddev))
    # Quantize to 16-level buckets to detect camera stuck inside a flat wall/box
    q = (arr.astype(np.uint8) >> 4)
    packed = (q[:, :, 0].astype(np.int32) << 8) | (q[:, :, 1].astype(np.int32) << 4) | q[:, :, 2].astype(np.int32)
    _, counts = np.unique(packed, return_counts=True)
    dominant_share = float(counts.max() / packed.size)
    # Spatial edge energy (mean abs diff between adjacent pixels)
    dx = np.abs(arr[:, 1:, :] - arr[:, :-1, :]).mean()
    dy = np.abs(arr[1:, :, :] - arr[:-1, :, :]).mean()
    edge_energy = float((dx + dy) * 0.5)
    return {
        "stddev": round(sd, 2),
        "dominant_color_share": round(dominant_share, 4),
        "edge_energy": round(edge_energy, 2),
    }


def assert_unobstructed(image, label=""):
    m = image_quality_metrics(image)
    assert m["stddev"] > 9, f"blank frame ({label}, stddev {m['stddev']:.2f})"
    assert m["dominant_color_share"] < 0.88, (
        f"frame appears occluded/flat ({label}, dominant color {m['dominant_color_share']*100:.1f}%)"
    )
    assert m["edge_energy"] > 0.6, f"frame lacks visual detail ({label}, edge energy {m['edge_energy']:.2f})"
    return m


def _frame_diff_metrics(img_a, img_b, pixel_threshold=DEFAULT_PIXEL_DIFF_THRESHOLD):
    a = np.asarray(img_a.convert("RGB"), dtype=np.float32)
    b = np.asarray(img_b.convert("RGB"), dtype=np.float32)
    if a.shape != b.shape:
        b = np.asarray(img_b.convert("RGB").resize(img_a.size, Image.Resampling.BILINEAR), dtype=np.float32)
    diff = np.abs(a - b)
    mean_delta = float(diff.mean())
    changed_mask = diff.max(axis=2) > pixel_threshold
    changed_fraction = float(changed_mask.mean())
    return mean_delta, changed_fraction


def measure_motion_frames(
    frames,
    *,
    min_pair_delta=DEFAULT_MIN_PAIR_DELTA,
    min_span_delta=DEFAULT_MIN_SPAN_DELTA,
    min_changed_fraction=DEFAULT_MIN_CHANGED_FRACTION,
    pixel_threshold=DEFAULT_PIXEL_DIFF_THRESHOLD,
):
    """Evaluate animation progression across a sequence of timestamped frames."""
    if len(frames) < 2:
        raise ValueError("measure_motion_frames requires at least 2 frames")

    pair_deltas = []
    pair_changed = []
    active_transitions = 0
    for i in range(len(frames) - 1):
        delta, frac = _frame_diff_metrics(frames[i], frames[i + 1], pixel_threshold=pixel_threshold)
        pair_deltas.append(round(delta, 3))
        pair_changed.append(round(frac, 5))
        if delta >= min_pair_delta or frac >= min_changed_fraction:
            active_transitions += 1

    span_delta, span_frac = _frame_diff_metrics(frames[0], frames[-1], pixel_threshold=pixel_threshold)
    mean_pair_delta = float(np.mean(pair_deltas))
    max_pair_delta = float(np.max(pair_deltas))
    max_changed_fraction = float(np.max(pair_changed))

    has_interval_motion = active_transitions >= 1 and (
        max_pair_delta >= min_pair_delta or max_changed_fraction >= min_changed_fraction
    )
    has_sustained_or_span_motion = (
        active_transitions >= 2
        or span_delta >= min_span_delta
        or span_frac >= min_changed_fraction
        or max_pair_delta >= min_pair_delta * 1.6
    )
    animated = bool(has_interval_motion and has_sustained_or_span_motion)

    return {
        "animated": animated,
        "sample_count": len(frames),
        "pair_deltas": pair_deltas,
        "pair_changed_fractions": pair_changed,
        "mean_pair_delta": round(mean_pair_delta, 3),
        "max_pair_delta": round(max_pair_delta, 3),
        "span_delta": round(span_delta, 3),
        "max_changed_fraction": round(max_changed_fraction, 5),
        "span_changed_fraction": round(span_frac, 5),
        "active_transitions": active_transitions,
        "active_ratio": round(active_transitions / max(1, len(pair_deltas)), 3),
    }


def assert_animated(frames, label="", **kwargs):
    m = measure_motion_frames(frames, **kwargs)
    assert m["animated"], (
        f"animation appears frozen/static ({label}: "
        f"pair_deltas={m['pair_deltas']}, span_delta={m['span_delta']}, "
        f"max_changed={m['max_changed_fraction']*100:.2f}%, "
        f"active_transitions={m['active_transitions']}/{max(1, m['sample_count']-1)})"
    )
    return m


def _sample_live_frames(page, sample_count=4, interval_ms=550):
    frames = []
    for i in range(sample_count):
        if i > 0:
            page.wait_for_timeout(interval_ms)
        frames.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"))
    return frames


def measure_fps(page, sample_frames=24):
    deltas = page.evaluate(
        """(n) => new Promise((resolve) => {
          const out = [];
          let last = performance.now();
          function step(now) {
            const dt = now - last;
            last = now;
            if (dt > 0 && dt < 5000) out.push(dt);
            if (out.length >= n) resolve(out);
            else requestAnimationFrame(step);
          }
          requestAnimationFrame((t) => { last = t; requestAnimationFrame(step); });
        })""",
        sample_frames,
    )
    if not deltas:
        return {"fps_median": 0.0, "frame_ms_median": 0.0, "frame_ms_p95": 0.0}
    arr = np.sort(np.asarray(deltas, dtype=np.float64))
    med_ms = float(np.median(arr))
    p95_ms = float(np.percentile(arr, 95))
    fps_med = 1000.0 / med_ms if med_ms > 0 else 0.0
    return {
        "fps_median": round(fps_med, 1),
        "frame_ms_median": round(med_ms, 2),
        "frame_ms_p95": round(p95_ms, 2),
    }


def detect_api(page):
    return page.evaluate(
        """() => {
          if (window.world && typeof window.world.capture === 'function') return 'world';
          if (window.__VOXEL_ANIM__) return 'anim';
          if (window.__VOXEL_BENCH__) return 'bench';
          if (window.__POLY_BENCH__) return 'poly';
          return 'generic';
        }"""
    )


def verify_scene(
    b,
    url,
    name,
    title,
    min_fps=0.0,
    allow_external=False,
    require_motion=False,
    motion_samples=4,
    motion_interval_ms=550,
):
    page = browserlib.new_page(b, 1280, 720)
    checks = []
    requests = []
    shot_metrics = {}
    motion_metrics = {}
    page.on("request", lambda r: requests.append(r.url))
    try:
        t0 = time.time()
        page.goto(f"{url}/{name}/index.html", wait_until="load")
        # Wait for studio world.ready, __VOXEL_ANIM__.ready, __VOXEL_BENCH__.ready, __POLY_BENCH__.ready, or visible canvas/svg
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
        page.wait_for_timeout(400)
        load_ms = round((time.time() - t0) * 1000)
        api = detect_api(page)
        checks.append(f"api:{api}")
        checks.append("http")

        if api == "world":
            count = int(page.evaluate("world.count"))
            assert count > 0, "no voxels rendered"
            img = decode(page.evaluate("world.capture(2, world.hero, 'image/png')"))
            shot_metrics["hero"] = assert_unobstructed(img, "hero")
            checks.append("nonblank")

            # Verify all configured camera shots for blank/occluded frames
            shots = page.evaluate("world.shots || []")
            for idx, cam in enumerate(shots):
                s_img = decode(page.evaluate("([t,c])=>world.capture(t,c,'image/png')", [2.0, cam]))
                shot_metrics[f"shot{idx+1}"] = assert_unobstructed(s_img, f"shot{idx+1}")
            if shots:
                checks.append(f"shots:{len(shots)}")

            if require_motion:
                timestamps = [0.5, 2.2, 4.4, 6.8]
                motion_frames = [
                    decode(page.evaluate("([t,c])=>world.capture(t,c,'image/png')", [ts, page.evaluate("world.hero")]))
                    for ts in timestamps
                ]
                motion_metrics = assert_animated(motion_frames, label=name)
                checks.append("animated")
                checks.append("motion")
            else:
                img2 = decode(page.evaluate("world.capture(6.5, world.hero, 'image/png')"))
                move = float(np.abs(np.asarray(img, dtype=np.float32) - np.asarray(img2, dtype=np.float32)).mean())
                assert move > 0.18, f"scene appears frozen (mean frame delta {move:.3f})"
                checks.append("animated")
            assert not page._voxel_errors, page._voxel_errors

            st = page.evaluate("world.state()")
            assert st["live"] is True, "expected live animation"
            checks.append("live")

            perf = measure_fps(page)
            if min_fps > 0:
                assert perf["fps_median"] >= min_fps, f"median FPS {perf['fps_median']} < {min_fps}"
            checks.append("fps")

            # pause / resume
            page.keyboard.press("Space")
            page.wait_for_function("world.state().live === false", timeout=5000)
            t1 = page.evaluate("world.state().t")
            page.wait_for_timeout(180)
            t2 = page.evaluate("world.state().t")
            assert abs(t2 - t1) < 0.05, "time advanced while paused"
            checks.append("pause")

            before = page.evaluate("world.state()")
            box = page.locator("canvas").bounding_box()
            cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            page.mouse.move(cx, cy)
            page.mouse.down()
            page.mouse.move(cx + 95, cy + 24, steps=5)
            page.mouse.up()
            page.wait_for_timeout(120)
            after = page.evaluate("world.state()")
            assert abs(after["goal"][4] - before["goal"][4]) > 5 or abs(after["goal"][5] - before["goal"][5]) > 2, "orbit failed"
            checks.append("orbit")

            page.mouse.move(cx, cy)
            page.mouse.wheel(0, -180)
            page.wait_for_timeout(120)
            after = page.evaluate("world.state()")
            assert after["goal"][3] < before["goal"][3] - 0.5, "zoom failed"
            checks.append("zoom")

            page.mouse.move(cx, cy)
            page.mouse.down(button="right")
            page.mouse.move(cx + 70, cy + 30, steps=4)
            page.mouse.up(button="right")
            page.wait_for_timeout(120)
            after = page.evaluate("world.state()")
            assert abs(after["goal"][0] - before["goal"][0]) > 0.1 or abs(after["goal"][2] - before["goal"][2]) > 0.1, "pan failed"
            checks.append("pan")

            page.keyboard.press("Home")
            page.wait_for_timeout(120)
            hero = page.evaluate("world.hero")
            goal = page.evaluate("world.state().goal")
            assert all(abs(goal[i] - hero[i]) < 1e-6 for i in range(6)), "reset failed"
            checks.append("reset")

            page.keyboard.press("Space")
            page.wait_for_function("world.state().live === true", timeout=5000)
            page.wait_for_timeout(100)
            assert page.evaluate("world.webglError()") == 0, "WebGL error"
            assert page.evaluate("world.state().error") == 0, "render error flag"
            checks.append("resume")
            checks.append("webgl")

            page.keyboard.press("KeyH")
            page.wait_for_timeout(120)
            assert page.evaluate("document.body.classList.contains('hide-hud')"), "HUD hide failed"
            page.keyboard.press("KeyH")
            page.wait_for_timeout(120)
            assert not page.evaluate("document.body.classList.contains('hide-hud')"), "HUD show failed"
            checks.append("hud-toggle")

            if not allow_external:
                bad = [u for u in requests if not (u.startswith(url) or u.startswith("file:") or u.startswith("data:"))]
                assert not bad, f"external requests: {bad}"
                checks.append("self-contained")

            page.goto(browserlib.scene_path(name).as_uri(), wait_until="load")
            page.wait_for_function("window.world && window.world.ready === true", timeout=45000)
            assert page.evaluate("world.count") == count, "count changed on file URL"
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_function("document.querySelector('canvas').height > document.querySelector('canvas').width", timeout=5000)
            page.wait_for_timeout(350)
            assert_unobstructed(decode(page.evaluate("world.capture(2, world.hero, 'image/png')")), "portrait")
            assert not page._voxel_errors, page._voxel_errors
            checks.append("file")
            checks.append("portrait")

            page.set_viewport_size({"width": 1280, "height": 720})
            page.goto(f"{url}/{name}/index.html?capture", wait_until="load")
            page.wait_for_function("window.world && window.world.ready === true", timeout=45000)
            assert page.evaluate("world.state().capture && document.body.classList.contains('capture')"), "capture mode not active"
            page.wait_for_timeout(250)
            assert_unobstructed(decode(page.evaluate("world.capture(2, world.hero, 'image/png')")), "capture")
            assert not page._voxel_errors, page._voxel_errors
            checks.append("capture")
            checks.append("zero-errors")
        else:
            # Engine-agnostic verification (__VOXEL_ANIM__, __VOXEL_BENCH__, __POLY_BENCH__, or generic scratch HTML/SVG)
            count = int(
                page.evaluate(
                    "Number((window.__VOXEL_ANIM__ && window.__VOXEL_ANIM__.count) || "
                    "(window.__VOXEL_BENCH__ && window.__VOXEL_BENCH__.count) || "
                    "(window.__POLY_BENCH__ && window.__POLY_BENCH__.count) || 0)"
                )
            )
            img1 = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
            shot_metrics["hero"] = assert_unobstructed(img1, "hero")
            checks.append("nonblank")

            if api == "bench":
                shot_count = int(page.evaluate("(window.__VOXEL_BENCH__.shots || []).length"))
                has_setter = bool(page.evaluate("typeof window.__VOXEL_BENCH__.setShot === 'function'"))
                if has_setter and shot_count > 1:
                    for idx in range(shot_count):
                        page.evaluate("(i) => window.__VOXEL_BENCH__.setShot(i)", idx)
                        page.wait_for_timeout(180)
                        s_img = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
                        shot_metrics[f"shot{idx}"] = assert_unobstructed(s_img, f"shot{idx}")
                    page.evaluate("window.__VOXEL_BENCH__.setShot(0)")
                    page.wait_for_timeout(150)
                    checks.append(f"shots:{shot_count}")

            if require_motion or api == "anim":
                has_set_time = bool(
                    page.evaluate(
                        "Boolean(window.__VOXEL_ANIM__ && typeof window.__VOXEL_ANIM__.setTime === 'function')"
                    )
                )
                if has_set_time:
                    dur = float(page.evaluate("Number(window.__VOXEL_ANIM__.duration || 8) || 8"))
                    sample_ts = [round(dur * f, 2) for f in (0.08, 0.34, 0.62, 0.88)]
                    motion_frames = []
                    for ts in sample_ts:
                        page.evaluate("(t) => window.__VOXEL_ANIM__.setTime(t)", ts)
                        page.wait_for_timeout(120)
                        motion_frames.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"))
                else:
                    motion_frames = _sample_live_frames(
                        page, sample_count=motion_samples, interval_ms=motion_interval_ms
                    )
                if require_motion:
                    motion_metrics = assert_animated(motion_frames, label=name)
                    checks.append("animated")
                    checks.append("motion")
                else:
                    motion_metrics = measure_motion_frames(motion_frames)
                    if motion_metrics["animated"]:
                        checks.append("animated")
            else:
                page.wait_for_timeout(650)
                img2 = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
                move = float(np.abs(np.asarray(img1, dtype=np.float32) - np.asarray(img2, dtype=np.float32)).mean())
                if move > 0.12:
                    checks.append("animated")

            perf = measure_fps(page)
            if min_fps > 0:
                assert perf["fps_median"] >= min_fps, f"median FPS {perf['fps_median']} < {min_fps}"
            checks.append("fps")

            # Test orbit drag visually when a canvas is present (skip safely for pure SVG scenes)
            canvas_loc = page.locator("canvas")
            box = canvas_loc.first.bounding_box() if canvas_loc.count() > 0 else None
            if box:
                cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
                before_drag = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
                page.mouse.move(cx, cy)
                page.mouse.down()
                page.mouse.move(cx + 120, cy + 30, steps=6)
                page.mouse.up()
                page.wait_for_timeout(200)
                after_drag = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
                drag_delta = float(
                    np.abs(np.asarray(before_drag, dtype=np.float32) - np.asarray(after_drag, dtype=np.float32)).mean()
                )
                if drag_delta > 0.5:
                    checks.append("orbit")

            # Portrait responsiveness
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            assert_unobstructed(Image.open(io.BytesIO(page.screenshot())).convert("RGB"), "portrait")
            checks.append("portrait")

            assert not page._voxel_errors, page._voxel_errors
            checks.append("zero-errors")

        return {
            "title": title,
            "api": api,
            "rendered_voxels": count,
            "load_ms": load_ms,
            "fps_median": perf["fps_median"],
            "frame_ms_median": perf["frame_ms_median"],
            "frame_ms_p95": perf["frame_ms_p95"],
            "shot_metrics": shot_metrics,
            "motion": motion_metrics,
            "console_errors": 0,
            "page_errors": 0,
            "browser_errors": 0,
            "checks": checks,
        }
    except Exception:
        errs = getattr(page, "_voxel_errors", [])
        if errs:
            print(f"  browser errors for {name}:", errs[:5], flush=True)
        raise
    finally:
        page.close()


def resolve_ids(raw_args):
    tuples = catalog.world_tuples(ROOT)
    order = [name for _, name, _ in tuples]
    if not raw_args:
        return order
    out = []
    for a in raw_args:
        if a.isdigit() and 1 <= int(a) <= len(order):
            out.append(order[int(a) - 1])
        elif a in order:
            out.append(a)
        else:
            raise SystemExit(f"Unknown scene: {a}")
    return out


def verify(raw_args, do_build=True, min_fps=0.0, require_motion=None, allow_static=False):
    selected = resolve_ids(raw_args)
    run_cfg = catalog.load_run_config(ROOT)
    allow_external = run_cfg.get("mode") == "scratch"
    if do_build and build is not None and (ROOT / "src" / "frame.html").is_file():
        built = build(set(selected), quiet=False)
        ids = [i for i in selected if i in built or (ROOT / i / "index.html").is_file()]
    else:
        ids = [i for i in selected if (ROOT / i / "index.html").is_file()]
    active_by_id = {w["id"]: w for w in catalog.active_worlds(ROOT)}
    titles = {name: title for _, name, title in catalog.world_tuples(ROOT)}
    report_dir = ROOT / ".captures" / "run" / "verified"
    report_dir.mkdir(parents=True, exist_ok=True)
    ok = True
    with browserlib.browser() as (b, url):
        for name in ids:
            started = time.time()
            if allow_static:
                need_motion = False
            elif require_motion is not None:
                need_motion = bool(require_motion)
            else:
                need_motion = catalog.is_animation_world(active_by_id.get(name), run_cfg)
            try:
                rep = verify_scene(
                    b, url, name, titles.get(name, name),
                    min_fps=min_fps, allow_external=allow_external,
                    require_motion=need_motion,
                )
            except Exception as exc:
                ok = False
                print(f"[{name}] FAILED: {type(exc).__name__}: {exc}", flush=True)
                continue
            (report_dir / f"{name}.json").write_text(json.dumps(rep, indent=2) + "\n")
            print(
                f"[{name}] PASS · {rep['rendered_voxels']:,} voxels · {rep['fps_median']} fps "
                f"(p95 {rep['frame_ms_p95']}ms) · load {rep['load_ms']}ms · {len(rep['checks'])} checks · "
                f"{time.time()-started:.1f}s",
                flush=True,
            )
    return ok


def gallery():
    expected = len(catalog.active_worlds(ROOT))
    with browserlib.browser() as (b, url):
        page = browserlib.new_page(b, 1440, 900)
        try:
            page.goto(url, wait_until="load")
            page.wait_for_selector(".card", timeout=15000)
            page.wait_for_function(
                f"document.querySelectorAll('.card').length >= {expected}", timeout=15000
            )
            cards = page.locator(".card").count()
            assert cards >= expected, f"gallery cards missing ({cards} < {expected})"
            page.wait_for_timeout(700)
            for i in range(cards):
                card = page.locator(".card").nth(i)
                wid = card.get_attribute("data-id")
                if not (ROOT / wid / "index.html").is_file():
                    continue
                card.click()
                page.wait_for_function(
                    """() => {
                      const f = document.querySelector('#viewport');
                      if (!f || !f.contentWindow) return false;
                      return Boolean(
                        (f.contentWindow.world && f.contentWindow.world.ready === true) ||
                        (f.contentWindow.__VOXEL_BENCH__ && f.contentWindow.__VOXEL_BENCH__.ready === true) ||
                        (f.contentDocument && f.contentDocument.querySelector('canvas'))
                      );
                    }""",
                    timeout=45000,
                )
                page.wait_for_timeout(280)
                assert_unobstructed(
                    Image.open(io.BytesIO(page.locator("#viewport").screenshot())).convert("RGB"),
                    f"gallery {wid}",
                )
                assert not page._voxel_errors, page._voxel_errors
            has_sheet = (ROOT / "contact-sheet.png").exists()
            btn_visible = page.locator("#contactSheetBtn").is_visible()
            if has_sheet:
                assert btn_visible, "contact sheet button hidden"
            print(
                f"[gallery] PASS · {cards} cards loaded · built iframes render · "
                f"contact sheet button {'visible' if btn_visible else 'hidden'}",
                flush=True,
            )
            return True
        finally:
            page.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scenes", nargs="*", help="optional scene IDs or 1-based indices")
    ap.add_argument("--gallery", action="store_true")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--min-fps", type=float, default=0.0)
    ap.add_argument("--require-motion", action="store_true", help="Require multi-timestamp animation motion progression")
    ap.add_argument("--allow-static", action="store_true", help="Skip motion requirement even on animation scenarios")
    args = ap.parse_args()
    if args.gallery:
        ok = gallery()
    else:
        ok = verify(
            args.scenes,
            do_build=not args.no_build,
            min_fps=args.min_fps,
            require_motion=True if args.require_motion else None,
            allow_static=args.allow_static,
        )
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

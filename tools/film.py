"""Render 14-second X-ready showcase videos and a dynamic N-world highlight reel.

Supports all three benchmark modes automatically:
  1. Studio / fixed-engine (`window.world.present`)
  2. Scratch with benchmark hook (`window.__VOXEL_BENCH__`)
  3. Generic scratch fallback (any single-file HTML canvas scene)

Usage:
  .venv/bin/python tools/film.py                # all configured showcase clips
  .venv/bin/python tools/film.py 3 7            # selected scene numbers or ids
  .venv/bin/python tools/film.py --reel         # highlight reel + showcases
  .venv/bin/python tools/film.py --reel --no-scenes
  .venv/bin/python tools/film.py --jobs 2 --root runs/my-run
"""

import argparse
import base64
import json
import shutil
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import catalog

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
OVERLAY_JS = (TOOLS / "film_overlay.js").read_text(encoding="utf-8")
PRESERVE_BUFFER_JS = """(() => {
  const orig = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function(type, attrs) {
    if (type === 'webgl' || type === 'webgl2' || type === 'experimental-webgl') {
      attrs = Object.assign({}, attrs || {}, { preserveDrawingBuffer: true });
    }
    return orig.call(this, type, attrs);
  };
})();"""
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
FPS = 30
MAX_FILM_JOBS = 2
DEFAULT_FILM_JOBS = 2
SCENE_SECONDS = 14
SCENE_FRAMES = FPS * SCENE_SECONDS
REEL_SCENE_SECONDS = 3.0
W, H = 1920, 1080

FFMPEG_ARGS = [
    "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-vcodec", "mjpeg", "-i", "-",
    "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-profile:v", "high", "-level", "4.2",
    "-vf", "scale=in_range=full:out_range=tv:flags=bicubic,format=yuv420p",
    "-pix_fmt", "yuv420p", "-color_range", "tv", "-r", str(FPS), "-g", "60", "-bf", "2",
    "-movflags", "+faststart",
    "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
]


def load_stats(root=ROOT):
    stats_path = Path(root) / "benchmark-stats.json"
    if not stats_path.exists():
        raise SystemExit(f"benchmark-stats.json missing in {root} — run tools/stats.py first")
    return json.loads(stats_path.read_text(encoding="utf-8"))


def catalog_worlds_by_id(root=ROOT):
    return {w["id"]: w for w in catalog.all_catalog_worlds(catalog.load_catalog(root))}


def video_tags(root=ROOT):
    return {w["id"]: w.get("video_tag", "VOXEL STUDY") for w in catalog.all_catalog_worlds(catalog.load_catalog(root))}


def reel_timing(world_count, seg_seconds=REEL_SCENE_SECONDS):
    """Compute intro, per-world cut (3.0s per world), outro, and total frames cleanly for any N worlds."""
    intro_frames = int(2.5 * FPS)
    outro_frames = int(1.5 * FPS)
    seg_frames = max(1, int(round(seg_seconds * FPS)))  # 90 frames (3.0s) per world
    total_frames = intro_frames + world_count * seg_frames + outro_frames
    return {
        "intro_frames": intro_frames,
        "seg_frames": seg_frames,
        "outro_frames": outro_frames,
        "total_frames": total_frames,
        "intro_seconds": intro_frames / FPS,
        "seg_seconds": seg_frames / FPS,
        "outro_seconds": outro_frames / FPS,
        "reel_seconds": total_frames / FPS,
    }


def _fallback_features(scene, cat_world):
    feats = [f for f in (scene.get("features") or []) if f]
    if feats:
        return feats
    labels = [s for s in (scene.get("shot_labels") or []) if isinstance(s, str) and s.strip()]
    if labels:
        return [lbl.replace("_", " ").replace("-", " ").title() for lbl in labels[:4]]
    desc = (cat_world.get("desc") or "").strip()
    if desc:
        return [desc]
    return []


def _run_meta(stats):
    run_mode = str(stats.get("mode") or "").strip()
    prompt_style = str(stats.get("prompt_style") or "").strip()
    effort = ""
    try:
        effort = catalog.resolve_run_effort(stats, fallback_model=stats.get("model", ""))
        if effort == "default":
            effort = ""
    except Exception:
        effort = ""
    return run_mode, prompt_style, effort


def _is_iso_run(stats, root=ROOT):
    if catalog.is_iso_world(run_cfg=stats):
        return True
    if "isometric" in str(stats.get("benchmark") or "").lower():
        return True
    try:
        run_cfg = catalog.load_run_config(root)
        if catalog.is_iso_world(run_cfg=run_cfg):
            return True
    except Exception:
        pass
    return False


def _is_bitmap_run(stats, root=ROOT):
    if _is_iso_run(stats, root=root):
        return True
    if catalog.is_bitmap_world(run_cfg=stats):
        return True
    if "bitmap" in str(stats.get("benchmark") or "").lower():
        return True
    try:
        run_cfg = catalog.load_run_config(root)
        if catalog.is_bitmap_world(run_cfg=run_cfg):
            return True
    except Exception:
        pass
    return False


def _run_track_kind(stats, root=ROOT):
    raw_track = str(stats.get("track") or "").strip().lower()
    if not raw_track:
        try:
            raw_track = str(catalog.load_run_config(root).get("track") or "").strip().lower()
        except Exception:
            raw_track = ""
    if raw_track == "mix" or "graphic mix" in str(stats.get("benchmark") or "").lower():
        return "mix", "graphic"
    if raw_track == "poly" or catalog.is_graphic_world(run_cfg=stats) or "poly-graphic" in str(stats.get("benchmark") or "").lower():
        return "poly", "graphic"
    if _is_iso_run(stats, root=root):
        track = raw_track or "iso"
        return track if track in catalog.VALID_TRACKS else "iso", "iso"
    if _is_bitmap_run(stats, root=root):
        track = raw_track or "bitmap"
        return track if track in catalog.VALID_TRACKS else "bitmap", "bitmap"
    if catalog.is_animation_world(run_cfg=stats):
        track = raw_track or "animation"
        return track if track in catalog.VALID_TRACKS else "animation", "animation"
    try:
        run_cfg = catalog.load_run_config(root)
        if catalog.is_graphic_world(run_cfg=run_cfg):
            return str(run_cfg.get("track") or "poly"), "graphic"
        if catalog.is_animation_world(run_cfg=run_cfg):
            return str(run_cfg.get("track") or "animation"), "animation"
    except Exception:
        pass
    return raw_track or catalog.DEFAULT_TRACK, "art"


def scene_opts(scene, stats, mode="scene", seg=0, timing=None, root=ROOT):
    tags = video_tags(root)
    cat_world = catalog_worlds_by_id(root).get(scene["id"], {})
    total_worlds = len(stats.get("scenes", []))
    timing = timing or reel_timing(total_worlds)
    subtitle = scene.get("subtitle") or scene.get("style_name") or cat_world.get("style_name") or cat_world.get("desc", "")
    features = _fallback_features(scene, cat_world)
    run_mode, prompt_style, effort = _run_meta(stats)
    track, run_kind = _run_track_kind(stats, root=root)
    is_mix = track == "mix"
    is_poly = track == "poly" or run_kind == "graphic"
    is_iso = run_kind == "iso"
    is_bitmap = run_kind == "bitmap"
    style_tag = str(scene.get("style_name") or cat_world.get("style_name") or "").strip().upper()
    default_tag = (
        style_tag or ("ALL-STYLES MIX" if is_mix else "POLY-GRAPHIC")
        if (is_mix or is_poly)
        else ("SIMCITY 2000 ISO" if is_iso else ("HD-2D BITMAP" if is_bitmap else "VOXEL STUDY"))
    )
    raw_tag = style_tag or tags.get(scene["id"], default_tag)
    if (is_iso or is_bitmap or is_poly or is_mix) and raw_tag.upper() == "VOXEL STUDY":
        raw_tag = default_tag
    bench_title = stats.get("benchmark") or catalog.benchmark_title(total_worlds, track=track, kind=run_kind)
    if is_iso:
        bench_title = bench_title.replace("Isometric 2D Bitmap Benchmark", "SimCity 2000 Isometric Benchmark")
    return {
        "mode": mode,
        "seg": seg,
        "index": scene["index"],
        "totalWorlds": total_worlds,
        "benchmarkTitle": bench_title,
        "isMix": is_mix,
        "isPoly": is_poly,
        "isIso": is_iso,
        "isBitmap": is_bitmap,
        "track": track,
        "kind": run_kind,
        "title": scene["title"],
        "subtitle": subtitle,
        "features": features,
        "accent": scene.get("accent", "#f5cd7e"),
        "voxels": scene["rendered_voxels"],
        "tokens": scene["output_tokens"],
        "tokS": scene.get("model_tok_s", 0),
        "passes": scene.get("iterations", 0),
        "durationLabel": scene["duration_label"],
        "model": catalog.resolve_export_model(stats, fallback=stats.get("model", "")),
        "runMode": run_mode,
        "promptStyle": prompt_style,
        "effort": effort,
        "run": stats["run"],
        "duration": SCENE_SECONDS,
        "fps": FPS,
        "tag": raw_tag,
        "reelDuration": timing["reel_seconds"],
        "introSeconds": timing["intro_seconds"],
        "segSeconds": timing["seg_seconds"],
        "outroSeconds": timing["outro_seconds"],
    }


def open_ffmpeg(out_path):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen(
        [FFMPEG] + FFMPEG_ARGS + [str(out_path)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )


def write_frame(proc, data_url, frame_idx):
    if not data_url or "," not in data_url:
        raise RuntimeError(f"empty frame {frame_idx}")
    raw = base64.b64decode(data_url.split(",", 1)[1])
    try:
        proc.stdin.write(raw)
    except BrokenPipeError as exc:
        err = proc.stderr.read().decode(errors="replace")[-1200:]
        raise RuntimeError(f"ffmpeg pipe closed at frame {frame_idx}: {err}") from exc


def finish_ffmpeg(proc, out_path):
    proc.stdin.close()
    err = proc.stderr.read().decode(errors="replace")
    code = proc.wait()
    if code != 0:
        raise RuntimeError(f"ffmpeg exit {code}: {err[-1500:]}")
    return out_path.stat().st_size


def prepare_page(page, url, scene_id):
    if not getattr(page, "_preserve_buf_hooked", False):
        page.add_init_script(PRESERVE_BUFFER_JS)
        page._preserve_buf_hooked = True
    page.goto(f"{url}/{scene_id}/index.html?capture", wait_until="load")
    page.wait_for_function(
        """() => Boolean(
          (window.world && window.world.ready === true) ||
          (window.__VOXEL_ANIM__ && window.__VOXEL_ANIM__.ready === true) ||
          (window.__VOXEL_BENCH__ && window.__VOXEL_BENCH__.ready === true) ||
          (window.__POLY_BENCH__ && window.__POLY_BENCH__.ready === true) ||
          document.querySelector('canvas') ||
          document.querySelector('svg')
        )""",
        timeout=60000,
    )
    page.wait_for_timeout(160)
    info = page.evaluate(
        """() => {
          const hasEngine = Boolean(
            window.world &&
            window.world.ready === true &&
            (typeof window.world.present === 'function' || typeof window.world.renderAt === 'function') &&
            Array.isArray(window.world.hero) &&
            window.world.canvas
          );
          const va = window.__VOXEL_ANIM__ || {};
          const vb = window.__VOXEL_BENCH__ || {};
          const pb = window.__POLY_BENCH__ || {};
          const w = window.world || {};
          if (!hasEngine) {
            for (const h of [va, vb, pb, w]) {
              try { if (typeof h.setHudVisible === 'function') h.setHudVisible(false); } catch (_) {}
              try { if (typeof h.setAutoOrbit === 'function') h.setAutoOrbit(true); } catch (_) {}
            }
          }
          const shots = Array.isArray(vb.shots) ? vb.shots : (Array.isArray(pb.shots) ? pb.shots : (Array.isArray(w.shots) ? w.shots : []));
          const hasSetShot = typeof vb.setShot === 'function' || typeof pb.setShot === 'function' || typeof w.setShot === 'function';
          const hasCanvas = hasEngine || Array.from(document.querySelectorAll('canvas')).some((el) => el.id !== '__voxel_film_compositor__');
          return { hasEngine, hasCanvas, shotCount: shots.length, hasSetShot };
        }"""
    )
    if not info["hasEngine"]:
        # Wait 2 animation frames so the scene's canvas has drawn cleanly after HUD hide
        page.evaluate(
            "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
        )
    page.evaluate(OVERLAY_JS)
    return info


def _step_scratch_frame(page, seg, prev_seg, shot_count, has_set_shot):
    """Advance a scratch scene by ~1 video frame (30fps) and switch camera shots at segment boundaries."""
    if seg != prev_seg and has_set_shot and shot_count > 1:
        shot_idx = seg % shot_count
        page.evaluate(
            """(idx) => {
              const vb = window.__VOXEL_BENCH__;
              const w = window.world;
              try {
                if (vb && typeof vb.setShot === 'function') vb.setShot(idx);
                else if (w && typeof w.setShot === 'function') w.setShot(idx);
              } catch (_) {}
            }""",
            shot_idx,
        )
    # Step 2 rAF ticks (~33ms at 60Hz) so live scene animations play smoothly at 30fps
    page.evaluate(
        "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
    )


def render_scene_worker(task):
    """Runs inside a worker process: render one scene's 14s showcase."""
    scene_id, scene, stats, root_str = task
    import browserlib

    root = Path(root_str)
    cap_dir = root / ".captures" / "film"
    started = time.time()
    out_path = root / scene_id / "showcase.mp4"
    cap_dir.mkdir(parents=True, exist_ok=True)
    opts = scene_opts(scene, stats, mode="scene", root=root)
    with browserlib.browser(directory=root) as (b, url):
        page = browserlib.new_page(b, W, H)
        try:
            pinfo = prepare_page(page, url, scene_id)
            proc = open_ffmpeg(out_path)
            t0 = time.time()
            prev_seg = -1
            for i in range(SCENE_FRAMES):
                if not pinfo["hasEngine"]:
                    seg = min(3, int((i / FPS) // 3.5))
                    _step_scratch_frame(page, seg, prev_seg, pinfo["shotCount"], pinfo["hasSetShot"])
                    prev_seg = seg
                if not pinfo["hasEngine"] and not pinfo.get("hasCanvas", True):
                    raw_bg = page.screenshot(type="jpeg", quality=92)
                    bg_url = "data:image/jpeg;base64," + base64.b64encode(raw_bg).decode("ascii")
                    data = page.evaluate("([i,o,bg])=>window.__filmFrameWithBg(i,o,bg)", [i, opts, bg_url])
                else:
                    data = page.evaluate("([i,o])=>window.__filmFrame(i,o)", [i, opts])
                write_frame(proc, data, i)
                if i and i % 60 == 0:
                    print(f"  [{scene_id}] frame {i}/{SCENE_FRAMES} ({time.time()-t0:.1f}s)", flush=True)
            size = finish_ffmpeg(proc, out_path)
            errors = list(page._voxel_errors)
            if errors:
                raise RuntimeError("browser errors: " + "; ".join(errors[:3]))
        finally:
            page.close()
    meta = {
        "scene": scene_id,
        "file": str(out_path.relative_to(root)),
        "bytes": size,
        "frames": SCENE_FRAMES,
        "fps": FPS,
        "seconds": SCENE_SECONDS,
        "resolution": [W, H],
        "render_seconds": round(time.time() - started, 1),
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (cap_dir / f"{scene_id}.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def render_scene(scene_id, stats, jobs=DEFAULT_FILM_JOBS, root=ROOT):
    scene = next(s for s in stats["scenes"] if s["id"] == scene_id)
    return render_scene_worker((scene_id, scene, stats, str(Path(root).resolve())))


def render_reel(stats, root=ROOT):
    """Render the N-world highlight reel: intro card, N hero cuts, outro card."""
    import browserlib

    root = Path(root).resolve()
    cap_dir = root / ".captures" / "film"
    started = time.time()
    cap_dir.mkdir(parents=True, exist_ok=True)
    out_path = root / "highlight-reel.mp4"
    scenes = stats["scenes"]
    n = len(scenes)
    timing = reel_timing(n)
    run_mode, prompt_style, effort = _run_meta(stats)
    track, run_kind = _run_track_kind(stats, root=root)
    is_mix = track == "mix"
    is_poly = track == "poly" or run_kind == "graphic"
    is_iso = run_kind == "iso"
    is_bitmap = run_kind == "bitmap"
    bench_title = stats.get("benchmark") or catalog.benchmark_title(n, track=track, kind=run_kind)
    if is_iso:
        bench_title = bench_title.replace("Isometric 2D Bitmap Benchmark", "SimCity 2000 Isometric Benchmark")
    base_opts = {
        "model": catalog.resolve_export_model(stats, fallback=stats.get("model", "")),
        "runMode": run_mode,
        "promptStyle": prompt_style,
        "effort": effort,
        "run": stats["run"],
        "totals": stats["totals"],
        "totalWorlds": n,
        "benchmarkTitle": bench_title,
        "isMix": is_mix,
        "isPoly": is_poly,
        "isIso": is_iso,
        "isBitmap": is_bitmap,
        "track": track,
        "kind": run_kind,
        "sceneNames": [s["title"] for s in scenes],
        "accent": "#f5cd7e",
        "reelDuration": timing["reel_seconds"],
        "introSeconds": timing["intro_seconds"],
        "segSeconds": timing["seg_seconds"],
        "outroSeconds": timing["outro_seconds"],
        "fps": FPS,
    }
    intro_frames = timing["intro_frames"]
    seg_frames = timing["seg_frames"]
    outro_frames = timing["outro_frames"]
    with browserlib.browser(directory=root) as (b, url):
        page = browserlib.new_page(b, W, H)
        try:
            prepare_page(page, url, scenes[0]["id"])
            proc = open_ffmpeg(out_path)
            t0 = time.time()
            for i in range(intro_frames):
                data = page.evaluate("([i,o])=>window.__filmFrame(i,o)", [i, dict(base_opts, mode="intro")])
                write_frame(proc, data, i)
            print(f"  [reel] intro {intro_frames} frames ({time.time()-t0:.1f}s)", flush=True)
            frame_idx = intro_frames
            for si, scene in enumerate(scenes):
                pinfo = prepare_page(page, url, scene["id"])
                opts = scene_opts(scene, stats, mode="reel-scene", seg=si, timing=timing, root=root)
                prev_sub = -1
                for f_in_seg in range(seg_frames):
                    if not pinfo["hasEngine"]:
                        # Optionally switch from hero (shot 0) to shot 1 halfway through the 3s cut
                        sub_shot = 1 if (f_in_seg >= seg_frames // 2 and pinfo["shotCount"] > 1) else 0
                        _step_scratch_frame(page, sub_shot, prev_sub, pinfo["shotCount"], pinfo["hasSetShot"])
                        prev_sub = sub_shot
                    if not pinfo["hasEngine"] and not pinfo.get("hasCanvas", True):
                        raw_bg = page.screenshot(type="jpeg", quality=92)
                        bg_url = "data:image/jpeg;base64," + base64.b64encode(raw_bg).decode("ascii")
                        data = page.evaluate("([i,o,bg])=>window.__filmFrameWithBg(i,o,bg)", [frame_idx, opts, bg_url])
                    else:
                        data = page.evaluate("([i,o])=>window.__filmFrame(i,o)", [frame_idx, opts])
                    write_frame(proc, data, frame_idx)
                    frame_idx += 1
                print(f"  [reel] scene {si+1}/{n} {scene['id']} ({time.time()-t0:.1f}s)", flush=True)
            for _ in range(outro_frames):
                data = page.evaluate("([i,o])=>window.__filmFrame(i,o)", [frame_idx, dict(base_opts, mode="outro")])
                write_frame(proc, data, frame_idx)
                frame_idx += 1
            size = finish_ffmpeg(proc, out_path)
            errors = list(page._voxel_errors)
            if errors:
                raise RuntimeError("browser errors: " + "; ".join(errors[:3]))
        finally:
            page.close()
    meta = {
        "file": "highlight-reel.mp4",
        "bytes": size,
        "frames": timing["total_frames"],
        "fps": FPS,
        "seconds": round(timing["reel_seconds"], 2),
        "world_count": n,
        "resolution": [W, H],
        "render_seconds": round(time.time() - started, 1),
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (cap_dir / "reel.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenes", nargs="*", help="scene numbers (1-N) or ids")
    ap.add_argument("--reel", action="store_true")
    ap.add_argument("--jobs", type=int, default=DEFAULT_FILM_JOBS)
    ap.add_argument("--no-scenes", action="store_true")
    ap.add_argument("--root", default=str(ROOT), help="run directory root")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    stats = load_stats(root)
    order = [s["id"] for s in stats["scenes"]]
    selected = []
    for a in args.scenes:
        if a.isdigit() and 1 <= int(a) <= len(order):
            selected.append(order[int(a) - 1])
        elif a in order:
            selected.append(a)
        else:
            raise SystemExit(f"Unknown scene {a}")
    t_all = time.time()
    if args.reel:
        meta = render_reel(stats, root=root)
        print(f"[reel] OK · {meta['frames']} frames · {meta['bytes']/1e6:.1f} MB · {meta['render_seconds']}s", flush=True)
    if not args.no_scenes:
        targets = selected or order
        jobs = max(1, min(MAX_FILM_JOBS, int(args.jobs or DEFAULT_FILM_JOBS)))
        started = time.time()
        if jobs <= 1 or len(targets) == 1:
            for sid in targets:
                meta = render_scene(sid, stats, root=root)
                print(f"[{sid}] OK · {meta['frames']} frames · {meta['bytes']/1e6:.1f} MB · {meta['render_seconds']}s", flush=True)
        else:
            with ProcessPoolExecutor(max_workers=min(jobs, len(targets))) as pool:
                futs = {
                    pool.submit(
                        render_scene_worker,
                        (sid, next(s for s in stats["scenes"] if s["id"] == sid), stats, str(root)),
                    ): sid
                    for sid in targets
                }
                for fut in as_completed(futs):
                    sid = futs[fut]
                    try:
                        meta = fut.result()
                        print(f"[{sid}] OK · {meta['frames']} frames · {meta['bytes']/1e6:.1f} MB · {meta['render_seconds']}s", flush=True)
                    except Exception as exc:
                        print(f"[{sid}] FAILED: {type(exc).__name__}: {exc}", flush=True)
                        raise
        print(f"Films complete in {time.time()-started:.1f}s wall", flush=True)
    print(f"Total film time {time.time()-t_all:.1f}s", flush=True)


if __name__ == "__main__":
    main()

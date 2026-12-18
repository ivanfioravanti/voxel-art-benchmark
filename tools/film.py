"""Render 14-second X-ready showcase videos and a dynamic N-world highlight reel.

Usage:
  .venv/bin/python tools/film.py                # all configured showcase clips
  .venv/bin/python tools/film.py 3 7            # selected scene numbers or ids
  .venv/bin/python tools/film.py --reel         # highlight reel + showcases
  .venv/bin/python tools/film.py --reel --no-scenes
  .venv/bin/python tools/film.py --jobs 4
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
CAP = ROOT / ".captures" / "film"
STATS_PATH = ROOT / "benchmark-stats.json"
OVERLAY_JS = (TOOLS / "film_overlay.js").read_text(encoding="utf-8")
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
FPS = 30
SCENE_SECONDS = 14
SCENE_FRAMES = FPS * SCENE_SECONDS
W, H = 1920, 1080

FFMPEG_ARGS = [
    "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-vcodec", "mjpeg", "-i", "-",
    "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-profile:v", "high", "-level", "4.2",
    "-vf", "scale=in_range=full:out_range=tv:flags=bicubic,format=yuv420p",
    "-pix_fmt", "yuv420p", "-color_range", "tv", "-r", str(FPS), "-g", "60", "-bf", "2",
    "-movflags", "+faststart",
    "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
]


def load_stats():
    if not STATS_PATH.exists():
        raise SystemExit("benchmark-stats.json missing — run tools/stats.py first")
    return json.loads(STATS_PATH.read_text(encoding="utf-8"))


def video_tags():
    return {w["id"]: w.get("video_tag", "VOXEL STUDY") for w in catalog.load_catalog(ROOT).get("worlds", [])}


def reel_timing(world_count):
    """Compute intro, per-world cut, outro, and total frames cleanly for any N worlds."""
    intro_frames = int(2.5 * FPS)
    outro_frames = int(1.5 * FPS)
    if world_count <= 8:
        seg_frames = int(3.5 * FPS)  # 105 frames -> 32s exact for 8 worlds
    elif world_count <= 16:
        seg_frames = int(2.25 * FPS)  # ~67 frames -> ~40s for 16 worlds
    else:
        seg_frames = int(2.0 * FPS)  # 60 frames -> ~52s for 24 worlds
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


def scene_opts(scene, stats, mode="scene", seg=0, timing=None):
    tags = video_tags()
    total_worlds = len(stats.get("scenes", []))
    timing = timing or reel_timing(total_worlds)
    return {
        "mode": mode,
        "seg": seg,
        "index": scene["index"],
        "totalWorlds": total_worlds,
        "benchmarkTitle": stats.get("benchmark") or catalog.benchmark_title(total_worlds),
        "title": scene["title"],
        "subtitle": scene.get("subtitle", ""),
        "features": scene.get("features", []),
        "accent": scene.get("accent", "#f5cd7e"),
        "voxels": scene["rendered_voxels"],
        "tokens": scene["output_tokens"],
        "tokS": scene.get("model_tok_s", 0),
        "passes": scene.get("iterations", 0),
        "durationLabel": scene["duration_label"],
        "model": stats["model"],
        "run": stats["run"],
        "duration": SCENE_SECONDS,
        "fps": FPS,
        "tag": tags.get(scene["id"], "VOXEL STUDY"),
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
    page.goto(f"{url}/{scene_id}/index.html?capture", wait_until="load")
    page.wait_for_function("window.world && window.world.ready === true", timeout=60000)
    page.wait_for_timeout(120)
    page.evaluate(OVERLAY_JS)


def render_scene_worker(task):
    """Runs inside a worker process: render one scene's 14s showcase."""
    scene_id, scene, stats = task
    import browserlib

    started = time.time()
    out_path = ROOT / scene_id / "showcase.mp4"
    CAP.mkdir(parents=True, exist_ok=True)
    opts = scene_opts(scene, stats, mode="scene")
    with browserlib.browser() as (b, url):
        page = browserlib.new_page(b, W, H)
        try:
            prepare_page(page, url, scene_id)
            proc = open_ffmpeg(out_path)
            t0 = time.time()
            for i in range(SCENE_FRAMES):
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
        "file": str(out_path.relative_to(ROOT)),
        "bytes": size,
        "frames": SCENE_FRAMES,
        "fps": FPS,
        "seconds": SCENE_SECONDS,
        "resolution": [W, H],
        "render_seconds": round(time.time() - started, 1),
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (CAP / f"{scene_id}.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def render_scene(scene_id, stats, jobs=4):
    scene = next(s for s in stats["scenes"] if s["id"] == scene_id)
    return render_scene_worker((scene_id, scene, stats))


def render_reel(stats):
    """Render the N-world highlight reel: intro card, N hero cuts, outro card."""
    import browserlib

    started = time.time()
    CAP.mkdir(parents=True, exist_ok=True)
    out_path = ROOT / "highlight-reel.mp4"
    scenes = stats["scenes"]
    n = len(scenes)
    timing = reel_timing(n)
    base_opts = {
        "model": stats["model"],
        "run": stats["run"],
        "totals": stats["totals"],
        "totalWorlds": n,
        "benchmarkTitle": stats.get("benchmark") or catalog.benchmark_title(n),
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
    with browserlib.browser() as (b, url):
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
                prepare_page(page, url, scene["id"])
                opts = scene_opts(scene, stats, mode="reel-scene", seg=si, timing=timing)
                for _ in range(seg_frames):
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
    (CAP / "reel.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenes", nargs="*", help="scene numbers (1-N) or ids")
    ap.add_argument("--reel", action="store_true")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--no-scenes", action="store_true")
    args = ap.parse_args()
    stats = load_stats()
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
        meta = render_reel(stats)
        print(f"[reel] OK · {meta['frames']} frames · {meta['bytes']/1e6:.1f} MB · {meta['render_seconds']}s", flush=True)
    if not args.no_scenes:
        targets = selected or order
        started = time.time()
        if args.jobs <= 1 or len(targets) == 1:
            for sid in targets:
                meta = render_scene(sid, stats)
                print(f"[{sid}] OK · {meta['frames']} frames · {meta['bytes']/1e6:.1f} MB · {meta['render_seconds']}s", flush=True)
        else:
            with ProcessPoolExecutor(max_workers=min(args.jobs, len(targets))) as pool:
                futs = {pool.submit(render_scene_worker, (sid, next(s for s in stats["scenes"] if s["id"] == sid), stats)): sid for sid in targets}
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

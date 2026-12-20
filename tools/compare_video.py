"""Compose 2-up (vertical) and 4-up (2x2 grid) comparison videos from run highlight reels.

Supports both CLI usage and programmatic invocation from Mission Control (`tools/arena.py`).

Usage:
  python3 tools/compare_video.py runs/run-a runs/run-b
  python3 tools/compare_video.py runs/run-a runs/run-b runs/run-c runs/run-d --preset compact
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
DEFAULT_FPS = 30

PRESETS = {
    "compact": {
        "id": "compact",
        "label": "Compact (Recommended)",
        "description": "Balanced quality & file size for sharing (X / web)",
        "crf": 24,
        "ffmpeg_preset": "medium",
        "tile_2": (1280, 720),   # 2-up output: 1280x1440
        "tile_4": (960, 540),    # 4-up output: 1920x1080
    },
    "small": {
        "id": "small",
        "label": "Small (Max Compression)",
        "description": "Smallest footprint for quick uploads & previews",
        "crf": 27,
        "ffmpeg_preset": "medium",
        "tile_2": (960, 540),    # 2-up output: 960x1080
        "tile_4": (640, 360),    # 4-up output: 1280x720
    },
    "high": {
        "id": "high",
        "label": "High Quality",
        "description": "Higher resolution & crisp detail (larger file)",
        "crf": 21,
        "ffmpeg_preset": "medium",
        "tile_2": (1920, 1080),  # 2-up output: 1920x2160
        "tile_4": (1280, 720),   # 4-up output: 2560x1440
    },
}

DEFAULT_PRESET = "compact"
META_FILENAME = ".meta.json"


def presets_public():
    """Return UI-friendly preset descriptors including exact 2-up and 4-up dimensions."""
    out = []
    for key in ("compact", "small", "high"):
        p = PRESETS[key]
        tw2, th2 = p["tile_2"]
        tw4, th4 = p["tile_4"]
        out.append(
            {
                "id": p["id"],
                "label": p["label"],
                "description": p["description"],
                "crf": p["crf"],
                "dim_2": f"{tw2}x{th2 * 2}",
                "dim_4": f"{tw4 * 2}x{th4 * 2}",
                "width_2": tw2,
                "height_2": th2 * 2,
                "width_4": tw4 * 2,
                "height_4": th4 * 2,
            }
        )
    return out


def format_size_bytes(num_bytes):
    n = max(0, int(num_bytes or 0))
    if n >= 1024 * 1024 * 1024:
        return f"{n / (1024 ** 3):.2f} GB"
    if n >= 1024 * 1024:
        return f"{n / (1024 ** 2):.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"


def _slugify(text, max_len=24):
    raw = str(text or "").strip().lower()
    if "/" in raw:
        raw = raw.rsplit("/", 1)[-1]
    slug = re.sub(r"[^a-z0-9._-]+", "-", raw).strip("-._")
    slug = re.sub(r"-{2,}", "-", slug)
    return (slug[:max_len].rstrip("-._")) or "run"


def sanitize_filename(raw_name):
    """Sanitize a user-provided filename strictly to a safe .mp4 basename."""
    name = str(raw_name or "").strip()
    if not name:
        return ""
    if "/" in name or "\\" in name or ".." in name:
        raise ValueError("Filename must not contain path separators or '..'")
    stem = name[:-4] if name.lower().endswith(".mp4") else name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-._")
    clean = re.sub(r"-{2,}", "-", clean)
    if not clean:
        raise ValueError("Filename contains no valid characters")
    return f"{clean[:96]}.mp4"


def default_output_filename(run_labels, layout, preset_id=DEFAULT_PRESET):
    count_tag = "2up" if layout == "1x2" else "4up"
    slugs = [_slugify(lbl, max_len=20 if layout == "1x2" else 14) for lbl in run_labels]
    joined = "-vs-".join(slugs) if layout == "1x2" else "-".join(slugs)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    suffix = f"-{preset_id}" if preset_id and preset_id != DEFAULT_PRESET else ""
    return f"cmp-{count_tag}-{joined[:72]}{suffix}-{stamp}.mp4"


def probe_video(path):
    """Return basic video metadata using ffprobe, or an empty dict if unavailable."""
    path = Path(path)
    if not path.is_file():
        return {}
    cmd = [
        FFPROBE,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "format=duration,size:stream=width,height,codec_name,pix_fmt,r_frame_rate,nb_frames",
        "-of",
        "json",
        str(path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if res.returncode != 0:
            return {}
        data = json.loads(res.stdout or "{}")
        fmt = data.get("format") or {}
        streams = data.get("streams") or []
        st = streams[0] if streams else {}
        return {
            "width": int(st.get("width") or 0),
            "height": int(st.get("height") or 0),
            "duration_s": round(float(fmt.get("duration") or 0.0), 2),
            "codec": str(st.get("codec_name") or ""),
            "pix_fmt": str(st.get("pix_fmt") or ""),
        }
    except Exception:
        return {}


def resolve_geometry(count, preset_id=DEFAULT_PRESET):
    """Return layout, tile dimensions, output dimensions, and encoding parameters."""
    if count not in (2, 4):
        raise ValueError(f"Comparison videos support 2 or 4 runs, got {count}")
    preset = PRESETS.get(preset_id or DEFAULT_PRESET)
    if preset is None:
        raise ValueError(f"Unknown compression preset: {preset_id!r}")
    if count == 2:
        tw, th = preset["tile_2"]
        out_w, out_h = tw, th * 2
        layout = "1x2"
    else:
        tw, th = preset["tile_4"]
        out_w, out_h = tw * 2, th * 2
        layout = "2x2"
    level = "5.1" if (out_w * out_h) > (1920 * 1080) else "4.2"
    return {
        "layout": layout,
        "preset": preset["id"],
        "tile_w": tw,
        "tile_h": th,
        "out_w": out_w,
        "out_h": out_h,
        "crf": preset["crf"],
        "ffmpeg_preset": preset["ffmpeg_preset"],
        "level": level,
    }


def build_filter_complex(count, tile_w, tile_h, fps=DEFAULT_FPS):
    """Build a resilient ffmpeg filtergraph for 2-up (vstack) or 4-up (2x2 grid)."""
    if count not in (2, 4):
        raise ValueError(f"Expected 2 or 4 inputs, got {count}")
    parts = []
    for idx in range(count):
        parts.append(
            f"[{idx}:v]"
            f"scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2:color=#070a12,"
            f"setsar=1,fps={fps}[v{idx}]"
        )
    if count == 2:
        parts.append("[v0][v1]vstack=inputs=2[v]")
    else:
        parts.append("[v0][v1]hstack=inputs=2[top]")
        parts.append("[v2][v3]hstack=inputs=2[bot]")
        parts.append("[top][bot]vstack=inputs=2[v]")
    return ";".join(parts)


def build_ffmpeg_command(input_paths, output_path, preset_id=DEFAULT_PRESET, fps=DEFAULT_FPS, progress_pipe=True):
    """Construct the full ffmpeg CLI invocation for composing a comparison video."""
    inputs = [Path(p) for p in input_paths]
    geom = resolve_geometry(len(inputs), preset_id=preset_id)
    fc = build_filter_complex(len(inputs), geom["tile_w"], geom["tile_h"], fps=fps)

    cmd = [FFMPEG, "-y", "-loglevel", "error"]
    if progress_pipe:
        cmd.extend(["-progress", "pipe:1", "-nostats"])
    for p in inputs:
        cmd.extend(["-i", str(p)])
    cmd.extend(
        [
            "-filter_complex",
            fc,
            "-map",
            "[v]",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            geom["ffmpeg_preset"],
            "-crf",
            str(geom["crf"]),
            "-profile:v",
            "high",
            "-level",
            geom["level"],
            "-pix_fmt",
            "yuv420p",
            "-color_range",
            "tv",
            "-r",
            str(fps),
            "-g",
            str(fps * 2),
            "-bf",
            "2",
            "-movflags",
            "+faststart",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            str(output_path),
        ]
    )
    return cmd, geom


def _meta_path(root):
    return Path(root).resolve() / "comparisons" / META_FILENAME


def _load_meta(root):
    p = _meta_path(root)
    try:
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_meta(root, data):
    p = _meta_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def record_comparison_meta(root, filename, entry):
    meta = _load_meta(root)
    meta[filename] = entry
    _save_meta(root, meta)


def delete_comparison(root, filename):
    """Delete a saved comparison video strictly inside <root>/comparisons/."""
    clean = sanitize_filename(filename)
    comp_dir = (Path(root).resolve() / "comparisons").resolve()
    target = (comp_dir / clean).resolve()
    try:
        target.relative_to(comp_dir)
    except ValueError:
        raise ValueError("Invalid comparison path")
    if not target.is_file():
        raise FileNotFoundError(f"Comparison video not found: {clean}")
    target.unlink()
    meta = _load_meta(root)
    if clean in meta:
        del meta[clean]
        _save_meta(root, meta)
    return clean


def list_comparisons(root):
    """Return metadata for all saved MP4 files in <root>/comparisons/, newest first."""
    comp_dir = (Path(root).resolve() / "comparisons").resolve()
    if not comp_dir.is_dir():
        return []
    meta = _load_meta(root)
    meta_dirty = False
    items = []
    mp4s = [p for p in comp_dir.iterdir() if p.is_file() and p.suffix.lower() == ".mp4" and not p.name.endswith(".tmp.mp4")]
    for p in mp4s:
        try:
            st = p.stat()
        except OSError:
            continue
        m = dict(meta.get(p.name) or {})
        if not m.get("width") or not m.get("height"):
            probed = probe_video(p)
            if probed:
                m.update(probed)
                meta[p.name] = m
                meta_dirty = True
        created_at = m.get("created_at") or datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        items.append(
            {
                "name": p.name,
                "url": f"/comparisons/{p.name}",
                "download_url": f"/comparisons/{p.name}?download=1",
                "size_bytes": st.st_size,
                "size_label": format_size_bytes(st.st_size),
                "width": int(m.get("width") or 0),
                "height": int(m.get("height") or 0),
                "duration_s": float(m.get("duration_s") or 0.0),
                "layout": str(m.get("layout") or ""),
                "preset": str(m.get("preset") or ""),
                "runs": list(m.get("runs") or []),
                "models": list(m.get("models") or []),
                "created_at": created_at,
                "mtime": st.st_mtime,
            }
        )
    if meta_dirty:
        try:
            _save_meta(root, meta)
        except Exception:
            pass
    items.sort(key=lambda x: x["mtime"], reverse=True)
    for item in items:
        item.pop("mtime", None)
    return items


def compose_comparison_video(
    input_paths,
    output_path,
    preset_id=DEFAULT_PRESET,
    fps=DEFAULT_FPS,
    on_progress=None,
    cancel_event=None,
):
    """Run ffmpeg to compose 2 or 4 input videos into output_path with progress reporting."""
    inputs = [Path(p).resolve() for p in input_paths]
    if len(inputs) not in (2, 4):
        raise ValueError(f"Expected 2 or 4 input videos, got {len(inputs)}")
    for p in inputs:
        if not p.is_file():
            raise FileNotFoundError(f"Input video not found: {p}")

    out_path = Path(output_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f".{out_path.stem}.tmp.mp4")

    durations = [probe_video(p).get("duration_s", 0.0) for p in inputs]
    target_duration = max([d for d in durations if d > 0.0] or [76.0])

    cmd, geom = build_ffmpeg_command(inputs, tmp_path, preset_id=preset_id, fps=fps, progress_pipe=True)

    started = time.monotonic()
    stderr_lines = []
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise RuntimeError("Comparison render cancelled")
            line = raw_line.strip()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                val = line.split("=", 1)[1].strip()
                if val.isdigit():
                    out_s = int(val) / 1_000_000.0
                    pct = min(99, max(0, int(round((out_s / max(0.1, target_duration)) * 100))))
                    if on_progress is not None:
                        on_progress(pct, out_s, target_duration)
            elif line == "progress=end" and on_progress is not None:
                on_progress(100, target_duration, target_duration)
        err_text = proc.stderr.read() if proc.stderr is not None else ""
        if err_text:
            stderr_lines.append(err_text.strip())
        rc = proc.wait()
        if rc != 0:
            detail = " ".join(stderr_lines).strip() or f"ffmpeg exited with status {rc}"
            raise RuntimeError(detail)
        if not tmp_path.is_file() or tmp_path.stat().st_size == 0:
            raise RuntimeError("ffmpeg produced an empty output file")
        os.replace(tmp_path, out_path)
    except Exception:
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass
        raise
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    elapsed_s = round(time.monotonic() - started, 2)
    probed = probe_video(out_path)
    size_bytes = out_path.stat().st_size
    return {
        "output_path": str(out_path),
        "name": out_path.name,
        "layout": geom["layout"],
        "preset": geom["preset"],
        "width": int(probed.get("width") or geom["out_w"]),
        "height": int(probed.get("height") or geom["out_h"]),
        "duration_s": float(probed.get("duration_s") or round(target_duration, 2)),
        "size_bytes": size_bytes,
        "size_label": format_size_bytes(size_bytes),
        "elapsed_s": elapsed_s,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("inputs", nargs="+", help="2 or 4 run directories (or highlight-reel.mp4 paths)")
    ap.add_argument("--preset", choices=list(PRESETS.keys()), default=DEFAULT_PRESET, help="Compression preset")
    ap.add_argument("--output", "-o", default="", help="Output MP4 path (defaults to comparisons/<auto>.mp4)")
    ap.add_argument("--fps", type=int, default=DEFAULT_FPS, help="Output frame rate (default 30)")
    args = ap.parse_args()

    resolved_inputs = []
    labels = []
    for raw in args.inputs:
        p = Path(raw)
        if p.is_dir():
            vid = p / "highlight-reel.mp4"
            if not vid.is_file():
                raise SystemExit(f"Missing highlight-reel.mp4 in {p}")
            resolved_inputs.append(vid)
            labels.append(p.name)
        elif p.is_file():
            resolved_inputs.append(p)
            labels.append(p.parent.name if p.name == "highlight-reel.mp4" else p.stem)
        else:
            raise SystemExit(f"Input not found: {raw}")

    geom = resolve_geometry(len(resolved_inputs), preset_id=args.preset)
    if args.output:
        out_path = Path(args.output)
    else:
        out_path = ROOT / "comparisons" / default_output_filename(labels, geom["layout"], args.preset)

    last_pct = [-1]

    def _cb(pct, out_s, total_s):
        if pct != last_pct[0] and (pct % 10 == 0 or pct == 100):
            last_pct[0] = pct
            print(f"[{pct:3d}%] {out_s:.1f}s / {total_s:.1f}s", flush=True)

    result = compose_comparison_video(
        resolved_inputs,
        out_path,
        preset_id=args.preset,
        fps=args.fps,
        on_progress=_cb,
    )
    print(
        f"Saved {result['output_path']} ({result['width']}x{result['height']}, "
        f"{result['size_label']}, {result['duration_s']}s) in {result['elapsed_s']}s"
    )


if __name__ == "__main__":
    main()

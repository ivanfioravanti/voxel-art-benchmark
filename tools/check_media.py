"""Validate final media, stats consistency, self-contained HTML and untouched prompt files for N worlds.

Usage: .venv/bin/python tools/check_media.py
Writes: .captures/run/media-check.json and .captures/run/film-grid.jpg (preview).
"""

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageStat

import catalog
import film

ROOT = Path(__file__).resolve().parents[1]
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
TMP = ROOT / ".captures" / "run" / "mediacheck"


def active_world_pairs():
    return [(w["id"], w["title"]) for w in catalog.active_worlds(ROOT)]


def probe(path):
    out = subprocess.run(
        [
            FFPROBE, "-v", "error", "-count_frames", "-show_entries",
            "format=duration,size,bit_rate,format_name:stream=index,codec_type,codec_name,profile,pix_fmt,width,height,r_frame_rate,avg_frame_rate,nb_read_frames,nb_frames,color_range,color_primaries",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    return json.loads(out.stdout)


def faststart(path):
    data = path.read_bytes()
    pos = 0
    order = []
    while pos + 8 <= len(data):
        size = int.from_bytes(data[pos : pos + 4], "big")
        typ = data[pos + 4 : pos + 8].decode("latin1")
        if size == 1:
            if pos + 16 > len(data):
                break
            size = int.from_bytes(data[pos + 8 : pos + 16], "big")
        elif size == 0:
            size = len(data) - pos
        order.append(typ)
        if size < 8:
            break
        pos += size
    return ("moov" in order and "mdat" in order and order.index("moov") < order.index("mdat")), order[:6]


def sample_frames(path, times, tag):
    TMP.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, t in enumerate(times):
        out = TMP / f"{tag}-{i:02d}.jpg"
        subprocess.run(
            [
                FFMPEG, "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                "-vf", "scale=480:-2", "-q:v", "2", str(out),
            ],
            check=True, capture_output=True,
        )
        if out.exists():
            frames.append(Image.open(out).convert("RGB"))
    return frames


def frame_stats(frames):
    means, stds = [], []
    for im in frames:
        a = np.asarray(im.convert("RGB"), dtype=np.float32)
        means.append(float(a.mean()))
        stds.append(float(a.std()))
    diffs = []
    for i in range(1, len(frames)):
        a = np.asarray(frames[i - 1].convert("RGB"), dtype=np.float32)
        b = np.asarray(frames[i].convert("RGB"), dtype=np.float32)
        diffs.append(float(np.abs(a - b).mean()))
    return means, stds, diffs


def check_video(path, kind="showcase", expected_frames=420, lo=12.0, hi=16.0, world_count=8):
    issues = []
    if not path.exists():
        return {"file": str(path.relative_to(ROOT)), "ok": False, "issues": ["missing"]}
    info = probe(path)
    streams = [s for s in info["streams"] if s.get("codec_type") == "video"]
    video = streams[0] if streams else {}
    fmt = info["format"]
    duration = float(fmt.get("duration", 0))
    fs_ok, atoms = faststart(path)
    actual_frames = int(video.get("nb_read_frames") or video.get("nb_frames") or 0)
    checks = {
        "h264": video.get("codec_name") == "h264",
        "profile": video.get("profile") in ("High", "Main", "Constrained Baseline"),
        "yuv420p": video.get("pix_fmt") == "yuv420p",
        "resolution": (video.get("width"), video.get("height")) in ((1920, 1080), (1280, 720)),
        "fps30": video.get("r_frame_rate") == "30/1",
        "duration": lo <= duration <= hi,
        "frames": abs(actual_frames - expected_frames) <= 2,
        "faststart": fs_ok,
        "no_audio": not any(s.get("codec_type") == "audio" for s in info["streams"]),
    }
    for k, v in checks.items():
        if not v:
            issues.append(f"{k} failed")
    dec = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-f", "null", "-"], capture_output=True, text=True)
    if dec.returncode != 0 or dec.stderr.strip():
        issues.append("decode errors: " + dec.stderr.strip()[:300])
    if kind == "showcase":
        times = [0.8, 2.6, 4.8, 7.0, 9.0, 11.2, 12.8, 13.5]
    else:
        rt = film.reel_timing(world_count)
        times = [0.9]
        for i in range(world_count):
            times.append(round(rt["intro_seconds"] + (i + 0.5) * rt["seg_seconds"], 2))
        times.append(round(max(0.5, duration - 0.8), 2))
    frames = sample_frames(path, times, f"{kind}-{path.stem}")
    means, stds, diffs = frame_stats(frames)
    dark = [i for i, m in enumerate(means) if m < 8]
    flat = [i for i, s in enumerate(stds) if s < 8]
    if len(frames) < len(times):
        issues.append(f"only {len(frames)}/{len(times)} sample frames decoded")
    if dark:
        issues.append(f"dark sample frames at {dark}")
    if flat:
        issues.append(f"flat sample frames at {flat}")
    motion = [d for d in diffs if d > 0.6]
    if len(motion) < max(2, len(diffs) - 2):
        issues.append(f"low motion/duplicate frames: diffs {[round(d, 2) for d in diffs]}")
    return {
        "file": str(path.relative_to(ROOT)),
        "ok": not issues,
        "issues": issues,
        "kind": kind,
        "duration": round(duration, 3),
        "size_bytes": path.stat().st_size,
        "bit_rate": int(fmt.get("bit_rate", 0)),
        "width": video.get("width"),
        "height": video.get("height"),
        "codec": video.get("codec_name"),
        "profile": video.get("profile"),
        "pix_fmt": video.get("pix_fmt"),
        "fps": video.get("r_frame_rate"),
        "frames": actual_frames,
        "faststart": fs_ok,
        "atoms": atoms,
        "sample_mean": [round(m, 1) for m in means],
        "sample_std": [round(s, 1) for s in stds],
        "sample_diff": [round(d, 2) for d in diffs],
        "checks": checks,
        "frames_sample": [f"{kind}-{path.stem}-{i:02d}.jpg" for i in range(len(frames))],
    }


def check_html(worlds, allow_cdn=False):
    issues = []
    for sid, _ in worlds:
        p = ROOT / sid / "index.html"
        if not p.exists():
            issues.append(f"{sid}: missing index.html")
            continue
        text = p.read_text(encoding="utf-8")
        if not allow_cdn:
            stripped = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            stripped = re.sub(r"(?m)^\s*//.*$", "", stripped)
            if "http://" in stripped or "https://" in stripped or "//cdn" in stripped:
                issues.append(f"{sid}: external URL found")
            if re.search(r"<script[^>]+\bsrc\s*=", text, re.I) or re.search(r"<link[^>]+\bhref\s*=\s*[\"']https?", text, re.I):
                issues.append(f"{sid}: external asset tag found")
            if re.search(r"@import\s+url|fetch\s*\(\s*[\"']https?", stripped):
                issues.append(f"{sid}: external fetch/import found")
        if "<canvas" not in text and "createElement('canvas')" not in text and 'createElement("canvas")' not in text:
            issues.append(f"{sid}: missing canvas")
        if len(text) < 4000:
            issues.append(f"{sid}: html unexpectedly small ({len(text)})")
    return issues


def check_untouched(worlds):
    issues = []
    cat = {w["id"]: w for w in catalog.load_catalog(ROOT).get("worlds", [])}
    active = {w["id"]: w for w in catalog.active_worlds(ROOT)}
    prompt_style = catalog.load_run_config(ROOT).get("prompt_style") or catalog.DEFAULT_PROMPT_STYLE
    for sid, _ in worlds:
        p = ROOT / sid / "prompt.md"
        if not p.exists():
            issues.append(f"{sid}/prompt.md missing")
            continue
        base_id = active.get(sid, {}).get("base_id", sid)
        if base_id in cat:
            expected = catalog.world_prompt(cat[base_id], prompt_style)
            if expected and expected not in p.read_text(encoding="utf-8"):
                issues.append(f"{sid}/prompt.md text differs from worlds.json ({prompt_style})")
    return issues


def make_film_grid(stats):
    scenes = stats["scenes"]
    TW, TH = 640, 360
    cols, rows = catalog.grid_layout(len(scenes))
    grid = Image.new("RGB", (cols * TW, rows * TH), "#080b12")
    d = ImageDraw.Draw(grid)
    fpath = "/System/Library/Fonts/Avenir Next.ttc"
    try:
        f = ImageFont.truetype(fpath, 22, index=2)
    except Exception:
        f = ImageFont.load_default()
    for i, s in enumerate(scenes):
        video = ROOT / s["id"] / "showcase.mp4"
        if not video.exists():
            continue
        frames = sample_frames(video, [6.5], f"grid-{s['id']}")
        if not frames:
            continue
        im = frames[0].resize((TW, TH), Image.Resampling.LANCZOS)
        x, y = (i % cols) * TW, (i // cols) * TH
        grid.paste(im, (x, y))
        d.rectangle((x, y + TH - 46, x + TW, y + TH), fill=(6, 9, 14))
        d.text((x + 14, y + TH - 36), f"{s['index']} · {s['title']}", font=f, fill=(245, 248, 253))
    out = ROOT / ".captures" / "run" / "film-grid.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    grid.save(out, quality=92)
    return out


def main():
    run_cfg = catalog.load_run_config(ROOT)
    worlds = active_world_pairs()
    n = len(worlds)
    report = {"videos": {}, "issues": [], "world_count": n}
    for sid, _ in worlds:
        r = check_video(ROOT / sid / "showcase.mp4", kind="showcase", expected_frames=420, lo=12.0, hi=16.0, world_count=n)
        report["videos"][sid] = r
        if not r["ok"]:
            report["issues"].append(f"{sid}/showcase.mp4: " + "; ".join(r["issues"]))

    rt = film.reel_timing(n)
    reel_path = ROOT / "highlight-reel.mp4"
    if reel_path.exists():
        reel = check_video(
            reel_path,
            kind="reel",
            expected_frames=rt["total_frames"],
            lo=max(10.0, rt["reel_seconds"] - 4.0),
            hi=rt["reel_seconds"] + 4.0,
            world_count=n,
        )
        report["videos"]["highlight-reel"] = reel
        if not reel["ok"]:
            report["issues"].append("highlight-reel.mp4: " + "; ".join(reel["issues"]))

    sheet = ROOT / "contact-sheet.png"
    if not sheet.exists():
        report["issues"].append("contact-sheet.png missing")
        sheet_info = {"exists": False}
    else:
        im = Image.open(sheet).convert("RGB")
        sd = max(ImageStat.Stat(im).stddev)
        sheet_info = {
            "exists": True,
            "size": list(im.size),
            "bytes": sheet.stat().st_size,
            "stddev": round(sd, 2),
            "ok": im.size[0] >= 2560 and im.size[1] >= 1440 and sd > 20,
        }
        if not sheet_info["ok"]:
            report["issues"].append(f"contact-sheet.png invalid: {sheet_info}")
    report["contact_sheet"] = sheet_info

    stats = json.loads((ROOT / "benchmark-stats.json").read_text(encoding="utf-8"))
    expected_model = run_cfg.get("model") or stats.get("model")
    tel = stats.get("telemetry", {})
    tt = tel.get("totals", {})
    sum_out = sum(s.get("output_tokens", 0) for s in stats.get("scenes", []))
    tel_ok = True
    if tt:
        tel_ok = (
            tt.get("output_tokens") == stats["totals"].get("output_tokens") == sum_out
            and tt.get("calls") == stats["totals"].get("model_calls")
            and abs(tt.get("parallel_tok_s", 0) - stats["totals"].get("parallel_tok_s", 0)) < 0.05
            and abs(tt.get("model_tok_s_aggregate", 0) - stats["totals"].get("model_tok_s_per_agent", 0)) < 0.05
        )
    stats_ok = (
        stats.get("model") == expected_model
        and len(stats.get("scenes", [])) == n
        and stats["totals"].get("console_errors", 0) == 0
        and stats["totals"].get("page_errors", 0) == 0
        and stats["totals"].get("browser_errors", 0) == 0
        and all(s.get("rendered_voxels", 0) > 0 for s in stats["scenes"])
        and all(
            (ROOT / s["id"] / "index.html").exists()
            and s["file_size_bytes"] == (ROOT / s["id"] / "index.html").stat().st_size
            for s in stats["scenes"]
        )
        and tel_ok
    )
    report["stats_ok"] = stats_ok
    if not stats_ok:
        report["issues"].append("benchmark-stats.json inconsistent or model/world count mismatch")
    allow_cdn = run_cfg.get("mode") == "scratch"
    html_issues = check_html(worlds, allow_cdn=allow_cdn)
    report["html_ok"] = not html_issues
    report["issues"].extend(html_issues)
    untouched = check_untouched(worlds)
    report["untouched_ok"] = not untouched
    report["issues"].extend(untouched)
    grid = make_film_grid(stats)
    report["film_grid"] = str(grid.relative_to(ROOT))
    report["ok"] = not report["issues"]
    out = ROOT / ".captures" / "run" / "media-check.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")

    print("=== MEDIA CHECK ===")
    for name, r in report["videos"].items():
        print(
            f"{name}: {'PASS' if r['ok'] else 'FAIL'} · {r.get('duration')}s · {r.get('frames')}f · "
            f"{r.get('codec')}/{r.get('profile')}/{r.get('pix_fmt')} · {r.get('width')}x{r.get('height')} · "
            f"{r.get('size_bytes', 0)/1e6:.1f} MB · faststart={r.get('faststart')}"
        )
        for i in r.get("issues", []):
            print("   -", i)
    print(f"contact sheet: {'PASS' if sheet_info.get('ok') else 'FAIL'} · {sheet_info.get('size')} · {sheet_info.get('bytes', 0)/1e6:.2f} MB")
    print(f"stats: {'PASS' if stats_ok else 'FAIL'} · telemetry: {'PASS' if tel_ok else 'FAIL'} · html: {'PASS' if report['html_ok'] else 'FAIL'} · untouched: {'PASS' if report['untouched_ok'] else 'FAIL'}")
    print("film grid:", report["film_grid"])
    if report["issues"]:
        print("ISSUES:")
        for i in report["issues"]:
            print(" -", i)
    print("OVERALL:", "PASS" if report["ok"] else "FAIL")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

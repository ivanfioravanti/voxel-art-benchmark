"""Compose a high-resolution benchmark contact sheet from hero captures + benchmark-stats.json.

Supports any world count N (4x2 at 3840x2160 for 8 worlds, 4x4 for 16 worlds, etc.).

Usage:
  .venv/bin/python tools/sheet.py
  .venv/bin/python tools/sheet.py --width 3840 --out contact-sheet.png
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import catalog

ROOT = Path(__file__).resolve().parents[1]
HEROES = ROOT / ".captures" / "heroes"

MAC_AVENIR = "/System/Library/Fonts/Avenir Next.ttc"
MAC_MENLO = "/System/Library/Fonts/Menlo.ttc"
MAC_DIN = "/System/Library/Fonts/Supplemental/DIN Alternate Bold.ttf"
LINUX_SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
LINUX_SANS_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
LINUX_MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
LINUX_MONO_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"

INK = (7, 10, 16)
WHITE = (247, 249, 253)
SOFT = (201, 210, 224)
MUTED = (143, 156, 178)
GOLD = (245, 205, 126)
GREEN = (120, 224, 150)
LINE = (35, 41, 54)
HAIR = (29, 34, 45)
OUTLINE = (57, 64, 78)


def font(size, weight="regular"):
    idx = {"regular": 7, "medium": 5, "demi": 2, "bold": 0, "heavy": 8, "italic": 4}.get(weight, 7)
    if Path(MAC_AVENIR).exists():
        return ImageFont.truetype(MAC_AVENIR, size, index=idx)
    fallback = LINUX_SANS_BOLD if weight in ("demi", "bold", "heavy") else LINUX_SANS
    if Path(fallback).exists():
        return ImageFont.truetype(fallback, size)
    return ImageFont.load_default()


def menlo(size, bold=False):
    if Path(MAC_MENLO).exists():
        return ImageFont.truetype(MAC_MENLO, size, index=1 if bold else 0)
    fallback = LINUX_MONO_BOLD if bold else LINUX_MONO
    if Path(fallback).exists():
        return ImageFont.truetype(fallback, size)
    return ImageFont.load_default()


def din(size):
    if Path(MAC_DIN).exists():
        return ImageFont.truetype(MAC_DIN, size)
    return font(size, "bold")


def rgb(hexstr):
    h = (hexstr or "#f2c777").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def tracked(draw, x, y, text, fnt, fill, spacing=2.0):
    for ch in text:
        draw.text((x, y), ch, font=fnt, fill=fill)
        x += draw.textlength(ch, font=fnt) + spacing
    return x


def fit_text(draw, text, fnt, max_width):
    if draw.textlength(text, font=fnt) <= max_width:
        return text
    cut = text
    while cut and draw.textlength(cut + "…", font=fnt) > max_width:
        cut = cut[:-1]
    return cut.rstrip() + "…"


def fit_font(draw, text, loader, max_width, start, minimum=12):
    size = start
    while size >= minimum:
        f = loader(size)
        if draw.textlength(text, font=f) <= max_width:
            return f
        size -= 1
    return loader(minimum)


def background(width, height):
    y = np.linspace(0, 1, height, dtype=np.float32)[:, None]
    x = np.linspace(0, 1, width, dtype=np.float32)[None, :]
    base = np.zeros((height, width, 3), dtype=np.float32)
    base[:, :, 0] = 7 + 5 * (1 - y) + 5 * np.exp(-((x - 0.08) ** 2 + (y - 0.95) ** 2) * 5)
    base[:, :, 1] = 10 + 7 * (1 - y) + 4 * np.exp(-((x - 0.08) ** 2 + (y - 0.95) ** 2) * 5)
    base[:, :, 2] = 16 + 14 * (1 - y) + 16 * np.exp(-((x - 0.92) ** 2 + (y - 0.08) ** 2) * 4)
    rng = np.random.default_rng(7)
    grain = rng.normal(0, 1.8, (height, width, 1)).astype(np.float32)
    base += grain
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB")


def rounded_image(img, size, radius):
    img = img.resize(size, Image.Resampling.LANCZOS)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=255)
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out, mask


def compute_geometry(n, width=3840):
    cols, rows = catalog.grid_layout(n)
    mx = 84
    gap = 32 if cols <= 4 else 22
    row_gap = 30 if rows <= 2 else 24
    grid_top = 332
    tile_w = (width - 2 * mx - (cols - 1) * gap) // cols
    tile_h = round(tile_w * 9 / 16)
    caption_h = 132 if cols <= 4 else 112
    footer_h = 472
    min_h = 2160 if rows <= 2 else 0
    height = max(min_h, grid_top + rows * (tile_h + caption_h) + (rows - 1) * row_gap + footer_h)
    return {
        "width": width,
        "height": height,
        "cols": cols,
        "rows": rows,
        "mx": mx,
        "gap": gap,
        "row_gap": row_gap,
        "grid_top": grid_top,
        "tile_w": tile_w,
        "tile_h": tile_h,
        "caption_h": caption_h,
    }


def _load_scene_frames(heroes_dir, scene_id, run_root, count=3):
    """Load up to `count` distinct views (hero + alternate angles/beats) for animated contact-sheet GIF."""
    heroes_dir = Path(heroes_dir)
    run_root = Path(run_root)
    hero_path = heroes_dir / f"{scene_id}.png"
    if not hero_path.exists():
        hero_path = heroes_dir / f"{scene_id}.jpg"
    if not hero_path.exists():
        raise FileNotFoundError(f"Missing hero capture: {heroes_dir / (scene_id + '.png')}")
    hero = Image.open(hero_path).convert("RGB")
    frames = [hero]

    # 1) Dedicated multi-view captures from tools/capture.py (<scene>-f2.jpg, <scene>-f3.jpg)
    for fi in range(2, count + 1):
        for ext in (".jpg", ".png"):
            cand = heroes_dir / f"{scene_id}-f{fi}{ext}"
            if cand.is_file():
                try:
                    frames.append(Image.open(cand).convert("RGB"))
                    break
                except Exception:
                    pass

    # 2) Fallback: agent preview multi-shot captures (.captures/agents/<scene>/shot1..2)
    if len(frames) < count:
        agent_dir = run_root / ".captures" / "agents" / scene_id
        for si in (1, 2, 3):
            if len(frames) >= count:
                break
            for ext in (".png", ".jpg"):
                cand = agent_dir / f"shot{si}{ext}"
                if cand.is_file():
                    try:
                        frames.append(Image.open(cand).convert("RGB"))
                        break
                    except Exception:
                        pass

    # 3) Fallback: slice quadrants from 2x2 strip image if present
    if len(frames) < count:
        for strip_cand in (
            heroes_dir / f"{scene_id}-strip.jpg",
            run_root / ".captures" / "agents" / scene_id / "strip.jpg",
        ):
            if strip_cand.is_file():
                try:
                    strip = Image.open(strip_cand).convert("RGB")
                    sw, sh = strip.size
                    hw, hh = sw // 2, sh // 2
                    for box in ((hw, 0, sw, hh), (0, hh, hw, sh), (hw, hh, sw, sh)):
                        if len(frames) >= count:
                            break
                        frames.append(strip.crop(box))
                    break
                except Exception:
                    pass

    while len(frames) < count:
        frames.append(hero)
    return frames[:count]


def _draw_tile_image(canvas_img, canvas_draw, tile_img, x, y, tile_w, tile_h, accent, index_label, compact, frame_idx=None, frame_total=3):
    card, _ = rounded_image(tile_img, (tile_w, tile_h), 20)
    canvas_img.alpha_composite(card, (x, y))
    canvas_draw.rounded_rectangle((x, y, x + tile_w - 1, y + tile_h - 1), radius=20, outline=OUTLINE, width=2)

    badge_w = 56 if compact else 62
    badge_h = 34 if compact else 40
    badge = Image.new("RGBA", (badge_w, badge_h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(badge)
    bd.rounded_rectangle((0, 0, badge_w - 1, badge_h - 1), radius=10, fill=(7, 10, 16, 178))
    bd.rounded_rectangle((0, 0, badge_w - 1, badge_h - 1), radius=10, outline=(255, 255, 255, 46), width=1)
    bd.text((13 if compact else 16, 6 if compact else 8), index_label, font=din(19 if compact else 23), fill=accent)
    canvas_img.alpha_composite(badge, (x + 14, y + 14))

    if frame_idx is not None and frame_total > 1:
        dot_r = 4 if compact else 5
        dot_gap = 12 if compact else 15
        pill_w = 18 + dot_gap * (frame_total - 1) + dot_r * 2
        pill_h = 22 if compact else 26
        pill = Image.new("RGBA", (pill_w, pill_h), (0, 0, 0, 0))
        pd = ImageDraw.Draw(pill)
        pd.rounded_rectangle((0, 0, pill_w - 1, pill_h - 1), radius=pill_h // 2, fill=(7, 10, 16, 176))
        pd.rounded_rectangle((0, 0, pill_w - 1, pill_h - 1), radius=pill_h // 2, outline=(255, 255, 255, 42), width=1)
        cy_dot = pill_h // 2
        for di in range(frame_total):
            cx_dot = 9 + dot_r + di * dot_gap
            fill_col = accent + (255,) if di == frame_idx else (255, 255, 255, 76)
            pd.ellipse((cx_dot - dot_r, cy_dot - dot_r, cx_dot + dot_r, cy_dot + dot_r), fill=fill_col)
        canvas_img.alpha_composite(pill, (x + tile_w - pill_w - 14, y + 14))

    canvas_draw.rounded_rectangle((x + 16, y + tile_h - 10, x + 16 + (64 if compact else 86), y + tile_h - 6), radius=2, fill=accent)


def render_sheet(
    stats_path=None,
    heroes_dir=None,
    out_path=None,
    width=3840,
    gif=True,
    gif_out_path=None,
    gif_width=1600,
    gif_duration_ms=1500,
):
    stats_path = Path(stats_path) if stats_path else ROOT / "benchmark-stats.json"
    heroes_dir = Path(heroes_dir) if heroes_dir else HEROES
    out_path = Path(out_path) if out_path else ROOT / "contact-sheet.png"
    run_root = stats_path.parent

    s = json.loads(stats_path.read_text(encoding="utf-8"))
    totals = s["totals"]
    scenes = s["scenes"]
    n = len(scenes)
    if n == 0:
        raise ValueError("benchmark-stats.json has no scenes")

    g = compute_geometry(n, width=width)
    W, H = g["width"], g["height"]
    MX, GAP, ROW_GAP = g["mx"], g["gap"], g["row_gap"]
    GRID_TOP, TILE_W, TILE_H, CAPTION_H = g["grid_top"], g["tile_w"], g["tile_h"], g["caption_h"]
    cols, rows = g["cols"], g["rows"]

    img = background(W, H).convert("RGBA")
    draw = ImageDraw.Draw(img)
    accent_gold = GOLD

    # soft glow behind the title area
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((80, -260, 1420, 380), fill=(236, 178, 92, 22))
    glow = glow.filter(ImageFilter.GaussianBlur(150))
    img.alpha_composite(glow)

    parallel_agents = s.get("parallel_agents") or totals.get("parallel_agents") or n
    mode = s.get("mode", "studio")
    prompt_style = (s.get("prompt_style") or catalog.DEFAULT_PROMPT_STYLE).strip().lower()
    prompt_badge = f"  ·  {prompt_style.upper()} PROMPTS" if prompt_style != "standard" else ""
    run_cfg = catalog.load_run_config(stats_path.parent)
    raw_track = str(s.get("track") or run_cfg.get("track") or "").strip().lower()
    is_mix = raw_track == "mix" or ("graphic mix" in str(s.get("benchmark") or "").lower())
    is_poly = (
        not is_mix
        and (
            raw_track == "poly"
            or catalog.is_graphic_world(run_cfg=s)
            or catalog.is_graphic_world(run_cfg=run_cfg)
            or ("poly-graphic" in str(s.get("benchmark") or "").lower())
        )
    )
    is_graphic_run = is_mix or is_poly
    is_iso = (
        not is_graphic_run
        and (
            catalog.is_iso_world(run_cfg=s)
            or catalog.is_iso_world(run_cfg=run_cfg)
            or ("isometric" in str(s.get("benchmark") or "").lower())
        )
    )
    is_bitmap = (
        not is_graphic_run
        and not is_iso
        and (
            catalog.is_bitmap_world(run_cfg=s)
            or catalog.is_bitmap_world(run_cfg=run_cfg)
            or ("bitmap" in str(s.get("benchmark") or "").lower())
        )
    )
    is_pixel_run = is_bitmap or is_iso
    is_anim = (
        not is_graphic_run
        and not is_pixel_run
        and (
            catalog.is_animation_world(run_cfg=s)
            or catalog.is_animation_world(run_cfg=run_cfg)
        )
    )
    run_track = raw_track or ("mix" if is_mix else ("poly" if is_poly else ("iso" if is_iso else ("bitmap" if is_bitmap else ("animation" if is_anim else "art")))))
    run_kind = "graphic" if is_graphic_run else ("iso" if is_iso else ("bitmap" if is_bitmap else ("animation" if is_anim else "art")))
    bench_title = s.get("benchmark") or catalog.benchmark_title(n, track=run_track, kind=run_kind)
    eyebrow_study = (
        "AUTONOMOUS ALL-STYLES GRAPHIC MIX"
        if is_mix
        else (
            "AUTONOMOUS POLY-GRAPHIC STUDY"
            if is_poly
            else (
                "AUTONOMOUS SIMCITY 2000 ISOMETRIC STUDY"
                if is_iso
                else (
                    "AUTONOMOUS HD-2D BITMAP STUDY"
                    if is_bitmap
                    else ("AUTONOMOUS VOXEL ANIMATION STUDY" if is_anim else "AUTONOMOUS VOXEL SCENE STUDY")
                )
            )
        )
    )

    # ---------------- header
    unit_hdr = "SCENARIOS" if is_graphic_run else ("CITIES" if is_iso else "WORLDS")
    tracked(
        draw,
        MX,
        72,
        f"{eyebrow_study}  /  {n} {unit_hdr}  ·  {parallel_agents} PARALLEL AGENTS  ·  {mode.upper()}{prompt_badge}",
        font(18, "demi"),
        (196, 188, 172),
        3.2,
    )
    title_font = fit_font(draw, bench_title, lambda sz: font(sz, "heavy"), 2220, 94, 54)
    draw.text((MX - 4, 98), bench_title, font=title_font, fill=WHITE)

    # model line
    display_model = catalog.resolve_export_model(s, fallback="unknown")
    draw.rounded_rectangle((MX, 224, MX + 5, 260), radius=2, fill=accent_gold)
    model_font = fit_font(draw, display_model, lambda sz: font(sz, "bold"), 2200, 37, 22)
    draw.text((MX + 20, 218), display_model, font=model_font, fill=WHITE)
    gen = s.get("generated_at", "")[:10]
    hw = f"{s['hardware']}  ·  " if s.get("hardware") else ""
    hyb = s.get("hybrid") if isinstance(s.get("hybrid"), dict) else None
    hyb_rev = int(hyb.get("revisions_requested") or 0) if hyb else 0
    hyb_rev_txt = f" ({hyb_rev} rev)" if hyb_rev else ""
    hyb_part = (
        f"coord {hyb.get('coordinator_share_pct', 0):.1f}% tok{hyb_rev_txt}  ·  "
        if hyb
        else ""
    )
    wall_part = f"{totals.get('agent_team_wall_label', '')} agent wall  ·  " if totals.get("agent_team_wall_label") else ""
    sub = (
        f"run {s.get('run', '')}  ·  {hw}{hyb_part}{n} standalone {'scenarios' if is_graphic_run else ('cities' if is_iso else 'worlds')}  ·  "
        f"{wall_part}{totals.get('duration_label', '')} end-to-end  ·  {gen}"
    )
    draw.text((MX + 21, 270), fit_text(draw, sub, menlo(17), 2260), font=menlo(17), fill=MUTED)

    # header stats
    err_total = (
        totals.get("console_errors", 0)
        + totals.get("page_errors", 0)
        + totals.get("browser_errors", 0)
    )
    parallel_rate = totals.get("parallel_tok_s", 0.0)
    distinct_styles = len({sc.get("style_name") or sc.get("kind") or "art" for sc in scenes})
    if is_graphic_run:
        first_stat = (
            ("RENDERED ELEMENTS", f"{totals.get('rendered_voxels', 0):,}", WHITE)
            if totals.get("rendered_voxels", 0) > 0
            else ("GRAPHIC STYLES", f"{distinct_styles}", WHITE)
        )
    else:
        first_stat = (
            "ISOMETRIC PIXELS" if is_iso else ("BITMAP PIXELS" if is_bitmap else "RENDERED VOXELS"),
            f"{totals.get('rendered_voxels', 0):,}",
            WHITE,
        )
    stat_blocks = [
        first_stat,
        ("OUTPUT TOKENS", f"{totals.get('output_tokens', 0):,}", WHITE),
        ("PARALLEL THROUGHPUT", f"{parallel_rate:.1f} tok/s" if parallel_rate else totals.get("duration_label", "—"), WHITE),
        ("BROWSER ERRORS", f"{err_total}", GREEN if err_total == 0 else (255, 130, 120)),
    ]
    col_starts = [2404, 2726, 3086, 3442]
    for (lab, val, col), cx in zip(stat_blocks, col_starts):
        tracked(draw, cx, 108, lab, menlo(13), (150, 162, 184), 2.2)
        vf = fit_font(draw, val, din, 310, 58, 30)
        draw.text((cx - 2, 128), val, font=vf, fill=col)

    peak_rate = totals.get("peak_parallel_tok_s")
    peak_txt = f"  ·  peak {peak_rate:.1f} tok/s" if peak_rate else ""
    cache_pct = totals.get("cache_hit_ratio")
    cache_txt = f"  ·  KV hit {cache_pct * 100:.1f}%" if isinstance(cache_pct, (int, float)) and cache_pct > 0 else ""
    sub_rt = (
        f"{parallel_agents} agents × {totals.get('model_tok_s_per_agent', 0.0):.1f} tok/s each"
        f"{peak_txt}{cache_txt}  ·  {totals.get('model_calls', 0)} calls"
    )
    draw.text((2404, 202), fit_text(draw, sub_rt, menlo(13), W - MX - 2404), font=menlo(13), fill=(150, 162, 184))

    for dx in (2376, 2700, 3060, 3414):
        draw.line((dx, 108, dx, 196), fill=HAIR, width=1)

    draw.line((MX, 318, W - MX, 318), fill=LINE, width=1)
    draw.line((MX, 318, MX + 150, 318), fill=accent_gold + (255,), width=3)

    # ---------------- tiles
    compact = cols > 4
    title_start = 24 if compact else 32
    sub_start = 15 if compact else 19
    stat_sz = 14 if compact else 17

    tile_placements = []
    for i, scene in enumerate(scenes):
        col = i % cols
        row = i // cols
        x = MX + col * (TILE_W + GAP)
        y = GRID_TOP + row * (TILE_H + CAPTION_H + ROW_GAP)
        accent = rgb(scene.get("accent", "#f2c777"))
        scene_frames = _load_scene_frames(heroes_dir, scene["id"], run_root, count=3)
        hero = scene_frames[0]
        index_label = scene.get("index", f"{i+1:02d}")
        tile_placements.append((x, y, accent, index_label, scene_frames))

        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle((x - 4, y - 2, x + TILE_W + 4, y + TILE_H + 16), radius=24, fill=(0, 0, 0, 150))
        shadow = shadow.filter(ImageFilter.GaussianBlur(18))
        img.alpha_composite(shadow)

        glow2 = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        g2 = ImageDraw.Draw(glow2)
        g2.rounded_rectangle((x, y, x + TILE_W, y + TILE_H), radius=22, outline=accent + (90,), width=5)
        glow2 = glow2.filter(ImageFilter.GaussianBlur(12))
        img.alpha_composite(glow2)

        _draw_tile_image(img, draw, hero, x, y, TILE_W, TILE_H, accent, index_label, compact)

        cy = y + TILE_H + (12 if compact else 16)
        right_label = f"{scene['iterations']} passes" if scene.get("iterations") else scene.get("duration_label", "")
        df = menlo(stat_sz, True)
        dw = draw.textlength(right_label, font=df) if right_label else 0
        tf = fit_font(draw, scene["title"], lambda sz: font(sz, "demi"), TILE_W - dw - 24, title_start, 14)
        draw.text((x + 1, cy - 2), scene["title"], font=tf, fill=WHITE)
        if right_label:
            draw.text((x + TILE_W - dw, cy + 5), right_label, font=df, fill=(214, 221, 234))

        line2 = scene.get("subtitle") or scene.get("style_name") or " ".join(scene.get("features", []))
        if is_graphic_run and scene.get("style_name") and scene["style_name"].lower() not in line2.lower():
            line2 = f"{scene['style_name']} · {line2}" if line2 else scene["style_name"]
        lf = fit_font(draw, line2, lambda sz: font(sz, "regular"), TILE_W - 8, sub_start, 12)
        draw.text((x + 1, cy + (34 if compact else 44)), fit_text(draw, line2, lf, TILE_W - 8), font=lf, fill=(176, 188, 208))

        sy = cy + (64 if compact else 80)
        scene_errs = scene.get("console_errors", 0) + scene.get("page_errors", 0) + scene.get("browser_errors", 0)
        count_lab = ("px" if compact else "bitmap px") if is_pixel_run else ("el" if (is_graphic_run and compact) else ("elements" if is_graphic_run else ("vox" if compact else "voxels")))
        parts = []
        if not is_graphic_run or scene.get("rendered_voxels", 0) > 0:
            parts.append((f"{scene.get('rendered_voxels', 0):,}", WHITE, count_lab))
        parts.append((f"{scene.get('output_tokens', 0):,}", WHITE, "tok" if compact else "output tokens"))
        if scene.get("model_tok_s"):
            parts.append((f"{scene['model_tok_s']:.1f}", WHITE, "tok/s"))
        parts.append((f"{scene_errs}", GREEN if scene_errs == 0 else (255, 130, 120), "err" if compact else "errors"))

        px = x + 1
        vf = menlo(stat_sz, True)
        lf2 = menlo(stat_sz)
        for idx_p, (val, vc, lab) in enumerate(parts):
            draw.text((px, sy), val, font=vf, fill=vc)
            px += draw.textlength(val, font=vf) + 5
            draw.text((px, sy), lab, font=lf2, fill=MUTED)
            px += draw.textlength(lab, font=lf2) + (12 if compact else 18)
            if idx_p < len(parts) - 1:
                draw.ellipse((px - (8 if compact else 12), sy + 7, px - (4 if compact else 7), sy + 11), fill=(104, 116, 136))
                px += 4 if compact else 6

    # ---------------- footer
    fy = GRID_TOP + rows * (TILE_H + CAPTION_H) + (rows - 1) * ROW_GAP + 6
    draw.line((MX, fy, W - MX, fy), fill=LINE, width=1)
    draw.line((MX, fy, MX + 90, fy), fill=accent_gold + (255,), width=3)

    tracked(draw, MX, fy + 30, "METHOD", menlo(14), GOLD, 2.6)
    per_agent_rate = totals.get("model_tok_s_per_agent", 0.0)
    rates = [sc.get("model_tok_s", 0.0) for sc in scenes if sc.get("model_tok_s")]
    rate_range = f" (range {min(rates):.1f}–{max(rates):.1f})" if len(rates) >= 2 else ""
    peak_note = f" Peak full-concurrency overlap: {totals['peak_parallel_tok_s']:.1f} tok/s." if totals.get("peak_parallel_tok_s") else ""
    cache_note = (
        f" Prompt-cache hit ratio: {totals['cache_hit_ratio'] * 100:.1f}%."
        if isinstance(totals.get("cache_hit_ratio"), (int, float)) and totals["cache_hit_ratio"] > 0
        else ""
    )
    count_method_line = (
        "Bitmap pixels are the total isometric pixel-art tiles, buildings, and sprite texels authored in each SimCity 2000-style world."
        if is_iso
        else (
            "Bitmap pixels are the total procedural pixel-art texels authored across textures and animated sprite frames in each HD-2D world."
            if is_bitmap
            else "Voxels are the live instanced-cuboid count reported by the final renderer for each world; scenery and animated blocks count once across shadow and reflection passes."
        )
    )
    method_lines = [
        count_method_line,
        f"Output tokens total {totals.get('output_tokens', 0):,} across {totals.get('model_calls', 0)} model calls ({s.get('token_measurement', 'provider usage / cl100k_base')}).",
        f"Throughput: {per_agent_rate:.1f} tok/s per agent{rate_range}. Effective parallel throughput: {parallel_rate:.1f} tok/s over {totals.get('agent_team_wall_label', '—')} team wall ({totals.get('full_run_tok_s', 0.0):.1f} tok/s full run).{peak_note}{cache_note}",
        f"Benchmark config: {n} worlds · {parallel_agents} parallel agents · mode={mode}. End-to-end wall clock: {totals.get('duration_label', '—')} (excludes media capture and verification).",
        f"Verification: headless Chromium over HTTP and file URLs, portrait layout, controls, HUD toggle, capture mode and FPS/WebGL checks — {err_total} total browser errors across all {n} worlds.",
    ]
    yy = fy + 62
    mf = font(17, "regular")
    for line in method_lines:
        draw.text((MX, yy), fit_text(draw, line, mf, 2260), font=mf, fill=(150, 162, 182))
        yy += 31

    cx = 2440
    tracked(draw, cx, fy + 30, "RUN COLOPHON", menlo(14), GOLD, 2.6)
    colophon_rows = [
        ("MODEL", s.get("model", "")),
        ("RUN", s.get("run", "")),
        ("HARDWARE", s.get("hardware") or "unspecified"),
        ("CONFIG", f"{n} worlds · {parallel_agents} parallel agents · mode={mode}"),
        (
            "TELEMETRY",
            f"{totals.get('output_tokens', 0):,} tok · {totals.get('model_calls', 0)} calls · "
            f"{per_agent_rate:.1f} tok/s/agent · {parallel_rate:.1f} tok/s parallel · {totals.get('duration_label', '—')}",
        ),
        (
            "RENDERER",
            s.get(
                "renderer",
                "IsoForge 2000 · 2:1 orthographic isometric pixel-art canvas · 90° rotation · Day/Golden/Night"
                if is_iso
                else (
                    "WebGL 2 · HD-2D pixel-art bitmaps · 2.5D billboards · shadows · bloom · tilt-shift"
                    if is_bitmap
                    else "WebGL 2 · instanced cuboids · shadows · reflections · bloom · FXAA"
                ),
            ),
        ),
        ("DELIVERABLES", f"contact-sheet.png · contact-sheet.gif · {n}× showcase.mp4 · highlight-reel.mp4 · benchmark-stats.json"),
        ("GRID", f"{W} × {H} ({cols} × {rows}) · tools/build.py · verify.py · capture.py · stats.py · sheet.py · film.py"),
    ]
    yy = fy + 62
    kf = menlo(14, True)
    vf = font(17, "regular")
    for key, val in colophon_rows:
        draw.text((cx, yy + 2), key, font=kf, fill=(143, 156, 178))
        draw.text((cx + 132, yy), fit_text(draw, str(val), vf, W - MX - (cx + 132)), font=vf, fill=(214, 221, 234))
        yy += 32

    draw.rounded_rectangle((MX, H - 118, MX + 4, H - 92), radius=2, fill=accent_gold)
    tracked(
        draw,
        MX + 18,
        H - 114,
        f"SINGLE-FILE WORLDS  ·  {n} × 14s SHOWCASES  ·  ONE HIGHLIGHT REEL  ·  ONE HIGH-RES CONTACT SHEET",
        menlo(13),
        (156, 167, 185),
        1.6,
    )
    hint = "EXPLORE:  python3 -m http.server 8000  →  index.html"
    hf = menlo(13)
    draw.text((W - MX - draw.textlength(hint, font=hf), H - 114), hint, font=hf, fill=(156, 167, 185))

    draw.line((MX, H - 76, W - MX, H - 76), fill=HAIR, width=1)
    tracked(draw, MX, H - 58, bench_title.upper(), menlo(12), (120, 131, 150), 2.4)
    right_text = f"{W} × {H}  ·  {cols} × {rows}  ·  " + s.get("model", "").upper()
    rf = menlo(12)
    draw.text((W - MX - draw.textlength(right_text, font=rf), H - 58), right_text, font=rf, fill=(120, 131, 150))

    img.convert("RGB").save(out_path, optimize=True)
    print(f"Wrote {out_path} ({out_path.stat().st_size:,} bytes, {W}x{H}, {cols}x{rows} grid for {n} worlds)")

    if gif:
        gif_path = Path(gif_out_path) if gif_out_path else out_path.with_suffix(".gif")
        gw = max(640, min(W, int(gif_width or 1600)))
        gh = max(360, int(round(H * (gw / W))))
        gif_frames = []
        for fi in range(3):
            frame_rgba = img.copy()
            fdraw = ImageDraw.Draw(frame_rgba)
            for x, y, accent, index_label, scene_frames in tile_placements:
                _draw_tile_image(
                    frame_rgba,
                    fdraw,
                    scene_frames[fi],
                    x,
                    y,
                    TILE_W,
                    TILE_H,
                    accent,
                    index_label,
                    compact,
                    frame_idx=fi,
                    frame_total=3,
                )
            rgb_small = frame_rgba.convert("RGB").resize((gw, gh), Image.Resampling.LANCZOS)
            gif_frames.append(rgb_small.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.FLOYDSTEINBERG))
        gif_frames[0].save(
            gif_path,
            save_all=True,
            append_images=gif_frames[1:],
            duration=max(300, int(gif_duration_ms or 1500)),
            loop=0,
            optimize=True,
            disposal=2,
        )
        print(f"Wrote {gif_path} ({gif_path.stat().st_size:,} bytes, {gw}x{gh}, 3-view animated GIF)")

    return out_path


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stats", default=None)
    ap.add_argument("--heroes", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--width", type=int, default=3840)
    ap.add_argument("--no-gif", action="store_true", help="skip generating 3-view animated contact-sheet.gif")
    ap.add_argument("--gif-out", default=None, help="optional output path for animated GIF")
    ap.add_argument("--gif-width", type=int, default=1600, help="pixel width of animated contact-sheet.gif (default: 1600)")
    ap.add_argument("--gif-duration", type=int, default=1500, help="milliseconds per frame in animated GIF (default: 1500)")
    args = ap.parse_args()
    render_sheet(
        args.stats,
        args.heroes,
        args.out,
        width=args.width,
        gif=not args.no_gif,
        gif_out_path=args.gif_out,
        gif_width=args.gif_width,
        gif_duration_ms=args.gif_duration,
    )


if __name__ == "__main__":
    main()

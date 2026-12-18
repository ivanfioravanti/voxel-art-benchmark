"""Capture clean 1920x1080 hero stills + scene metadata for every configured world.

Usage:
  .venv/bin/python tools/capture.py [scene_id_or_number ...] [--shots] [--t 2.0]

Outputs:
  .captures/heroes/<scene>.png   (1920x1080 clean hero)
  .captures/heroes/<scene>.jpg   (quality 94)
  .captures/heroes/<scene>-strip.jpg  (when --shots)
  .captures/run/scene_meta.json  (merged metadata + voxel counts + errors)
"""

import base64
import io
import json
import sys
import time
from pathlib import Path

from PIL import Image, ImageStat

import browserlib
import catalog
from build import build

ROOT = Path(__file__).resolve().parents[1]
HEROES = ROOT / ".captures" / "heroes"
META_PATH = ROOT / ".captures" / "run" / "scene_meta.json"


def decode(data_url):
    return Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGB")


def resolve_selectors(args):
    tuples = catalog.world_tuples(ROOT)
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


def capture(ids, make_strips=False, t=2.0, width=1920, height=1080):
    selected = resolve_selectors(ids)
    built = build(set(selected) if selected else None, quiet=False)
    ids = [i for i in selected if i in built] if selected else built
    titles = {name: title for _, name, title in catalog.world_tuples(ROOT)}
    HEROES.mkdir(parents=True, exist_ok=True)
    META_PATH.parent.mkdir(parents=True, exist_ok=True)
    meta = json.loads(META_PATH.read_text()) if META_PATH.exists() else {}
    ok = True
    with browserlib.browser() as (b, url):
        for name in ids:
            page = browserlib.new_page(b, width, height)
            try:
                t0 = time.time()
                page.goto(f"{url}/{name}/index.html?capture", wait_until="load")
                page.wait_for_function("window.world && window.world.ready === true", timeout=45000)
                page.wait_for_timeout(200)
                info = page.evaluate(
                    """(t) => ({
                      count: world.count,
                      hero: world.hero,
                      shots: world.shots,
                      meta: { title: world.meta.title, subtitle: world.meta.subtitle, features: world.meta.features, accent: world.meta.accent, shotLabels: world.meta.shotLabels },
                      settings: { fov: world.settings.fov },
                      state: world.state(),
                      webglError: world.webglError()
                    })""",
                    t,
                )
                hero = decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t, info["hero"]]))
                if hero.size != (width, height):
                    raise AssertionError(f"unexpected capture size {hero.size}")
                sd = max(ImageStat.Stat(hero).stddev)
                if sd < 9:
                    raise AssertionError(f"hero frame is blank (stddev {sd:.2f})")
                hero.save(HEROES / f"{name}.png")
                hero.resize((1600, 900), Image.Resampling.LANCZOS).save(HEROES / f"{name}.jpg", quality=94)
                if make_strips:
                    frames = [hero]
                    for cam in info["shots"][:3]:
                        frames.append(decode(page.evaluate("([t,cam])=>world.capture(t,cam,'image/png')", [t, cam])))
                    strip = Image.new("RGB", (1920, 1080), "#080b12")
                    for j, img in enumerate(frames[:4]):
                        strip.paste(img.resize((960, 540), Image.Resampling.LANCZOS), ((j % 2) * 960, (j // 2) * 540))
                    strip.save(HEROES / f"{name}-strip.jpg", quality=92)
                errors = list(page._voxel_errors)
                if errors:
                    raise AssertionError("; ".join(errors[:3]))
                meta[name] = {
                    "name": name,
                    "title": titles.get(name, name),
                    "count": info["count"],
                    "meta": info["meta"],
                    "hero": info["hero"],
                    "shots": info["shots"],
                    "fov": info["settings"]["fov"],
                    "webglError": info["webglError"],
                    "browser_errors": len(errors),
                    "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "capture_ms": round((time.time() - t0) * 1000),
                }
                META_PATH.write_text(json.dumps(meta, indent=2) + "\n")
                print(f"[{name}] OK · {info['count']:,} voxels · {meta[name]['capture_ms']}ms · {HEROES / (name + '.jpg')}", flush=True)
            except Exception as exc:
                ok = False
                print(f"[{name}] FAILED: {type(exc).__name__}: {exc}", flush=True)
                for e in getattr(page, "_voxel_errors", [])[:5]:
                    print("   ERROR:", e[:500], flush=True)
            finally:
                page.close()
    return ok


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    t = 2.0
    if "--t" in sys.argv:
        t = float(sys.argv[sys.argv.index("--t") + 1])
    ok = capture(args, make_strips="--shots" in sys.argv, t=t)
    sys.exit(0 if ok else 1)

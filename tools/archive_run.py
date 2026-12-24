"""Stage a self-contained archive of this benchmark run under runs/<run-id>/.

Usage: .venv/bin/python tools/archive_run.py
"""

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = json.loads((ROOT / "tools" / "run.json").read_text())
DEST = ROOT / "runs" / RUN["run"]
WORLDS = ["medieval-castle", "mediterranean-harbor", "floating-sky-island", "pirate-cove", "jungle-temple", "treehouse-village", "cyberpunk-alley", "alpine-village"]


def copy(src, dst):
    src, dst = Path(src), Path(dst)
    if not src.exists():
        return
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".DS_Store", "__pycache__", "*.pyc"))
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def main():
    if DEST.exists():
        shutil.rmtree(DEST)
    DEST.mkdir(parents=True)
    for f in ["AGENTS.md", "README.md", "RUN.md", "index.html", "benchmark-stats.json", "contact-sheet.png", "contact-sheet.gif", "highlight-reel.mp4", ".gitignore"]:
        copy(ROOT / f, DEST / f)
    copy(ROOT / "START.md", DEST / "START.md")
    copy(ROOT / "docs", DEST / "docs")
    copy(ROOT / "src", DEST / "src")
    copy(ROOT / "tools", DEST / "tools")
    for w in WORLDS:
        for f in ["prompt.md", "index.html", "showcase.mp4"]:
            copy(ROOT / w / f, DEST / w / f)
    # evidence: captures, verification reports, timings, media check
    copy(ROOT / ".captures" / "heroes", DEST / ".captures" / "heroes")
    copy(ROOT / ".captures" / "run" / "verified", DEST / ".captures" / "run" / "verified")
    copy(ROOT / ".captures" / "run" / "scene_meta.json", DEST / ".captures" / "run" / "scene_meta.json")
    copy(ROOT / ".captures" / "run" / "timeline.json", DEST / ".captures" / "run" / "timeline.json")
    copy(ROOT / ".captures" / "run" / "media-check.json", DEST / ".captures" / "run" / "media-check.json")
    copy(ROOT / ".captures" / "run" / "agent-telemetry.json", DEST / ".captures" / "run" / "agent-telemetry.json")
    copy(ROOT / ".captures" / "run" / "film-grid.jpg", DEST / ".captures" / "run" / "film-grid.jpg")
    for w in WORLDS:
        for f in ["timing.json", "metrics.json"]:
            copy(ROOT / ".captures" / "agents" / w / f, DEST / ".captures" / "agents" / w / f)
        copy(ROOT / ".captures" / "film" / f"{w}.json", DEST / ".captures" / "film" / f"{w}.json")
    copy(ROOT / ".captures" / "film" / "reel.json", DEST / ".captures" / "film" / "reel.json")
    (DEST / "tools" / "run.json").write_text(json.dumps(RUN, indent=2) + "\n")
    (DEST / "START.md").write_text(
        f"# Completed run: {RUN['run']}\n\n"
        f"Model: **{RUN['model']}** ({RUN.get('hardware', '')}).\n\n"
        "This folder is a self-contained archive of the run: prompts, sources, build/preview/verify/media tools,\n"
        "the eight standalone worlds, showcase clips, 4K contact sheet, highlight reel, benchmark stats,\n"
        "hero captures, verification reports, author timings and the media validation report.\n\n"
        "Reproduce from this folder:\n\n"
        "```sh\n"
        "python3 -m http.server 8000 --bind 127.0.0.1   # open http://127.0.0.1:8000/\n"
        ".venv/bin/python tools/build.py\n"
        ".venv/bin/python tools/verify.py\n"
        ".venv/bin/python tools/verify.py --gallery\n"
        ".venv/bin/python tools/capture.py --shots\n"
        ".venv/bin/python tools/stats.py\n"
        ".venv/bin/python tools/sheet.py\n"
        ".venv/bin/python tools/film.py\n"
        ".venv/bin/python tools/film.py --reel\n"
        ".venv/bin/python tools/check_media.py\n"
        "```\n\n"
        "The original benchmark instructions and prompts are unchanged; see `AGENTS.md`, `README.md` and `RUN.md`.\n"
    )
    total = sum(p.stat().st_size for p in DEST.rglob("*") if p.is_file())
    print(f"Archived run to {DEST} ({total/1e6:.1f} MB)")


if __name__ == "__main__":
    main()

"""Append project events to JSONL. Only explicitly selected evidence is saved."""

import argparse
import difflib
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import traceback
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRACE_DIR = ROOT / "traces"


def run_id():
    name = os.getenv("VOXEL_TRACE", "local")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", name):
        raise ValueError("VOXEL_TRACE must be a short run name, e.g. coast-01")
    return name


def digest(data):
    return hashlib.sha256(data).hexdigest()


def html_info(scene):
    path = ROOT / scene / "index.html"
    if not path.is_file():
        return {}
    data = path.read_bytes()
    return {"html_sha256": digest(data), "file_size_bytes": len(data)}


def append(event, scene=None, *, origin="observed", **fields):
    run = run_id()
    if run == "off":
        return
    thread = os.getenv("VOXEL_THREAD") or os.getenv("CODEX_THREAD_ID")
    if thread and os.getenv("VOXEL_SOURCE") == "1":
        fields["thread"] = digest(thread.encode())[:20]
    row = dict(
        schema_version=1,
        recorded_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        run=run,
        model=os.getenv("VOXEL_MODEL") or None,
        scene=scene,
        event=event,
        origin=origin,
        **fields,
    )
    TRACE_DIR.mkdir(exist_ok=True)
    with (TRACE_DIR / f"{run}.jsonl").open("a", encoding="utf-8") as log:
        fcntl.flock(log, fcntl.LOCK_EX)
        log.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        log.flush()


@contextmanager
def step(event, scene=None):
    """Record completed operations and the project location of failed checks."""
    if run_id() == "off":
        yield None
        return
    started = time.monotonic()
    fields = {}
    try:
        yield fields
    except BaseException as exc:
        # An exception message can contain machine-specific paths, URLs or secrets.
        fields.update(status="failed", error_type=type(exc).__name__)
        for frame in traceback.extract_tb(exc.__traceback__):
            path = Path(frame.filename)
            if path.parent == ROOT / "tools" and path.name != "build_log.py":
                fields["failed_at"] = f"tools/{path.name}:{frame.lineno}"
        raise
    else:
        fields["status"] = "passed"
    finally:
        fields["elapsed_ms"] = round(1000 * (time.monotonic() - started))
        if scene and "html_sha256" not in fields:
            fields.update(html_info(scene))
        append(event, scene, **fields)


def unified_patch(scene, before, after):
    path = f"{scene}/index.html"
    lines = difflib.unified_diff(
        before.decode().splitlines(keepends=True),
        after.decode().splitlines(keepends=True),
        f"a/{path}",
        f"b/{path}",
        n=2,
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in lines
    )


def build_details(scene, before, after, root=None):
    """The HTML embeds the exact scene, renderer and controls used in this build."""
    base = Path(root) if root is not None else ROOT
    prompt_path = base / scene / "prompt.md"
    details = {
        "prompt": prompt_path.read_text(encoding="utf-8").strip() if prompt_path.is_file() else "",
        "previous_html_sha256": digest(before) if before is not None else None,
        "changed": before != after,
    }
    # Prepared runs opt in. Keep a source even if the subsequent browser check fails.
    if os.getenv("VOXEL_SOURCE") == "1" and run_id() != "off":
        sha = digest(after)
        relative = f"{run_id()}/revisions/{sha}.html"
        target = TRACE_DIR / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(after)
        if digest(target.read_bytes()) != sha:
            raise ValueError("Stored source hash mismatch")
        details.update(source=relative, html_sha256=sha, file_size_bytes=len(after))
    if before is not None and before != after and os.getenv("VOXEL_DIFF") == "1":
        details["patch"] = unified_patch(scene, before, after)
    return details


def preview_file(path):
    """Keep each distinct JPEG so later renders cannot overwrite the evidence."""
    run = run_id()
    if run == "off":
        return None
    data = path.read_bytes()
    relative = f"{run}/{digest(data)}.jpg"
    target = TRACE_DIR / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_bytes(data)
    return relative


def export():
    run = run_id()
    log = TRACE_DIR / f"{run}.jsonl"
    data = log.read_bytes()
    attachments = set()
    for line in data.splitlines():
        row = json.loads(line)
        if row["run"] != run:
            raise ValueError("Mismatched run ID")
        if source := row.get("source"):
            if (
                not re.fullmatch(rf"{run}/revisions/[a-f0-9]{{64}}\.html", source)
                or Path(source).stem != row["html_sha256"]
            ):
                raise ValueError("Invalid revision name")
            attachments.add(source)
        for key in ("preview", "comparison", "shot_strip"):
            if relative := row.get(key):
                if not re.fullmatch(rf"{run}/[a-f0-9]{{64}}\.jpg", relative):
                    raise ValueError("Invalid attachment name")
                attachments.add(relative)
    out = TRACE_DIR / f"{run}.zip"
    with zipfile.ZipFile(
        out.with_suffix(".zip.tmp"), "w", zipfile.ZIP_DEFLATED
    ) as bundle:
        bundle.writestr(log.name, data)
        for relative in sorted(attachments):
            content = (TRACE_DIR / relative).read_bytes()
            if digest(content) != Path(relative).stem:
                raise ValueError(f"Attachment hash mismatch for {relative}")
            bundle.writestr(relative, content)
    out.with_suffix(".zip.tmp").replace(out)
    print(out)


def snapshot(args):
    """Record a standalone HTML revision without invoking the original builder."""
    scene = args.scene
    if args.browser_errors is not None and args.browser_errors < 0:
        raise ValueError("Negative error count")
    previous = ROOT / ".captures" / run_id() / scene / "previous.html"
    with step("snapshot", scene) as fields:
        html = (ROOT / scene / "index.html").read_bytes()
        before = previous.read_bytes() if previous.is_file() else None
        fields.update(build_details(scene, before, html))
        if args.preview:
            if not args.preview.read_bytes().startswith(b"\xff\xd8\xff"):
                raise ValueError("Expected a JPEG preview")
            fields["preview"] = preview_file(args.preview)
        if args.browser_errors is not None:
            fields["reported_browser_errors"] = args.browser_errors
            fields["browser_status"] = "failed" if args.browser_errors else "passed"
        if args.error:
            fields["browser_error"] = args.error
            fields["browser_status"] = "failed"
        previous.parent.mkdir(parents=True, exist_ok=True)
        previous.write_bytes(html)


def main():
    config = ROOT / "tools" / "run.json"
    if config.exists():
        defaults = json.loads(config.read_text())
        os.environ.setdefault("VOXEL_TRACE", defaults["run"])
        os.environ.setdefault("VOXEL_MODEL", defaults["model"])
        if defaults.get("record_source"):
            os.environ.setdefault("VOXEL_SOURCE", "1")
            os.environ.setdefault("VOXEL_DIFF", "1")
    scenes = sorted(p.parent.name for p in ROOT.glob("*/prompt.md"))

    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="cmd", required=True)
    note = subs.add_parser(
        "note", help="Save a short, shareable observation about a scene"
    )
    note.add_argument("scene", choices=scenes)
    note.add_argument(
        "--outcome", choices=["improved", "regressed", "mixed", "unchanged"]
    )
    plan = subs.add_parser("plan", help="Record a shareable design brief")
    plan.add_argument("scene", choices=scenes)
    plan.add_argument("--goal", required=True)
    plan.add_argument("--approach", required=True)
    critique = subs.add_parser(
        "critique", help="Assess the current version before editing"
    )
    critique.add_argument("scene", choices=scenes)
    critique.add_argument("--issue", required=True)
    critique.add_argument("--check", required=True)
    start = subs.add_parser("start", help="Record the start of work on a prompt")
    start.add_argument("scene", choices=scenes)
    snap = subs.add_parser("snapshot", help="Record a standalone scene revision")
    snap.add_argument("scene", choices=scenes)
    snap.add_argument("--error", help="Shareable browser error or render failure")
    snap.add_argument("--preview", type=Path, help="JPEG from the current revision")
    snap.add_argument(
        "--browser-errors", type=int, help="Observed console and page error count"
    )
    for field in ("issue", "change", "check", "result"):
        note.add_argument("--" + field, required=True)
    subs.add_parser(
        "export", help="Bundle logged scene events, images and source revisions"
    )
    args = parser.parse_args()
    if run_id() == "off":
        parser.error("Tracing is off. Set VOXEL_TRACE to the run name.")
    # A missing local Codex session must not stop a build or its evidence export.
    if (TRACE_DIR / "private" / "binding.json").is_file():
        try:
            import agent_events

            agent_events.sync()
        except (OSError, ValueError, KeyError, ImportError) as exc:
            print(
                f"Agent event sync skipped ({type(exc).__name__}). Run tools/agent_events.py sync to retry.",
                file=sys.stderr,
            )
    if args.cmd == "export":
        export()
    elif args.cmd == "start":
        append(
            "start",
            args.scene,
            prompt=(ROOT / args.scene / "prompt.md").read_text().strip(),
        )
    elif args.cmd == "snapshot":
        snapshot(args)
    elif args.cmd == "plan":
        append(
            "plan", args.scene, origin="author", goal=args.goal, approach=args.approach
        )
    elif args.cmd == "critique":
        info = html_info(args.scene)
        if not info:
            parser.error("A critique requires an existing HTML version.")
        append(
            "critique",
            args.scene,
            origin="author",
            issue=args.issue,
            check=args.check,
            **info,
        )
    else:
        append(
            "review",
            args.scene,
            origin="author",
            issue=args.issue,
            change=args.change,
            check=args.check,
            result=args.result,
            **({"outcome": args.outcome} if args.outcome else {}),
            **html_info(args.scene),
        )
        print(TRACE_DIR / f"{run_id()}.jsonl")


if __name__ == "__main__":
    main()

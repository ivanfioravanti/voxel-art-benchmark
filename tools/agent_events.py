"""Local-only, allowlisted client events. No raw session or provider payloads."""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Never put these records in the image bundle or the public build log.
PRIVATE = ROOT / "traces" / "private"
SENSITIVE = re.compile(
    r"(?i)(?:\.(?:codex|ssh|aws|gnupg|netrc|npmrc|env|pi/agent)\b|traces/private|"
    r"(?:password|passwd|credential|secret|api[_-]?key|authorization|cookie|access[_-]?token|"
    r"refresh[_-]?token|hf_token|github_token)\b|"
    r"-----BEGIN .*PRIVATE KEY|\bbearer\s|\b(?:gh[pousr]_|hf_|sk-|github_pat_)[\w-]{10,}|"
    r"\b(?:printenv|env|set|export)\s*(?:$|[;|])|://[^/\s]+:[^/\s]+@|"
    r"<(?:system|developer|environment_context|INSTRUCTIONS)>|encrypted_content|raw_content)"
)
USAGE = {
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "thinking_tokens",
    "total_tokens",
    "cache_read_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "input",
    "output",
    "cacheRead",
    "cacheWrite",
    "totalTokens",
}


def key(s):
    return hashlib.sha256(str(s).encode()).hexdigest()[:20]


def clean(text, limit=32000):
    if not isinstance(text, str):
        return None
    if SENSITIVE.search(text):
        return "[filtered]"
    text = text.replace(str(ROOT), ".").replace(str(Path.home()), "~")
    text = re.sub(r"/(?:Users|home)/[^/\s]+", "~", text)
    text = re.sub(r"(https?://[^\s?#]+)[?#][^\s]+", r"\1?[filtered]", text)
    text = re.sub(r"[A-Za-z0-9+/=_-]{160,}", "[binary omitted]", text)
    return text if len(text) <= limit else text[:limit] + " [truncated]"


def usage(values):
    return {
        k: v
        for k, v in (values or {}).items()
        if k in USAGE and type(v) in (int, float)
    }


def visible(parts):
    if isinstance(parts, str):
        return clean(parts)
    return clean(
        "\n".join(
            p["text"]
            for p in (parts or [])
            if isinstance(p, dict)
            and p.get("type") in ("Text", "text", "output_text", "input_text")
            and isinstance(p.get("text"), str)
        )
    )


def event(kind, **fields):
    return {"event": kind, **{k: v for k, v in fields.items() if v is not None}}


def client_item(item, *, excerpts=False):
    """Codex UI items only. Never fall back to provider response contents."""
    kind = item.get("type")
    if kind in (
        "AgentMessage",
        "agentMessage",
        "agent_message",
        "UserMessage",
        "userMessage",
        "Plan",
        "plan",
    ):
        phase = item.get("phase")
        if phase not in (None, "commentary", "final_answer", "final"):
            return
        text = visible(item.get("content", item.get("text")))
        if text:
            yield event(
                "message",
                role="user" if kind.lower() == "usermessage" else "assistant",
                phase=phase or ("plan" if kind.lower() == "plan" else None),
                text=text,
            )
    elif kind in ("Reasoning", "reasoning"):
        # Only the readable sections of a completed client display item.
        # The provider's reasoning text, private channels and opaque blobs are never read.
        sections = item.get("summary_text", item.get("summary", []))
        if isinstance(sections, list):
            for section in sections:
                if isinstance(section, str) and section.strip():
                    yield event("display_summary", text=clean(section))
    elif kind in ("ImageView", "imageView", "image_view"):
        path = item.get("path")
        if isinstance(path, str):
            # Record the reviewed project file, never image bytes or outside paths.
            try:
                relative = (ROOT / path).resolve().relative_to(ROOT)
            except (ValueError, OSError, RuntimeError):
                yield event("image_view", path="[filtered]")
            else:
                yield event("image_view", path=clean(str(relative)))
    elif kind in ("CommandExecution", "commandExecution", "command_execution"):
        cmd = item.get("command")
        if isinstance(cmd, list):
            cmd = (
                cmd[-1] if len(cmd) >= 3 and cmd[-2] in ("-lc", "-c") else " ".join(cmd)
            )
        cmd = clean(cmd)
        output = item.get("aggregated_output", item.get("aggregatedOutput", ""))
        d = item.get("duration") or {}
        ms = (
            round(1000 * d.get("secs", 0) + d.get("nanos", 0) / 1e6)
            if isinstance(d, dict) and d
            else item.get("durationMs")
        )
        yield event(
            "command",
            command=cmd,
            exit_code=item.get("exit_code", item.get("exitCode")),
            status=item.get("status"),
            duration_ms=ms,
            output_chars=len(output or ""),
            output=clean(output, 64000)
            if excerpts and cmd and cmd != "[filtered]" and output
            else None,
        )
    elif kind in ("FileChange", "fileChange", "file_change"):
        changes = item.get("changes", [])
        if isinstance(changes, dict):
            changes = [
                dict(change, path=path)
                for path, change in changes.items()
                if isinstance(change, dict)
            ]
        for c in changes:
            action = c.get("kind", c.get("type"))
            if isinstance(action, dict):
                action = action.get("type")
            yield event(
                "file_change",
                path=clean(c.get("path")),
                action=clean(action),
                status=item.get("status"),
                diff=clean(c.get("diff")) if excerpts else None,
            )
    elif kind in (
        "McpToolCall",
        "mcpToolCall",
        "mcp_tool_call",
        "DynamicToolCall",
        "dynamicToolCall",
    ):
        args = item.get("arguments")
        yield event(
            "tool",
            tool=clean(item.get("tool")),
            server=clean(item.get("server")),
            title=clean(args.get("title")) if isinstance(args, dict) else None,
            status=item.get("status"),
            duration_ms=item.get("durationMs"),
        )
    elif kind in ("SubAgentActivity", "collabAgentToolCall", "CollabAgentToolCall"):
        yield event(
            "worker",
            action=clean(item.get("kind", item.get("tool"))),
            worker=clean(item.get("agent_path")),
            worker_model=clean(item.get("model")),
            effort=clean(item.get("reasoning_effort")),
        )
    elif kind in ("WebSearch", "webSearch", "web_search"):
        yield event("search", query=clean(item.get("query")))


def codex_record(r, excerpts):
    k = r.get("type")
    p = r.get("payload") or {}
    if k == "token_usage_record":
        yield event("usage", usage=usage(p.get("usage")), scope="response")
    elif k == "event_msg":
        if p.get("type") == "item_completed":
            yield from client_item(p["item"], excerpts=excerpts)
        elif p.get("type") in ("task_started", "task_complete", "turn_aborted"):
            yield event(p["type"], duration_ms=p.get("duration_ms"))
        elif p.get("type") == "token_count" and p.get("info"):
            yield event(
                "usage",
                usage=usage(p["info"].get("total_token_usage")),
                scope="cumulative",
            )
    elif k in ("item.completed", "item/completed"):
        yield from client_item(
            r.get("item") or r.get("params", {}).get("item", {}), excerpts=excerpts
        )
    elif k in ("turn.started", "turn.completed", "turn.failed"):
        yield event(k, usage=usage(r.get("usage")))


def codex_files(thread, home):
    """Follow only worker starts from the bound thread, within one project."""
    todo = [(thread, None)]
    seen = set()
    while todo:
        tid, parent = todo.pop()
        if tid in seen:
            continue
        if not re.fullmatch(r"[a-f0-9-]{36}", tid):
            raise ValueError("Invalid Codex thread ID")
        seen.add(tid)
        paths = list(home.glob(f"*/*/*/rollout-*-{tid}.jsonl"))
        if not paths and parent:
            continue
        if len(paths) != 1:
            raise ValueError("Expected one saved Codex session for the selected thread")
        path = paths[0]
        with path.open("rb") as f:
            head = json.loads(f.readline())
            m = head["payload"]
            if (
                head["type"] != "session_meta"
                or m["id"] != tid
                or Path(m["cwd"]).resolve() != ROOT
                or m.get("parent_thread_id") != parent
            ):
                raise ValueError("Codex thread, project or parent mismatch")
            if m.get("forked_from_id") and not m.get("subagent_history_start_ordinal"):
                raise ValueError("Cannot separate inherited history")
            rows = []
            for line_no, line in enumerate(f, 1):
                if line_no <= m.get(
                    "subagent_history_start_ordinal", 0
                ) or not line.endswith(b"\n"):
                    continue
                if not any(
                    tag in line[:150]
                    for tag in (
                        b'"event_msg"',
                        b'"turn_context"',
                        b'"token_usage_record"',
                    )
                ):
                    continue
                r = json.loads(line)
                p = r.get("payload", {})
                if r.get("type") == "event_msg" and p.get("type") == "item_completed":
                    item = p["item"]
                    if (
                        item.get("type") == "SubAgentActivity"
                        and item.get("kind") == "started"
                        and item.get("agent_thread_id")
                    ):
                        todo.append((item["agent_thread_id"], tid))
                rows.append((line_no, r))
        yield tid, m.get("agent_path", "/root"), rows


def codex_events(thread, home, excerpts=False):
    for tid, actor, records in codex_files(thread, home):
        per_call = any(r["type"] == "token_usage_record" for _, r in records)
        model = next(
            (
                r["payload"].get("model")
                for _, r in records
                if r["type"] == "turn_context"
            ),
            None,
        )
        turn = None
        for i, r in records:
            p = r.get("payload", {})
            if r["type"] == "turn_context" or r["type"] == "token_usage_record":
                model = p.get("model", model)
            if p.get("turn_id"):
                turn = key(p["turn_id"])
            if per_call and p.get("type") == "token_count":
                continue
            for j, e in enumerate(codex_record(r, excerpts)):
                yield dict(
                    event_id=key((tid, i, j)),
                    at=r["timestamp"],
                    actor=actor,
                    thread=key(tid),
                    turn=turn,
                    model=clean(model),
                    **e,
                )


def tool_details(args, excerpts):
    if not isinstance(args, dict):
        return {}
    fields = {}
    for label in (
        "path",
        "file_path",
        "target_file",
        "command",
        "CommandLine",
        "TargetFile",
        "AbsolutePath",
        "DirectoryPath",
        "Path",
        "Cwd",
        "Description",
        "Instruction",
        "description",
    ):
        if isinstance(args.get(label), str):
            fields[label] = clean(args[label])
    if excerpts and not any(v == "[filtered]" for v in fields.values()):
        for label in (
            "content",
            "oldText",
            "newText",
            "diff",
            "CodeContent",
            "TargetContent",
            "ReplacementContent",
        ):
            if isinstance(args.get(label), str):
                fields[label] = clean(args[label])
    return fields


def pi_record(r, excerpts):
    k = r.get("type")
    if k in ("turn_start", "turn_end", "agent_start", "agent_settled"):
        yield event(k, aborted=r.get("aborted"))
    elif k in ("message_end", "message"):
        msg = r.get("message", {})
        role = msg.get("role")
        parts = msg.get("content", [])
        if role in ("user", "assistant"):
            text = visible(parts)
            if text:
                yield event("message", role=role, text=text)
            if role != "assistant":
                return
            for part in parts if isinstance(parts, list) else []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "toolCall":
                    yield event(
                        "tool",
                        tool=clean(part.get("name")),
                        call=key(part.get("id")),
                        arguments=tool_details(part.get("arguments"), excerpts),
                    )
                elif part.get("type") == "reasoning_summary" and part.get("text"):
                    yield event("display_summary", text=clean(part["text"]))
            if msg.get("usage"):
                yield event(
                    "usage",
                    usage=usage(msg["usage"]),
                    scope="response",
                    stop=clean(msg.get("stopReason")),
                )
        elif role == "toolResult":
            yield event(
                "tool_result",
                tool=clean(msg.get("toolName")),
                call=key(msg.get("toolCallId")),
                failed=msg.get("isError"),
                output=visible(parts) if excerpts else None,
            )


def agy_record(r, excerpts):
    k = r.get("event")
    if k == "init":
        yield event("start")
    elif k == "step_update":
        step = r.get(k, {})
        kind = step.get("step_type", "")
        fields = {
            "step": step.get("step_index"),
            "state": step.get("state"),
            "duration_seconds": step.get("duration_seconds"),
        }
        if step.get("subagent_info"):
            for worker in step["subagent_info"].get("subagents", []):
                yield event(
                    "worker",
                    action="subagent",
                    worker=clean(worker.get("type_name")),
                    child_thread=key(worker["conversation_id"])
                    if worker.get("conversation_id")
                    else None,
                    **fields,
                )
        elif kind == "tool" or step.get("tool_info"):
            info = step.get("tool_info") or {}
            args = tool_details(
                info.get("parameters") or step.get("arguments"), excerpts
            )
            output = info.get("output")
            error = info.get("error") or {}
            include = excerpts and "[filtered]" not in args.values()
            yield event(
                "tool",
                tool=clean(step.get("tool_name") or info.get("name")),
                arguments=args,
                output=clean(output, 64000) if include else None,
                output_chars=len(output) if isinstance(output, str) else None,
                failed=bool(error) if step.get("state") == "DONE" or error else None,
                error_type=clean(error.get("type"))
                if isinstance(error, dict)
                else None,
                error=clean(error.get("message"))
                if include and isinstance(error, dict)
                else None,
                **fields,
            )
        elif kind in (
            "agent_response",
            "user_input",
            "reasoning_summary",
            "thought_summary",
        ):
            text = clean(step.get("text_delta") or step.get("text"))
            if text:
                if kind.endswith("_summary"):
                    yield event("display_summary", text=text, **fields)
                else:
                    yield event(
                        "message_delta",
                        role="user" if kind == "user_input" else "assistant",
                        text=text,
                        **fields,
                    )
            elif fields["state"] == "DONE":
                yield event("step", step_type=kind, **fields)
        elif kind in (
            "run_command",
            "write_to_file",
            "view_file",
            "edit_file",
            "replace_file_content",
            "tool_call",
            "tool_result",
            "search",
            "list_directory",
            "read_file",
            "grep_search",
            "mcp_tool",
            "browser_subagent",
        ):
            yield event(
                "tool",
                tool=clean(step.get("tool_name", kind)),
                arguments=tool_details(step.get("arguments", step), excerpts),
                **fields,
            )
        elif re.fullmatch("[a-z_]{1,60}", kind):
            yield event("step", step_type=kind, **fields)
        if step.get("usage"):
            yield event("usage", scope="step", usage=usage(step["usage"]), **fields)
    elif k == "result":
        result = r.get("result") or {}
        if isinstance(result, str):
            result = {"response": result}
        yield event(
            "result",
            text=clean(result.get("response") or result.get("text")),
            usage=usage(result.get("usage") or r.get("usage")),
            status=clean(result.get("status")),
            error=clean(result.get("error")) if excerpts else None,
            scope="cumulative",
            duration_seconds=result.get("duration_seconds"),
        )


def imported(client, lines, excerpts):
    parse = {"pi": pi_record, "agy": agy_record, "codex": codex_record}[client]
    session = None
    model = None
    for n, line in enumerate(lines):
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("type") == "session_meta":
            raise ValueError(
                "Use attach for saved Codex sessions to validate project and parent"
            )
        if r.get("type") == "session" or r.get("event") == "init":
            header = r.get("init", r)
            if header.get("cwd") and Path(header["cwd"]).resolve() != ROOT:
                raise ValueError("Client workspace does not match this project")
            session = (
                r.get("conversation_id") or header.get("conversation_id") or r.get("id")
            )
            model = clean(header.get("model"))
        if r.get("type") == "thread.started":
            session = r.get("thread_id")
        msg = r.get("message") or {}
        if not isinstance(msg, dict):
            msg = {}
        model = clean(msg.get("model") or r.get("model") or model)
        ts = r.get("timestamp") or msg.get("timestamp")
        if isinstance(ts, (float, int)):
            ts = datetime.fromtimestamp(ts / 1000, timezone.utc).isoformat()
        for j, e in enumerate(parse(r, excerpts)):
            yield dict(
                event_id=key((client, session, n, j, key(line))),
                at=ts,
                sequence=n,
                actor="/root",
                thread=key(session) if session else None,
                model=model,
                **e,
            )


def save_stream(client, lines, excerpts):
    """Commit completed events regularly, including when a pipe is interrupted."""
    batch = []
    added = 0
    last = 0
    result = None
    try:
        for event_row in imported(client, lines, excerpts):
            event_row["received_at"] = datetime.now(timezone.utc).isoformat(
                timespec="milliseconds"
            )
            batch.append(event_row)
            if len(batch) >= 64 or time.monotonic() - last >= 3:
                result = save(client, batch)
                added += result["added"]
                batch.clear()
                last = time.monotonic()
    finally:
        if batch:
            result = save(client, batch)
            added += result["added"]
    return {**(result or {}), "added": added}


def private_dir():
    if PRIVATE.is_symlink():
        raise ValueError("Refusing symlinked event directory")
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    return PRIVATE


def write_atomic(path, data):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8"
    ) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def save(client, rows):
    import fcntl

    target = private_dir() / f"{client}.jsonl"
    config = ROOT / "tools" / "run.json"
    run = (
        json.loads(config.read_text())["run"]
        if config.exists()
        else os.environ.get("VOXEL_TRACE", "local")
    )
    with (PRIVATE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prior = {}
        if target.exists():
            with target.open() as f:
                for line in f:
                    row = json.loads(line)
                    prior[row["event_id"]] = row
        count = len(prior)
        for row in rows:
            if row["event_id"] in prior:
                continue
            prior[row["event_id"]] = {
                "schema_version": 1,
                "run": run,
                "client": client,
                **row,
            }
        ordered = list(prior.values())
        if client == "codex" and all(r.get("at") for r in ordered):
            ordered.sort(key=lambda r: r["at"])
        if len(prior) != count:
            write_atomic(
                target,
                "".join(
                    json.dumps(r, ensure_ascii=False, allow_nan=False) + "\n"
                    for r in ordered
                ),
            )
        return {
            "added": len(prior) - count,
            "events": len(prior),
            "actors": len({row["thread"] for row in ordered}),
            "counts": dict(Counter(row["event"] for row in ordered)),
        }


def bindings():
    path = PRIVATE / "binding.json"
    if not path.exists():
        return {}
    options = json.loads(path.read_text())
    # Accept the original single-thread format on existing runs.
    if "thread" in options:
        return {options["thread"]: options["excerpts"]}
    return options["threads"]


def attach(thread, excerpts=False, additional=False):
    selected = bindings()
    if selected and thread not in selected and not additional:
        raise ValueError("A thread is already bound. Use --additional for a restart.")
    sessions = Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "sessions"
    # Validate the project and consume the session before changing the binding.
    result = save("codex", codex_events(thread, sessions, excerpts))
    selected[thread] = excerpts
    write_atomic(PRIVATE / "binding.json", json.dumps({"threads": selected}) + "\n")
    return result


def sync():
    selected = bindings()
    if not selected:
        return None
    sessions = Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "sessions"
    rows = (
        row
        for thread, excerpts in selected.items()
        for row in codex_events(thread, sessions, excerpts)
    )
    return save("codex", rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="cmd", required=True)
    bind = subs.add_parser(
        "attach", help="Bind one Codex project thread and its workers"
    )
    bind.add_argument("thread")
    bind.add_argument(
        "--additional",
        action="store_true",
        help="Include a second project thread after restarting in another pane",
    )
    bind.add_argument(
        "--excerpts",
        action="store_true",
        help="Retain filtered command output and file diffs locally",
    )
    poll = subs.add_parser("sync", help="Catch up from the bound Codex session")
    poll.add_argument(
        "--watch", action="store_true", help="Refresh every 10 seconds until stopped"
    )
    ingest = subs.add_parser(
        "import", help="Read a selected client JSONL file or stdin (-)"
    )
    ingest.add_argument("client", choices=["agy", "pi", "codex"])
    ingest.add_argument("input")
    ingest.add_argument("--excerpts", action="store_true")
    args = parser.parse_args()
    if args.cmd == "attach":
        try:
            print(attach(args.thread, args.excerpts, args.additional))
        except ValueError as exc:
            parser.error(str(exc))
    elif args.cmd == "sync":
        while True:
            result = sync()
            if result is None:
                parser.error("Attach a Codex thread first.")
            if result["added"] or not args.watch:
                print(result, flush=True)
            if not args.watch:
                break
            time.sleep(10)
    else:
        if args.input == "-":
            print(save_stream(args.client, sys.stdin.buffer, args.excerpts))
        else:
            with open(args.input, "rb") as f:
                print(save(args.client, imported(args.client, f, args.excerpts)))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Inspect one T3 Code thread through the running server's official CLI."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from typing import Any, Dict, Optional, Sequence


# T3 Code 38576e11ca947446aa272b45154539762a926c96:
# apps/server/src/cli/thread.ts:1211-1250; packages/contracts/src/orchestratorMcp.ts:525-573.
DEFAULT_MAX_MESSAGES = 10
COMMAND_TIMEOUT_SECONDS = 60


class HydrationError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def nonnegative_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a nonnegative integer") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("must be a nonnegative integer")
    return number


def _command_failure(result: subprocess.CompletedProcess) -> HydrationError:
    detail = (result.stderr or result.stdout or "").strip()
    if not detail:
        detail = f"t3 exited with status {result.returncode} without an error message"
    lower = detail.lower()
    if "no running t3 code server" in lower:
        code = "server_not_running"
    elif "could not reach the t3 code server" in lower:
        code = "server_unreachable"
    elif "thread" in lower and ("was not found" in lower or "not found" in lower):
        code = "thread_not_found"
    else:
        code = "t3_failed"
    return HydrationError(code, detail)


def read_thread(thread_id: str, binary: str, base_dir: Optional[str], limit: int) -> Dict[str, Any]:
    # Keep the exact command in this one place: no server start, send, or database fallback.
    command = [binary, "thread", "show"]
    if not thread_id.startswith("-"):
        command.append(thread_id)
    command.extend(["--messages", str(limit), "--json"])
    if base_dir is not None:
        if base_dir.startswith("-"):
            command.append("--base-dir=" + base_dir)
        else:
            command.extend(["--base-dir", base_dir])
    if thread_id.startswith("-"):
        # Effect's lexer treats everything after -- as a positional operand.
        command.extend(["--", thread_id])
    try:
        result = subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        raise HydrationError("missing_t3", f"T3 CLI not found: {binary}") from exc
    except subprocess.TimeoutExpired as exc:
        raise HydrationError("server_unreachable", "t3 thread show timed out") from exc
    except UnicodeError as exc:
        raise HydrationError("invalid_output", "t3 thread show returned invalid text") from exc
    except OSError as exc:
        raise HydrationError("t3_failed", f"Cannot run T3 CLI: {exc}") from exc
    if result.returncode:
        raise _command_failure(result)
    try:
        payload = json.loads(result.stdout)
    except (TypeError, ValueError) as exc:
        raise HydrationError("invalid_output", "t3 thread show returned malformed or non-JSON output") from exc
    if not isinstance(payload, dict):
        raise HydrationError("invalid_output", "t3 thread show JSON must be an object")
    thread, messages = payload.get("thread"), payload.get("messages")
    if not isinstance(thread, dict) or thread.get("threadId") != thread_id:
        raise HydrationError("invalid_output", "t3 thread show returned a missing or mismatched thread ID")
    if (any(not isinstance(thread.get(key), str) or not thread[key] for key in ("projectId", "providerInstanceId"))
            or any(not isinstance(thread.get(key), str) for key in ("title", "status", "model"))
            or any(key not in thread or (thread[key] is not None and not isinstance(thread[key], str))
                   for key in ("branch", "worktreePath"))):
        raise HydrationError("invalid_output", "t3 thread show returned invalid thread metadata")
    if not isinstance(messages, list):
        raise HydrationError("invalid_output", "t3 thread show JSON must contain a messages array")
    for message in messages:
        if (not isinstance(message, dict)
                or message.get("role") not in ("user", "assistant", "system")
                or not isinstance(message.get("text"), str)
                or "runId" not in message
                or (message["runId"] is not None and not isinstance(message["runId"], str))):
            raise HydrationError("invalid_output", "t3 thread show returned an invalid message")
    if "error" not in payload or (payload["error"] is not None and not isinstance(payload["error"], str)):
        raise HydrationError("invalid_output", "t3 thread show returned an invalid error field")
    count = thread.get("pendingRequestCount")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise HydrationError("invalid_output", "t3 thread show returned an invalid pending request count")
    questions = thread.get("pendingQuestionRequestIds", [])
    if not isinstance(questions, list) or not all(isinstance(item, str) for item in questions):
        raise HydrationError("invalid_output", "t3 thread show returned invalid pending question IDs")
    return payload


def make_report(payload: Dict[str, Any], limit: int) -> Dict[str, Any]:
    thread = payload["thread"]
    # The pinned show result has an instance ID, but no provider-native session ID
    # or driver mapping. It cannot safely identify another hydrator's target.
    all_messages = payload["messages"]
    messages = all_messages[-limit:] if limit else []
    count = thread.get("pendingRequestCount")
    return {
        "read_only": True,
        "dispatch_eligible": False,
        "recommended_delivery": "clipboard",
        "thread": thread,
        "project": {
            "project_id": thread.get("projectId"),
            "workspace_root": None,
            "worktree_path": thread.get("worktreePath"),
            "branch": thread.get("branch"),
        },
        "provider": {
            "provider_instance_id": thread.get("providerInstanceId"),
            "driver": None,
            "provider_session_id": None,
            "native_session_id": None,
            "native_session_note": (
                "The pinned T3 thread show output exposes neither a native provider "
                "session ID nor a provider driver mapping; providerInstanceId is not either."
            ),
        },
        "pending": {
            "request_count": count,
            "waiting_for_input": count > 0 if count is not None else None,
            "question_request_ids": thread.get("pendingQuestionRequestIds", []),
            "approval_details": None,
            "note": "The count includes pending requests; thread show does not expose approval details.",
        },
        "messages": messages,
        "messages_received": len(all_messages),
        "max_messages": limit,
        "latest_run_error": payload["error"],
        "follow_up_hydration": {
            "mapping_available": False,
            "requires": "Independently verify the exact native provider session ID and store path before running one command.",
            "commands": {
                "omp": 'python3 "$SKILL_DIR/scripts/omp_hydrate.py" inspect "<VERIFIED_OMP_SESSION_ID>" --cwd "<WORKTREE_PATH>"',
                "codex": 'python3 "$SKILL_DIR/scripts/codex_hydrate.py" inspect "<VERIFIED_CODEX_SESSION_ID>" --codex-home "<CODEX_HOME>"',
                "pi": 'python3 "$SKILL_DIR/scripts/pi_hydrate.py" inspect "<VERIFIED_PI_SESSION_ID>" --cwd "<WORKTREE_PATH>"',
                "opencode": 'python3 "$SKILL_DIR/scripts/opencode_hydrate.py" inspect "<VERIFIED_OPENCODE_SESSION_ID>" --db "<OPENCODE_DB>"',
            },
        },
        "follow_up_note": (
            "T3 does not provide the mapping needed to run these commands. Select the matching "
            "provider hydrator only after independently verifying its exact native session ID and store path."
        ),
    }


def _json_block(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, indent=2)
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}json\n{text}\n{fence}"


def render_markdown(report: Dict[str, Any]) -> str:
    sections = ["# T3 Code thread hydration", "",
                "Read-only inspection; dispatch is ineligible. Recommended delivery: clipboard.", ""]
    for title, key in (("Thread", "thread"), ("Project", "project"), ("Provider", "provider"),
                       ("Pending requests", "pending")):
        sections.extend([f"## {title}", "", _json_block(report[key]), ""])
    sections.extend(["## Messages", "",
                     f"Showing {len(report['messages'])} of {report['messages_received']} returned messages "
                     f"(requested maximum {report['max_messages']}).", "",
                     _json_block(report["messages"]), "",
                     "## Latest run error", "", _json_block(report["latest_run_error"]), "",
                     "## Follow-up hydration", "",
                     report["follow_up_note"], "",
                     _json_block(report["follow_up_hydration"]), ""])
    return "\n".join(sections)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only T3 Code thread hydration")
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="Inspect one explicit thread on a running local T3 server")
    inspect.add_argument("thread_id", help="Exact T3 thread ID")
    inspect.add_argument("--base-dir", default=None, help="T3 data directory (overrides T3CODE_HOME)")
    inspect.add_argument("--t3-bin", default="t3", help="T3 CLI executable")
    inspect.add_argument("--max-messages", type=nonnegative_int, default=DEFAULT_MAX_MESSAGES)
    inspect.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    thread_id = args.thread_id.strip()
    if not thread_id:
        parser.error("thread ID must be nonblank")
    if thread_id.casefold() == "latest":
        parser.error("latest is a selector, not an explicit T3 thread ID")
    try:
        source = read_thread(thread_id, args.t3_bin, args.base_dir, args.max_messages)
        report = make_report(source, args.max_messages)
    except HydrationError as exc:
        if args.json:
            print(json.dumps({"error": str(exc), "error_code": exc.code, "read_only": True,
                              "dispatch_eligible": False, "recommended_delivery": "clipboard"},
                             ensure_ascii=False, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

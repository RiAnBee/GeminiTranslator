#!/usr/bin/env python3
"""Read-only deep hydrator for oh-my-pi (omp) sessions and memory stores.

Resolves an omp session (by UUID, ID prefix, .jsonl path, or cwd), checks omp
session lease status, walks the active parentId branch of the JSONL tree
(including compactions, branch summaries, context_notes, tool calls, and
linked subagent transcripts), and reads companion context/memory layers:
  - Magic Context (context.db / store.db)
  - Claude Mem (~/.claude-mem/claude-mem.db and/or local HTTP 127.0.0.1:37728)
  - OMP native memories (~/.omp/agent/memories*.db)

Designed for Python 3.9+ using standard library only. Strictly read-only.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


DEFAULT_MAX_CHARS = 90000
RECENT_FULL_TURNS = 6
OLD_TOOL_PREVIEW_CHARS = 500
RECENT_TOOL_PREVIEW_CHARS = 4000
THINKING_PREVIEW_CHARS = 600
SESSION_HEADER_SCAN_BYTES = 128 * 1024
SESSION_HEADER_SCAN_LINES = 82
SESSION_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def get_agent_dir() -> Path:
    env_dir = os.environ.get("PI_CODING_AGENT_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".omp" / "agent"


def get_sessions_dir(override: Optional[str] = None) -> Path:
    if override:
        return Path(override).expanduser()
    return get_agent_dir() / "sessions"


def get_xdg_data_home() -> Path:
    env_dir = os.environ.get("XDG_DATA_HOME", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".local" / "share"


def get_xdg_state_home() -> Path:
    env_dir = os.environ.get("XDG_STATE_HOME", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".local" / "state"


def safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def git_root_for(path_str: Optional[str]) -> Optional[str]:
    if not path_str or not safe_is_dir(Path(path_str)):
        return None
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=path_str,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        return out or None
    except Exception:
        return None


def project_path_candidates(cwd: Optional[str]) -> List[str]:
    candidates: List[str] = []
    if not cwd:
        return candidates
    for raw in (cwd, git_root_for(cwd)):
        if not raw:
            continue
        for variant in (raw, os.path.realpath(raw)):
            if variant and variant not in candidates:
                candidates.append(variant)
    return candidates


def encode_cwd_dirname(cwd: str) -> str:
    # omp encodes /Users/foo/bar as --Users-foo-bar-- (similar to pi/claude)
    cleaned = cwd.strip("/").replace("/", "-")
    return f"--{cleaned}--"


def _filename_session_id(path: Path) -> str:
    return path.stem.split("_", 1)[-1]


def parse_session_header(path: Path) -> Dict[str, Any]:
    meta: Dict[str, Any] = {
        "path": str(path),
        "filename": path.name,
        "session_id": "",
        "cwd": "",
        "timestamp": "",
        "version": None,
        "title": "",
        "first_user_preview": "",
        "mtime": 0.0,
        "size_bytes": 0,
    }
    try:
        st = path.stat()
        meta["mtime"] = st.st_mtime
        meta["size_bytes"] = st.st_size
    except OSError:
        return meta

    title_slot = ""
    try:
        with path.open("rb") as fh:
            remaining = SESSION_HEADER_SCAN_BYTES
            for _ in range(SESSION_HEADER_SCAN_LINES):
                line = fh.readline(remaining)
                if not line:
                    break
                remaining -= len(line)
                if not remaining and not line.endswith(b"\n"):
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                etype = obj.get("type")
                if etype == "title" and obj.get("v") == 1 and isinstance(obj.get("title"), str):
                    title_slot = obj["title"]
                elif etype == "session":
                    if obj.get("id"):
                        meta["session_id"] = str(obj["id"])
                    if obj.get("title"):
                        meta["title"] = str(obj["title"])
                    if obj.get("cwd"):
                        meta["cwd"] = str(obj["cwd"])
                    if obj.get("timestamp"):
                        meta["timestamp"] = str(obj["timestamp"])
                    meta["version"] = obj.get("version")
                elif etype == "session_info" and obj.get("name"):
                    meta["title"] = str(obj["name"])
                elif etype == "message" and not meta["first_user_preview"]:
                    msg = obj.get("message") or {}
                    if isinstance(msg, dict) and msg.get("role") == "user":
                        preview = extract_text_from_content(msg.get("content")).strip()
                        if preview:
                            meta["first_user_preview"] = preview.replace("\n", " ")[:140]
                if not remaining or (meta["version"] == 3 and title_slot and meta["first_user_preview"]):
                    break
    except OSError:
        pass
    meta["title"] = title_slot or meta["title"]
    meta["session_id"] = meta["session_id"] or _filename_session_id(path)
    return meta


def discover_session_files(sessions_dir: Path) -> List[Path]:
    if not safe_is_dir(sessions_dir):
        return []
    try:
        files = [Path(p) for p in glob.glob(str(sessions_dir / "**" / "*.jsonl"), recursive=True)]
    except OSError:
        return []
    files.sort(key=safe_mtime, reverse=True)
    return files


def resolve_session(
    target: Optional[str],
    sessions_dir: Path,
    cwd: Optional[str] = None,
) -> Tuple[Optional[Path], List[Dict[str, Any]], str]:
    """Return (resolved_path, candidate_metas, error_message)."""
    if target:
        expanded = Path(target).expanduser()
        if safe_is_file(expanded):
            return expanded.resolve(), [parse_session_header(expanded.resolve())], ""

    files = discover_session_files(sessions_dir)
    if not files:
        return None, [], f"No omp session .jsonl files found under {sessions_dir}"

    q = (target or "").strip().lower()
    if SESSION_UUID.fullmatch(q):
        named = [p for p in files if _filename_session_id(p).lower() == q]
        if len(named) == 1:
            meta = parse_session_header(named[0])
            if meta["version"] is not None and meta["session_id"].lower() == q:
                return named[0], [meta], ""

    if not q or q == "latest":
        if cwd:
            cands = set(project_path_candidates(cwd))
            for path in files:
                meta = parse_session_header(path)
                if meta["cwd"] and (meta["cwd"] in cands or os.path.realpath(meta["cwd"]) in cands):
                    return path, [meta], ""
        return files[0], [parse_session_header(files[0])], ""

    metas = [parse_session_header(f) for f in files]
    exact = [m for m in metas if m["session_id"].lower() == q]
    if len(exact) == 1:
        return Path(exact[0]["path"]), exact, ""
    if len(exact) > 1:
        return None, exact[:10], f"Ambiguous session selector '{target}' matched {len(exact)} sessions."

    prefix = [
        m for m in metas
        if m["session_id"].lower().startswith(q) or q in Path(m["path"]).stem.lower()
    ]
    if len(prefix) == 1:
        return Path(prefix[0]["path"]), prefix, ""
    if len(prefix) > 1:
        return None, prefix[:10], f"Ambiguous session selector '{target}' matched {len(prefix)} sessions."

    titles = [m for m in metas if m["title"].lower() == q]
    if len(titles) == 1:
        return Path(titles[0]["path"]), titles, ""
    if len(titles) > 1:
        return None, titles[:10], f"Ambiguous session selector '{target}' matched {len(titles)} sessions."
    return None, metas[:10], f"Session '{target}' not found under {sessions_dir}."


def check_omp_lease(session_id: str) -> Dict[str, Any]:
    if not session_id:
        return {"status": "unknown", "source": "none", "detail": "empty session_id"}
    try:
        proc = subprocess.run(
            ["omp", "session", "lease", "--json", "--", session_id],
            capture_output=True,
            text=True,
            timeout=4,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip())
            held = [str(x) for x in data.get("held", [])]
            if session_id in held:
                return {"status": "held", "source": "omp_cli", "raw": data}
            return {"status": "free", "source": "omp_cli", "raw": data}
        err = (proc.stderr or proc.stdout or "").strip()
        return {"status": "unknown", "source": "omp_cli_error", "detail": err[:300]}
    except FileNotFoundError:
        return {"status": "unknown", "source": "omp_not_found", "detail": "omp binary not in PATH"}
    except Exception as exc:
        return {"status": "unknown", "source": "exception", "detail": str(exc)[:300]}


def extract_text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                itype = item.get("type")
                if itype == "text" and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif itype == "input_text" and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif itype == "image":
                    parts.append("[image attachment]")
        return "\n".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return ""


def parse_assistant_content(content: Any) -> Tuple[str, List[str], List[Dict[str, Any]]]:
    """Return (visible_text, thinking_blocks, tool_calls)."""
    if isinstance(content, str):
        return content, [], []
    if not isinstance(content, list):
        return "", [], []

    texts: List[str] = []
    thoughts: List[str] = []
    calls: List[Dict[str, Any]] = []
    for part in content:
        if not isinstance(part, dict):
            continue
        ptype = part.get("type")
        if ptype == "text" and isinstance(part.get("text"), str):
            texts.append(part["text"])
        elif ptype == "thinking":
            t = part.get("thinking") or part.get("text") or ""
            if isinstance(t, str) and t.strip():
                thoughts.append(t.strip())
        elif ptype in ("toolCall", "tool_use", "tool-call"):
            calls.append({
                "id": part.get("id") or part.get("toolCallId") or "",
                "name": part.get("name") or part.get("toolName") or "unknown",
                "arguments": part.get("arguments") or part.get("input") or {},
            })
    return "\n".join(texts).strip(), thoughts, calls


def compact_text(text: str, limit: int, suffix_hint: str = "") -> str:
    text = text.strip()
    if limit <= 0 or len(text) <= limit:
        return text
    head = int(limit * 0.7)
    tail = max(0, limit - head)
    omitted = len(text) - head - tail
    hint = f" {suffix_hint}" if suffix_hint else ""
    if tail > 40:
        return f"{text[:head]}\n... [{omitted} chars compacted{hint}] ...\n{text[-tail:]}"
    return f"{text[:limit]}\n... [{len(text) - limit} chars compacted{hint}]"


def format_tool_args(name: str, args: Any) -> str:
    if not isinstance(args, dict):
        return compact_text(str(args), 200)
    # Highlight key fields cleanly
    priority_keys = ("path", "file_path", "CommandLine", "command", "query", "pattern", "description", "Role", "text")
    shown: List[str] = []
    for k in priority_keys:
        if k in args and args[k] is not None:
            shown.append(f"{k}={compact_text(str(args[k]), 120)}")
    if not shown:
        return compact_text(json.dumps(args, ensure_ascii=False), 200)
    return ", ".join(shown)


def reconstruct_session_tree(session_path: Path, *, goal_only: bool = False) -> Dict[str, Any]:
    header: Dict[str, Any] = {}
    by_id: Dict[str, Dict[str, Any]] = {}
    headerless_entries: List[Dict[str, Any]] = []
    parse_warnings: List[str] = []
    title_slot = ""
    total_entries = 0

    with session_path.open("r", encoding="utf-8", errors="replace") as fh:
        for line_no, raw_line in enumerate(fh, 1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                entry = json.loads(stripped)
            except json.JSONDecodeError as exc:
                parse_warnings.append(f"Line {line_no}: malformed JSON ({exc.msg})")
                continue
            if not isinstance(entry, dict):
                parse_warnings.append(f"Line {line_no}: non-object JSON skipped")
                continue
            total_entries += 1
            etype = entry.get("type")
            if etype == "session":
                if not header:
                    header = entry
                continue
            if etype == "title" and entry.get("v") == 1 and isinstance(entry.get("title"), str):
                title_slot = entry["title"]
                continue
            eid = entry.get("id")
            if isinstance(eid, str) and eid:
                if goal_only and etype != "mode_change":
                    entry = {key: entry[key] for key in ("id", "parentId", "activeLeafId") if key in entry}
                by_id[eid] = entry
            elif not goal_only:
                headerless_entries.append(entry)
            elif etype == "mode_change":
                parse_warnings.append(f"Line {line_no}: mode change has no entry ID")

    if title_slot and header:
        header = {**header, "title": title_slot}

    # OMP late/off-branch entries can preserve a different active leaf.
    active_branch: List[Dict[str, Any]] = []
    active_ids: Set[str] = set()
    if by_id:
        last_id = next(reversed(by_id))
        cur_id = by_id[last_id].get("activeLeafId", last_id)
        if cur_id is not None and (not isinstance(cur_id, str) or cur_id not in by_id):
            cur_id = next((eid for eid in reversed(by_id) if by_id[eid].get("activeLeafId", eid) == eid), None)
        seen: Set[str] = set()
        reversed_chain: List[Dict[str, Any]] = []
        while cur_id and cur_id not in seen and cur_id in by_id:
            seen.add(cur_id)
            node = by_id[cur_id]
            reversed_chain.append(node)
            active_ids.add(cur_id)
            parent_id = node.get("parentId")
            cur_id = str(parent_id) if isinstance(parent_id, str) and parent_id else None
        active_branch = list(reversed(reversed_chain))
    else:
        active_branch = headerless_entries

    if goal_only:
        return {"header": header, "active_branch": active_branch, "parse_warnings": parse_warnings}

    # Identify abandoned / non-active branch entries (excluding sidecar telemetry like model_usage)
    parent_ids = {str(e.get("parentId")) for e in by_id.values() if e.get("parentId")}
    abandoned_ids = [
        eid for eid in by_id
        if eid not in active_ids and by_id[eid].get("type") not in ("model_usage",)
    ]
    abandoned_tips: List[Dict[str, Any]] = []
    for eid in abandoned_ids:
        if eid not in parent_ids:
            node = by_id[eid]
            abandoned_tips.append({
                "id": eid,
                "type": node.get("type"),
                "timestamp": node.get("timestamp"),
                "preview": summarize_entry_preview(node),
            })

    return {
        "header": header,
        "total_entries": total_entries,
        "active_branch": active_branch,
        "abandoned_branch_count": len(abandoned_ids),
        "abandoned_tips": abandoned_tips[-5:],
        "parse_warnings": parse_warnings,
    }


def _persisted_goal(tree: Dict[str, Any]) -> Dict[str, Any]:
    result: Dict[str, Any] = {"source": "omp_session_jsonl", "status": "unknown"}
    if tree["parse_warnings"] or tree["header"].get("version") != 3 or not tree["header"].get("id"):
        return {**result, "reason": "incomplete or unsupported OMP session format"}
    latest = next((e for e in reversed(tree["active_branch"]) if e.get("type") == "mode_change"), None)
    if latest is None:
        return {**result, "status": "none"}
    mode = latest.get("mode")
    data = latest.get("data")
    goal = data.get("goal") if isinstance(data, dict) else None
    if goal is None and mode in ("none", "plan", "plan_paused", "vibe"):
        return {**result, "status": "none"}
    if (
        isinstance(goal, dict)
        and isinstance(goal.get("id"), str) and goal["id"]
        and isinstance(goal.get("objective"), str) and goal["objective"].strip()
        and all(type(goal.get(key)) in (int, float) for key in ("tokensUsed", "timeUsedSeconds", "createdAt", "updatedAt"))
    ):
        status = goal.get("status")
        if (mode == "goal" and status in ("active", "complete", "budget-limited")) or (mode == "goal_paused" and status in ("paused", "complete")):
            return {**result, "status": status, "goal": goal}
    return {**result, "reason": "unrecognized persisted mode or Goal record"}


def summarize_entry_preview(entry: Dict[str, Any]) -> str:
    etype = entry.get("type")
    if etype == "message":
        msg = entry.get("message") or {}
        role = msg.get("role", "?")
        txt = extract_text_from_content(msg.get("content"))
        if not txt and isinstance(msg.get("content"), list):
            txt, _, calls = parse_assistant_content(msg.get("content"))
            if not txt and calls:
                txt = f"[tool calls: {', '.join(c['name'] for c in calls)}]"
        return f"{role}: {compact_text(txt.replace(chr(10), ' '), 100)}"
    return f"{etype}"


def extract_session_details(
    session_path: Path,
    tree: Dict[str, Any],
    full_tools: bool = False,
) -> Dict[str, Any]:
    header = tree["header"]
    active_branch = tree["active_branch"]

    session_id = str(header.get("id") or "")
    if not session_id:
        stem = session_path.stem
        session_id = stem.split("_", 1)[1] if "_" in stem else stem

    cwd = str(header.get("cwd") or "")
    model = ""
    thinking_level = ""
    session_name = str(header.get("title") or "")
    labels: List[Dict[str, Any]] = []
    compactions: List[Dict[str, Any]] = []
    branch_summaries: List[Dict[str, Any]] = []
    custom_entries: List[Dict[str, Any]] = []
    context_notes_latest: Optional[str] = None
    context_notes_updates = 0
    latest_todos: Any = None
    subagent_refs: List[str] = []

    turns: List[Dict[str, Any]] = []
    current_turn: Optional[Dict[str, Any]] = None
    pending_calls: Dict[str, Dict[str, Any]] = {}

    def ensure_turn(ts: Any) -> Dict[str, Any]:
        nonlocal current_turn
        if current_turn is None:
            current_turn = {
                "turn_index": len(turns) + 1,
                "timestamp": ts,
                "user_text": "",
                "assistant_texts": [],
                "thinking": [],
                "tool_events": [],
            }
            turns.append(current_turn)
        return current_turn

    for entry in active_branch:
        etype = entry.get("type")
        ts = entry.get("timestamp")

        if etype == "model_change":
            provider = entry.get("provider") or ""
            model_id = entry.get("modelId") or entry.get("model") or ""
            model = f"{provider}/{model_id}".strip("/") if provider else str(model_id)
        elif etype == "thinking_level_change":
            thinking_level = str(entry.get("thinkingLevel") or entry.get("level") or "")
        elif etype == "session_info":
            if entry.get("name"):
                session_name = str(header.get("title") or entry["name"])
        elif etype == "label":
            labels.append({"targetId": entry.get("targetId"), "label": entry.get("label")})
        elif etype == "compaction":
            compactions.append({
                "timestamp": ts,
                "firstKeptEntryId": entry.get("firstKeptEntryId"),
                "tokensBefore": entry.get("tokensBefore"),
                "tokensAfter": entry.get("tokensAfter"),
                "summary": entry.get("summary") or entry.get("shortSummary") or "",
            })
        elif etype == "branch_summary":
            branch_summaries.append({
                "timestamp": ts,
                "fromId": entry.get("fromId"),
                "summary": entry.get("summary") or "",
            })
        elif etype == "context_notes":
            content_text = extract_text_from_content(entry.get("content")) or str(entry.get("text") or "")
            context_notes_latest = content_text or None
            context_notes_updates += 1
        elif etype in ("custom", "custom_message"):
            custom_type = entry.get("customType") or entry.get("name") or etype
            content_text = extract_text_from_content(entry.get("content")) or json.dumps(entry.get("data", ""), ensure_ascii=False)
            if "context_note" in str(custom_type).lower():
                context_notes_latest = content_text
                context_notes_updates += 1
            else:
                custom_entries.append({"type": custom_type, "timestamp": ts, "content": compact_text(content_text, 600)})
        elif etype == "message":
            msg = entry.get("message") or {}
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role == "user":
                txt = extract_text_from_content(msg.get("content")).strip()
                current_turn = {
                    "turn_index": len(turns) + 1,
                    "timestamp": ts or msg.get("timestamp"),
                    "user_text": txt,
                    "assistant_texts": [],
                    "thinking": [],
                    "tool_events": [],
                }
                turns.append(current_turn)
            elif role == "assistant":
                t = ensure_turn(ts or msg.get("timestamp"))
                if msg.get("model"):
                    provider = msg.get("provider") or ""
                    model = f"{provider}/{msg['model']}".strip("/") if provider else str(msg["model"])
                vis_text, thoughts, calls = parse_assistant_content(msg.get("content"))
                if vis_text:
                    t["assistant_texts"].append(vis_text)
                if thoughts:
                    t["thinking"].extend(thoughts)
                for c in calls:
                    cid = str(c.get("id") or "")
                    cname = str(c.get("name") or "unknown")
                    cargs = c.get("arguments")
                    event_rec = {
                        "id": cid,
                        "name": cname,
                        "args_summary": format_tool_args(cname, cargs),
                        "raw_args": cargs if full_tools else None,
                        "is_error": False,
                        "output": "",
                    }
                    t["tool_events"].append(event_rec)
                    if cid:
                        pending_calls[cid] = event_rec

                    # Track context_notes and todo mutations
                    if cname == "context_notes" and isinstance(cargs, dict) and "text" in cargs:
                        context_notes_latest = str(cargs["text"]) or None
                        context_notes_updates += 1
                    elif cname in ("todo", "todo_write", "todowrite") and isinstance(cargs, dict):
                        latest_todos = cargs
            elif role == "toolResult":
                t = ensure_turn(ts or msg.get("timestamp"))
                cid = str(msg.get("toolCallId") or "")
                tname = str(msg.get("toolName") or "")
                out_text = extract_text_from_content(msg.get("content")).strip()
                is_err = bool(msg.get("isError"))

                # Detect subagent session file references
                for match in re.findall(r"(/[^\s\"']+?\.jsonl)", out_text):
                    if match != str(session_path) and match not in subagent_refs:
                        subagent_refs.append(match)

                if tname == "context_notes" and not is_err and out_text and context_notes_latest is None:
                    context_notes_latest = out_text

                if cid and cid in pending_calls:
                    pending_calls[cid]["output"] = out_text
                    pending_calls[cid]["is_error"] = is_err
                else:
                    t["tool_events"].append({
                        "id": cid,
                        "name": tname or "toolResult",
                        "args_summary": "",
                        "raw_args": None,
                        "is_error": is_err,
                        "output": out_text,
                    })

    # Also locate sibling subagent files if omp stored subagent transcripts beside session
    subagent_summaries: List[Dict[str, Any]] = []
    for ref in subagent_refs[:8]:
        rp = Path(ref)
        if safe_is_file(rp):
            subagent_summaries.append(summarize_subagent_file(rp))

    return {
        "session_id": session_id,
        "session_path": str(session_path),
        "cwd": cwd,
        "session_name": session_name,
        "active_model": model,
        "thinking_level": thinking_level,
        "started_at": header.get("timestamp") or "",
        "total_entries": tree["total_entries"],
        "active_branch_entries": len(active_branch),
        "abandoned_branch_count": tree["abandoned_branch_count"],
        "abandoned_tips": tree["abandoned_tips"],
        "parse_warnings": tree["parse_warnings"],
        "labels": labels,
        "compactions": compactions,
        "branch_summaries": branch_summaries,
        "context_notes": {
            "updates": context_notes_updates,
            "latest": context_notes_latest,
        },
        "latest_todos": latest_todos,
        "custom_entries": custom_entries[-10:],
        "subagents": subagent_summaries,
        "turns": turns,
    }


def summarize_subagent_file(path: Path) -> Dict[str, Any]:
    try:
        sub_tree = reconstruct_session_tree(path)
        first_user = ""
        last_assistant = ""
        for entry in sub_tree["active_branch"]:
            if entry.get("type") != "message":
                continue
            msg = entry.get("message") or {}
            role = msg.get("role")
            if role == "user" and not first_user:
                first_user = compact_text(extract_text_from_content(msg.get("content")), 240)
            elif role == "assistant":
                vis, _, _ = parse_assistant_content(msg.get("content"))
                if vis:
                    last_assistant = compact_text(vis, 500)
        return {
            "path": str(path),
            "entries": len(sub_tree["active_branch"]),
            "task_preview": first_user,
            "result_preview": last_assistant,
        }
    except Exception as exc:
        return {"path": str(path), "error": str(exc)}


def open_sqlite_ro(path: Path, warnings: Optional[List[str]] = None) -> Optional[sqlite3.Connection]:
    try:
        if not path.is_file():
            return None
        uri = f"file:{urllib.parse.quote(str(path))}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        return conn
    except OSError as exc:
        if warnings is not None:
            warnings.append(f"{path}: {exc}")
        return None
    except sqlite3.Error as exc:
        if warnings is not None:
            warnings.append(f"{path}: {exc}")
        return None


def table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def table_columns(conn: sqlite3.Connection, table_name: str) -> Set[str]:
    try:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return {str(r["name"]) for r in rows}
    except sqlite3.Error:
        return set()


def safe_query(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    try:
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.Error:
        return []


def hydrate_magic_context(session_id: str, cwd: str, *, open_db=None) -> Dict[str, Any]:
    env_db = os.environ.get("MAGIC_CONTEXT_DB", "").strip()
    data_home = get_xdg_data_home()
    candidates = []
    if env_db:
        candidates.append(Path(env_db).expanduser())
    else:
        candidates.extend([
            data_home / "cortexkit" / "magic-context" / "context.db",
            data_home / "cortexkit" / "magic-context" / "store.db",
            data_home / "cortexkit" / "plexus" / "store.db",
        ])

    result: Dict[str, Any] = {
        "found": False,
        "db_paths": [],
        "warnings": [],
        "compartments": [],
        "session_facts": [],
        "notes": [],
        "memories": [],
        "primers": [],
        "user_memories": [],
    }

    proj_cands = project_path_candidates(cwd)
    placeholders = ",".join("?" for _ in proj_cands) if proj_cands else ""

    for db_path in candidates:
        conn = (open_db or open_sqlite_ro)(db_path, warnings=result["warnings"])
        if not conn:
            continue
        result["found"] = True
        result["db_paths"].append(str(db_path))
        try:
            # Standard context.db tables
            if table_exists(conn, "compartments") and session_id:
                cols = table_columns(conn, "compartments")
                select_cols = [c for c in ("sequence", "title", "content", "p1", "importance", "episode_type", "start_message", "end_message", "harness") if c in cols]
                if select_cols:
                    rows = safe_query(
                        conn,
                        f"SELECT {', '.join(select_cols)} FROM compartments WHERE session_id = ? ORDER BY sequence ASC",
                        (session_id,),
                    )
                    for r in rows:
                        r["summary_text"] = r.get("p1") or r.get("content") or ""
                        r.pop("p1", None)
                    result["compartments"].extend(rows)

            if table_exists(conn, "session_facts") and session_id:
                result["session_facts"].extend(
                    safe_query(
                        conn,
                        "SELECT category, content, harness FROM session_facts WHERE session_id = ? ORDER BY id ASC",
                        (session_id,),
                    )
                )

            if table_exists(conn, "notes"):
                cols = table_columns(conn, "notes")
                where_parts = []
                params: List[Any] = []
                if session_id and "session_id" in cols:
                    where_parts.append("session_id = ?")
                    params.append(session_id)
                if proj_cands and "project_path" in cols:
                    where_parts.append(f"project_path IN ({placeholders})")
                    params.extend(proj_cands)
                if where_parts:
                    status_clause = "status = 'active' AND " if "status" in cols else ""
                    result["notes"].extend(
                        safe_query(
                            conn,
                            f"SELECT type, content, session_id, project_path FROM notes WHERE {status_clause}({' OR '.join(where_parts)}) ORDER BY updated_at DESC LIMIT 30",
                            params,
                        )
                    )

            if table_exists(conn, "memories"):
                cols = table_columns(conn, "memories")
                if proj_cands and "project_path" in cols:
                    status_clause = "status = 'active' AND " if "status" in cols else ""
                    order_expr = "CASE WHEN source_session_id = ? THEN 0 ELSE 1 END, COALESCE(importance, 50) DESC, updated_at DESC" if "source_session_id" in cols else "updated_at DESC"
                    mparams: List[Any] = list(proj_cands)
                    if "source_session_id" in cols:
                        mparams.append(session_id or "")
                    result["memories"].extend(
                        safe_query(
                            conn,
                            f"SELECT category, content, source_session_id, importance, verification_status FROM memories WHERE {status_clause}project_path IN ({placeholders}) ORDER BY {order_expr} LIMIT 40",
                            mparams,
                        )
                    )

            if table_exists(conn, "primers") and proj_cands:
                cols = table_columns(conn, "primers")
                status_clause = "status = 'active' AND " if "status" in cols else ""
                result["primers"].extend(
                    safe_query(
                        conn,
                        f"SELECT question, answer, total_support FROM primers WHERE {status_clause}project_path IN ({placeholders}) ORDER BY total_support DESC LIMIT 20",
                        proj_cands,
                    )
                )

            if table_exists(conn, "user_memories"):
                cols = table_columns(conn, "user_memories")
                status_clause = "WHERE status = 'active'" if "status" in cols else ""
                result["user_memories"].extend(
                    safe_query(
                        conn,
                        f"SELECT content FROM user_memories {status_clause} ORDER BY updated_at DESC LIMIT 20",
                    )
                )

            # Fallback for mc_* store.db tables
            if not result["compartments"] and table_exists(conn, "mc_compartments") and session_id:
                rows = safe_query(
                    conn,
                    "SELECT sequence, title, content, p1, importance, episode_type FROM mc_compartments WHERE session_id = ? ORDER BY sequence ASC",
                    (session_id,),
                )
                for r in rows:
                    r["summary_text"] = r.get("p1") or r.get("content") or ""
                    r.pop("p1", None)
                result["compartments"].extend(rows)

            if not result["memories"] and table_exists(conn, "mc_memories") and proj_cands:
                result["memories"].extend(
                    safe_query(
                        conn,
                        f"SELECT category, content, source_session_id, importance FROM mc_memories WHERE status = 'active' AND project_path IN ({placeholders}) LIMIT 40",
                        proj_cands,
                    )
                )

            if not result["notes"] and table_exists(conn, "mc_notes"):
                cols = table_columns(conn, "mc_notes")
                where_parts = []
                params = []
                if session_id and "session_id" in cols:
                    where_parts.append("session_id = ?")
                    params.append(session_id)
                if proj_cands and "project_path" in cols:
                    where_parts.append(f"project_path IN ({placeholders})")
                    params.extend(proj_cands)
                if where_parts:
                    status_clause = "status = 'active' AND " if "status" in cols else ""
                    result["notes"].extend(
                        safe_query(
                            conn,
                            f"SELECT type, content, session_id, project_path FROM mc_notes WHERE {status_clause}({' OR '.join(where_parts)}) LIMIT 30",
                            params,
                        )
                    )
        finally:
            conn.close()

    return result


def compute_claude_mem_projects(cwd: str) -> List[str]:
    host = socket.gethostname()
    slugs: List[str] = []
    for cand in project_path_candidates(cwd):
        digest = hashlib.sha256(f"{host}:{cand}".encode("utf-8")).hexdigest()[:12]
        slug = f"{os.path.basename(cand)}-{digest}"
        if slug not in slugs:
            slugs.append(slug)
    return slugs


def hydrate_claude_mem(session_id: str, cwd: str, allow_http: bool = True, *, open_db=None) -> Dict[str, Any]:
    env_db = os.environ.get("CLAUDE_MEM_DB", "").strip()
    db_path = Path(env_db).expanduser() if env_db else (Path.home() / ".claude-mem" / "claude-mem.db")
    base_url = os.environ.get("CLAUDE_MEM_URL", "http://127.0.0.1:37728").rstrip("/")

    result: Dict[str, Any] = {
        "found": False,
        "db_path": str(db_path) if safe_is_file(db_path) else None,
        "warnings": [],
        "project_slugs": compute_claude_mem_projects(cwd),
        "session_summaries": [],
        "observations": [],
        "user_prompts": [],
        "http_search_results": [],
    }

    conn = (open_db or open_sqlite_ro)(db_path, warnings=result["warnings"])
    if conn:
        result["found"] = True
        try:
            like_sid = f"%{session_id}%" if session_id else ""
            slugs = result["project_slugs"]
            slug_ph = ",".join("?" for _ in slugs) if slugs else ""

            if table_exists(conn, "session_summaries"):
                cols = table_columns(conn, "session_summaries")
                where_parts = []
                params: List[Any] = []
                if like_sid and "sdk_session_id" in cols:
                    where_parts.append("sdk_session_id LIKE ?")
                    params.append(like_sid)
                if slugs and "project" in cols:
                    where_parts.append(f"project IN ({slug_ph})")
                    params.extend(slugs)
                if where_parts:
                    result["session_summaries"] = safe_query(
                        conn,
                        f"SELECT * FROM session_summaries WHERE {' OR '.join(where_parts)} ORDER BY id DESC LIMIT 10",
                        params,
                    )

            if table_exists(conn, "observations"):
                cols = table_columns(conn, "observations")
                where_parts = []
                params = []
                if like_sid and "sdk_session_id" in cols:
                    where_parts.append("sdk_session_id LIKE ?")
                    params.append(like_sid)
                if slugs and "project" in cols:
                    where_parts.append(f"project IN ({slug_ph})")
                    params.extend(slugs)
                if where_parts:
                    sel = [c for c in ("id", "sdk_session_id", "project", "tool_name", "type", "title", "subtitle", "narrative", "text", "facts", "files_modified", "created_at") if c in cols]
                    result["observations"] = safe_query(
                        conn,
                        f"SELECT {', '.join(sel)} FROM observations WHERE {' OR '.join(where_parts)} ORDER BY id DESC LIMIT 30",
                        params,
                    )

            if table_exists(conn, "user_prompts") and like_sid:
                cols = table_columns(conn, "user_prompts")
                if "sdk_session_id" in cols:
                    result["user_prompts"] = safe_query(
                        conn,
                        "SELECT prompt_number, prompt_text, created_at FROM user_prompts WHERE sdk_session_id LIKE ? ORDER BY id ASC LIMIT 30",
                        (like_sid,),
                    )
        finally:
            conn.close()

    if allow_http and (not result["observations"] and not result["session_summaries"]):
        for slug in result["project_slugs"][:2]:
            try:
                qs = urllib.parse.urlencode({"query": "*", "project": slug, "limit": "10"})
                req = urllib.request.Request(f"{base_url}/api/search?{qs}")
                with urllib.request.urlopen(req, timeout=1.5) as resp:
                    if resp.status == 200:
                        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                        result["found"] = True
                        result["http_search_results"].append({"project": slug, "payload": payload})
            except (urllib.error.URLError, TimeoutError, ValueError, OSError):
                continue

    return result


def hydrate_omp_native_memories(session_id: str, cwd: str) -> Dict[str, Any]:
    env_dir = os.environ.get("OMP_MEMORIES_DIR", "").strip()
    mem_dir = Path(env_dir).expanduser() if env_dir else (get_agent_dir() / "memories")
    agent_dir = get_agent_dir()

    db_candidates: List[Path] = []
    for p in (agent_dir / "memories.db", agent_dir / "mnemopi.db"):
        if safe_is_file(p):
            db_candidates.append(p)
    if safe_is_dir(mem_dir):
        try:
            db_candidates.extend(sorted(mem_dir.glob("*.db")))
        except OSError:
            pass

    out: Dict[str, Any] = {"found": False, "databases": [], "warnings": [], "entries": []}
    for db_path in db_candidates[:4]:
        conn = open_sqlite_ro(db_path, warnings=out["warnings"])
        if not conn:
            continue
        out["found"] = True
        out["databases"].append(str(db_path))
        try:
            tables = [
                r["name"]
                for r in safe_query(conn, "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '%_fts%'")
            ]
            for tbl in tables[:8]:
                cols = table_columns(conn, tbl)
                text_cols = [c for c in ("content", "fact", "summary", "text", "title", "key", "value") if c in cols]
                if not text_cols:
                    continue
                if session_id and "session_id" in cols:
                    rows = safe_query(conn, f"SELECT * FROM {tbl} WHERE session_id = ? LIMIT 20", (session_id,))
                elif cwd and ("cwd" in cols or "project_path" in cols):
                    col = "cwd" if "cwd" in cols else "project_path"
                    cands = project_path_candidates(cwd)
                    ph = ",".join("?" for _ in cands)
                    rows = safe_query(conn, f"SELECT * FROM {tbl} WHERE {col} IN ({ph}) LIMIT 20", cands) if cands else []
                else:
                    rows = safe_query(conn, f"SELECT * FROM {tbl} LIMIT 15")
                if rows:
                    out["entries"].append({"db": str(db_path), "table": tbl, "rows": rows})
        finally:
            conn.close()
    return out


def detect_project_instructions(cwd: str) -> List[str]:
    found: List[str] = []
    if not cwd or not safe_is_dir(Path(cwd)):
        return found
    check_dirs = [cwd]
    gr = git_root_for(cwd)
    if gr and gr not in check_dirs:
        check_dirs.append(gr)
    for d in check_dirs:
        for fname in ("AGENTS.md", "GEMINI.md", "CLAUDE.md"):
            p = Path(d) / fname
            if safe_is_file(p) and str(p) not in found:
                found.append(str(p))
    return found


def render_markdown_report(
    details: Dict[str, Any],
    lease: Dict[str, Any],
    magic_ctx: Dict[str, Any],
    claude_mem: Dict[str, Any],
    omp_mem: Dict[str, Any],
    project_docs: List[str],
    turn_range: Optional[Tuple[int, int]] = None,
    full_tools: bool = False,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> str:
    lines: List[str] = []
    lines.append(f"# OMP Session Deep Hydration: `{details['session_id']}`")
    lines.append("")
    lines.append("## 1. Session & Runtime Metadata")
    lines.append(f"- **Session ID**: `{details['session_id']}`")
    if details["session_name"]:
        lines.append(f"- **Title**: {details['session_name']}")
    lines.append(f"- **File**: `{details['session_path']}`")
    lines.append(f"- **Working Directory (`cwd`)**: `{details['cwd'] or '(unknown)'}`")
    lines.append(f"- **Model / Thinking**: `{details['active_model'] or '(unknown)'}` (thinking: `{details['thinking_level'] or 'default'}`)")
    lines.append(f"- **Lease Status**: `{lease['status']}` (source: `{lease['source']}`)" + (f" — {lease.get('detail', '')}" if lease.get("detail") else ""))
    if "persisted_goal" in details:
        goal = details["persisted_goal"]
        lines.append(f"- **Persisted Goal**: `{goal['status']}`" + (f" — {goal['reason']}" if "reason" in goal else ""))
    lines.append(f"- **Tree Stats**: {details['active_branch_entries']} active-branch entries / {details['total_entries']} total JSONL lines; {len(details['turns'])} turns; {details['abandoned_branch_count']} off-branch entries")
    if project_docs:
        lines.append(f"- **Project Rule Files**: {', '.join(f'`{p}`' for p in project_docs)}")
    if details["parse_warnings"]:
        lines.append(f"- **Parse Warnings**: {'; '.join(details['parse_warnings'][:5])}")
    lines.append("")

    # Context notes & compaction & todos
    if details["context_notes"]["latest"]:
        lines.append("## 2. Active `context_notes` Notebook")
        lines.append(details["context_notes"]["latest"])
        lines.append("")

    if details["latest_todos"]:
        lines.append("## 2b. Latest Todo State")
        lines.append("```json")
        lines.append(json.dumps(details["latest_todos"], ensure_ascii=False, indent=2))
        lines.append("```")
        lines.append("")

    if details["compactions"] or details["branch_summaries"]:
        lines.append("## 3. Compaction & Branch Summaries (Earlier History)")
        for idx, comp in enumerate(details["compactions"], 1):
            lines.append(f"### Compaction #{idx} (tokens: {comp.get('tokensBefore')} -> {comp.get('tokensAfter')})")
            lines.append(comp["summary"])
            lines.append("")
        for idx, bs in enumerate(details["branch_summaries"], 1):
            lines.append(f"### Branch Summary #{idx} (from `{bs.get('fromId')}`)")
            lines.append(bs["summary"])
            lines.append("")

    # Memory & Context Layers
    has_mem = any([
        magic_ctx["compartments"],
        magic_ctx["session_facts"],
        magic_ctx["notes"],
        magic_ctx["memories"],
        magic_ctx["primers"],
        magic_ctx["user_memories"],
        claude_mem["session_summaries"],
        claude_mem["observations"],
        claude_mem["http_search_results"],
        omp_mem["entries"],
    ])
    lines.append("## 4. External Memory & Context Layers")
    mem_warnings = magic_ctx.get("warnings", []) + claude_mem.get("warnings", []) + omp_mem.get("warnings", [])
    if mem_warnings:
        lines.append(f"- **Access Warnings**: {'; '.join(mem_warnings)}")
    if not has_mem:
        lines.append(
            f"- Magic Context DB checked ({', '.join(magic_ctx['db_paths']) or 'not found'}): no matching rows.\n"
            f"- Claude Mem checked ({claude_mem['db_path'] or 'DB not found'}): no matching rows.\n"
            f"- OMP native memory DBs checked ({', '.join(omp_mem['databases']) or 'none found'}): no matching rows."
        )
    else:
        if magic_ctx["found"]:
            lines.append(f"### Magic Context (`{', '.join(magic_ctx['db_paths'])}`)")
            if magic_ctx["compartments"]:
                lines.append("#### Compressed History Compartments")
                for c in magic_ctx["compartments"]:
                    lines.append(f"- **[#{c.get('sequence')} | imp={c.get('importance')} | {c.get('episode_type') or 'work'}] {c.get('title')}**\n  {compact_text(str(c.get('summary_text', '')), 1200)}")
            if magic_ctx["session_facts"]:
                lines.append("#### Session Facts")
                for f in magic_ctx["session_facts"]:
                    lines.append(f"- `[{f.get('category')}]` {f.get('content')}")
            if magic_ctx["notes"]:
                lines.append("#### Active Notes")
                for n in magic_ctx["notes"]:
                    lines.append(f"- `[{n.get('type')}]` {n.get('content')}")
            if magic_ctx["memories"]:
                lines.append("#### Project Memories")
                for m in magic_ctx["memories"]:
                    src = " *(this session)*" if m.get("source_session_id") == details["session_id"] else ""
                    lines.append(f"- `[{m.get('category')}]`{src} {m.get('content')}")
            if magic_ctx["primers"]:
                lines.append("#### Project Primers")
                for p in magic_ctx["primers"]:
                    lines.append(f"- **Q:** {p.get('question')}\n  **A:** {p.get('answer')}")
            if magic_ctx["user_memories"]:
                lines.append("#### User Profile Memories")
                for u in magic_ctx["user_memories"]:
                    lines.append(f"- {u.get('content')}")
            lines.append("")

        if claude_mem["session_summaries"] or claude_mem["observations"] or claude_mem["http_search_results"]:
            lines.append("### Claude Mem")
            for s in claude_mem["session_summaries"]:
                lines.append(f"- **Summary ({s.get('created_at', '')})**: {compact_text(json.dumps(s, ensure_ascii=False), 800)}")
            for o in claude_mem["observations"]:
                title = o.get("title") or o.get("tool_name") or "observation"
                body = o.get("narrative") or o.get("text") or o.get("facts") or ""
                lines.append(f"- **[{o.get('type') or o.get('tool_name')}] {title}**: {compact_text(str(body), 500)}")
            for h in claude_mem["http_search_results"]:
                lines.append(f"- **HTTP search ({h['project']})**: {compact_text(json.dumps(h['payload'], ensure_ascii=False), 1200)}")
            lines.append("")

        if omp_mem["entries"]:
            lines.append("### OMP Native Memories")
            for block in omp_mem["entries"]:
                lines.append(f"- **{Path(block['db']).name} :: `{block['table']}`**")
                for row in block["rows"][:15]:
                    lines.append(f"  - {compact_text(json.dumps(row, ensure_ascii=False), 400)}")
            lines.append("")

    # Turns
    all_turns = details["turns"]
    total_turns = len(all_turns)
    selected_turns = all_turns
    if turn_range:
        lo, hi = turn_range
        selected_turns = [t for t in all_turns if lo <= t["turn_index"] <= hi]

    lines.append(f"## 5. Active Branch Transcript ({len(selected_turns)}/{total_turns} turns)")
    for t in selected_turns:
        idx = t["turn_index"]
        is_recent = idx > max(0, total_turns - RECENT_FULL_TURNS)
        tool_limit = 0 if full_tools else (RECENT_TOOL_PREVIEW_CHARS if is_recent else OLD_TOOL_PREVIEW_CHARS)

        lines.append(f"### Turn {idx}" + (f" ({t['timestamp']})" if t.get("timestamp") else ""))
        if t["user_text"]:
            lines.append("**User:**")
            lines.append(t["user_text"])
        if t["thinking"]:
            merged_thoughts = "\n---\n".join(t["thinking"])
            limit = 0 if full_tools else THINKING_PREVIEW_CHARS
            lines.append(f"**Thinking (preview):** {compact_text(merged_thoughts, limit)}")
        if t["tool_events"]:
            lines.append("**Tools:**")
            for ev in t["tool_events"]:
                status_tag = "ERROR" if ev["is_error"] else "ok"
                lines.append(f"- `{ev['name']}` ({ev['args_summary']}) -> `{status_tag}`")
                if ev["output"]:
                    hint = f"rerun with --turn-range {idx}:{idx} --full-tools"
                    rendered_out = compact_text(ev["output"], tool_limit, suffix_hint=hint)
                    lines.append(f"  > {rendered_out.replace(chr(10), chr(10) + '  > ')}")
        if t["assistant_texts"]:
            lines.append("**Assistant:**")
            lines.append("\n\n".join(t["assistant_texts"]))
        lines.append("")

    if details["subagents"]:
        lines.append("## 6. Referenced Subagent Transcripts")
        for sub in details["subagents"]:
            lines.append(f"- `{sub['path']}` ({sub.get('entries', '?')} entries)")
            if sub.get("task_preview"):
                lines.append(f"  - Task: {sub['task_preview']}")
            if sub.get("result_preview"):
                lines.append(f"  - Result: {sub['result_preview']}")
        lines.append("")

    if details["abandoned_tips"]:
        lines.append("## 7. Off-Branch / Abandoned Tips")
        for tip in details["abandoned_tips"]:
            lines.append(f"- `{tip['id']}` ({tip['type']}): {tip['preview']}")
        lines.append("")

    full_text = "\n".join(lines)
    if max_chars > 0 and len(full_text) > max_chars:
        # Preserve head (metadata + memory + compactions) and tail (latest turns)
        head_budget = int(max_chars * 0.45)
        tail_budget = max_chars - head_budget
        omitted = len(full_text) - head_budget - tail_budget
        return (
            full_text[:head_budget]
            + f"\n\n... [{omitted} chars truncated by --max-chars={max_chars}; inspect specific turns with `--turn-range START:END --full-tools`] ...\n\n"
            + full_text[-tail_budget:]
        )
    return full_text


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deep read-only hydrator for omp sessions & memory stores")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List recent omp sessions")
    p_list.add_argument("--cwd", default="", help="Prefer sessions matching cwd")
    p_list.add_argument("--sessions-dir", default=None, help="Override omp sessions dir")
    p_list.add_argument("--limit", type=int, default=20, help="Max sessions to return")
    p_list.add_argument("--json", action="store_true", help="Output JSON")

    p_insp = sub.add_parser("inspect", help="Deeply inspect an omp session + memories")
    p_insp.add_argument("target", nargs="?", default="", help="Session UUID, ID prefix, exact title, .jsonl path, or 'latest'")
    p_insp.add_argument("--cwd", default="", help="Fallback cwd hint")
    p_insp.add_argument("--sessions-dir", default=None, help="Override omp sessions dir")
    p_insp.add_argument("--turn-range", default="", help="Inclusive 1-based turn slice START:END")
    p_insp.add_argument("--full-tools", action="store_true", help="Do not compact tool outputs or thinking")
    p_insp.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS, help="Output char cap (0 = unlimited)")
    p_insp.add_argument("--no-http", action="store_true", help="Skip HTTP fallback for claude-mem")
    p_insp.add_argument("--json", action="store_true", help="Output structured JSON")
    p_insp.add_argument("--resolve-only", action="store_true", help="Only resolve bounded session metadata; skip transcript, lease and memories")

    p_goal = sub.add_parser("goal-status", help="Read the persisted Goal on the active OMP session branch")
    p_goal.add_argument("target", help="Session UUID, unique ID prefix, exact title, or .jsonl path")
    p_goal.add_argument("--sessions-dir", default=None, help="Override omp sessions dir")
    p_goal.add_argument("--json", action="store_true", help="Output structured JSON")

    args = parser.parse_args(argv)
    sessions_dir = get_sessions_dir(args.sessions_dir)

    if args.cmd == "list":
        files = discover_session_files(sessions_dir)
        metas = [parse_session_header(f) for f in (files if args.cwd else files[:args.limit])]
        if args.cwd:
            cands = set(project_path_candidates(args.cwd))
            metas.sort(key=lambda m: (0 if m["cwd"] in cands else 1, -m["mtime"]))
            metas = metas[:args.limit]
        if args.json:
            print(json.dumps({"sessions_dir": str(sessions_dir), "sessions": metas}, ensure_ascii=False, indent=2))
        else:
            if not metas:
                print(f"No sessions found in {sessions_dir}")
                return 0
            for m in metas:
                dt = datetime.fromtimestamp(m["mtime"], tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
                title = m["title"] or m["first_user_preview"] or "(no preview)"
                print(f"{m['session_id']}  {dt}  cwd={m['cwd'] or '?'}  {title}")
        return 0

    if args.cmd in ("inspect", "goal-status"):
        if args.cmd == "goal-status" and args.target.strip().lower() in ("", "latest"):
            payload = {"error": "goal-status requires an explicit session selector", "candidates": []}
            print(json.dumps(payload) if args.json else payload["error"], file=sys.stdout if args.json else sys.stderr)
            return 2
        resolved, candidates, err = resolve_session(args.target or None, sessions_dir, cwd=getattr(args, "cwd", None) or None)
        if not resolved:
            payload = {"error": err, "candidates": candidates}
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(f"ERROR: {err}", file=sys.stderr)
                for c in candidates:
                    print(f"  - {c['session_id']}  cwd={c['cwd']}  {c['first_user_preview']}", file=sys.stderr)
            return 2

        meta = candidates[0]
        if args.cmd == "goal-status":
            try:
                goal = _persisted_goal(reconstruct_session_tree(resolved, goal_only=True))
            except OSError as exc:
                goal = {"source": "omp_session_jsonl", "status": "unknown", "reason": str(exc)}
            payload = {"session_id": meta["session_id"], "path": str(resolved), **goal}
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(f"{meta['session_id']}: persisted Goal {goal['status']}")
                if goal.get("goal"):
                    print(goal["goal"]["objective"])
                if goal.get("reason"):
                    print(goal["reason"])
            return 0

        if args.resolve_only:
            skipped = ["transcript", "lease", "magic_context", "claude_mem", "omp_memories", "project_docs", "goal"]
            if args.json:
                print(json.dumps({"session": meta, "not_read": skipped}, ensure_ascii=False, indent=2))
            else:
                print(f"{meta['session_id']}  cwd={meta['cwd'] or '?'}  {meta['title'] or meta['first_user_preview']}")
                print(f"Not read: {', '.join(skipped)}")
            return 0

        turn_range: Optional[Tuple[int, int]] = None
        if args.turn_range:
            m = re.match(r"^\s*(\d+)\s*:\s*(\d+)\s*$", args.turn_range)
            if not m:
                print(f"Invalid --turn-range '{args.turn_range}', expected START:END", file=sys.stderr)
                return 2
            turn_range = (int(m.group(1)), int(m.group(2)))

        tree = reconstruct_session_tree(resolved)
        details = extract_session_details(resolved, tree, full_tools=args.full_tools)
        details["persisted_goal"] = _persisted_goal(tree)
        effective_cwd = details["cwd"] or args.cwd or os.getcwd()

        lease = check_omp_lease(details["session_id"])
        magic_ctx = hydrate_magic_context(details["session_id"], effective_cwd)
        claude_mem = hydrate_claude_mem(details["session_id"], effective_cwd, allow_http=not args.no_http)
        omp_mem = hydrate_omp_native_memories(details["session_id"], effective_cwd)
        project_docs = detect_project_instructions(effective_cwd)

        if args.json:
            payload = {
                "details": details,
                "lease": lease,
                "magic_context": magic_ctx,
                "claude_mem": claude_mem,
                "omp_memories": omp_mem,
                "project_docs": project_docs,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(
                render_markdown_report(
                    details=details,
                    lease=lease,
                    magic_ctx=magic_ctx,
                    claude_mem=claude_mem,
                    omp_mem=omp_mem,
                    project_docs=project_docs,
                    turn_range=turn_range,
                    full_tools=args.full_tools,
                    max_chars=args.max_chars,
                )
            )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

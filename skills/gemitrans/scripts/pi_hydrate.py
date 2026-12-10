#!/usr/bin/env python3
"""Read-only hydration of Pi session JSONL and companion memory stores."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import codex_hydrate
import executor_runtime
import omp_hydrate


DEFAULT_MAX_CHARS = omp_hydrate.DEFAULT_MAX_CHARS
# These top-level record types are handled by the existing OMP reader but are
# not Pi session entries. Pi extensions use custom/custom_message instead.
_OMP_ENTRY_TYPES = {"context_notes", "model_usage"}
_CONTEXT_NAMES = ("AGENTS.override.md", "AGENTS.md", "AGENTS.MD", "CLAUDE.md", "CLAUDE.MD")


@dataclass(frozen=True)
class PiConfig:
    agent_dir: Path
    scope: Path
    custom_session_dir: bool
    scope_source: str
    warnings: Tuple[str, ...] = ()
    error: str = ""


def _lexical_path(value: str, cwd: Optional[Path] = None) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (cwd or Path.cwd()) / path
    return Path(os.path.abspath(path))


def _path(value: str, cwd: Optional[Path] = None) -> Path:
    return _lexical_path(value, cwd).resolve()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _omp_root() -> Path:
    return (Path.home() / ".omp").resolve()


def _unsafe_root(path: Path, lexical: Path) -> bool:
    omp = _omp_root()
    lexical_omp = _lexical_path("~/.omp")
    return (_inside(path, omp) or _inside(omp, path)
            or _inside(lexical, lexical_omp) or _inside(lexical_omp, lexical))


def _warn(warnings: List[str], message: str) -> None:
    if message not in warnings:
        warnings.append(message)


def add_location_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default="", help="Prefer sessions from this working directory")
    parser.add_argument("--pi-agent-dir", default=None, help="Pi agent directory (ignores PI_CODING_AGENT_DIR)")
    parser.add_argument("--session-dir", default=None, help="Pi custom session directory")


def _settings_session_dir(path: Path, warnings: List[str]) -> Optional[str]:
    try:
        with path.open("r", encoding="utf-8-sig") as fh:
            settings = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        _warn(warnings, f"Could not read Pi settings {path}: {exc}")
        return None
    if not isinstance(settings, dict):
        _warn(warnings, f"Invalid Pi settings object: {path}")
        return None
    value = settings.get("sessionDir")
    if value is None:
        return None
    if not isinstance(value, str):
        _warn(warnings, f"Invalid sessionDir in {path}; pass --session-dir explicitly")
        return None
    return value


def config_from_args(args: argparse.Namespace) -> PiConfig:
    warnings: List[str] = []
    cwd_input = _lexical_path(getattr(args, "cwd", "") or os.getcwd())
    cwd = cwd_input.resolve()
    explicit_agent = getattr(args, "pi_agent_dir", None)
    agent_input = _lexical_path(explicit_agent or "~/.pi/agent", cwd_input)
    agent = agent_input.resolve()
    if os.environ.get("PI_CODING_AGENT_DIR") and not explicit_agent:
        warnings.append("Ambient PI_CODING_AGENT_DIR ignored; select Pi explicitly with --pi-agent-dir.")
    if _unsafe_root(agent, agent_input):
        return PiConfig(agent, agent / "sessions", False, "invalid", tuple(warnings),
                        "Pi agent directory cannot be ~/.omp, an ancestor of it, or resolve into it.")

    explicit = getattr(args, "session_dir", None)
    env = os.environ.get("PI_CODING_AGENT_SESSION_DIR", "")
    source = "default"
    session_dir = explicit or env
    if explicit:
        source = "--session-dir"
    elif env:
        source = "PI_CODING_AGENT_SESSION_DIR"
    else:
        global_value = _settings_session_dir(agent / "settings.json", warnings)
        project_value = _settings_session_dir(cwd / ".pi" / "settings.json", warnings)
        session_dir = project_value if project_value is not None else global_value
        if session_dir:
            source = "project settings.json" if project_value is not None else "agent settings.json"
    scope_input = _lexical_path(session_dir, cwd_input) if session_dir else agent_input / "sessions"
    scope = scope_input.resolve()
    if _unsafe_root(scope, scope_input):
        return PiConfig(agent, scope, bool(session_dir), source, tuple(warnings),
                        "Pi session directory cannot be ~/.omp, an ancestor of it, or resolve into it.")
    return PiConfig(agent, scope, bool(session_dir), source, tuple(warnings))


def _read_jsonl(path: Path, warnings: List[str], include_entries: bool = False) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    header: Dict[str, Any] = {}
    entries: List[Dict[str, Any]] = []
    name = ""
    first_user = ""
    foreign = set()
    malformed = False
    try:
        stat = path.stat()
        with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
            for line_no, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    malformed = True
                    _warn(warnings, f"{path}: malformed JSON on line {line_no} was skipped")
                    continue
                if not isinstance(entry, dict):
                    malformed = True
                    _warn(warnings, f"{path}: non-object JSON on line {line_no} was skipped")
                    continue
                if not header:
                    if entry.get("type") != "session" or not isinstance(entry.get("id"), str) or not entry["id"]:
                        return {}, []
                    header = entry
                    continue
                typ = entry.get("type")
                if typ == "session_info":
                    value = entry.get("name")
                    name = value.strip() if isinstance(value, str) else ""
                if typ in _OMP_ENTRY_TYPES:
                    foreign.add(typ)
                if typ == "message" and not first_user:
                    message = entry.get("message")
                    if isinstance(message, dict) and message.get("role") == "user":
                        first_user = omp_hydrate.extract_text_from_content(message.get("content")).strip()
                if include_entries:
                    entries.append(entry)
    except (OSError, UnicodeError) as exc:
        _warn(warnings, f"Could not read session {path}: {exc}")
        return {}, []
    if not header:
        return {}, []
    return {"header": header, "session_name": name, "first_user_preview": first_user.replace("\n", " ")[:140],
            "mtime": stat.st_mtime, "size_bytes": stat.st_size, "foreign_types": sorted(foreign),
            "malformed": malformed}, entries


def _metadata(path: Path, config: PiConfig, warnings: List[str]) -> Optional[Dict[str, Any]]:
    data, _ = _read_jsonl(path, warnings)
    if not data:
        return None
    header = data["header"]
    canonical = path.resolve()
    external = not _inside(canonical, config.scope)
    omp_path = (_inside(canonical, _omp_root())
                or _inside(_lexical_path(str(path)), _lexical_path("~/.omp")))
    foreign = bool(data["foreign_types"] or omp_path)
    origin = "omp" if foreign else ("external" if external else "pi")
    if data["foreign_types"]:
        _warn(warnings, f"{path}: OMP-specific record types found: {', '.join(data['foreign_types'])}")
    cwd = header.get("cwd")
    cwd = str(_path(cwd)) if isinstance(cwd, str) and os.path.isabs(cwd) else ""
    return {
        "session_id": header["id"],
        "session_path": str(canonical),
        "cwd": cwd,
        "session_name": data["session_name"],
        "origin_kind": origin,
        "resume_eligible": bool(cwd) and not (external or foreign or data["malformed"]),
        "external_file": external,
        "first_user_preview": data["first_user_preview"],
        "started_at": header.get("timestamp") or "",
        "parent_session": header.get("parentSession"),
        "version": header.get("version", 1),
        "mtime": data["mtime"],
        "size_bytes": data["size_bytes"],
        "foreign_entry_types": data["foreign_types"],
    }


def _files(config: PiConfig, warnings: List[str]) -> List[Path]:
    if config.error:
        return []
    try:
        children = list(config.scope.iterdir())
    except FileNotFoundError:
        return []
    except OSError as exc:
        _warn(warnings, f"Could not list Pi sessions in {config.scope}: {exc}")
        return []
    files: List[Path] = []
    for child in children:
        # Do not discover a symlinked store or transcript from a selected root.
        if child.is_symlink():
            continue
        if child.is_file() and child.suffix == ".jsonl":
            files.append(child)
        elif not config.custom_session_dir and child.is_dir():
            try:
                files.extend(p for p in child.iterdir() if not p.is_symlink() and p.is_file() and p.suffix == ".jsonl")
            except OSError as exc:
                _warn(warnings, f"Could not list {child}: {exc}")
    return files


def _sort_key(meta: Dict[str, Any], cwd: Optional[str]) -> Tuple[int, float, str]:
    preferred = str(_path(cwd)) if cwd else ""
    return (0 if preferred and meta.get("cwd") == preferred else 1,
            -float(meta.get("mtime") or 0), meta["session_path"])


def list_sessions(config: PiConfig, cwd: Optional[str] = None, limit: int = 20,
                  warnings: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    warnings = warnings if warnings is not None else []
    metas = []
    for path in _files(config, warnings):
        if not _inside(path.resolve(), config.scope) or _inside(path.resolve(), _omp_root()):
            continue
        meta = _metadata(path, config, warnings)
        if meta and meta["origin_kind"] == "pi":
            metas.append(meta)
    metas.sort(key=lambda meta: _sort_key(meta, cwd))
    return metas[:max(0, limit)]


def resolve_session(target: Optional[str], config: PiConfig, cwd: Optional[str] = None,
                    warnings: Optional[List[str]] = None) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str]:
    """Resolve an exact ID, unique prefix, session name, latest, or explicit JSONL."""
    warnings = warnings if warnings is not None else []
    if config.error:
        return None, [], config.error
    query = (target or "latest").strip() or "latest"
    path_query = query.endswith(".jsonl") or "/" in query or "\\" in query or query.startswith("~")
    if path_query:
        path = _lexical_path(query)
        if path.is_file():
            if path.suffix != ".jsonl":
                return None, [], f"Transcript is not JSONL: {path}"
            meta = _metadata(path, config, warnings)
            if not meta:
                return None, [], f"Not a Pi session JSONL: {path}"
            return meta, [meta], ""
    metas = list_sessions(config, cwd, sys.maxsize, warnings)
    if query.lower() == "latest":
        if not metas:
            return None, [], f"No Pi sessions found under {config.scope}."
        return metas[0], metas[:10], ""
    lower = query.casefold()
    candidates = [m for m in metas if m["session_id"].casefold() == lower]
    if not candidates:
        candidates = [m for m in metas if m["session_id"].casefold().startswith(lower)]
    if not candidates:
        candidates = [m for m in metas if m["session_name"].casefold() == lower]
    if not candidates:
        candidates = [m for m in metas if lower in m["session_name"].casefold()]
    if len(candidates) > 1:
        return None, candidates, f"Ambiguous session selector '{query}' matched {len(candidates)} sessions."
    if not candidates:
        if path_query:
            return None, [], f"Transcript file or session name not found: {path}"
        return None, [], f"Pi session '{query}' not found under {config.scope}."
    return candidates[0], candidates, ""


def probe_ownership(session: Dict[str, Any], config: PiConfig, *, snapshot=None) -> Dict[str, Any]:
    warnings: List[str] = []
    try:
        rows, scan_warnings = snapshot if snapshot is not None else executor_runtime.scan_processes("pi")
        rows = list(rows)
        warnings.extend(str(warning) for warning in scan_warnings)
    except Exception as exc:
        rows = []
        warnings.append(f"Pi process inventory failed: {exc}")
    if rows:
        status, reason = "held", "Visible Pi processes may own the JSONL; Pi has no per-session writer lease."
    elif warnings:
        status, reason = "unknown", "Pi process inventory was incomplete; no writer lease can establish exclusive ownership."
    elif config.error or not session.get("resume_eligible"):
        status, reason = "unknown", "This is not a verified Pi session in the selected store."
    else:
        status, reason = "free", "No Pi processes were visible; Pi has no native JSONL writer lease."
    return {"status": status, "reason": reason, "live_cli": rows, "warnings": warnings,
            "writer_lock": {"status": "not_available", "reason": "Pi uses exclusive create only for a new file, then appends without a writer lease."}}


def _entry_preview(entry: Dict[str, Any]) -> str:
    if entry.get("type") == "message":
        msg = entry.get("message") or {}
        if not isinstance(msg, dict):
            return "message"
        text = omp_hydrate.extract_text_from_content(msg.get("content"))
        if not text:
            text, _, calls = omp_hydrate.parse_assistant_content(msg.get("content"))
            if not text and calls:
                text = "tool calls: " + ", ".join(str(call["name"]) for call in calls)
        return f"{msg.get('role', '?')}: {omp_hydrate.compact_text(text, 800)}"
    if entry.get("type") in ("branch_summary", "compaction"):
        return omp_hydrate.compact_text(str(entry.get("summary") or ""), 800)
    return omp_hydrate.compact_text(json.dumps(entry, ensure_ascii=False, default=str), 800)


def reconstruct_transcript(meta: Dict[str, Any], warnings: Optional[List[str]] = None) -> Dict[str, Any]:
    warnings = warnings if warnings is not None else []
    data, raw_entries = _read_jsonl(Path(meta["session_path"]), warnings, include_entries=True)
    if not data:
        return {**meta, "error": "Session could not be read", "turns": [], "turn_count": 0}
    entries: List[Dict[str, Any]] = []
    version = data["header"].get("version", 1)
    legacy = isinstance(version, (int, float)) and version < 2
    previous = None
    for index, raw in enumerate(raw_entries, 1):
        entry = dict(raw)
        if legacy:
            entry["id"] = f"legacy-{index}"
            entry["parentId"] = previous
            previous = entry["id"]
            if entry.get("type") == "compaction" and isinstance(entry.get("firstKeptEntryIndex"), int):
                kept = entry["firstKeptEntryIndex"]
                if 1 <= kept <= len(raw_entries):
                    entry["firstKeptEntryId"] = f"legacy-{kept}"
        entries.append(entry)
    by_id = {e["id"]: e for e in entries if isinstance(e.get("id"), str) and e["id"]}
    leaf = entries[-1].get("id") if entries else None
    branch: List[Dict[str, Any]] = []
    seen = set()
    cursor = leaf
    while isinstance(cursor, str) and cursor in by_id and cursor not in seen:
        seen.add(cursor)
        entry = by_id[cursor]
        branch.append(entry)
        cursor = entry.get("parentId")
    if cursor:
        _warn(warnings, f"Session branch has a missing or cyclic parent: {cursor}")
    branch.reverse()
    off_branch = [{"id": e.get("id"), "parentId": e.get("parentId"), "type": e.get("type"),
                   "timestamp": e.get("timestamp"), "preview": _entry_preview(e)}
                  for e in entries if e.get("id") not in seen]
    context = branch
    last_compaction = next((i for i in range(len(branch) - 1, -1, -1)
                            if branch[i].get("type") == "compaction"), None)
    if last_compaction is not None:
        comp = branch[last_compaction]
        kept = next((i for i, e in enumerate(branch[:last_compaction])
                     if e.get("id") == comp.get("firstKeptEntryId")), last_compaction)
        context = [comp] + [e for e in branch[kept:last_compaction]
                            if not (e.get("type") == "message" and isinstance(e.get("message"), dict)
                                    and e["message"].get("role") == "system")] + branch[last_compaction + 1:]
    effective_edits = {}
    for entry in context:
        if entry.get("type") == "context_edit" and isinstance(entry.get("targetId"), str):
            effective_edits[entry["targetId"]] = entry
    records: List[Dict[str, Any]] = []
    turns: List[Dict[str, Any]] = []
    history: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    pending: Dict[str, Dict[str, Any]] = {}
    active_model = ""
    thinking_level = "off"

    def turn(timestamp: Any, new: bool = False) -> Dict[str, Any]:
        nonlocal current
        if new or current is None:
            current = {"turn_index": len(turns) + 1, "timestamp": timestamp, "user_text": "",
                       "assistant_texts": [], "thinking": [], "tool_events": [], "events": []}
            turns.append(current)
        return current

    for entry in branch:
        typ = entry.get("type")
        ident = entry.get("id")
        history.append({"id": ident, "type": typ})
        if typ == "model_change":
            active_model = "/".join(str(entry.get(k) or "") for k in ("provider", "modelId")).strip("/")
        elif typ == "thinking_level_change":
            thinking_level = str(entry.get("thinkingLevel") or "off")
        if typ != "message":
            records.append(entry)
            continue
        msg = entry.get("message")
        if not isinstance(msg, dict):
            records.append(entry)
            continue
        role = msg.get("role")
        ts = entry.get("timestamp") or msg.get("timestamp")
        if role == "user":
            item = turn(ts, new=True)
            item["user_text"] = omp_hydrate.extract_text_from_content(msg.get("content"))
            item["events"].append({"type": "user", "entry_id": ident})
        elif role == "assistant":
            item = turn(ts)
            if msg.get("model"):
                active_model = "/".join(str(msg.get(k) or "") for k in ("provider", "model")).strip("/")
            content = msg.get("content")
            parts = content if isinstance(content, list) else [{"type": "text", "text": content}]
            for part in parts:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text" and isinstance(part.get("text"), str):
                    item["assistant_texts"].append(part["text"])
                    item["events"].append({"type": "assistant", "index": len(item["assistant_texts"]) - 1, "entry_id": ident})
                elif part.get("type") == "thinking" and isinstance(part.get("thinking"), str):
                    item["thinking"].append(part["thinking"])
                    item["events"].append({"type": "thinking", "index": len(item["thinking"]) - 1, "entry_id": ident})
                elif part.get("type") == "toolCall":
                    call = {"id": str(part.get("id") or ""), "name": str(part.get("name") or ""),
                            "arguments": part.get("arguments", {}), "output": "", "is_error": False}
                    item["tool_events"].append(call)
                    item["events"].append({"type": "tool_call", "index": len(item["tool_events"]) - 1, "entry_id": ident})
                    if call["id"]:
                        pending[call["id"]] = call
        elif role == "toolResult":
            item = turn(ts)
            call_id = str(msg.get("toolCallId") or "")
            call = pending.get(call_id)
            if call not in item["tool_events"]:
                call = {"id": call_id, "name": str(msg.get("toolName") or ""), "arguments": None,
                        "output": "", "is_error": False}
                item["tool_events"].append(call)
            call["output"] = omp_hydrate.extract_text_from_content(msg.get("content"))
            call["is_error"] = bool(msg.get("isError"))
            for key in ("details", "usage", "nestedCalls"):
                if key in msg:
                    call[key] = msg[key]
            item["events"].append({"type": "tool_output", "index": item["tool_events"].index(call), "entry_id": ident})
        elif role == "bashExecution":
            item = turn(ts)
            execution = {key: msg[key] for key in ("exitCode", "cancelled", "truncated",
                         "fullOutputPath", "fullOutputError", "excludeFromContext") if key in msg}
            call = {"id": str(ident or ""), "name": "bash (direct)",
                    "arguments": {"command": msg.get("command", "")},
                    "output": str(msg.get("output") or ""),
                    "is_error": bool(msg.get("cancelled") or msg.get("exitCode") not in (None, 0)),
                    "execution": execution}
            item["tool_events"].append(call)
            index = len(item["tool_events"]) - 1
            item["events"].extend([{"type": "tool_call", "index": index, "entry_id": ident},
                                   {"type": "tool_output", "index": index, "entry_id": ident}])
        else:
            records.append(entry)
    return {**meta, "session_name": data["session_name"], "active_model": active_model,
            "thinking_level": thinking_level, "leaf_id": leaf, "total_entries": len(entries),
            "active_branch_entries": len(branch), "off_branch_entries": off_branch,
            "context_entry_ids": [e.get("id") for e in context],
            "effective_context_edits": list(effective_edits.values()),
            "context_note": "Conversation turns preserve raw history; context edits affect only future model-visible content.",
            "history": history, "records": records,
            "compactions": [e for e in records if e.get("type") == "compaction"],
            "branch_summaries": [e for e in records if e.get("type") == "branch_summary"],
            "context_edits": [e for e in records if e.get("type") == "context_edit"],
            "turn_count": len(turns), "turns": turns,
            "branch_note": "Persisted branch reconstructed from the last appended entry; in-memory navigation without an append cannot be observed."}


def _instruction_files(agent: Path, cwd: str, warnings: List[str]) -> List[Dict[str, Any]]:
    project = _path(cwd)
    dirs = [agent] + list(reversed([project, *project.parents]))
    found: List[Dict[str, Any]] = []
    seen = set()

    def add(path: Path, kind: str, condition: str) -> bool:
        if not path.is_file():
            return False
        try:
            canonical = path.resolve()
            if canonical in seen:
                return True
            content = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            _warn(warnings, f"Could not read instruction file {path}: {exc}")
            return False
        seen.add(canonical)
        found.append({"path": str(path), "kind": kind, "condition": condition, "content": content})
        return True

    for directory in dirs:
        for name in _CONTEXT_NAMES:
            if add(directory / name, "context", "loaded unless context files are disabled"):
                break
    for directory in dirs[1:]:
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
            add(directory / name, "companion_rule", "available on disk; not necessarily loaded by Pi")
    for name in ("SYSTEM.md", "APPEND_SYSTEM.md"):
        add(agent / name, "system_prompt", "used unless a trusted project file overrides it")
        add(project / ".pi" / name, "system_prompt", "used only when the project is trusted")
    return found


def _prepare_turns(details: Dict[str, Any], selected: Optional[Tuple[int, int]], full_tools: bool) -> None:
    total = details["turn_count"]
    if selected:
        details["turns"] = [t for t in details["turns"] if selected[0] <= t["turn_index"] <= selected[1]]
    if full_tools:
        return
    for turn in details["turns"]:
        index = turn["turn_index"]
        limit = (omp_hydrate.RECENT_TOOL_PREVIEW_CHARS if index > max(0, total - omp_hydrate.RECENT_FULL_TURNS)
                 else omp_hydrate.OLD_TOOL_PREVIEW_CHARS)
        hint = f"rerun with --turn-range {index}:{index} --full-tools --max-chars 0"
        for event in turn["tool_events"]:
            event["output"] = omp_hydrate.compact_text(event["output"], limit, suffix_hint=hint)
            args = event["arguments"]
            if args is not None:
                serialized = json.dumps(args, ensure_ascii=False, default=str)
                if len(serialized) > limit:
                    event["arguments"] = omp_hydrate.compact_text(serialized, limit, suffix_hint=hint)


def _render(payload: Dict[str, Any]) -> str:
    details = payload["details"]
    ownership = payload["ownership"]
    lines = [f"# Pi Session Deep Hydration: `{details['session_id']}`", "",
             f"- **File:** `{details['session_path']}`",
             f"- **Working directory:** `{details.get('cwd') or '(unknown)'}`",
             f"- **Name:** {details.get('session_name') or '(untitled)'}",
             f"- **Model / thinking:** `{details.get('active_model') or '(unknown)'}` / `{details.get('thinking_level')}`",
             f"- **Origin / resume eligible:** `{details['origin_kind']}` / `{details['resume_eligible']}`",
             f"- **Ownership:** `{ownership['status']}` — {ownership['reason']}",
             f"- **Turns:** {details['turn_count']}; **persisted leaf:** `{details.get('leaf_id')}`",
             "- " + details["branch_note"], ""]
    for heading, value in (("Active branch non-message records", details["records"]),
                           ("Off-branch entries", details["off_branch_entries"]),
                           ("Context entry IDs", details["context_entry_ids"]),
                           ("Effective context edits", details["effective_context_edits"]),
                           ("Project instructions and Pi prompts", payload["instructions"]),
                           ("Magic Context", payload["magic_context"]),
                           ("Claude Mem", payload["claude_mem"])):
        lines.extend([f"## {heading}", "```json", json.dumps(value, ensure_ascii=False, indent=2, default=str), "```", ""])
    lines.append(f"## Transcript ({len(details['turns'])}/{details['turn_count']} turns)")
    for item in details["turns"]:
        lines.extend([f"### Turn {item['turn_index']}", ""])
        for event in item["events"]:
            typ = event["type"]
            if typ == "user":
                lines.extend(["**User:**", item["user_text"], ""])
            elif typ == "assistant":
                lines.extend(["**Assistant:**", item["assistant_texts"][event["index"]], ""])
            elif typ == "thinking":
                lines.extend(["**Thinking:**", item["thinking"][event["index"]], ""])
            elif typ == "tool_call":
                call = item["tool_events"][event["index"]]
                lines.extend([f"**Tool call:** `{call['name']}` [{call['id']}]",
                              json.dumps(call["arguments"], ensure_ascii=False, default=str), ""])
                if "execution" in call:
                    lines.extend(["**Direct bash metadata:** " + json.dumps(call["execution"], ensure_ascii=False), ""])
            elif typ == "tool_output":
                call = item["tool_events"][event["index"]]
                lines.extend([f"**Tool output:** `{call['name']}` [{call['id']}] (error={call['is_error']})",
                              call["output"], ""])
    if payload["warnings"]:
        lines.extend(["## Warnings", *("- " + warning for warning in payload["warnings"]), ""])
    return "\n".join(lines)


def _print_payload(payload: Dict[str, Any], as_json: bool, max_chars: int) -> None:
    def render() -> str:
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str) if as_json else _render(payload)
    text = render()
    if max_chars > 0 and len(text) > max_chars:
        excess = len(text) - max_chars
        for turn in payload["details"]["turns"]:
            hint = f"rerun with --turn-range {turn['turn_index']}:{turn['turn_index']} --full-tools --max-chars 0"
            for event in turn["tool_events"]:
                out = event["output"]
                if len(out) > 256:
                    compacted = omp_hydrate.compact_text(out, max(120, len(out) - excess - 100), suffix_hint=hint)
                    excess -= max(0, len(out) - len(compacted))
                    event["output"] = compacted
                if excess <= 0:
                    break
            if excess <= 0:
                break
        text = render()
        if len(text) > max_chars:
            _warn(payload["warnings"], f"--max-chars={max_chars} exceeded to preserve conversation, instructions, and memories; select a turn range.")
            text = render()
    print(text)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only hydration for Pi sessions")
    sub = parser.add_subparsers(dest="cmd", required=True)
    listing = sub.add_parser("list", help="List Pi sessions")
    add_location_options(listing)
    listing.add_argument("--limit", type=int, default=20)
    listing.add_argument("--json", action="store_true")
    inspect = sub.add_parser("inspect", help="Inspect a Pi session and memories")
    inspect.add_argument("target", nargs="?", default="latest")
    add_location_options(inspect)
    inspect.add_argument("--turn-range", default="")
    inspect.add_argument("--full-tools", action="store_true")
    inspect.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    inspect.add_argument("--no-http", action="store_true")
    inspect.add_argument("--resolve-only", action="store_true", help="Output JSON resolution without transcript, memory, or ownership")
    inspect.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    config = config_from_args(args)
    warnings = list(config.warnings)
    if config.error:
        if args.json or (args.cmd == "inspect" and args.resolve_only):
            print(json.dumps({"error": config.error, "candidates": [], "warnings": warnings}, ensure_ascii=False, indent=2))
        else:
            print(f"ERROR: {config.error}", file=sys.stderr)
        return 2
    if args.cmd == "list":
        if args.limit < 0:
            parser.error("--limit must be nonnegative")
        sessions = list_sessions(config, args.cwd or None, args.limit, warnings)
        if args.json:
            print(json.dumps({"pi_agent_dir": str(config.agent_dir), "session_dir": str(config.scope),
                              "session_dir_source": config.scope_source, "sessions": sessions, "warnings": warnings},
                             ensure_ascii=False, indent=2))
        else:
            for meta in sessions:
                print(f"{meta['session_id']}  cwd={meta['cwd'] or '?'}  {meta['session_name'] or '(untitled)'}  {meta['session_path']}")
            if not sessions:
                print(f"No Pi sessions found in {config.scope}")
            for warning in warnings:
                print(f"Warning: {warning}", file=sys.stderr)
        return 0
    turn_range = None
    if args.turn_range:
        match = re.fullmatch(r"\s*(\d+)\s*:\s*(\d+)\s*", args.turn_range)
        if not match or int(match.group(1)) < 1 or int(match.group(1)) > int(match.group(2)):
            parser.error("--turn-range must be an inclusive 1-based START:END range")
        turn_range = (int(match.group(1)), int(match.group(2)))
    if args.max_chars < 0:
        parser.error("--max-chars must be nonnegative")
    meta, candidates, error = resolve_session(args.target, config, args.cwd or None, warnings)
    if not meta:
        if args.json or args.resolve_only:
            print(json.dumps({"error": error, "candidates": candidates, "warnings": warnings}, ensure_ascii=False, indent=2))
        else:
            print(f"ERROR: {error}", file=sys.stderr)
            for candidate in candidates:
                print(f"  - {candidate['session_id']}  cwd={candidate['cwd'] or '?'}  {candidate['session_name']}  {candidate['session_path']}", file=sys.stderr)
            for warning in warnings:
                print(f"Warning: {warning}", file=sys.stderr)
        return 2
    if args.resolve_only:
        print(json.dumps({"session": meta, "candidates": candidates, "warnings": warnings}, ensure_ascii=False, indent=2))
        return 0
    details = reconstruct_transcript(meta, warnings)
    if details.get("error"):
        if args.json:
            print(json.dumps({"error": details["error"], "candidates": candidates, "warnings": warnings}, ensure_ascii=False, indent=2))
        else:
            print(f"ERROR: {details['error']}", file=sys.stderr)
        return 2
    effective_cwd = str(details.get("cwd") or args.cwd or os.getcwd())
    ownership = probe_ownership(meta, config)
    magic = omp_hydrate.hydrate_magic_context(meta["session_id"], effective_cwd, open_db=codex_hydrate.open_sqlite_ro)
    claude = omp_hydrate.hydrate_claude_mem(meta["session_id"], effective_cwd,
                                           allow_http=not args.no_http, open_db=codex_hydrate.open_sqlite_ro)
    instructions = _instruction_files(config.agent_dir, effective_cwd, warnings)
    for layer in (ownership, magic, claude):
        for warning in layer.get("warnings", []):
            _warn(warnings, str(warning))
    _prepare_turns(details, turn_range, args.full_tools)
    payload = {"details": details, "ownership": ownership, "magic_context": magic, "claude_mem": claude,
               "project_docs": [item["path"] for item in instructions if item["kind"] in {"context", "companion_rule"}],
               "instructions": instructions, "warnings": warnings}
    _print_payload(payload, args.json, args.max_chars)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Read OpenCode session stores without starting a client or changing the store."""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import sqlite3
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import codex_hydrate
import executor_runtime
import omp_hydrate


@dataclass(frozen=True)
class Config:
    data_dir: Path
    scope: Path
    memory_db: bool = False


def _warn(warnings: List[str], message: str) -> None:
    if message not in warnings:
        warnings.append(message)


def add_location_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default="", help="Prefer sessions from this working directory")
    parser.add_argument("--data-dir", help="OpenCode data directory")
    parser.add_argument("--db", help="Explicit OpenCode database path")


def config_from_args(args: argparse.Namespace) -> Config:
    data = getattr(args, "data_dir", None)
    data_dir = Path(data).expanduser() if data else omp_hydrate.get_xdg_data_home() / "opencode"
    data_dir = data_dir.resolve()
    explicit = getattr(args, "db", None)
    filename = explicit if explicit is not None else os.environ.get("OPENCODE_DB", "opencode.db")
    if filename == ":memory:":
        return Config(data_dir, Path(":memory:"), True)
    path = Path(filename).expanduser() if explicit is not None else Path(filename)
    if not path.is_absolute():
        path = (Path.cwd() if explicit is not None else data_dir) / path
    return Config(data_dir, path.resolve())


def _open(config: Config, warnings: List[str]) -> Tuple[Optional[sqlite3.Connection], bool]:
    if config.memory_db:
        _warn(warnings, "The :memory: OpenCode database cannot be inspected by another process.")
        return None, False
    local_warnings: List[str] = []
    conn = codex_hydrate.open_sqlite_ro(config.scope, warnings=local_warnings)
    for warning in local_warnings:
        _warn(warnings, warning)
    if conn is None:
        _warn(warnings, f"Cannot read OpenCode database: {config.scope}")
        return None, False
    # A private DB/WAL copy is distinguishable from the helper's immutable fallback.
    reliable = getattr(conn, "snapshot_dir", None) is not None
    return conn, reliable


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info("' + table + '")')}


def _tables(conn: sqlite3.Connection) -> set:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _object(value: Any, warnings: List[str], label: str) -> Dict[str, Any]:
    if value is None or value == "":
        return {}
    try:
        result = json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError):
        _warn(warnings, f"Invalid JSON in {label}.")
        return {}
    if not isinstance(result, dict):
        _warn(warnings, f"Expected a JSON object in {label}.")
        return {}
    return result


def _path(value: Any) -> str:
    if not isinstance(value, str) or not value or not os.path.isabs(value):
        return ""
    return os.path.realpath(os.path.expanduser(value))


def _row_meta(row: Dict[str, Any], kind: str, config: Config, reliable: bool,
              worktrees: Dict[str, str], supported: bool, warnings: List[str]) -> Dict[str, Any]:
    sid = str(row.get("id") or "")
    metadata_warnings: List[str] = []
    metadata = _object(row.get("metadata"), metadata_warnings, f"session {sid} metadata")
    for warning in metadata_warnings:
        _warn(warnings, warning)
    place = metadata.get("$opencode_experimental_cwd")
    directory = row.get("directory") or ""
    cwd = directory
    environment = "local" if not row.get("workspace_id") else "workspace"
    valid_place = not metadata_warnings
    if place is not None:
        valid_place = (isinstance(place, dict) and isinstance(place.get("environment"), dict)
                       and isinstance(place.get("absolute"), str) and bool(_path(place.get("absolute")))
                       and isinstance(place["environment"].get("id"), str))
        if valid_place:
            cwd = place["absolute"]
            environment = place["environment"]["id"]
        else:
            _warn(warnings, f"Session {sid} has an invalid stored working directory.")
    model = _object(row.get("model"), warnings, f"session {sid} model")
    archived = row.get("time_archived") is not None
    origin = {"v2": "shared-store/unknown-client", "next": "early-v2-read-only",
              "legacy": "legacy-read-only"}[kind]
    return {
        "session_id": sid, "cwd": str(cwd), "directory": str(directory),
        "worktree": worktrees.get(str(row.get("project_id") or ""), ""),
        "subpath": row.get("path") or "", "project_id": row.get("project_id") or "",
        "workspace_id": row.get("workspace_id"), "environment": environment,
        "parent_id": row.get("parent_id"), "slug": row.get("slug") or "",
        "title": row.get("title") or "", "session_name": row.get("title") or "",
        "agent": row.get("agent") or "", "model": model.get("id") or model.get("modelID") or "",
        "provider": model.get("providerID") or "", "variant": model.get("variant") or "",
        "created_at": row.get("time_created"), "updated_at": row.get("time_updated"),
        "archived": archived, "db": str(config.scope), "origin_kind": origin,
        "storage_kind": kind, "snapshot_consistent": reliable,
        "resume_eligible": bool(kind == "v2" and supported and reliable and not archived
                                and valid_place and _path(cwd) and environment == "local"
                                and not row.get("workspace_id")),
    }


def _db_sessions(conn: sqlite3.Connection, config: Config, reliable: bool,
                 warnings: List[str]) -> List[Dict[str, Any]]:
    tables = _tables(conn)
    worktrees: Dict[str, str] = {}
    if "project" in tables and {"id", "worktree"} <= _columns(conn, "project"):
        worktrees = {str(row["id"]): str(row["worktree"] or "")
                     for row in conn.execute("SELECT id, worktree FROM project")}
    shapes = []
    if {"session_v2", "session_message"} <= tables:
        shapes.append(("session_v2", "v2"))
    if "session" in tables and {"message", "part"} <= tables:
        shapes.append(("session", "legacy"))
    elif "session" in tables and {"project", "session_message"} <= tables and "session_v2" not in tables:
        shapes.append(("session", "next"))
    if not shapes:
        _warn(warnings, f"{config.scope}: unsupported OpenCode database schema.")
        return []
    result: List[Dict[str, Any]] = []
    seen = set()
    for table, kind in shapes:
        cols = _columns(conn, table)
        required = {"id", "project_id", "directory", "time_created", "time_updated"}
        if not required <= cols:
            _warn(warnings, f"{config.scope}: {table} is missing required session columns.")
            continue
        msgcols = _columns(conn, "session_message") if kind == "v2" else set()
        # These fields are needed to prove local identity and restart safety, not just readability.
        safety = {"workspace_id", "parent_id", "slug", "title", "metadata", "time_archived",
                  "time_busy", "time_idle", "time_suspended"}
        inbox = (_columns(conn, "session_inbox") if "session_inbox" in tables else set())
        supported = (safety <= cols and {"id", "session_id", "type", "seq", "data"} <= msgcols
                     and {"session_id", "wake_on_restart"} <= inbox)
        for item in conn.execute('SELECT * FROM "' + table + '"'):
            row = dict(item)
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            result.append(_row_meta(row, kind, config, reliable, worktrees, supported, warnings))
    return result


def _read_sessions(config: Config, warnings: List[str]) -> List[Dict[str, Any]]:
    conn, reliable = _open(config, warnings)
    if conn is None:
        return []
    try:
        conn.execute("BEGIN")
        return _db_sessions(conn, config, reliable, warnings)
    except sqlite3.Error as exc:
        _warn(warnings, f"{config.scope}: cannot read session store: {exc}")
        return []
    finally:
        conn.close()


def _score(meta: Dict[str, Any], cwd: Optional[str], roots: Dict[str, Optional[str]]) -> Optional[int]:
    if not cwd:
        return 0
    wanted, actual = os.path.realpath(os.path.expanduser(cwd)), _path(meta.get("cwd"))
    if not wanted or not actual:
        return None
    if wanted == actual:
        return 0
    for value in (wanted, actual):
        if value not in roots:
            roots[value] = omp_hydrate.git_root_for(value)
    left, right = _path(roots[wanted]), _path(roots[actual])
    if left and right:
        return 1 if left == right else None
    if left or right:
        return None
    # Without git evidence only an ancestor relationship is safe; siblings are not a match.
    try:
        common = os.path.commonpath([wanted, actual])
    except ValueError:
        return None
    return 1 if common in (wanted, actual) else None


def _scoped(metas: List[Dict[str, Any]], cwd: Optional[str]) -> List[Dict[str, Any]]:
    roots: Dict[str, Optional[str]] = {}
    ranked = []
    for meta in metas:
        score = _score(meta, cwd, roots)
        if score is not None:
            ranked.append((score, meta))
    ranked.sort(key=lambda item: (item[0], -(item[1].get("updated_at") or 0), item[1]["session_id"]))
    return [item[1] for item in ranked]


def list_sessions(config: Config, cwd: Optional[str] = None, limit: int = 20,
                  warnings: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    warnings = warnings if warnings is not None else []
    return _scoped(_read_sessions(config, warnings), cwd)[:max(0, limit)]


def _export(path: Path, warnings: List[str]) -> Optional[Dict[str, Any]]:
    try:
        with path.open(encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError) as exc:
        _warn(warnings, f"Cannot read export {path}: {exc}")
        return None
    if not isinstance(value, dict) or not isinstance(value.get("info"), dict) or not isinstance(value.get("messages"), list):
        _warn(warnings, f"{path}: expected an OpenCode info/messages export.")
        return None
    if not isinstance(value["info"].get("id"), str):
        _warn(warnings, f"{path}: export has no session ID.")
        return None
    return value


def _export_meta(path: Path, data: Dict[str, Any]) -> Dict[str, Any]:
    info = data["info"]
    location = info.get("location") if isinstance(info.get("location"), dict) else {}
    model = info.get("model") if isinstance(info.get("model"), dict) else {}
    time = info.get("time") if isinstance(info.get("time"), dict) else {}
    return {
        "session_id": info["id"], "cwd": location.get("directory") or info.get("directory") or "",
        "directory": location.get("directory") or info.get("directory") or "", "worktree": "",
        "subpath": info.get("subpath") or "", "project_id": info.get("projectID") or "",
        "workspace_id": location.get("workspaceID") or info.get("workspaceID"),
        "parent_id": info.get("parentID"), "slug": info.get("slug") or "",
        "title": info.get("title") or "", "session_name": info.get("title") or "",
        "agent": info.get("agent") or "", "model": model.get("id") or model.get("modelID") or "",
        "provider": model.get("providerID") or "", "variant": model.get("variant") or "",
        "created_at": time.get("created"), "updated_at": time.get("updated"),
        "archived": time.get("archived") is not None, "db": "", "export_path": str(path),
        "origin_kind": "export-read-only", "storage_kind": "export", "snapshot_consistent": False,
        "resume_eligible": False,
    }


def resolve_session(target: Optional[str], config: Config, cwd: Optional[str] = None,
                    warnings: Optional[List[str]] = None) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str]:
    warnings = warnings if warnings is not None else []
    query = (target or "latest").strip() or "latest"
    latest = query.casefold() == "latest"
    if not latest:
        direct = Path(query).expanduser()
        if direct.is_file():
            direct = direct.resolve()
            if direct.suffix.lower() == ".json":
                data = _export(direct, warnings)
                if data is None:
                    return None, [], f"Invalid OpenCode export: {direct}"
                meta = _export_meta(direct, data)
                return meta, [meta], ""
            selected = replace(config, scope=direct, memory_db=False)
            return resolve_session("latest", selected, cwd=cwd, warnings=warnings)
        if direct.is_absolute() or direct.suffix.lower() in {".json", ".db", ".sqlite", ".sqlite3"}:
            return None, [], f"OpenCode input file not found: {direct}"
    metas = _read_sessions(config, warnings)
    if latest:
        candidates = _scoped([m for m in metas if not m["archived"] and not m["parent_id"]], cwd)
        if not candidates:
            return None, [], f"No unarchived top-level OpenCode sessions found in scope {config.scope}."
        return candidates[0], candidates[:10], ""
    lower = query.casefold()
    # Exact identifiers name a session explicitly, including one outside a cwd hint.
    candidates = [m for m in metas if m["session_id"].casefold() == lower]
    if not candidates:
        scoped = _scoped(metas, cwd)
        candidates = [m for m in scoped if m["session_id"].casefold().startswith(lower)
                      or lower in (m["title"].casefold(), m["slug"].casefold())]
        if not candidates:
            candidates = [m for m in scoped if lower in m["title"].casefold() or lower in m["slug"].casefold()]
    if len(candidates) > 1:
        return None, candidates, f"Ambiguous session selector '{query}' matched {len(candidates)} sessions."
    if not candidates:
        return None, [], f"OpenCode session '{query}' not found in scope {config.scope}."
    return candidates[0], candidates, ""


def _registrations() -> Tuple[List[Dict[str, Any]], List[str]]:
    directory = omp_hydrate.get_xdg_state_home() / "opencode"
    rows: List[Dict[str, Any]] = []
    warnings: List[str] = []
    try:
        with os.scandir(directory) as entries:
            paths = sorted(Path(entry.path) for entry in entries
                           if entry.name.startswith("service") and entry.name.endswith(".json"))
    except FileNotFoundError:
        return rows, warnings
    except OSError:
        return rows, [f"Cannot read OpenCode service registrations in {directory}."]
    for path in paths:
        try:
            with path.open(encoding="utf-8") as handle:
                data = json.load(handle)
            pid = data.get("pid") if isinstance(data, dict) else None
            if (isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0
                    or not isinstance(data.get("url"), str)
                    or any(key in data and not isinstance(data[key], str) for key in ("id", "version", "password"))):
                raise ValueError("invalid registration")
        except (OSError, ValueError):
            rows.append({"file": str(path), "status": "unknown"})
            _warn(warnings, f"Cannot read or interpret service registration {path}.")
            continue
        try:
            os.kill(pid, 0)
            status = "live"
        except ProcessLookupError:
            status = "stale"
        except OSError as exc:
            status = "stale" if exc.errno == errno.ESRCH else "unknown"
            if status == "unknown":
                _warn(warnings, f"Cannot determine whether registered service PID {pid} is live.")
        rows.append({"file": str(path), "pid": pid, "status": status})
    return rows, warnings


def _db_ownership(session: Dict[str, Any], config: Config, warnings: List[str]) -> Tuple[str, str, Dict[str, Any]]:
    if (session.get("storage_kind") != "v2"
            or _path(session.get("db")) != _path(str(config.scope))):
        return "unknown", "The selected record is not a supported local v2 resume target in this database.", {}
    conn, reliable = _open(config, warnings)
    if conn is None or not reliable:
        if conn is not None:
            conn.close()
        return "unknown", "A current DB/WAL snapshot is unavailable; immutable reads cannot establish ownership.", {}
    try:
        conn.execute("BEGIN")
        tables = _tables(conn)
        required = {"id", "directory", "metadata", "workspace_id", "time_archived", "time_busy", "time_idle", "time_suspended"}
        if ("session_v2" not in tables or not required <= _columns(conn, "session_v2")
                or "session_inbox" not in tables
                or not {"session_id", "wake_on_restart"} <= _columns(conn, "session_inbox")):
            return "unknown", "Database lacks the v2 execution and inbox fields required for an ownership decision.", {}
        row = conn.execute("SELECT * FROM session_v2 WHERE id = ?", (session["session_id"],)).fetchone()
        if row is None:
            return "unknown", "The exact session no longer exists; a run could create a different session.", {}
        fresh = _row_meta(dict(row), "v2", config, True, {}, True, warnings)
        if (not session.get("resume_eligible") or not fresh["resume_eligible"]
                or _path(fresh["cwd"]) != _path(session.get("cwd"))):
            return "unknown", "The session is archived, nonlocal, or its working directory changed.", {}
        busy_sessions = [r[0] for r in conn.execute(
            "SELECT id FROM session_v2 WHERE time_busy IS NOT NULL AND time_busy > coalesce(time_idle, -1)")]
        claims = [r[0] for r in conn.execute("SELECT id FROM session_v2 WHERE time_suspended IS NOT NULL")]
        wakes = [r[0] for r in conn.execute("SELECT DISTINCT session_id FROM session_inbox WHERE wake_on_restart != 0")]
        pending = conn.execute("SELECT COUNT(*) FROM session_inbox WHERE session_id = ?", (session["session_id"],)).fetchone()[0]
        evidence = {"session_busy": session["session_id"] in busy_sessions, "busy_sessions": busy_sessions,
                    "execution_claims": claims, "restart_wakes": wakes, "pending_inbox": pending}
        if busy_sessions or claims or wakes or pending:
            return "held", "The database contains busy, pending, or restartable execution.", evidence
        return "free", "No activity, execution claim, or restart wake was observed in the snapshot.", evidence
    except (sqlite3.Error, OSError, TypeError, ValueError) as exc:
        _warn(warnings, f"Cannot check the OpenCode execution state: {exc}")
        return "unknown", "OpenCode execution state could not be read.", {}
    finally:
        conn.close()


def probe_ownership(session: Dict[str, Any], config: Config, *, snapshot: Any = None) -> Dict[str, Any]:
    warnings: List[str] = []
    try:
        processes, scan_warnings = executor_runtime.scan_processes("opencode") if snapshot is None else snapshot
        processes = list(processes)
        warnings.extend(str(warning) for warning in scan_warnings)
    except (OSError, ValueError, TypeError) as exc:
        processes = []
        warnings.append(f"OpenCode process inventory unavailable: {exc}")
    registrations, registration_warnings = _registrations()
    warnings.extend(registration_warnings)
    db_status, db_reason, evidence = _db_ownership(session, config, warnings)
    live = [p for p in processes if p.get("kind") in {"tui", "cli", "desktop", "server"}]
    service_live = any(r["status"] == "live" for r in registrations)
    unknown = bool(warnings or any(r["status"] == "unknown" for r in registrations) or db_status == "unknown")
    if live or service_live or db_status == "held":
        status, reason = "held", "A local OpenCode process, registered service, or restartable execution may own the store."
    elif unknown:
        status, reason = "unknown", db_reason if db_status == "unknown" else "Process or service ownership could not be determined."
    else:
        status, reason = "free", db_reason
    return {"status": status, "reason": reason, "live_cli": live, "registrations": registrations,
            "database": evidence, "warnings": warnings,
            "caveat": "Point-in-time observation only; another client can start after this probe."}


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (_text(item) for item in value)))
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        if "content" in value:
            return _text(value["content"])
        return json.dumps(value, ensure_ascii=False, default=str)
    return "" if value is None else str(value)


def _db_messages(meta: Dict[str, Any], warnings: List[str]) -> List[Dict[str, Any]]:
    config = Config(Path(meta["db"]).parent, Path(meta["db"]))
    conn, _ = _open(config, warnings)
    if conn is None:
        return []
    sid, kind = meta["session_id"], meta["storage_kind"]
    try:
        conn.execute("BEGIN")
        tables = _tables(conn)
        if kind in ("v2", "next"):
            rows = conn.execute("SELECT id, type, seq, data FROM session_message WHERE session_id = ? ORDER BY seq", (sid,)).fetchall()
            parts: Dict[str, List[Dict[str, Any]]] = {}
            if kind == "v2" and "session_part" in tables:
                for row in conn.execute("SELECT message_id, type, data FROM session_part WHERE session_id = ? ORDER BY message_id, ordinal", (sid,)):
                    item = _object(row["data"], warnings, f"part for {row['message_id']}")
                    item["type"] = row["type"]
                    parts.setdefault(row["message_id"], []).append(item)
            messages = []
            for row in rows:
                item = _object(row["data"], warnings, f"message {row['id']}")
                item.update({"id": row["id"], "type": row["type"], "seq": row["seq"]})
                if row["type"] == "assistant" and row["id"] in parts:
                    inline = item.get("content") if isinstance(item.get("content"), list) else []
                    item["content"] = parts[row["id"]] + inline
                messages.append(item)
            return messages
        rows = conn.execute("SELECT id, data FROM message WHERE session_id = ? ORDER BY time_created, id", (sid,)).fetchall()
        parts = {}
        for row in conn.execute("SELECT message_id, data FROM part WHERE session_id = ? ORDER BY id", (sid,)):
            parts.setdefault(row["message_id"], []).append(_object(row["data"], warnings, f"part for {row['message_id']}"))
        messages = []
        for row in rows:
            item = _object(row["data"], warnings, f"message {row['id']}")
            item.update({"id": row["id"], "type": item.get("role", "unknown"), "content": parts.get(row["id"], [])})
            messages.append(item)
        return messages
    except sqlite3.Error as exc:
        _warn(warnings, f"Cannot read session transcript from {meta['db']}: {exc}")
        return []
    finally:
        conn.close()


def _messages(meta: Dict[str, Any], warnings: List[str]) -> List[Dict[str, Any]]:
    if meta["storage_kind"] != "export":
        return _db_messages(meta, warnings)
    data = _export(Path(meta["export_path"]), warnings)
    if data is None:
        return []
    messages = []
    for message in data["messages"]:
        if not isinstance(message, dict):
            _warn(warnings, "Skipped an invalid export message.")
            continue
        if isinstance(message.get("info"), dict):
            # V1 exports wrap message info and its separate parts.
            item = dict(message["info"])
            item["type"] = item.get("role", "unknown")
            item["content"] = message.get("parts") if isinstance(message.get("parts"), list) else []
            messages.append(item)
        else:
            messages.append(message)
    return messages


def reconstruct_transcript(meta: Dict[str, Any], warnings: Optional[List[str]] = None) -> Dict[str, Any]:
    warnings = warnings if warnings is not None else []
    details = dict(meta)
    turns: List[Dict[str, Any]] = []
    compactions: List[Dict[str, Any]] = []
    changes: List[Dict[str, Any]] = []

    def turn(new: bool = False) -> Dict[str, Any]:
        if not turns or new:
            turns.append({"turn_index": len(turns) + 1, "timestamp": "", "user_messages": [],
                          "assistant_texts": [], "thinking": [], "tool_events": [], "events": []})
        return turns[-1]

    def event(current: Dict[str, Any], typ: str, field: str, value: Any) -> None:
        current["events"].append({"type": typ, "index": len(current[field])})
        current[field].append(value)

    for message in _messages(meta, warnings):
        typ = message.get("type") or message.get("role")
        current = turn(typ == "user" and bool(turns))
        if typ in ("model-switched", "agent-switched", "location-switched"):
            changes.append(message)
            continue
        model = message.get("model") if isinstance(message.get("model"), dict) else {}
        if model:
            details["model"] = model.get("id") or model.get("modelID") or details.get("model", "")
            details["provider"] = model.get("providerID") or details.get("provider", "")
        elif message.get("modelID"):
            details["model"], details["provider"] = message.get("modelID"), message.get("providerID", "")
        if message.get("agent"):
            details["agent"] = message["agent"]
        if typ in ("user", "synthetic", "system"):
            content = message.get("text")
            if content is None:
                content = [p.get("text", "") for p in message.get("content", [])
                           if isinstance(p, dict) and p.get("type") == "text" and not p.get("ignored")]
            text = _text(content)
            if text:
                event(current, "user" if typ == "user" else typ, "user_messages", text)
            for part in message.get("content", []) if isinstance(message.get("content"), list) else []:
                if isinstance(part, dict) and part.get("type") == "compaction":
                    compactions.append({"summary": "", "status": "requested", "auto": part.get("auto")})
                    current["events"].append({"type": "compaction", "index": len(compactions) - 1})
        elif typ == "compaction":
            compactions.append({"summary": _text(message.get("summary")), "status": message.get("status"),
                                "reason": message.get("reason"), "metadata": message.get("metadata", {})})
            current["events"].append({"type": "compaction", "index": len(compactions) - 1})
        elif typ == "assistant":
            for part in message.get("content", []) if isinstance(message.get("content"), list) else []:
                if not isinstance(part, dict):
                    continue
                ptype = part.get("type")
                if ptype == "text":
                    event(current, "assistant", "assistant_texts", _text(part.get("text")))
                elif ptype == "reasoning":
                    event(current, "reasoning", "thinking", _text(part.get("text")))
                elif ptype == "tool":
                    state = part.get("state") if isinstance(part.get("state"), dict) else {}
                    name = part.get("name") or part.get("tool") or "tool"
                    args = state.get("input") or {}
                    output = state.get("content") if "content" in state else state.get("output", state.get("error", ""))
                    tool = {"name": name, "call_id": part.get("id") or part.get("callID") or "",
                            "status": state.get("status") or "", "args_summary": omp_hydrate.format_tool_args(name, args),
                            "output": _text(output)}
                    event(current, "tool_call", "tool_events", tool)
                    current["events"].append({"type": "tool_output", "index": len(current["tool_events"]) - 1})
            if message.get("summary"):
                summary = "\n".join(current["assistant_texts"])
                compactions.append({"summary": summary, "status": "legacy-summary"})
                current["events"].append({"type": "compaction", "index": len(compactions) - 1})
        elif typ == "shell":
            tool = {"name": "shell", "call_id": message.get("shellID") or "", "status": message.get("status") or "",
                    "args_summary": str(message.get("command") or ""), "output": _text(message.get("output"))}
            event(current, "tool_call", "tool_events", tool)
            current["events"].append({"type": "tool_output", "index": len(current["tool_events"]) - 1})
    details.update({"turns": turns, "turn_count": len(turns), "compactions": compactions,
                    "configuration_updates": changes})
    return details


def _children(meta: Dict[str, Any], config: Config, warnings: List[str]) -> List[Dict[str, Any]]:
    if meta["storage_kind"] == "export":
        return []
    selected = replace(config, scope=Path(meta["db"]), memory_db=False)
    return [row for row in _read_sessions(selected, warnings) if row.get("parent_id") == meta["session_id"]]


def _render(payload: Dict[str, Any]) -> str:
    details = payload["details"]
    lines = [f"# OpenCode Session Deep Hydration: `{details['session_id']}`", "",
             "## Session & Runtime Metadata",
             f"- **Working directory**: `{details.get('cwd') or '(unknown)'}`",
             f"- **Location directory / project subpath**: `{details.get('directory') or '(unknown)'}` / `{details.get('subpath') or '.'}`",
             f"- **Project / worktree / workspace**: `{details.get('project_id') or '(unknown)'}` / `{details.get('worktree') or '(unknown)'}` / `{details.get('workspace_id') or '(local)'}`",
             f"- **Parent**: `{details.get('parent_id') or '(none)'}`; **archived**: {details.get('archived', False)}",
             f"- **Store**: `{details.get('db') or details.get('export_path') or '(unknown)'}`",
             f"- **Title**: {details.get('title') or '(untitled)'}",
             f"- **Provider / model**: `{details.get('provider') or '(unknown)'}` / `{details.get('model') or '(unknown)'}`",
             f"- **Origin**: `{details['origin_kind']}`",
             f"- **Ownership**: `{payload['ownership']['status']}` — {payload['ownership']['reason']}",
             f"- **Resume eligible**: {details['resume_eligible']}; **turns**: {details['turn_count']}", ""]
    for heading, value in (("Child sessions", details.get("subagents", [])),
                           ("Configuration changes", details.get("configuration_updates", [])),
                           ("Project rules", payload["project_docs"]), ("Magic Context", payload["magic_context"]),
                           ("Claude Mem", payload["claude_mem"])):
        lines.extend([f"## {heading}", "```json", json.dumps(value, ensure_ascii=False, indent=2, default=str), "```", ""])
    lines.append(f"## Transcript ({len(details['turns'])}/{details['turn_count']} turns)")
    fields = {"user": ("User", "user_messages"), "synthetic": ("Synthetic", "user_messages"),
              "system": ("System", "user_messages"), "assistant": ("Assistant", "assistant_texts"),
              "reasoning": ("Reasoning", "thinking")}
    for turn in details["turns"]:
        lines.extend([f"### Turn {turn['turn_index']}", ""])
        for ev in turn["events"]:
            typ, idx = ev["type"], ev["index"]
            if typ in fields:
                label, field = fields[typ]
                lines.extend([f"**{label}:**", turn[field][idx], ""])
            elif typ == "compaction":
                lines.extend(["**Compaction:**", details["compactions"][idx].get("summary") or "(no summary)", ""])
            elif typ == "tool_call":
                tool = turn["tool_events"][idx]
                lines.extend([f"**Tool call:** `{tool['name']}` ({tool['args_summary']})", ""])
            elif typ == "tool_output":
                tool = turn["tool_events"][idx]
                if tool["output"]:
                    lines.extend([f"**Tool output ({tool['call_id']}):**", tool["output"], ""])
    if payload["warnings"]:
        lines.extend(["## Warnings", *("- " + warning for warning in payload["warnings"]), ""])
    return "\n".join(lines)


def _print_payload(payload: Dict[str, Any], as_json: bool, max_chars: int) -> None:
    def render() -> str:
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str) if as_json else _render(payload)
    result = render()
    if max_chars and len(result) > max_chars:
        excess = len(result) - max_chars
        for turn in payload["details"]["turns"]:
            for tool in turn["tool_events"]:
                output = tool["output"]
                if len(output) < 256:
                    continue
                hint = f"rerun with --turn-range {turn['turn_index']}:{turn['turn_index']} --full-tools --max-chars 0"
                compacted = omp_hydrate.compact_text(output, max(120, len(output) - excess - 100), suffix_hint=hint)
                excess -= max(0, len(output) - len(compacted))
                tool["output"] = compacted
                if excess <= 0:
                    break
            if excess <= 0:
                break
        result = render()
        if len(result) > max_chars:
            _warn(payload["warnings"], f"--max-chars={max_chars} exceeded to preserve messages and memories; inspect a turn range.")
            result = render()
    print(result)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only OpenCode session and memory hydration")
    commands = parser.add_subparsers(dest="cmd", required=True)
    listing = commands.add_parser("list", help="List OpenCode sessions")
    add_location_options(listing)
    listing.add_argument("--limit", type=int, default=20)
    listing.add_argument("--json", action="store_true")
    inspect = commands.add_parser("inspect", help="Inspect an OpenCode session or JSON export")
    inspect.add_argument("target", nargs="?", default="latest")
    add_location_options(inspect)
    inspect.add_argument("--turn-range", default="")
    inspect.add_argument("--full-tools", action="store_true")
    inspect.add_argument("--max-chars", type=int, default=omp_hydrate.DEFAULT_MAX_CHARS)
    inspect.add_argument("--no-http", action="store_true", help="Keep memory hydration offline (the default)")
    inspect.add_argument("--resolve-only", action="store_true", help="Resolve metadata without transcripts, memory, or ownership")
    inspect.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    config = config_from_args(args)
    warnings: List[str] = []
    if args.cmd == "list":
        if args.limit < 0:
            parser.error("--limit must be nonnegative")
        sessions = list_sessions(config, args.cwd or None, args.limit, warnings)
        if args.json:
            print(json.dumps({"db": str(config.scope), "data_dir": str(config.data_dir), "sessions": sessions, "warnings": warnings}, ensure_ascii=False, indent=2))
        else:
            for meta in sessions:
                print(f"{meta['session_id']}  cwd={meta['cwd'] or '?'}  {meta['title'] or '(untitled)'}  origin={meta['origin_kind']}")
            if not sessions:
                print(f"No sessions found in {config.scope}")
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
    if meta is None:
        if args.json or args.resolve_only:
            print(json.dumps({"error": error, "candidates": candidates, "warnings": warnings}, ensure_ascii=False, indent=2))
        else:
            print(f"ERROR: {error}", file=sys.stderr)
            for candidate in candidates:
                print(f"  - {candidate['session_id']}  cwd={candidate['cwd'] or '?'}  {candidate['title']}", file=sys.stderr)
            for warning in warnings:
                print(f"Warning: {warning}", file=sys.stderr)
        return 2
    if args.resolve_only:
        print(json.dumps({"session": meta, "candidates": candidates, "warnings": warnings}, ensure_ascii=False, indent=2))
        return 0
    selected = replace(config, scope=Path(meta["db"]), memory_db=False) if meta.get("db") else config
    details = reconstruct_transcript(meta, warnings)
    details["subagents"] = _children(meta, selected, warnings)
    effective_cwd = str(details.get("cwd") or args.cwd or os.getcwd())
    ownership = probe_ownership(meta, selected)
    magic = omp_hydrate.hydrate_magic_context(meta["session_id"], effective_cwd, open_db=codex_hydrate.open_sqlite_ro)
    # Hydration never connects to a service. The flag remains accepted for adapter compatibility.
    claude = omp_hydrate.hydrate_claude_mem(meta["session_id"], effective_cwd, allow_http=False, open_db=codex_hydrate.open_sqlite_ro)
    for layer in (ownership, magic, claude):
        for warning in layer.get("warnings", []):
            _warn(warnings, str(warning))
    codex_hydrate._prepare_turns(details, turn_range, args.full_tools)
    payload = {"details": details, "ownership": ownership, "magic_context": magic, "claude_mem": claude,
               "project_docs": omp_hydrate.detect_project_instructions(effective_cwd), "warnings": warnings}
    _print_payload(payload, args.json, args.max_chars)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

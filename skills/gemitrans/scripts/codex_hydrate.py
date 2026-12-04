#!/usr/bin/env python3
"""Read-only Codex CLI session, transcript, and memory hydration."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import codex_runtime
import omp_hydrate


DEFAULT_MAX_CHARS = omp_hydrate.DEFAULT_MAX_CHARS
RECENT_FULL_TURNS = omp_hydrate.RECENT_FULL_TURNS
OLD_TOOL_PREVIEW_CHARS = omp_hydrate.OLD_TOOL_PREVIEW_CHARS
RECENT_TOOL_PREVIEW_CHARS = omp_hydrate.RECENT_TOOL_PREVIEW_CHARS
_UUID_IN_NAME = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_ID_PREFIX = re.compile(r"[0-9a-fA-F-]{1,36}\Z")
_THREAD_COLUMNS = (
    "id", "thread_id", "rollout_path", "cwd", "model", "reasoning_effort",
    "title", "name", "first_user_message", "git_branch", "sandbox_policy",
    "approval_mode", "originator", "source", "archived", "updated_at",
    "updated_at_ms", "created_at", "attached_thread_parent_id",
)
_CONFIG_KEYS = {
    "model", "model_provider", "model_reasoning_effort", "approval_policy",
    "sandbox_mode", "web_search", "personality", "service_tier", "profile",
}


def _warn(warnings: List[str], text: str) -> None:
    if text not in warnings:
        warnings.append(text)


class _SnapshotConnection(sqlite3.Connection):
    """Own a private DB/WAL snapshot until the read-only connection closes."""

    snapshot_dir: Any = None

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self.snapshot_dir is not None:
                self.snapshot_dir.cleanup()
                self.snapshot_dir = None


def _file_stamp(path: Path) -> Optional[Tuple[int, int, int, int, int]]:
    try:
        st = path.stat()
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    except FileNotFoundError:
        return None


def open_sqlite_ro(path: Path, warnings: Optional[List[str]] = None) -> Optional[sqlite3.Connection]:
    """Read a stable DB/WAL copy without creating sidecars beside the source."""
    try:
        if _file_stamp(path) is None:
            return None
    except OSError as exc:
        if warnings is not None:
            _warn(warnings, f"{path}: {exc}")
        return None
    wal = Path(str(path) + "-wal")
    try:
        for _ in range(3):
            snapshot = tempfile.TemporaryDirectory(prefix="gemitrans-sqlite-")
            try:
                before = (_file_stamp(path), _file_stamp(wal))
                if before[0] is None:
                    raise FileNotFoundError(str(path))
                copy = Path(snapshot.name) / "snapshot.sqlite"
                shutil.copyfile(path, copy)
                if before[1] is not None:
                    shutil.copyfile(wal, Path(str(copy) + "-wal"))
                if before != (_file_stamp(path), _file_stamp(wal)):
                    snapshot.cleanup()
                    continue
                uri = f"file:{urllib.parse.quote(str(copy))}?mode=ro"
                conn = sqlite3.connect(uri, uri=True, timeout=2.0, factory=_SnapshotConnection)
                conn.snapshot_dir = snapshot
                conn.row_factory = sqlite3.Row
                try:
                    conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
                except sqlite3.Error:
                    conn.close()
                    raise
                return conn
            except (OSError, sqlite3.Error):
                snapshot.cleanup()
                raise
        reason = "database or WAL changed during snapshot"
    except (OSError, sqlite3.Error) as exc:
        reason = str(exc)

    if warnings is not None:
        _warn(warnings, f"{path}: {reason}; using immutable read (recent WAL changes may be missing)")
    conn = None
    try:
        uri = f"file:{urllib.parse.quote(str(path.resolve()))}?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        return conn
    except (OSError, sqlite3.Error) as exc:
        if conn is not None:
            conn.close()
        if warnings is not None:
            _warn(warnings, f"{path}: immutable read failed: {exc}")
        return None


def _inside(path: Path, home: Path) -> bool:
    try:
        path.resolve().relative_to(home.resolve())
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _timestamp(value: Any) -> float:
    if isinstance(value, (int, float)):
        return value / 1000 if value > 100000000000 else float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def _path_id(path: Path) -> str:
    matches = _UUID_IN_NAME.findall(path.name)
    return matches[-1].lower() if matches else ""


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info("' + table + '")')}


def _state_rows(home: Path, warnings: List[str], prefix: str = "") -> List[Dict[str, Any]]:
    db = home / "state_5.sqlite"
    if not omp_hydrate.safe_is_file(db):
        _warn(warnings, f"Codex state database missing or inaccessible: {db}")
        return []
    conn = open_sqlite_ro(db, warnings)
    if conn is None:
        return []
    try:
        cols = _columns(conn, "threads")
        id_col = "id" if "id" in cols else "thread_id" if "thread_id" in cols else ""
        if not id_col:
            _warn(warnings, f"{db}: threads table or thread ID column missing")
            return []
        chosen = [col for col in _THREAD_COLUMNS if col in cols]
        sql = "SELECT " + ", ".join('"' + col + '"' for col in chosen) + ' FROM "threads"'
        params: Tuple[Any, ...] = ()
        if prefix:
            sql += ' WHERE "' + id_col + '" >= ? AND "' + id_col + '" < ?'
            params = (prefix, prefix + "\uffff")
        return [dict(row) for row in conn.execute(sql, params)]
    except sqlite3.Error as exc:
        _warn(warnings, f"{db}: cannot read thread metadata: {exc}")
        return []
    finally:
        conn.close()


def _index(home: Path, warnings: List[str]) -> Dict[str, Dict[str, Any]]:
    path = home / "session_index.jsonl"
    index: Dict[str, Dict[str, Any]] = {}
    if not omp_hydrate.safe_is_file(path):
        _warn(warnings, f"Codex session index missing or inaccessible: {path}")
        return index
    try:
        with path.open(encoding="utf-8") as fh:
            for number, line in enumerate(fh, 1):
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("expected object")
                    sid = str(row.get("id") or row.get("thread_id") or "").lower()
                    if sid:
                        index[sid] = row
                except (ValueError, TypeError):
                    _warn(warnings, f"{path}: invalid index record at line {number}")
    except (OSError, UnicodeError) as exc:
        _warn(warnings, f"{path}: {exc}")
    return index


def _rollout_files(home: Path, warnings: List[str]) -> Iterable[Path]:
    for base in (home / "sessions", home / "archived_sessions"):
        if not omp_hydrate.safe_is_dir(base):
            continue
        try:
            for path in base.rglob("rollout-*.jsonl"):
                if omp_hydrate.safe_is_file(path) and _inside(path, home):
                    yield path
        except OSError as exc:
            _warn(warnings, f"{base}: {exc}")


def _policy(value: Any) -> Any:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    if not isinstance(value, dict):
        return value
    allowed = ("type", "mode", "network_access", "writable_roots", "exclude_tmpdir_env_var", "exclude_slash_tmp")
    return {key: value[key] for key in allowed if key in value}


def _empty_meta(session_id: str, path: str = "") -> Dict[str, Any]:
    return {
        "session_id": session_id, "thread_id": session_id, "rollout_path": path,
        "cwd": "", "model": "", "reasoning_effort": "", "title": "", "name": "",
        "session_name": "", "index_name": "", "first_user_message": "", "git_branch": "",
        "sandbox_policy": None, "approval_mode": "", "originator": "", "source": "",
        "origin_kind": "unknown", "archived": False, "updated_at": None,
        "external_file": False, "resume_eligible": False, "identity_verified": False,
        "identity_conflict": False, "identity_warnings": [], "header_session_id": "",
    }


def _merge_meta(meta: Dict[str, Any], row: Dict[str, Any], home: Path) -> None:
    for key in ("cwd", "model", "reasoning_effort", "title", "name", "first_user_message",
                "git_branch", "approval_mode", "originator", "source", "updated_at", "updated_at_ms",
                "attached_thread_parent_id"):
        value = row.get(key)
        if value not in (None, ""):
            meta[key] = value
    if row.get("sandbox_policy") not in (None, ""):
        meta["sandbox_policy"] = _policy(row["sandbox_policy"])
    if row.get("archived") is not None:
        meta["archived"] = bool(row["archived"])
    meta["session_name"] = meta.get("name") or meta.get("title") or ""
    meta["origin_kind"] = codex_runtime.origin_kind(meta.get("originator", ""), meta.get("source", ""))
    # Shared-daemon CLI and desktop can both say vscode; an absent
    # originator cannot distinguish them without the rollout header.
    if not meta.get("originator") and str(meta.get("source") or "").lower() == "vscode":
        meta["origin_kind"] = "unknown"
    path = meta.get("rollout_path") or ""
    meta["external_file"] = bool(path and not _inside(Path(path), home))
    meta["resume_eligible"] = (bool(path) and _inside(Path(path), home / "sessions")
                               and not meta["external_file"] and not meta["archived"]
                               and meta["origin_kind"] == "cli" and meta["identity_verified"]
                               and not meta["identity_conflict"])


def _header(path: Path, warnings: List[str]) -> Dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as fh:
            for number, line in enumerate(fh, 1):
                if number > 200:
                    break
                try:
                    entry = json.loads(line)
                except ValueError:
                    _warn(warnings, f"{path}: invalid JSON at line {number}")
                    continue
                if isinstance(entry, dict) and entry.get("type") == "session_meta":
                    return entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
    except (OSError, UnicodeError) as exc:
        _warn(warnings, f"{path}: {exc}")
    return {}


def _enrich(meta: Dict[str, Any], home: Path, warnings: List[str],
            header: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    path = Path(meta["rollout_path"]) if meta.get("rollout_path") else None
    if path and path.suffix == ".jsonl" and omp_hydrate.safe_is_file(path):
        if header is None:
            header = _header(path, warnings)
        raw_ids = [str(header[key]).strip() for key in ("id", "session_id") if header.get(key)]
        valid_ids = [sid.lower() for sid in raw_ids if codex_runtime.UUID_RE.fullmatch(sid)]
        header_id = valid_ids[0] if valid_ids else ""
        indexed_id = str(meta.get("session_id") or "").lower()
        filename_id = _path_id(path)
        indexed_origin = str(meta.get("origin_kind") or "unknown")
        if not meta.get("originator") and str(meta.get("source") or "").lower() == "vscode":
            indexed_origin = "unknown"
        header_origin = codex_runtime.origin_kind(header.get("originator"), header.get("source"))
        if not header.get("originator") and str(header.get("source") or "").lower() == "vscode":
            header_origin = "unknown"
        issues = []
        if not header_id:
            issues.append("session_meta has no valid Codex thread UUID")
        if len({sid.lower() for sid in raw_ids}) > 1:
            issues.append("session_meta id and session_id disagree")
        if indexed_id and header_id and indexed_id != header_id:
            issues.append(f"selected thread {indexed_id} differs from session_meta thread {header_id}")
        if filename_id and indexed_id and filename_id != indexed_id:
            issues.append(f"filename thread {filename_id} differs from selected thread {indexed_id}")
        if filename_id and header_id and filename_id != header_id:
            issues.append(f"filename thread {filename_id} differs from session_meta thread {header_id}")
        origin_conflict = indexed_origin != "unknown" and header_origin != "unknown" and indexed_origin != header_origin
        if origin_conflict:
            issues.append(f"indexed origin {indexed_origin} differs from session_meta origin {header_origin}")
        meta["header_session_id"] = header_id
        meta["header_origin_kind"] = header_origin
        meta["identity_verified"] = bool(header_id)
        if not indexed_id and header_id:
            meta["session_id"] = meta["thread_id"] = header_id
        for issue in issues:
            message = f"{path}: {issue}; not eligible for CLI resume"
            _warn(warnings, message)
            if message not in meta["identity_warnings"]:
                meta["identity_warnings"].append(message)
        meta["identity_conflict"] = bool(meta["identity_warnings"])
        # Indexed identity wins; header metadata fills gaps without replacing a conflicting origin.
        missing = {key: value for key, value in header.items() if not meta.get(key)}
        git = header.get("git")
        if not meta.get("git_branch") and isinstance(git, dict):
            missing["git_branch"] = git.get("branch")
        if origin_conflict:
            missing.pop("originator", None)
            missing.pop("source", None)
        _merge_meta(meta, missing, home)
    if path:
        meta["archived"] = meta["archived"] or _inside(path, home / "archived_sessions")
    _merge_meta(meta, {}, home)
    return meta


def _collect(home: Path, warnings: List[str], prefix: str = "") -> List[Dict[str, Any]]:
    index = _index(home, warnings)
    rows = _state_rows(home, warnings, prefix)
    metas: Dict[str, Dict[str, Any]] = {}
    indexed_paths = {}
    for row in rows:
        sid = str(row.get("id") or row.get("thread_id") or "").lower()
        if not codex_runtime.UUID_RE.fullmatch(sid):
            continue
        path = str(row.get("rollout_path") or "")
        if path and not Path(path).is_absolute():
            path = str(home / path)
        # A path outside CODEX_HOME is available only by an explicit file selector.
        if path and not _inside(Path(path), home):
            path = ""
        meta = _empty_meta(sid, path)
        _merge_meta(meta, row, home)
        if path:
            indexed_paths[sid] = path
        metas[sid] = meta
    for sid, record in index.items():
        if prefix and not sid.startswith(prefix):
            continue
        meta = metas.setdefault(sid, _empty_meta(sid))
        title = record.get("thread_name") or record.get("title") or record.get("name")
        if title:
            meta["index_name"] = str(title)
            if not meta.get("name"):
                meta["name"] = str(title)
        if not meta.get("updated_at"):
            meta["updated_at"] = record.get("updated_at")
        _merge_meta(meta, {}, home)
    # The indexed path is already sufficient for an exact UUID. Do not walk
    # unrelated rollout directories unless that path is absent or unavailable.
    if prefix and codex_runtime.UUID_RE.fullmatch(prefix):
        exact = metas.get(prefix.lower())
        if exact and _available(exact):
            return list(metas.values())
    for path in _rollout_files(home, warnings):
        sid = _path_id(path)
        if not sid or (prefix and not sid.startswith(prefix)):
            continue
        meta = metas.setdefault(sid, _empty_meta(sid))
        old = meta.get("rollout_path") or ""
        if not old or not omp_hydrate.safe_is_file(Path(old)):
            meta["rollout_path"] = str(path)
        elif old != str(path) and old != indexed_paths.get(sid) and _mtime(path) > _mtime(Path(old)):
            meta["rollout_path"] = str(path)
        if _inside(path, home / "archived_sessions") and meta["rollout_path"] == str(path):
            meta["archived"] = True
    return list(metas.values())


def _available(meta: Dict[str, Any]) -> bool:
    path = meta.get("rollout_path") or ""
    return bool(path and path.endswith(".jsonl") and omp_hydrate.safe_is_file(Path(path)))


def _sort_key(meta: Dict[str, Any], candidates: set) -> Tuple[int, float]:
    session_cwd = str(meta.get("cwd") or "")
    match = bool(session_cwd and (session_cwd in candidates or os.path.realpath(session_cwd) in candidates))
    path = meta.get("rollout_path") or ""
    when = (_timestamp(meta.get("updated_at_ms")) or _timestamp(meta.get("updated_at"))
            or (_mtime(Path(path)) if path else 0.0))
    return (0 if match else 1, -when)


def list_sessions(home: Path, cwd: Optional[str] = None, limit: int = 20,
                  warnings: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    warnings = warnings if warnings is not None else []
    metas = _collect(home, warnings)
    # Unindexed rollouts need their header to support cwd preference.
    for meta in metas:
        if _available(meta) and not meta.get("cwd"):
            _enrich(meta, home, warnings)
    cwd_candidates = set(omp_hydrate.project_path_candidates(cwd)) if cwd else set()
    metas.sort(key=lambda meta: _sort_key(meta, cwd_candidates))
    return [_enrich(meta, home, warnings) if _available(meta) and not meta["identity_verified"] else meta
            for meta in metas[:max(0, limit)]]


def resolve_session(target: Optional[str], home: Path, cwd: Optional[str] = None,
                    warnings: Optional[List[str]] = None) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str]:
    """Return (resolved metadata, matching candidates, error); never follow implicit external paths."""
    warnings = warnings if warnings is not None else []
    home = Path(home).expanduser()
    query = (target or "latest").strip()
    direct = Path(query).expanduser()
    if omp_hydrate.safe_is_file(direct):
        if direct.suffix != ".jsonl":
            return None, [], f"Direct transcript must be a .jsonl file: {direct}"
        path = direct.resolve()
        header = _header(path, warnings)
        meta = _enrich(_empty_meta(_path_id(path), str(path)), home, warnings, header)
        if not meta.get("header_session_id"):
            return None, [], f"Not a Codex transcript: {path} has no valid session_meta thread UUID."
        if _inside(direct.absolute().parent, home / "archived_sessions"):
            meta["archived"] = True
            meta["resume_eligible"] = False
        if not meta["external_file"] and not meta["identity_conflict"]:
            sid = meta["session_id"]
            indexed = next((row for row in _collect(home, warnings, sid) if row["session_id"] == sid), None)
            if indexed and _available(indexed) and Path(indexed["rollout_path"]).resolve() == path:
                indexed["archived"] = indexed["archived"] or meta["archived"]
                meta = _enrich(indexed, home, warnings, header)
            else:
                meta["resume_eligible"] = False
                _warn(warnings, f"{path}: this file is not the active store's rollout for thread {sid}")
        return meta, [meta], ""
    lower = query.lower()
    is_latest = not query or lower == "latest"
    is_prefix = bool(_ID_PREFIX.fullmatch(query)) and not is_latest
    metas = _collect(home, warnings, lower if is_prefix else "")
    cwd_candidates = set(omp_hydrate.project_path_candidates(cwd)) if cwd else set()
    if is_latest:
        for meta in metas:
            if _available(meta) and not meta.get("cwd"):
                _enrich(meta, home, warnings)
        candidates = [meta for meta in metas if _available(meta)]
        candidates.sort(key=lambda meta: _sort_key(meta, cwd_candidates))
        if not candidates:
            return None, [], f"No readable Codex JSONL rollouts found under {home}."
        selected = _enrich(candidates[0], home, warnings)
        return selected, candidates[:10], ""
    candidates = [m for m in metas if m["session_id"].lower() == lower]
    if not candidates and is_prefix:
        candidates = [m for m in metas if m["session_id"].lower().startswith(lower)]
    if not candidates and is_prefix:
        # A title such as 'abc' can look like a hexadecimal UUID prefix.
        metas = _collect(home, warnings)
    if not candidates:
        def names(meta: Dict[str, Any]) -> List[str]:
            return [str(meta.get(k) or "").lower() for k in ("title", "name", "session_name", "index_name")]
        candidates = [m for m in metas if lower in names(m)]
        if not candidates:
            candidates = [m for m in metas if any(lower in name for name in names(m))
                          or lower in Path(m.get("rollout_path") or "").name.lower()]
    for meta in candidates:
        if _available(meta):
            _enrich(meta, home, warnings)
    candidates.sort(key=lambda meta: _sort_key(meta, cwd_candidates))
    if len(candidates) > 1:
        return None, candidates, f"Ambiguous session selector '{query}' matched {len(candidates)} sessions."
    if not candidates:
        if Path(query).suffix == ".jsonl" or direct.is_absolute():
            return None, [], f"Transcript file not found: {direct}"
        return None, [], f"Codex session '{query}' not found under {home}."
    selected = candidates[0]
    if not _available(selected):
        return None, candidates, f"Rollout for Codex session '{query}' is missing or not an uncompressed JSONL file."
    return selected, candidates, ""


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(part for part in (_text(item) for item in value) if part)
    if isinstance(value, dict):
        kind = value.get("type")
        if kind in ("image", "input_image", "output_image"):
            return "[image attachment]"
        if kind in ("text", "input_text", "output_text", "summary_text") and isinstance(value.get("text"), str):
            return value["text"]
        if "content" in value:
            return _text(value["content"])
        if isinstance(value.get("text"), str):
            return value["text"]
    return ""


def _safe_output(value: Any) -> Any:
    if isinstance(value, list):
        return [_safe_output(item) for item in value]
    if isinstance(value, dict):
        if value.get("type") in ("image", "input_image", "output_image"):
            return "[image attachment]"
        return {key: _safe_output(item) for key, item in value.items()
                if key not in ("encrypted_content", "image_url", "b64_json", "base64")}
    return value


def _output_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    text = _text(value)
    if text:
        return text
    return json.dumps(_safe_output(value), ensure_ascii=False, default=str) if value is not None else ""


def _args_summary(payload: Dict[str, Any]) -> str:
    if payload.get("type") == "custom_tool_call":
        raw = payload.get("input")
        return f"custom input omitted ({len(raw)} chars)" if isinstance(raw, str) else "custom input omitted"
    args = payload.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return "input omitted"
    if not isinstance(args, dict):
        return "input omitted"
    parts = []
    for key in ("path", "file_path", "cwd", "pattern", "description"):
        value = args.get(key)
        if isinstance(value, (str, int, float, bool)):
            parts.append(f"{key}={omp_hydrate.compact_text(str(value), 160)}")
    other = [str(key) for key in args if key not in ("path", "file_path", "cwd", "pattern", "description")]
    if other:
        parts.append("other fields omitted: " + ", ".join(other))
    return "; ".join(parts)


def _boilerplate(text: str) -> bool:
    value = text.lstrip()
    return (value.startswith("# AGENTS.md instructions for ")
            or value.startswith("<environment_context>")
            or value.startswith("<permissions instructions>"))


def _settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in ("cwd", "model", "reasoning_effort", "approval_mode", "approval_policy"):
        if payload.get(key) not in (None, ""):
            out["approval_mode" if key == "approval_policy" else key] = payload[key]
    if payload.get("sandbox_policy") is not None:
        out["sandbox_policy"] = _policy(payload["sandbox_policy"])
    mode = payload.get("collaboration_mode")
    settings = mode.get("settings") if isinstance(mode, dict) else None
    if isinstance(settings, dict) and settings.get("reasoning_effort"):
        out["reasoning_effort"] = settings["reasoning_effort"]
    reasoning = payload.get("reasoning")
    if isinstance(reasoning, dict) and reasoning.get("effort"):
        out["reasoning_effort"] = reasoning["effort"]
    elif isinstance(reasoning, str):
        out["reasoning_effort"] = reasoning
    if payload.get("effort") and not out.get("reasoning_effort"):
        out["reasoning_effort"] = payload["effort"]
    return out


def reconstruct_transcript(meta: Dict[str, Any], warnings: Optional[List[str]] = None) -> Dict[str, Any]:
    warnings = warnings if warnings is not None else []
    path = Path(meta["rollout_path"])
    details: Dict[str, Any] = dict(meta)
    details.update({"session_path": str(path), "turns": [], "turn_count": 0,
                    "compactions": [], "configuration_updates": [], "subagents": [], "total_entries": 0})
    turns: List[Dict[str, Any]] = details["turns"]
    current: Optional[Dict[str, Any]] = None
    pending: Dict[str, Tuple[Dict[str, Any], int]] = {}
    closed = False
    started = False

    def new_turn(ts: Any, turn_id: str = "") -> Dict[str, Any]:
        turn = {"turn_index": len(turns) + 1, "turn_id": turn_id, "timestamp": ts or "",
                "user_text": "", "user_messages": [], "assistant_texts": [], "thinking": [],
                "tool_events": [], "events": []}
        turns.append(turn)
        return turn

    def ensure(ts: Any, turn_id: str = "") -> Dict[str, Any]:
        nonlocal current, closed, started
        if current is None or closed:
            current = new_turn(ts, turn_id)
            closed = False
            started = False
        elif turn_id and current.get("turn_id") and current["turn_id"] != turn_id:
            current = new_turn(ts, turn_id)
            started = False
        elif turn_id:
            current["turn_id"] = turn_id
        return current

    try:
        with path.open(encoding="utf-8") as fh:
            for number, line in enumerate(fh, 1):
                try:
                    entry = json.loads(line)
                    if not isinstance(entry, dict):
                        raise ValueError("expected object")
                except (ValueError, TypeError):
                    _warn(warnings, f"{path}: invalid JSON at line {number}")
                    continue
                details["total_entries"] += 1
                kind, ts = entry.get("type"), entry.get("timestamp") or ""
                payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
                subtype = payload.get("type")
                if kind == "session_meta":
                    continue
                if kind == "event_msg" and subtype == "task_started":
                    turn = ensure(ts, str(payload.get("turn_id") or ""))
                    if started and (turn["user_messages"] or turn["assistant_texts"] or turn["tool_events"]):
                        current = turn = new_turn(ts, str(payload.get("turn_id") or ""))
                    turn["started_at"] = payload.get("started_at") or ts
                    started = True
                    continue
                if kind == "event_msg" and subtype == "task_complete":
                    if current is not None and not closed:
                        current["completed_at"] = payload.get("completed_at") or ts
                        current["duration_ms"] = payload.get("duration_ms")
                        closed = True
                    continue
                if kind == "turn_context":
                    turn = ensure(ts, str(payload.get("turn_id") or ""))
                    updates = _settings(payload)
                    turn["context"] = updates
                    details.update(updates)
                    continue
                if kind == "event_msg" and subtype == "thread_settings_applied":
                    settings = payload.get("thread_settings")
                    updates = _settings(settings if isinstance(settings, dict) else {})
                    details.update(updates)
                    if updates:
                        details["configuration_updates"].append({"timestamp": ts, **updates})
                        if current is not None and not closed:
                            current["events"].append({"type": "configuration_update", "index": len(details["configuration_updates"]) - 1})
                    continue
                if kind in ("compacted", "compaction") or (kind == "event_msg" and subtype in ("context_compacted", "compaction")):
                    summary = _text(payload.get("summary") or payload.get("message") or entry.get("summary") or "")
                    compaction = {"timestamp": ts, "summary": summary}
                    details["compactions"].append(compaction)
                    if summary:
                        turn = ensure(ts)
                        turn["events"].append({"type": "compaction", "index": len(details["compactions"]) - 1})
                    continue
                if kind != "response_item":
                    continue
                if subtype == "configuration_update":
                    updates = _settings(payload)
                    if updates:
                        details.update(updates)
                        details["configuration_updates"].append({"timestamp": ts, **updates})
                        turn = ensure(ts)
                        turn["events"].append({"type": "configuration_update", "index": len(details["configuration_updates"]) - 1})
                    continue
                if subtype == "message":
                    role = payload.get("role")
                    if role not in ("user", "assistant"):
                        continue
                    text = _text(payload.get("content")).strip()
                    if not text or (role == "user" and _boilerplate(text)):
                        continue
                    turn = ensure(ts)
                    if role == "user":
                        if turn["user_messages"] and not started and not turn["turn_id"]:
                            current = turn = new_turn(ts)
                        turn["user_messages"].append(text)
                        turn["user_text"] = "\n\n".join(turn["user_messages"])
                        turn["events"].append({"type": "user", "index": len(turn["user_messages"]) - 1})
                    else:
                        turn["assistant_texts"].append(text)
                        turn["events"].append({"type": "assistant", "index": len(turn["assistant_texts"]) - 1})
                    continue
                if subtype == "reasoning":
                    summary = _text(payload.get("summary")).strip()
                    if summary:
                        turn = ensure(ts)
                        turn["thinking"].append(summary)
                        turn["events"].append({"type": "reasoning", "index": len(turn["thinking"]) - 1})
                    continue
                if subtype in ("function_call", "custom_tool_call"):
                    turn = ensure(ts)
                    call_id = str(payload.get("call_id") or payload.get("id") or "")
                    event = {"id": call_id, "call_id": call_id, "name": str(payload.get("name") or "unknown"),
                             "args_summary": _args_summary(payload), "output": "", "is_error": False,
                             "type": subtype, "timestamp": ts}
                    turn["tool_events"].append(event)
                    index = len(turn["tool_events"]) - 1
                    turn["events"].append({"type": "tool_call", "index": index, "call_id": call_id})
                    if call_id:
                        pending[call_id] = (turn, index)
                    continue
                if subtype in ("function_call_output", "custom_tool_call_output"):
                    call_id = str(payload.get("call_id") or "")
                    origin = pending.pop(call_id, None)
                    if origin is None:
                        turn = ensure(ts)
                        index = len(turn["tool_events"])
                        event = {"id": call_id, "call_id": call_id, "name": "unknown", "args_summary": "",
                                 "type": subtype, "timestamp": ts}
                        turn["tool_events"].append(event)
                    else:
                        turn, index = origin
                        event = turn["tool_events"][index]
                    event["output"] = _output_text(payload.get("output"))
                    event["is_error"] = bool(payload.get("is_error") or payload.get("isError"))
                    event["output_timestamp"] = ts
                    turn["events"].append({"type": "tool_output", "index": index, "call_id": call_id})
    except (OSError, UnicodeError) as exc:
        _warn(warnings, f"{path}: {exc}")
    details["turn_count"] = len(turns)
    details["active_model"] = details.get("model") or ""
    details["thinking_level"] = details.get("reasoning_effort") or ""
    return details


def hydrate_subagents(home: Path, session_id: str, warnings: List[str]) -> List[Dict[str, Any]]:
    db = home / "state_5.sqlite"
    if not omp_hydrate.safe_is_file(db):
        _warn(warnings, f"Codex state database missing or inaccessible: {db}")
        return []
    conn = open_sqlite_ro(db, warnings)
    if conn is None:
        return []
    try:
        cols = _columns(conn, "thread_spawn_edges")
        if not {"parent_thread_id", "child_thread_id"}.issubset(cols):
            _warn(warnings, f"{db}: thread_spawn_edges table or parent/child columns missing")
            return []
        status = ', "status"' if "status" in cols else ""
        rows = [dict(row) for row in conn.execute(
            'SELECT "parent_thread_id", "child_thread_id"' + status +
            ' FROM "thread_spawn_edges" WHERE "parent_thread_id" = ?', (session_id,))]
        thread_cols = _columns(conn, "threads")
        id_col = "id" if "id" in thread_cols else "thread_id" if "thread_id" in thread_cols else ""
        chosen = [c for c in ("cwd", "title", "name", "originator", "source", "archived", "rollout_path") if c in thread_cols]
        if id_col and chosen:
            sql = 'SELECT ' + ', '.join('"' + c + '"' for c in chosen) + ' FROM "threads" WHERE "' + id_col + '" = ?'
            for row in rows:
                child = conn.execute(sql, (row["child_thread_id"],)).fetchone()
                if child:
                    row.update(dict(child))
                    row["origin_kind"] = codex_runtime.origin_kind(row.get("originator", ""), row.get("source", ""))
        return rows
    except sqlite3.Error as exc:
        _warn(warnings, f"{db}: cannot read subagent links: {exc}")
        return []
    finally:
        conn.close()


def hydrate_codex_memories(home: Path, session_id: str, cwd: str) -> Dict[str, Any]:
    result: Dict[str, Any] = {"found": False, "files": [], "stage1_outputs": [], "warnings": []}
    memdir = home / "memories"
    if not omp_hydrate.safe_is_dir(memdir):
        _warn(result["warnings"], f"Codex native memory directory missing or inaccessible: {memdir}")
    for name in ("memory_summary.md", "MEMORY.md"):
        path = memdir / name
        if omp_hydrate.safe_is_file(path):
            try:
                result["files"].append({"path": str(path), "content": path.read_text(encoding="utf-8")})
                result["found"] = True
            except (OSError, UnicodeError) as exc:
                _warn(result["warnings"], f"{path}: {exc}")
    summaries = memdir / "rollout_summaries"
    if omp_hydrate.safe_is_dir(summaries):
        try:
            for path in summaries.rglob("*.md"):
                try:
                    content = path.read_text(encoding="utf-8")
                    if (session_id and (session_id.lower() in path.name.lower() or session_id in content)) or (cwd and cwd in content):
                        result["files"].append({"path": str(path), "content": content})
                        result["found"] = True
                except (OSError, UnicodeError) as exc:
                    _warn(result["warnings"], f"{path}: {exc}")
        except OSError as exc:
            _warn(result["warnings"], f"{summaries}: {exc}")
    db = home / "memories_1.sqlite"
    if not omp_hydrate.safe_is_file(db):
        _warn(result["warnings"], f"Codex native memory database missing or inaccessible: {db}")
        return result
    conn = open_sqlite_ro(db, result["warnings"])
    if conn is None:
        return result
    try:
        cols = _columns(conn, "stage1_outputs")
        if not cols:
            _warn(result["warnings"], f"{db}: stage1_outputs table missing")
            return result
        terms, values = [], []
        for col, value in (("thread_id", session_id), ("session_id", session_id), ("cwd", cwd), ("project_path", cwd)):
            if col in cols and value:
                terms.append('"' + col + '" = ?')
                values.append(value)
        if not terms:
            _warn(result["warnings"], f"{db}: stage1_outputs has no usable session or project key")
            return result
        result["stage1_outputs"] = [dict(row) for row in conn.execute(
            'SELECT * FROM "stage1_outputs" WHERE ' + ' OR '.join(terms), values)]
        result["found"] = result["found"] or bool(result["stage1_outputs"])
    except sqlite3.Error as exc:
        _warn(result["warnings"], f"{db}: cannot read stage1_outputs: {exc}")
    finally:
        conn.close()
    return result


def _toml_scalar(value: str) -> Any:
    value = value.strip()
    if value.startswith('"'):
        try:
            parsed, _ = json.JSONDecoder().raw_decode(value)
            return parsed if isinstance(parsed, str) and len(parsed) <= 200 else None
        except ValueError:
            return None
    if value.startswith("'"):
        end = value.find("'", 1)
        return value[1:end] if 0 < end <= 201 else None
    token = value.split("#", 1)[0].strip()
    if token in ("true", "false"):
        return token == "true"
    if re.fullmatch(r"-?\d+", token):
        return int(token)
    return None


def config_summary(home: Path, cwd: str, warnings: List[str]) -> List[Dict[str, Any]]:
    paths = [home / "config.toml"]
    for project in omp_hydrate.project_path_candidates(cwd):
        path = Path(project) / ".codex" / "config.toml"
        if path not in paths:
            paths.append(path)
    configs = []
    for path in paths:
        if not omp_hydrate.safe_is_file(path):
            continue
        values: Dict[str, Any] = {}
        try:
            in_root = True
            with path.open(encoding="utf-8") as fh:
                for line in fh:
                    stripped = line.strip()
                    if stripped.startswith("["):
                        in_root = False
                    if not in_root or "=" not in stripped:
                        continue
                    key, raw = stripped.split("=", 1)
                    key = key.strip()
                    if key in _CONFIG_KEYS:
                        value = _toml_scalar(raw)
                        if value is not None:
                            values[key] = value
            configs.append({"path": str(path), "values": values})
        except (OSError, UnicodeError) as exc:
            _warn(warnings, f"{path}: {exc}")
    return configs


def _prepare_turns(details: Dict[str, Any], turn_range: Optional[Tuple[int, int]], full_tools: bool) -> None:
    total = details["turn_count"]
    if turn_range:
        lo, hi = turn_range
        details["turns"] = [t for t in details["turns"] if lo <= t["turn_index"] <= hi]
    if full_tools:
        return
    for turn in details["turns"]:
        idx = turn["turn_index"]
        limit = RECENT_TOOL_PREVIEW_CHARS if idx > max(0, total - RECENT_FULL_TURNS) else OLD_TOOL_PREVIEW_CHARS
        hint = f"rerun with --turn-range {idx}:{idx} --full-tools --max-chars 0"
        for event in turn["tool_events"]:
            event["output"] = omp_hydrate.compact_text(event["output"], limit, suffix_hint=hint)


def _render(payload: Dict[str, Any]) -> str:
    details = payload["details"]
    ownership = payload["ownership"]
    lines = [f"# Codex CLI Session Deep Hydration: `{details['session_id']}`", "",
             "## Session & Runtime Metadata",
             f"- **File**: `{details['rollout_path']}`",
             f"- **Working directory**: `{details.get('cwd') or '(unknown)'}`",
             f"- **Title**: {details.get('session_name') or '(untitled)'}",
             f"- **Model / reasoning**: `{details.get('model') or '(unknown)'}` / `{details.get('reasoning_effort') or '(unknown)'}`",
             f"- **Origin**: `{details.get('origin_kind', 'unknown')}` (originator={details.get('originator') or '?'}, source={details.get('source') or '?'})",
             f"- **Ownership**: `{ownership.get('status', 'unknown')}`",
             f"- **Writer lock**: {json.dumps(ownership.get('writer_lock', {}), ensure_ascii=False)}",
             f"- **Live CLI processes**: {json.dumps(ownership.get('live_cli', []), ensure_ascii=False)}",
             f"- **Archived**: {details.get('archived', False)}; **external direct file**: {details.get('external_file', False)}",
             f"- **Turns**: {details['turn_count']}; **project rules**: {', '.join(payload['project_docs']) or '(none found)'}", ""]
    if not details["resume_eligible"]:
        lines.extend(["Read-only inspection: this record is not a verified, unarchived CLI dispatch target.", ""])
    for heading, value in (("Configuration (allowlisted)", details.get("config", [])),
                           ("Codex Native Memories", payload["codex_memories"]),
                           ("Magic Context", payload["magic_context"]),
                           ("Claude Mem", payload["claude_mem"]),
                           ("Linked Subagents", details.get("subagents", []))):
        lines.extend([f"## {heading}", "```json", json.dumps(value, ensure_ascii=False, indent=2, default=str), "```", ""])
    lines.append(f"## Transcript ({len(details['turns'])}/{details['turn_count']} turns)")
    for turn in details["turns"]:
        idx = turn["turn_index"]
        lines.extend([f"### Turn {idx}" + (f" ({turn['timestamp']})" if turn.get("timestamp") else ""), ""])
        for event in turn["events"]:
            typ, index = event["type"], event.get("index", 0)
            if typ == "user":
                lines.extend(["**User:**", turn["user_messages"][index], ""])
            elif typ == "assistant":
                lines.extend(["**Assistant:**", turn["assistant_texts"][index], ""])
            elif typ == "reasoning":
                lines.extend(["**Reasoning summary:**", turn["thinking"][index], ""])
            elif typ == "tool_call":
                tool = turn["tool_events"][index]
                lines.extend([f"**Tool call:** `{tool['name']}` ({tool['args_summary']}) [call_id={tool['call_id']}]", ""])
            elif typ == "tool_output":
                tool = turn["tool_events"][index]
                if tool and tool["output"]:
                    lines.extend([f"**Tool output ({tool['call_id']}):**", tool["output"], ""])
            elif typ == "compaction":
                lines.extend(["**Compaction summary:**", details["compactions"][index]["summary"], ""])
            elif typ == "configuration_update":
                lines.extend(["**Configuration update:** " + json.dumps(details["configuration_updates"][index], ensure_ascii=False), ""])
    if payload["warnings"]:
        lines.extend(["## Warnings", *("- " + warning for warning in payload["warnings"]), ""])
    return "\n".join(lines)


def _print_payload(payload: Dict[str, Any], as_json: bool, max_chars: int) -> None:
    def render() -> str:
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str) if as_json else _render(payload)

    result = render()
    if max_chars > 0 and len(result) > max_chars:
        excess = len(result) - max_chars
        for turn in payload["details"]["turns"]:
            for event in turn["tool_events"]:
                output = event["output"]
                if len(output) < 256:
                    continue
                allowed = max(120, len(output) - excess - 100)
                hint = f"rerun with --turn-range {turn['turn_index']}:{turn['turn_index']} --full-tools --max-chars 0"
                compacted = omp_hydrate.compact_text(output, allowed, suffix_hint=hint)
                excess -= max(0, len(output) - len(compacted))
                event["output"] = compacted
                if excess <= 0:
                    break
            if excess <= 0:
                break
        result = render()
        if len(result) > max_chars:
            _warn(payload["warnings"], f"--max-chars={max_chars} exceeded to preserve user/assistant messages and memories; inspect a turn range to narrow output.")
            result = render()
    print(result)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deep read-only hydration for Codex CLI sessions")
    sub = parser.add_subparsers(dest="cmd", required=True)
    listing = sub.add_parser("list", help="List Codex sessions")
    listing.add_argument("--codex-home", default=None)
    listing.add_argument("--cwd", default="")
    listing.add_argument("--limit", type=int, default=20)
    listing.add_argument("--json", action="store_true")
    inspect = sub.add_parser("inspect", help="Inspect a Codex session and memories")
    inspect.add_argument("target", nargs="?", default="latest")
    inspect.add_argument("--codex-home", default=None)
    inspect.add_argument("--cwd", default="")
    inspect.add_argument("--turn-range", default="")
    inspect.add_argument("--full-tools", action="store_true")
    inspect.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    inspect.add_argument("--no-http", action="store_true")
    inspect.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    home = codex_runtime.get_codex_home(args.codex_home)
    warnings: List[str] = []
    if args.cmd == "list":
        if args.limit < 0:
            parser.error("--limit must be nonnegative")
        sessions = list_sessions(home, args.cwd or None, args.limit, warnings)
        if args.json:
            print(json.dumps({"codex_home": str(home), "sessions": sessions, "warnings": warnings}, ensure_ascii=False, indent=2))
        else:
            for meta in sessions:
                print(f"{meta['session_id']}  cwd={meta.get('cwd') or '?'}  {meta.get('session_name') or '(untitled)'}  origin={meta['origin_kind']}" + ("  [rollout unavailable]" if not _available(meta) else ""))
            if not sessions:
                print(f"No sessions found in {home}")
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
    meta, candidates, error = resolve_session(args.target, home, args.cwd or None, warnings)
    if meta is None:
        if args.json:
            print(json.dumps({"error": error, "candidates": candidates, "warnings": warnings}, ensure_ascii=False, indent=2))
        else:
            print(f"ERROR: {error}", file=sys.stderr)
            for candidate in candidates:
                print(f"  - {candidate['session_id']}  cwd={candidate.get('cwd') or '?'}  {candidate.get('session_name') or ''}", file=sys.stderr)
            for warning in warnings:
                print(f"Warning: {warning}", file=sys.stderr)
        return 2
    details = reconstruct_transcript(meta, warnings)
    effective_cwd = str(details.get("cwd") or args.cwd or os.getcwd())
    details["subagents"] = hydrate_subagents(home, details["session_id"], warnings)
    details["config"] = config_summary(home, effective_cwd, warnings)
    if details.get("external_file"):
        ownership = {"status": "unknown", "writer_lock": {"status": "unknown"},
                     "process_status": "unknown", "live_cli": [],
                     "warnings": ["External transcript is not a CLI target under this CODEX_HOME; ownership was not probed."]}
    else:
        ownership = codex_runtime.probe_ownership(home, details["session_id"], effective_cwd)
    codex_memories = hydrate_codex_memories(home, details["session_id"], effective_cwd)
    magic = omp_hydrate.hydrate_magic_context(details["session_id"], effective_cwd, open_db=open_sqlite_ro)
    claude = omp_hydrate.hydrate_claude_mem(details["session_id"], effective_cwd, allow_http=not args.no_http, open_db=open_sqlite_ro)
    for layer in (ownership, codex_memories, magic, claude):
        for warning in layer.get("warnings", []):
            _warn(warnings, str(warning))
    _prepare_turns(details, turn_range, args.full_tools)
    payload = {"details": details, "ownership": ownership, "codex_memories": codex_memories,
               "magic_context": magic, "claude_mem": claude,
               "project_docs": omp_hydrate.detect_project_instructions(effective_cwd), "warnings": warnings}
    _print_payload(payload, args.json, args.max_chars)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

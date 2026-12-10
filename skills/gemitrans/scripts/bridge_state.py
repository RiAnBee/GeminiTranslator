"""Shared bridge state; OMP retains its original top-level keys."""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def get_state_file() -> Path:
    override = os.environ.get("GEMITRANS_STATE_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_cfg).expanduser() if xdg_cfg else Path.home() / ".config"
    return base / "gemitrans" / "state.json"


def get_handoffs_dir() -> Path:
    override = os.environ.get("GEMITRANS_HANDOFFS_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state).expanduser() if xdg_state else Path.home() / ".local" / "state"
    return base / "gemitrans" / "handoffs"


def empty_state() -> Dict[str, Any]:
    return dict(version=1, last_backend=None, last_target=None, last_session_id=None,
                last_cwd=None, updated_at=None, session_bindings={})


def load_state() -> Dict[str, Any]:
    state = empty_state()
    try:
        data = json.loads(get_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if isinstance(data, dict):
        state.update(data)
        if not isinstance(state.get("session_bindings"), dict):
            state["session_bindings"] = {}
    return state


def save_state(state: Dict[str, Any]) -> Path:
    path = get_state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


@contextmanager
def update_state():
    path = get_state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Lock a stable sibling inode: the state file itself is replaced atomically.
    with path.with_name(path.name + ".lock").open("a+b") as lock:
        if os.name == "nt":
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(lock, fcntl.LOCK_EX)
        state = load_state()
        yield state
        save_state(state)


def mapping(value):
    return value if isinstance(value, dict) else {}


def scoped_state(namespace, scope):
    saved = mapping(mapping(load_state().get(namespace)).get(str(scope)))
    return {**empty_state(), **saved, "session_bindings": mapping(saved.get("session_bindings"))}


def record_scoped_binding(namespace, scope, backend, target, session_id, cwd):
    with update_state() as state:
        scopes = mapping(state.get(namespace))
        state[namespace] = scopes
        saved = mapping(scopes.get(str(scope)))
        scopes[str(scope)] = saved
        ts = now_iso()
        saved.update(last_backend=backend, last_target=target, updated_at=ts)
        if cwd:
            saved["last_cwd"] = cwd
        if session_id:
            saved["last_session_id"] = session_id
            bindings = mapping(saved.get("session_bindings"))
            saved["session_bindings"] = bindings
            bindings[session_id] = dict(backend=backend, target=target, cwd=cwd, updated_at=ts)

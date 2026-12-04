"""GeminiTranslator's shared state file; OMP keeps its original top-level keys."""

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

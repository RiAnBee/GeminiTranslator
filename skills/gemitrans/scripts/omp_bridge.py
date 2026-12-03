#!/usr/bin/env python3
"""Multi-terminal OMP bridge with dynamic backend memory for GeminiTranslator.

Supports dispatching compiled specs to, and capturing live output from, an
open or resumable oh-my-pi (omp) session across:
  - herdr        (Herdr terminal workspace manager; active when HERDR_ENV=1)
  - tern         (Tern neoterminal via `tern ls/send/capture`)
  - terminal-app (macOS Terminal.app via osascript, with clipboard+handoff fallback)
  - omp-resume   (`omp -p --resume <id>`, strictly gated by `omp session lease`)
  - clipboard    (System clipboard + handoff markdown file fallback)

Remembers the most recently used backend and per-session targets in user-local
XDG config (`~/.config/gemitrans/state.json`), never inside the skill repo.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


SUPPORTED_BACKENDS = ("herdr", "tern", "terminal-app", "omp-resume", "clipboard")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def get_state_file() -> Path:
    override = os.environ.get("GEMITRANS_STATE_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_cfg).expanduser() if xdg_cfg else (Path.home() / ".config")
    return base / "gemitrans" / "state.json"


def get_handoffs_dir() -> Path:
    override = os.environ.get("GEMITRANS_HANDOFFS_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state).expanduser() if xdg_state else (Path.home() / ".local" / "state")
    return base / "gemitrans" / "handoffs"


def load_state() -> Dict[str, Any]:
    path = get_state_file()
    default: Dict[str, Any] = {
        "version": 1,
        "last_backend": None,
        "last_target": None,
        "last_session_id": None,
        "last_cwd": None,
        "updated_at": None,
        "session_bindings": {},
    }
    try:
        if not path.is_file():
            return default
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default
        default.update(data)
        if not isinstance(default.get("session_bindings"), dict):
            default["session_bindings"] = {}
        return default
    except Exception:
        return default


def save_state(state: Dict[str, Any]) -> Path:
    path = get_state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def record_binding(
    backend: str,
    target: Optional[str],
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    state = load_state()
    ts = now_iso()
    state["last_backend"] = backend
    state["last_target"] = target
    if session_id:
        state["last_session_id"] = session_id
    if cwd:
        state["last_cwd"] = cwd
    state["updated_at"] = ts
    if session_id:
        state["session_bindings"][session_id] = {
            "backend": backend,
            "target": target,
            "cwd": cwd,
            "updated_at": ts,
        }
    save_state(state)
    return state


def run_cmd(
    cmd: Sequence[str],
    input_text: Optional[str] = None,
    timeout: int = 10,
) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(cmd),
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError:
        return 127, "", f"Binary not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"Command timed out after {timeout}s: {' '.join(cmd)}"
    except Exception as exc:
        return 1, "", str(exc)


def resolve_bin(name: str, extra_paths: Sequence[str] = ()) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    for p in extra_paths:
        try:
            if Path(p).is_file() and os.access(p, os.X_OK):
                return p
        except OSError:
            continue
    return None


def write_handoff_file(text: str, session_id: Optional[str] = None) -> Path:
    handoff_dir = get_handoffs_dir()
    handoff_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", (session_id or "spec"))[:40].strip("-") or "spec"
    out = handoff_dir / f"{stamp}_{slug}.md"
    out.write_text(text.rstrip() + "\n", encoding="utf-8")
    return out


def copy_to_clipboard(text: str) -> Tuple[bool, str]:
    if sys.platform == "darwin":
        pbcopy = resolve_bin("pbcopy")
        if pbcopy:
            rc, _, err = run_cmd([pbcopy], input_text=text, timeout=5)
            return rc == 0, ("pbcopy" if rc == 0 else err.strip())
    for candidate in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        exe = resolve_bin(candidate[0])
        if exe:
            rc, _, err = run_cmd([exe] + candidate[1:], input_text=text, timeout=5)
            return rc == 0, (candidate[0] if rc == 0 else err.strip())
    return False, "No clipboard utility found (pbcopy / wl-copy / xclip / xsel)"


# ---------------------------------------------------------------------------
# Herdr adapter
# ---------------------------------------------------------------------------

def probe_herdr(cwd: Optional[str] = None) -> Dict[str, Any]:
    herdr_bin = resolve_bin("herdr", [str(Path.home() / ".local" / "bin" / "herdr")])
    in_herdr = os.environ.get("HERDR_ENV") == "1"
    if not herdr_bin:
        return {"backend": "herdr", "available": False, "reason": "herdr binary not found"}
    if not in_herdr:
        return {
            "backend": "herdr",
            "available": False,
            "reason": "HERDR_ENV != 1 (outside Herdr-managed pane)",
        }

    rc_a, out_a, err_a = run_cmd([herdr_bin, "agent", "list"], timeout=5)
    rc_p, out_p, err_p = run_cmd([herdr_bin, "pane", "list"], timeout=5)
    if rc_a != 0 and rc_p != 0:
        return {
            "backend": "herdr",
            "available": False,
            "reason": (err_a or err_p or "herdr list failed").strip(),
        }

    candidates = parse_herdr_candidates(out_a, out_p, cwd=cwd)
    return {
        "backend": "herdr",
        "available": True,
        "binary": herdr_bin,
        "caller_pane_id": os.environ.get("HERDR_PANE_ID", ""),
        "candidates": candidates,
    }


def parse_herdr_candidates(agent_out: str, pane_out: str, cwd: Optional[str] = None) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    seen_targets: set = set()

    def add_item(item: Dict[str, Any]) -> None:
        target = str(item.get("target") or "")
        if not target or target in seen_targets:
            return
        seen_targets.add(target)
        candidates.append(item)

    # Try JSON first for agent list
    for raw, kind in ((agent_out, "agent"), (pane_out, "pane")):
        s = raw.strip()
        if not s:
            continue
        if s.startswith("{") or s.startswith("["):
            try:
                parsed = json.loads(s)
                rows: List[Any] = []
                if isinstance(parsed, list):
                    rows = parsed
                elif isinstance(parsed, dict):
                    res = parsed.get("result")
                    if isinstance(res, list):
                        rows = res
                    elif isinstance(res, dict):
                        for k in ("agents", "panes", "items"):
                            if isinstance(res.get(k), list):
                                rows = res[k]
                                break
                    else:
                        for k in ("agents", "panes", "items"):
                            if isinstance(parsed.get(k), list):
                                rows = parsed[k]
                                break
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    pane_id = str(r.get("pane_id") or r.get("paneId") or r.get("id") or "")
                    name = str(r.get("name") or r.get("agent_name") or "")
                    agent_kind = str(r.get("agent") or r.get("kind") or r.get("program") or r.get("title") or "")
                    status = str(r.get("status") or r.get("state") or "")
                    item_cwd = str(r.get("cwd") or "")
                    target = name or pane_id
                    is_omp = "omp" in f"{name} {agent_kind} {r}".lower()
                    score = (10 if is_omp else 0) + (5 if cwd and item_cwd == cwd else 0) + (3 if kind == "agent" else 0)
                    add_item({
                        "target": target,
                        "pane_id": pane_id,
                        "name": name,
                        "kind": agent_kind or kind,
                        "status": status,
                        "cwd": item_cwd,
                        "is_omp": is_omp,
                        "score": score,
                    })
                continue
            except json.JSONDecodeError:
                pass

        # Fallback text table parsing
        for line in s.splitlines():
            line_s = line.strip()
            if not line_s or line_s.startswith(("---", "===", "ID", "PANE", "NAME")):
                continue
            pane_m = re.search(r"\b(w\d+:p\d+)\b", line_s)
            pane_id = pane_m.group(1) if pane_m else ""
            tokens = line_s.split()
            target = pane_id or (tokens[0] if tokens else "")
            if not target:
                continue
            is_omp = "omp" in line_s.lower()
            status_m = re.search(r"\b(idle|working|blocked|done|unknown)\b", line_s.lower())
            add_item({
                "target": target,
                "pane_id": pane_id,
                "name": tokens[0] if tokens and not tokens[0].startswith("w") else "",
                "kind": "agent" if kind == "agent" else "pane",
                "status": status_m.group(1) if status_m else "",
                "cwd": "",
                "raw": line_s,
                "is_omp": is_omp,
                "score": (10 if is_omp else 0) + (3 if kind == "agent" else 0),
            })

    candidates.sort(key=lambda c: c.get("score", 0), reverse=True)
    return candidates


def herdr_read_screen(herdr_bin: str, target: str, lines: int) -> Tuple[bool, str]:
    rc, out, err = run_cmd([herdr_bin, "agent", "read", target, "--source", "recent", "--lines", str(lines)], timeout=6)
    if rc == 0:
        return True, out
    rc2, out2, err2 = run_cmd([herdr_bin, "pane", "read", target, "--source", "recent", "--lines", str(lines)], timeout=6)
    if rc2 == 0:
        return True, out2
    return False, (err or err2 or "herdr read failed").strip()


def herdr_send(
    herdr_bin: str,
    target: str,
    text: str,
    wait: bool = False,
    timeout_ms: int = 120000,
    force: bool = False,
) -> Dict[str, Any]:
    if not force:
        rc_g, out_g, _ = run_cmd([herdr_bin, "agent", "get", target], timeout=5)
        if rc_g == 0 and "blocked" in out_g.lower():
            return {
                "ok": False,
                "backend": "herdr",
                "target": target,
                "error": "Target Herdr agent is currently in 'blocked' state (approval/question dialog open). Resolve it or pass --force.",
            }

    cmd = [herdr_bin, "agent", "prompt", target, text]
    if wait:
        cmd.extend(["--wait", "--timeout", str(timeout_ms)])
    rc, out, err = run_cmd(cmd, timeout=max(15, timeout_ms // 1000 + 10) if wait else 15)
    if rc == 0:
        return {"ok": True, "backend": "herdr", "target": target, "method": "agent prompt", "stdout": out.strip()}

    # If target is a raw pane without agent tracking, advise or fallback only if --force
    if force and re.match(r"^w\d+:p\d+$", target):
        rc_t, _, err_t = run_cmd([herdr_bin, "pane", "send-text", target, text], timeout=8)
        if rc_t == 0:
            rc_k, _, err_k = run_cmd([herdr_bin, "pane", "send-keys", target, "Enter"], timeout=5)
            if rc_k == 0:
                return {"ok": True, "backend": "herdr", "target": target, "method": "pane send-text+keys"}
            return {"ok": False, "backend": "herdr", "target": target, "error": err_k.strip()}
        return {"ok": False, "backend": "herdr", "target": target, "error": err_t.strip()}

    return {"ok": False, "backend": "herdr", "target": target, "error": (err or out).strip()}


# ---------------------------------------------------------------------------
# Tern adapter
# ---------------------------------------------------------------------------

def probe_tern(cwd: Optional[str] = None) -> Dict[str, Any]:
    tern_bin = resolve_bin("tern", ["/Applications/Tern.app/Contents/MacOS/tern"])
    if not tern_bin:
        return {"backend": "tern", "available": False, "reason": "tern binary not found"}

    rc, out, err = run_cmd([tern_bin, "ls", "--json"], timeout=5)
    if rc != 0:
        return {
            "backend": "tern",
            "available": False,
            "binary": tern_bin,
            "reason": (err or out or "tern ls failed").strip(),
        }

    try:
        parsed = json.loads(out)
    except json.JSONDecodeError:
        return {"backend": "tern", "available": True, "binary": tern_bin, "candidates": [], "raw": out[:500]}

    candidates = extract_tern_candidates(parsed, cwd=cwd)
    return {
        "backend": "tern",
        "available": True,
        "binary": tern_bin,
        "caller_pane": os.environ.get("TERN_PANE", ""),
        "candidates": candidates,
    }


def extract_tern_candidates(node: Any, cwd: Optional[str] = None, ctx_session: str = "") -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []

    def walk(obj: Any, session_name: str, tab_title: str) -> None:
        if isinstance(obj, list):
            for item in obj:
                walk(item, session_name, tab_title)
            return
        if not isinstance(obj, dict):
            return

        cur_session = str(obj.get("session") or obj.get("session_name") or session_name or "")
        cur_tab = str(obj.get("tab_title") or tab_title or "")

        # Detect session/tab containers
        if "tabs" in obj and isinstance(obj["tabs"], list):
            sname = str(obj.get("name") or obj.get("title") or obj.get("id") or cur_session)
            walk(obj["tabs"], sname, cur_tab)
        for child_key in ("sessions", "windows", "panes", "blocks", "children"):
            if child_key in obj and isinstance(obj[child_key], list):
                tname = str(obj.get("title") or obj.get("name") or cur_tab) if child_key in ("panes", "blocks") else cur_tab
                walk(obj[child_key], cur_session, tname)

        # Leaf block / pane check (skip containers, exited blocks, and the calling pane)
        bid = obj.get("id") or obj.get("block_id") or obj.get("pane_id")
        is_container = any(k in obj for k in ("tabs", "windows", "sessions", "panes", "blocks", "children"))
        is_leaf = bid is not None and not is_container
        if is_leaf and obj.get("exited") is None:
            bid_str = str(bid)
            caller_pane = os.environ.get("TERN_PANE", "")
            if caller_pane and bid_str == caller_pane:
                return
            title = str(obj.get("title") or obj.get("label") or "")
            prog = str(obj.get("program") or obj.get("command") or obj.get("process") or obj.get("kind") or "")
            bcwd = str(obj.get("cwd") or obj.get("dir") or "")
            is_omp = "omp" in f"{title} {prog} {obj.get('kind', '')}".lower()
            score = (10 if is_omp else 0) + (5 if cwd and bcwd == cwd else 0) + (1 if obj.get("focused") else 0)
            target = f"{cur_session}/{bid_str}" if cur_session and "/" not in bid_str else bid_str
            results.append({
                "target": bid_str,
                "qualified_target": target,
                "session": cur_session,
                "tab": cur_tab,
                "title": title,
                "program": prog,
                "cwd": bcwd,
                "focused": bool(obj.get("focused")),
                "is_omp": is_omp,
                "score": score,
            })

    walk(node, ctx_session, "")
    results.sort(key=lambda c: c.get("score", 0), reverse=True)
    return results


def tern_read_screen(tern_bin: str, target: str, lines: int) -> Tuple[bool, str]:
    rc, out, err = run_cmd([tern_bin, "capture", target, "--surfaces"], timeout=6)
    if rc != 0:
        rc, out, err = run_cmd([tern_bin, "capture", target], timeout=6)
    if rc != 0:
        return False, (err or out or "tern capture failed").strip()
    split_lines = out.splitlines()
    return True, "\n".join(split_lines[-lines:])


def tern_send(tern_bin: str, target: str, text: str, press_enter: bool = True) -> Dict[str, Any]:
    rc, out, err = run_cmd([tern_bin, "send", target, "paste", text], timeout=10)
    if rc != 0:
        return {"ok": False, "backend": "tern", "target": target, "error": (err or out or "tern send paste failed").strip()}
    if press_enter:
        time.sleep(0.12)
        rc_k, out_k, err_k = run_cmd([tern_bin, "send", target, "keys", "Enter"], timeout=5)
        if rc_k != 0:
            return {"ok": False, "backend": "tern", "target": target, "error": (err_k or out_k or "tern send keys Enter failed").strip()}
    return {"ok": True, "backend": "tern", "target": target, "method": "tern send paste + Enter"}


# ---------------------------------------------------------------------------
# macOS Terminal.app adapter
# ---------------------------------------------------------------------------

TERMINAL_LIST_SCRIPT = r'''
if application "Terminal" is not running then
    return "NOT_RUNNING"
end if
tell application "Terminal"
    set outLines to {}
    repeat with w in windows
        set wid to id of w
        set wfront to (index of w is 1)
        set tidx to 0
        repeat with t in tabs of w
            set tidx to tidx + 1
            set ttty to ""
            try
                set ttty to tty of t
            end try
            set tsel to false
            try
                set tsel to selected of t
            end try
            set tprocs to ""
            try
                set oldDelims to AppleScript's text item delimiters
                set AppleScript's text item delimiters to ","
                set tprocs to (processes of t) as string
                set AppleScript's text item delimiters to oldDelims
            end try
            set tname to ""
            try
                set tname to custom title of t
            end try
            if tname is "" then
                try
                    set tname to name of w
                end try
            end if
            set end of outLines to (wid as string) & "\t" & (tidx as string) & "\t" & (wfront as string) & "\t" & (tsel as string) & "\t" & ttty & "\t" & tprocs & "\t" & tname
        end repeat
    end repeat
    set oldDelims to AppleScript's text item delimiters
    set AppleScript's text item delimiters to linefeed
    set res to outLines as string
    set AppleScript's text item delimiters to oldDelims
    return res
end tell
'''


def probe_terminal_app() -> Dict[str, Any]:
    if sys.platform != "darwin":
        return {"backend": "terminal-app", "available": False, "reason": "macOS only"}
    osascript = resolve_bin("osascript")
    if not osascript:
        return {"backend": "terminal-app", "available": False, "reason": "osascript not found"}
    pgrep = resolve_bin("pgrep", ["/usr/bin/pgrep"])
    if pgrep:
        rc_pg, _, err_pg = run_cmd([pgrep, "-x", "Terminal"], timeout=2)
        if rc_pg == 1 and not err_pg.strip():
            return {"backend": "terminal-app", "available": False, "reason": "Terminal.app is not running"}

    rc, out, err = run_cmd([osascript, "-e", TERMINAL_LIST_SCRIPT], timeout=2)
    if rc != 0:
        return {"backend": "terminal-app", "available": False, "reason": (err or out).strip()}
    s = out.strip()
    if s == "NOT_RUNNING":
        return {"backend": "terminal-app", "available": False, "reason": "Terminal.app is not running"}

    candidates: List[Dict[str, Any]] = []
    for line in s.splitlines():
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        wid, tidx, wfront, tsel, ttty, tprocs, tname = parts[:7]
        target = f"{wid}:{tidx}"
        proc_lower = tprocs.lower()
        name_lower = tname.lower()
        is_omp = "omp" in proc_lower or "omp" in name_lower or ("bun" in proc_lower and "zsh" in proc_lower)
        score = (10 if is_omp else 0) + (2 if tsel == "true" else 0) + (1 if wfront == "true" else 0)
        candidates.append({
            "target": target,
            "window_id": wid,
            "tab_index": tidx,
            "tty": ttty,
            "processes": tprocs,
            "title": tname,
            "selected": tsel == "true",
            "front_window": wfront == "true",
            "is_omp": is_omp,
            "score": score,
        })
    candidates.sort(key=lambda c: c.get("score", 0), reverse=True)
    return {"backend": "terminal-app", "available": True, "candidates": candidates}


def parse_terminal_target(target: str) -> Tuple[str, str]:
    if ":" in target:
        wid, tidx = target.split(":", 1)
        return wid.strip(), tidx.strip()
    return target.strip(), "1"


def terminal_app_read_screen(target: str, lines: int) -> Tuple[bool, str]:
    osascript = resolve_bin("osascript")
    if not osascript:
        return False, "osascript not found"
    wid, tidx = parse_terminal_target(target)
    script = (
        'tell application "Terminal"\n'
        f'  set c to contents of tab {tidx} of window id {wid}\n'
        '  return c\n'
        'end tell'
    )
    rc, out, err = run_cmd([osascript, "-e", script], timeout=6)
    if rc != 0:
        return False, (err or out or "osascript read failed").strip()
    return True, "\n".join(out.splitlines()[-lines:])


def terminal_app_send(
    target: str,
    text: str,
    session_id: Optional[str] = None,
    prefer_paste: bool = True,
) -> Dict[str, Any]:
    osascript = resolve_bin("osascript")
    if not osascript:
        return {"ok": False, "backend": "terminal-app", "target": target, "error": "osascript not found"}
    wid, tidx = parse_terminal_target(target)
    handoff_path = write_handoff_file(text, session_id=session_id)

    # Single-line short prompts can go straight into `do script` on the target tab
    if "\n" not in text and len(text) <= 400:
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        script = (
            'tell application "Terminal"\n'
            f'  do script "{escaped}" in tab {tidx} of window id {wid}\n'
            'end tell'
        )
        rc, _, err = run_cmd([osascript, "-e", script], timeout=8)
        if rc == 0:
            return {"ok": True, "backend": "terminal-app", "target": target, "method": "do script (single-line)", "handoff_file": str(handoff_path)}
        return {"ok": False, "backend": "terminal-app", "target": target, "error": err.strip(), "handoff_file": str(handoff_path)}

    # Multi-line spec: try clipboard + Cmd+V paste + Return if allowed, else fall back to single-line handoff pointer
    if prefer_paste:
        copied, _ = copy_to_clipboard(text)
        if copied:
            paste_script = (
                'tell application "Terminal"\n'
                '  activate\n'
                f'  set index of window id {wid} to 1\n'
                f'  set selected of tab {tidx} of window id {wid} to true\n'
                'end tell\n'
                'delay 0.15\n'
                'tell application "System Events"\n'
                '  keystroke "v" using command down\n'
                '  delay 0.15\n'
                '  key code 36\n'
                'end tell'
            )
            rc_p, _, err_p = run_cmd([osascript, "-e", paste_script], timeout=8)
            if rc_p == 0:
                return {"ok": True, "backend": "terminal-app", "target": target, "method": "pbcopy + Cmd+V + Return", "handoff_file": str(handoff_path)}
            # Fall through to file-pointer `do script` if System Events lacks Accessibility permission

    pointer_msg = f"请完整读取并严格执行以下规格文件中的全部要求与约束：{handoff_path}"
    escaped_ptr = pointer_msg.replace("\\", "\\\\").replace('"', '\\"')
    fallback_script = (
        'tell application "Terminal"\n'
        f'  do script "{escaped_ptr}" in tab {tidx} of window id {wid}\n'
        'end tell'
    )
    rc_f, _, err_f = run_cmd([osascript, "-e", fallback_script], timeout=8)
    if rc_f == 0:
        return {
            "ok": True,
            "backend": "terminal-app",
            "target": target,
            "method": "do script (handoff file pointer fallback)",
            "handoff_file": str(handoff_path),
        }
    return {"ok": False, "backend": "terminal-app", "target": target, "error": err_f.strip(), "handoff_file": str(handoff_path)}


# ---------------------------------------------------------------------------
# OMP Headless Resume adapter
# ---------------------------------------------------------------------------

def probe_omp_resume(session_id: Optional[str] = None) -> Dict[str, Any]:
    omp_bin = resolve_bin("omp", [str(Path.home() / ".local" / "bin" / "omp")])
    if not omp_bin:
        return {"backend": "omp-resume", "available": False, "reason": "omp binary not found"}
    if not session_id:
        return {"backend": "omp-resume", "available": True, "binary": omp_bin, "lease": "unknown", "note": "Pass --session-id to check lease"}

    rc, out, err = run_cmd([omp_bin, "session", "lease", "--json", "--", session_id], timeout=5)
    if rc != 0:
        return {
            "backend": "omp-resume",
            "available": False,
            "binary": omp_bin,
            "lease": "unknown",
            "reason": (err or out or "omp session lease check failed").strip(),
        }
    try:
        data = json.loads(out.strip())
    except json.JSONDecodeError:
        return {"backend": "omp-resume", "available": False, "binary": omp_bin, "lease": "unknown", "reason": out.strip()}

    held = [str(x) for x in data.get("held", [])]
    if session_id in held:
        return {
            "backend": "omp-resume",
            "available": False,
            "blocked_by_lease": True,
            "binary": omp_bin,
            "lease": "held",
            "reason": "Session lease is held by an active omp TUI; use herdr/tern/terminal-app or close the TUI first to avoid forking.",
        }
    return {"backend": "omp-resume", "available": True, "binary": omp_bin, "lease": "free"}


def omp_resume_send(omp_bin: str, session_id: str, text: str, cwd: Optional[str] = None, allow_fork: bool = False) -> Dict[str, Any]:
    if not session_id:
        return {"ok": False, "backend": "omp-resume", "error": "--session-id is required for omp-resume"}
    probe = probe_omp_resume(session_id)
    if probe.get("blocked_by_lease") and not allow_fork:
        return {"ok": False, "backend": "omp-resume", "target": session_id, "error": probe["reason"]}

    cmd = [omp_bin, "-p", "--resume", session_id]
    if cwd and os.path.isdir(cwd):
        cmd.extend(["--cwd", cwd])
    cmd.append(text)
    rc, out, err = run_cmd(cmd, timeout=300)
    if rc == 0:
        return {"ok": True, "backend": "omp-resume", "target": session_id, "method": "omp -p --resume", "stdout": out.strip()}
    return {"ok": False, "backend": "omp-resume", "target": session_id, "error": (err or out).strip()}


# ---------------------------------------------------------------------------
# Discovery & Ranking
# ---------------------------------------------------------------------------

def discover_all(session_id: Optional[str] = None, cwd: Optional[str] = None) -> Dict[str, Any]:
    state = load_state()
    probes = {
        "herdr": probe_herdr(cwd=cwd),
        "tern": probe_tern(cwd=cwd),
        "terminal-app": probe_terminal_app(),
        "omp-resume": probe_omp_resume(session_id=session_id),
        "clipboard": {"backend": "clipboard", "available": True, "candidates": [{"target": "clipboard"}]},
    }

    binding = state.get("session_bindings", {}).get(session_id or "") if session_id else None
    last_backend = state.get("last_backend")

    ranked: List[str] = []
    # 1. Explicit per-session remembered backend if still available
    if isinstance(binding, dict) and binding.get("backend") in probes:
        b = binding["backend"]
        if probes[b].get("available"):
            ranked.append(b)
    # 2. Global last-used backend (dynamic memory across runs)
    if last_backend in probes and last_backend not in ranked and probes[last_backend].get("available"):
        ranked.append(last_backend)
    # 3. Live environment preference fallback
    for b in ("herdr", "tern", "terminal-app", "omp-resume", "clipboard"):
        if b not in ranked and probes[b].get("available"):
            ranked.append(b)

    recommended_backend = ranked[0] if ranked else "clipboard"
    recommended_target = None
    ambiguous_targets = False
    cands = probes[recommended_backend].get("candidates") or []
    cand_targets = {c.get("target") for c in cands if c.get("target")}

    if isinstance(binding, dict) and binding.get("backend") == recommended_backend and binding.get("target"):
        bt = binding["target"]
        if not cand_targets or bt in cand_targets:
            recommended_target = bt

    if not recommended_target and cands:
        omp_cands = [c for c in cands if c.get("is_omp")]
        if cwd:
            cwd_omp = [c for c in omp_cands if c.get("cwd") == cwd]
            if len(cwd_omp) == 1:
                recommended_target = cwd_omp[0].get("target")
            elif len(cwd_omp) > 1:
                ambiguous_targets = True
                recommended_target = cwd_omp[0].get("target")
        if not recommended_target:
            if len(omp_cands) == 1:
                recommended_target = omp_cands[0].get("target")
            elif len(omp_cands) > 1:
                if state.get("last_backend") == recommended_backend and state.get("last_target") in {c.get("target") for c in omp_cands}:
                    recommended_target = state["last_target"]
                else:
                    ambiguous_targets = True
                    recommended_target = omp_cands[0].get("target")
            elif state.get("last_backend") == recommended_backend and state.get("last_target") in cand_targets:
                recommended_target = state["last_target"]
            else:
                if len(cands) > 1:
                    ambiguous_targets = True
                recommended_target = cands[0].get("target")

    return {
        "state_file": str(get_state_file()),
        "remembered_last_backend": last_backend,
        "remembered_last_target": state.get("last_target"),
        "session_binding": binding,
        "recommended_backend": recommended_backend,
        "recommended_target": recommended_target,
        "ambiguous_targets": ambiguous_targets,
        "available_order": ranked,
        "probes": probes,
    }


def read_spec_input(args: argparse.Namespace) -> str:
    if getattr(args, "spec_file", ""):
        return Path(args.spec_file).expanduser().read_text(encoding="utf-8")
    if getattr(args, "text", ""):
        return args.text
    if getattr(args, "stdin", False) or not sys.stdin.isatty():
        return sys.stdin.read()
    raise ValueError("Provide --spec-file, --text, or pipe text via --stdin")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-terminal OMP bridge for GeminiTranslator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_disc = sub.add_parser("discover", help="Discover active terminals/backends and show remembered default")
    p_disc.add_argument("--session-id", default="", help="Optional omp session ID")
    p_disc.add_argument("--cwd", default="", help="Optional working directory hint")
    p_disc.add_argument("--json", action="store_true", help="Output JSON")

    p_state = sub.add_parser("state", help="Inspect or update remembered backend state")
    p_state.add_argument("--set-backend", choices=SUPPORTED_BACKENDS, default="", help="Persist default backend")
    p_state.add_argument("--target", default="", help="Optional target pane/tab/session")
    p_state.add_argument("--session-id", default="", help="Optional session binding")
    p_state.add_argument("--cwd", default="", help="Optional cwd")
    p_state.add_argument("--json", action="store_true", help="Output JSON")

    p_read = sub.add_parser("read-screen", help="Capture live terminal output from an open omp pane")
    p_read.add_argument("--backend", choices=("herdr", "tern", "terminal-app"), default="", help="Backend (default: remembered/auto)")
    p_read.add_argument("--target", default="", help="Pane/block/window:tab ID")
    p_read.add_argument("--session-id", default="", help="Optional session ID for target lookup")
    p_read.add_argument("--lines", type=int, default=120, help="Trailing lines to return")

    p_send = sub.add_parser("send", help="Dispatch a confirmed spec/prompt to omp")
    p_send.add_argument("--backend", choices=SUPPORTED_BACKENDS, default="", help="Backend (default: remembered/auto)")
    p_send.add_argument("--target", default="", help="Target pane/block/window:tab/session ID")
    p_send.add_argument("--session-id", default="", help="Bound omp session ID")
    p_send.add_argument("--cwd", default="", help="Working directory hint")
    p_send.add_argument("--spec-file", default="", help="Path to file containing prompt/spec")
    p_send.add_argument("--text", default="", help="Inline prompt/spec text")
    p_send.add_argument("--stdin", action="store_true", help="Read prompt/spec from stdin")
    p_send.add_argument("--wait", action="store_true", help="Wait for completion (herdr)")
    p_send.add_argument("--timeout-ms", type=int, default=120000, help="Wait timeout ms (herdr)")
    p_send.add_argument("--no-enter", action="store_true", help="Do not press Enter after pasting (tern)")
    p_send.add_argument("--no-paste", action="store_true", help="Use handoff pointer instead of Cmd+V (terminal-app)")
    p_send.add_argument("--allow-fork", action="store_true", help="Allow omp-resume even if lease is held")
    p_send.add_argument("--force", action="store_true", help="Force send even if agent blocked (herdr)")
    p_send.add_argument("--dry-run", action="store_true", help="Resolve backend/target and print plan without sending")
    p_send.add_argument("--json", action="store_true", help="Output JSON")

    args = parser.parse_args(argv)

    if args.cmd == "state":
        if args.set_backend:
            st = record_binding(args.set_backend, args.target or None, session_id=args.session_id or None, cwd=args.cwd or None)
        else:
            st = load_state()
        if args.json:
            print(json.dumps({"state_file": str(get_state_file()), "state": st}, ensure_ascii=False, indent=2))
        else:
            print(f"State file: {get_state_file()}")
            print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "discover":
        info = discover_all(session_id=args.session_id or None, cwd=args.cwd or None)
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"Recommended: {info['recommended_backend']} (target={info['recommended_target']})")
            print(f"Remembered last: {info['remembered_last_backend']} (target={info['remembered_last_target']})")
            print(f"Available order: {', '.join(info['available_order'])}")
            for b, p in info["probes"].items():
                status = "OK" if p.get("available") else f"NO ({p.get('reason', '')})"
                print(f"- {b}: {status}")
                for c in (p.get("candidates") or [])[:5]:
                    print(f"    * target={c.get('target')} is_omp={c.get('is_omp')} title={c.get('title', c.get('name', ''))}")
        return 0

    if args.cmd == "read-screen":
        info = discover_all(session_id=args.session_id or None)
        backend = args.backend or info["recommended_backend"]
        if backend not in ("herdr", "tern", "terminal-app"):
            for alt in ("herdr", "tern", "terminal-app"):
                if info["probes"][alt].get("available"):
                    backend = alt
                    break
        if backend not in ("herdr", "tern", "terminal-app") or not info["probes"][backend].get("available"):
            print(f"No live screen-readable backend available (selected: {backend})", file=sys.stderr)
            return 2

        target = args.target or (info["recommended_target"] if backend == info["recommended_backend"] else "")
        if not target:
            cands = info["probes"][backend].get("candidates") or []
            if not cands:
                print(f"No candidates found for backend {backend}", file=sys.stderr)
                return 2
            target = str(cands[0]["target"])

        if backend == "herdr":
            ok, out = herdr_read_screen(info["probes"]["herdr"]["binary"], target, args.lines)
        elif backend == "tern":
            ok, out = tern_read_screen(info["probes"]["tern"]["binary"], target, args.lines)
        else:
            ok, out = terminal_app_read_screen(target, args.lines)

        if not ok:
            print(f"read-screen error ({backend}:{target}): {out}", file=sys.stderr)
            return 1
        print(out)
        return 0

    if args.cmd == "send":
        try:
            text = read_spec_input(args).strip()
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        if not text:
            print("ERROR: Spec text is empty.", file=sys.stderr)
            return 2

        info = discover_all(session_id=args.session_id or None, cwd=args.cwd or None)
        backend = args.backend or info["recommended_backend"]
        probe = info["probes"].get(backend, {})
        if not probe.get("available") and not (backend == "omp-resume" and args.allow_fork and probe.get("binary")):
            out_err = {
                "ok": False,
                "backend": backend,
                "error": probe.get("reason") or f"Backend '{backend}' is unavailable.",
                "available_order": info["available_order"],
            }
            print(json.dumps(out_err, ensure_ascii=False, indent=2) if args.json else out_err["error"], file=sys.stderr)
            return 2

        target = args.target
        if not target:
            if backend == info["recommended_backend"] and info.get("recommended_target"):
                target = str(info["recommended_target"])
            elif backend == "omp-resume":
                target = args.session_id
            else:
                cands = probe.get("candidates") or []
                if len(cands) > 1 and not any(c.get("is_omp") for c in cands):
                    # Ambiguous targets when none clearly identifies omp
                    payload = {"ok": False, "backend": backend, "error": "Multiple candidate targets found; specify --target.", "candidates": cands[:10]}
                    print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
                    return 2
                if cands:
                    target = str(cands[0]["target"])

        if args.dry_run:
            plan = {
                "dry_run": True,
                "backend": backend,
                "target": target,
                "session_id": args.session_id or None,
                "text_chars": len(text),
                "state_file": str(get_state_file()),
            }
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0

        if backend == "herdr":
            if not target:
                print("ERROR: No target pane/agent found in Herdr.", file=sys.stderr)
                return 2
            res = herdr_send(probe["binary"], target, text, wait=args.wait, timeout_ms=args.timeout_ms, force=args.force)
        elif backend == "tern":
            if not target:
                print("ERROR: No target block found in Tern.", file=sys.stderr)
                return 2
            res = tern_send(probe["binary"], target, text, press_enter=not args.no_enter)
        elif backend == "terminal-app":
            if not target:
                print("ERROR: No target tab found in Terminal.app.", file=sys.stderr)
                return 2
            res = terminal_app_send(target, text, session_id=args.session_id or None, prefer_paste=not args.no_paste)
        elif backend == "omp-resume":
            res = omp_resume_send(probe["binary"], target or args.session_id, text, cwd=args.cwd or None, allow_fork=args.allow_fork)
        else:
            handoff_path = write_handoff_file(text, session_id=args.session_id or None)
            copied, detail = copy_to_clipboard(text)
            res = {
                "ok": True,
                "backend": "clipboard",
                "target": "clipboard",
                "clipboard_copied": copied,
                "clipboard_detail": detail,
                "handoff_file": str(handoff_path),
            }

        if res.get("ok"):
            record_binding(backend, target, session_id=args.session_id or None, cwd=args.cwd or None)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            if res.get("ok"):
                print(f"Dispatched via {backend} -> {target} ({res.get('method', 'ok')})")
                if res.get("handoff_file"):
                    print(f"Handoff file: {res['handoff_file']}")
                if res.get("stdout"):
                    print(res["stdout"])
            else:
                print(f"ERROR ({backend}): {res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

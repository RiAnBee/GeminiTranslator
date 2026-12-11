#!/usr/bin/env python3
"""Discover, read and dispatch to Codex CLI. Desktop-origin threads are read-only."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
import tempfile
import time
from pathlib import Path

from bridge_state import get_handoffs_dir, get_state_file, mapping, record_scoped_binding, scoped_state
from codex_hydrate import resolve_session
from codex_runtime import (GUI_TEXT, UUID_RE, get_codex_home, probe_ownership,
                           process_identity, run_command, same_cwd, scan_cli_processes)
from executor_runtime import caller_pids, caller_ttys
from omp_bridge import HERDR_PANE_ID, TERMINAL_LIST_SCRIPT, copy_to_clipboard, read_spec_input, resolve_bin
import orca_backend

LIVE = ("herdr", "tern", "terminal-app", "orca")
HEADLESS = "codex-exec-resume"
BACKENDS = LIVE + (HEADLESS, "clipboard")


def decoded(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def result_object(text):
    data = mapping(decoded(text))
    return mapping(data.get("result", data))


def rows_from(text, key):
    data = decoded(text)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    rows = result_object(text).get(key)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def unavailable(reason, binary=None):
    return {"available": False, "reason": reason, "binary": binary, "candidates": []}


def pane_probe(binary, candidates):
    if not candidates:
        return unavailable("No foreground Codex CLI pane found.", binary)
    return {"available": True, "binary": binary, "candidates": candidates}


def codex_foreground_filter():
    callers = caller_pids()

    def identity(row):
        proc = process_identity(row)
        return proc if proc and proc["pid"] and not row.get("caller") and int(proc["pid"]) not in callers else None

    return identity


def make_candidate(target, row, proc, cwd, **extra):
    title = str(row.get("terminal_title_stripped") or row.get("title") or row.get("terminal_title") or "")
    pcwd = str(proc.get("cwd") or row.get("foreground_cwd") or row.get("cwd") or "")
    return {"target": target, "title": title, "cwd": pcwd, "pid": proc.get("pid"),
            "launch_thread_id": proc.get("launch_thread_id", ""), "session_id": "",
            "is_codex": True, "score": 10 + (5 if same_cwd(pcwd, cwd) else 0)
            + int(bool(re.search(r"\bcodex\b", title, re.I))), **extra}


def herdr_session_id(row):
    session = mapping(row.get("agent_session") or row.get("session"))
    for value in (row.get("agent_session_id"), row.get("session_id"), session.get("session_id"), session.get("id")):
        if isinstance(value, str) and UUID_RE.fullmatch(value):
            return value.lower()
    return ""


def herdr_foreground(binary, target, identify=process_identity):
    rc, raw, _ = run_command([binary, "pane", "process-info", "--pane", target], timeout=3)
    if rc:
        return None
    info = result_object(raw)
    rows = mapping(info.get("process_info", info)).get("foreground_processes") or []
    return next((p for row in rows if (p := identify(mapping(row))) is not None and not p["remote"]), None)


def probe_herdr(cwd, explicit=False):
    if not explicit and os.environ.get("HERDR_ENV") != "1":
        return unavailable("HERDR_ENV != 1; specify --backend herdr to use an external Herdr socket.")
    binary = resolve_bin("herdr", [str(Path.home() / ".local/bin/herdr")])
    if not binary:
        return unavailable("herdr binary not found.")
    ra, agents, ea = run_command([binary, "agent", "list"])
    rp, panes, ep = run_command([binary, "pane", "list"])
    if ra and rp:
        return unavailable((ea or ep).strip() or "Herdr socket unavailable.", binary)
    agent_rows = {str(a.get("pane_id")): a for a in rows_from(agents, "agents")} if not ra else {}
    pane_rows = {str(p.get("pane_id")): p for p in rows_from(panes, "panes")} if not rp else {}
    identify = codex_foreground_filter()
    candidates = []
    for pane_id in dict.fromkeys([*agent_rows, *pane_rows]):
        if not re.fullmatch(HERDR_PANE_ID, pane_id) or pane_id == os.environ.get("HERDR_PANE_ID"):
            continue
        agent = agent_rows.get(pane_id, {})
        pane = {**agent, **pane_rows.get(pane_id, {})}
        kind = str(agent.get("agent") or pane.get("agent") or "").casefold()
        tracked = bool(agent and kind == "codex")
        if (kind and kind != "codex") or GUI_TEXT.search(str(pane.get("title") or pane.get("terminal_title") or "")):
            continue
        proc = herdr_foreground(binary, pane_id, identify=identify)
        if proc is None:
            continue
        candidates.append(make_candidate(pane_id, pane, proc, cwd,
                                         name=agent.get("name"), tracked=tracked,
                                         status=str(pane.get("agent_status") or pane.get("status") or pane.get("state") or ""),
                                         session_id=herdr_session_id(pane)))
    return pane_probe(binary, candidates)


def tern_blocks(node, session=""):
    if isinstance(node, list):
        for child in node:
            yield from tern_blocks(child, session)
    elif isinstance(node, dict):
        if "tabs" in node:
            session = str(node.get("name") or node.get("id") or session)
        containers = ("sessions", "windows", "tabs", "panes", "blocks", "children", "detached")
        if any(key in node for key in containers):
            for key in containers:
                yield from tern_blocks(node.get(key), session)
        else:
            target = node.get("block_id") or node.get("pane_id") or node.get("id")
            if target is not None:
                yield session, str(target), node


def tern_foreground(binary, target, identify=process_identity):
    rc, out, _ = run_command([binary, "process", target, "--json"], timeout=3)
    if rc:
        return None
    proc = identify(mapping(result_object(out).get("foreground")))
    return proc if proc and not proc["remote"] else None


def probe_tern(cwd):
    binary = resolve_bin("tern", ["/Applications/Tern.app/Contents/MacOS/tern"])
    if not binary:
        return unavailable("tern binary not found.")
    rc, raw, err = run_command([binary, "ls", "--json"])
    data = decoded(raw)
    if rc or data is None:
        return unavailable(err.strip() or "tern ls did not return JSON.", binary)
    callers = {str(value) for value in (os.environ.get("TERN_PANE"), mapping(data).get("caller_pane")) if value is not None}
    identify = codex_foreground_filter()
    candidates = []
    for session, target, row in tern_blocks(data):
        qualified = f"{session}/{target}" if session else target
        exited = row.get("exited")
        if (target.startswith("-") or target in callers or qualified in callers or row.get("caller")
                or row.get("live") is False or (exited is not None and exited is not False)
                or GUI_TEXT.search(f"{row.get('program', '')} {row.get('title', '')}")):
            continue
        proc = tern_foreground(binary, target, identify=identify)
        if proc:
            candidates.append(make_candidate(target, row, proc, cwd, qualified_target=qualified))
    return pane_probe(binary, candidates)


def probe_terminal(cwd, processes):
    if sys.platform != "darwin":
        return unavailable("Terminal.app is macOS only.")
    callers = caller_ttys() if processes else set()
    by_tty = {p["tty"]: p for p in processes if p["foreground"] and not p["remote"] and p["tty"] not in callers}
    if not by_tty:
        return unavailable("No local foreground Codex CLI TTY found.")
    osa = resolve_bin("osascript")
    if not osa:
        return unavailable("osascript not found.")
    rc, out, err = run_command([osa, "-e", TERMINAL_LIST_SCRIPT], timeout=4)
    if rc or out.strip() == "NOT_RUNNING":
        return unavailable(err.strip() or "Terminal.app is not running.", osa)
    candidates = []
    for line in out.splitlines():
        fields = line.split("\t", 6)
        if len(fields) != 7:
            continue
        window, tab, _, _, tty, names, title = fields
        proc = by_tty.get(tty.removeprefix("/dev/"))
        if proc and window.isdecimal() and tab.isdecimal() and not GUI_TEXT.search(names):
            candidates.append(make_candidate(f"{window}:{tab}", {"title": title}, proc, cwd, tty=tty))
    return pane_probe(osa, candidates)


def saved_state(home):
    return scoped_state("codex_cli", home)


def record_binding(home, backend, target, session_id, cwd):
    record_scoped_binding("codex_cli", home, backend, target, session_id, cwd)
    return saved_state(home)


def match_strength(candidate, session_id, cwd):
    reported = candidate["session_id"]
    if session_id and reported:
        return 3 if reported == session_id else -1
    if session_id and candidate["launch_thread_id"] == session_id:
        return 2
    if candidate["cwd"] and cwd:
        return 1 if same_cwd(candidate["cwd"], cwd) else -1
    return 0


def matches_target(candidate, target):
    return bool(target) and target in (candidate["target"], candidate.get("name"), candidate.get("qualified_target"))


def pick_live(probes, session_id, cwd, binding, order, *, backend=None, target=None):
    choices = []
    for name in (backend,) if backend else order:
        for c in probes.get(name, {}).get("candidates", []):
            strength = match_strength(c, session_id, cwd)
            if strength >= 0 and (target is None or matches_target(c, target)):
                choices.append((name, c, strength))
    if not choices:
        return None, None, False
    if target is None:
        strongest = max(c[2] for c in choices)
        choices = [c for c in choices if c[2] == strongest]
        for name, c, _ in choices:
            if binding.get("backend") == name and matches_target(c, binding.get("target")):
                return name, c, False
    if len(choices) > 1:
        return None, None, True
    name, c, _ = choices[0]
    return name, c, False


def headless_block(ownership, live_related=False, allow_conflict=False):
    lock = ownership["writer_lock"]["status"]
    if lock != "free":
        return f"Codex native writer lock is {lock}; do not start another writer."
    status = ownership["process_status"]
    if status == "unknown":
        return "Local Codex CLI process ownership is unknown."
    if allow_conflict and ownership["live_cli"]:
        ttys = caller_ttys()
        if any(row["tty"] in ttys for row in ownership["live_cli"]):
            return "The caller's own Codex CLI may own this thread."
    if not allow_conflict and (status == "held" or live_related):
        return "A live Codex CLI may own this thread. Use the confirmed pane or close it before resuming."
    return ""


def discover(home, session, cwd, explicit_backend=None):
    session_id = session.get("session_id", "")
    saved = saved_state(home)
    binding = mapping(saved["session_bindings"].get(session_id))
    snapshot = scan_cli_processes()
    ownership = probe_ownership(home, session_id, cwd, snapshot=snapshot)
    eligible = not session_id or session.get("resume_eligible", False)
    probes = ({"herdr": probe_herdr(cwd, explicit_backend == "herdr"), "tern": probe_tern(cwd),
               "terminal-app": probe_terminal(cwd, snapshot[0]),
               "orca": orca_backend.probe("codex", explicit=explicit_backend == "orca", binary=resolve_bin("orca"))} if eligible else
              {name: unavailable("Selected thread is read-only.") for name in LIVE})
    for name, probe in probes.items():
        probe["backend"] = name
        probe["candidates"].sort(key=lambda candidate: candidate.get("score", 0), reverse=True)
    live_order = list(dict.fromkeys(b for b in (binding.get("backend"), saved.get("last_backend"), *LIVE) if b in LIVE))
    name, candidate, ambiguous = None, None, False
    if eligible:
        if explicit_backend in LIVE:
            name, candidate, ambiguous = pick_live(probes, session_id, cwd, binding, live_order, backend=explicit_backend)
        if not name and not ambiguous:
            name, candidate, ambiguous = pick_live(probes, session_id, cwd, binding, live_order)
    live_related = bool(session_id and any(match_strength(c, session_id, cwd) >= 0 for b in LIVE for c in probes[b]["candidates"]))
    codex = resolve_bin("codex", [str(Path.home() / ".local/bin/codex")])
    if not codex:
        resume = unavailable("codex binary not found.")
    elif not session_id or not eligible:
        resume = unavailable("An active-store Codex CLI thread UUID is required.", codex)
    elif reason := headless_block(ownership, live_related):
        resume = unavailable(reason, codex)
    else:
        resume = {"available": True, "binary": codex, "candidates": [{"target": session_id}]}
    probes[HEADLESS] = {"backend": HEADLESS, **resume}
    probes["clipboard"] = ({"backend": "clipboard", "available": True, "candidates": [{"target": "clipboard"}]}
                           if eligible else {"backend": "clipboard", **unavailable("Selected thread is read-only.")})
    available = [b for b in live_order if eligible and any(match_strength(c, session_id, cwd) >= 0 for c in probes[b]["candidates"])]
    if resume["available"]:
        available.append(HEADLESS)
    if eligible:
        available.append("clipboard")
    recommended = name or (available[0] if available and not ambiguous else None)
    return {"state_file": str(get_state_file()), "codex_home": str(home), "session_id": session_id or None,
            "resume_eligible": session.get("resume_eligible"),
            "session_origin": session.get("origin_kind"), "ownership": ownership, "session_binding": binding or None,
            "remembered_last_backend": saved.get("last_backend"), "remembered_last_target": saved.get("last_target"),
            "live_order": live_order, "live_related": live_related, "available_order": available,
            "recommended_backend": recommended, "recommended_target": candidate["target"] if candidate else (
                session_id if recommended == HEADLESS else "clipboard" if recommended == "clipboard" else None),
            "ambiguous_targets": ambiguous, "probes": probes}


def handoff_file(text, session_id, executor="codex"):
    directory = get_handoffs_dir().resolve()
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", session_id or "spec")[:80]
    fd, name = tempfile.mkstemp(dir=directory, prefix=f"{executor}-{slug}-", suffix=".md")
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(text)
    return Path(name)


def pointer_text(path):
    if any(ord(c) < 32 or ord(c) == 127 for c in str(path)):
        raise ValueError("Handoff path must contain no control characters.")
    return f"Read the confirmed GeminiTranslator spec at {shlex.quote(str(path))} and follow its requirements."


def error_result(message, **fields):
    return {"ok": False, "error": message, **fields}


def command_result(rc, out, err, method, **fields):
    if rc:
        return error_result((err or out).strip() or f"{method} failed ({rc}).", **fields)
    return {"ok": True, "method": method, "stdout": out.strip(), **fields}


def paste_then_enter(paste, enter, method, no_enter, still_foreground):
    rc, out, err = run_command(paste, timeout=10)
    if rc:
        return command_result(rc, out, err, method, delivery_unknown=True)
    if no_enter:
        return {"ok": True, "method": method, "submitted": False}
    time.sleep(0.12)
    if not still_foreground():
        return error_result("Paste was sent but the foreground process changed; Enter was not sent.",
                            paste_delivered=True, submitted=False)
    rc, out, err = run_command(enter)
    return command_result(rc, out, err, method + " + Enter",
                          **({"paste_delivered": True, "delivery_unknown": True} if rc else {"submitted": True}))


def same_process(probe, binary, candidate):
    current = probe(binary, candidate["target"], identify=codex_foreground_filter())
    return bool(current and current["pid"] and current["pid"] == candidate["pid"])


def herdr_send(binary, candidate, text, args):
    target = candidate["target"]
    tracked = candidate["tracked"]
    status = candidate["status"].casefold()
    if tracked:
        rc, out, _ = run_command([binary, "agent", "get", target])
        if rc:
            return error_result("Herdr lost the selected agent. Discover again before sending.")
        agent = result_object(out)
        agent = mapping(agent.get("agent", agent))
        status = str(agent.get("agent_status") or agent.get("status") or agent.get("state") or status).casefold()
        current_session = herdr_session_id(agent)
        if (agent.get("agent") or agent.get("kind")) != "codex" or (
                candidate["session_id"] and current_session != candidate["session_id"]):
            return error_result("Herdr agent or thread changed. Discover again before sending.")
    if status == "blocked" and not args.force:
        return error_result("Herdr agent is blocked; resolve the dialog before sending (manual override: --force).")
    if not same_process(herdr_foreground, binary, candidate):
        return error_result("Foreground Herdr Codex CLI process changed. Discover again before sending.")
    if tracked and not args.no_enter and status != "blocked":
        command = [binary, "agent", "prompt", target, text]
        if args.wait:
            command += ["--wait", "--timeout", str(args.timeout_ms)]
        rc, out, err = run_command(command, timeout=args.timeout_ms / 1000 + 5 if args.wait else 15)
        return command_result(rc, out, err, "herdr agent prompt", **({"delivery_unknown": True} if rc else {"submitted": True}))
    if args.wait:
        return error_result("--wait requires a tracked Herdr agent and normal submission.")
    return paste_then_enter([binary, "pane", "send-text", target, text],
                            [binary, "pane", "send-keys", target, "Enter"], "herdr pane send-text",
                            args.no_enter, lambda: same_process(herdr_foreground, binary, candidate))


TERMINAL_TARGET = '''
on run argv
    set wid to (item 1 of argv) as integer
    set tid to (item 2 of argv) as integer
    set expectedTTY to item 3 of argv
    if application id "com.apple.Terminal" is not running then error "Terminal is no longer running."
    tell application id "com.apple.Terminal"
        set t to tab tid of window id wid
        if (tty of t) is not expectedTTY then error "Selected tab changed. Discover again."
        ACTION
    end tell
    AFTER
end run
'''
TERMINAL_SELECTED = '''
    tell application id "com.apple.Terminal"
        if (id of front window) is not wid then error "Selected Terminal window changed."
        if (tty of selected tab of front window) is not expectedTTY then error "Selected Terminal tab changed."
    end tell
'''
TERMINAL_KEY = '''
    tell application "System Events"
        if (bundle identifier of (first application process whose frontmost is true)) is not "com.apple.Terminal" then error "Terminal is no longer frontmost."
        KEY_ACTION
    end tell
'''


def terminal_call(binary, candidate, action, after="", values=()):
    window, tab = candidate["target"].split(":")
    script = TERMINAL_TARGET.replace("ACTION", action).replace("AFTER", after)
    return run_command([binary, "-e", script, window, tab, candidate["tty"], *values], timeout=7)


def terminal_foreground(candidate):
    current, _ = scan_cli_processes()
    return any(p["pid"] == candidate["pid"] and p["foreground"] and not p["remote"]
               and p["tty"] == candidate["tty"].removeprefix("/dev/") for p in current)


def terminal_send(binary, candidate, text, session_id, args, still_foreground=None, write_handoff=handoff_file):
    still_foreground = still_foreground or (lambda: terminal_foreground(candidate))
    if not still_foreground():
        return error_result("Foreground CLI process changed; rediscover before sending.")
    if not args.no_paste:
        allowed, result, _ = run_command([binary, "-e", 'tell application "System Events" to return UI elements enabled'], timeout=4)
        if allowed == 0 and result.strip().lower() == "true" and copy_to_clipboard(text)[0]:
            if not still_foreground():
                return error_result("Foreground CLI process changed; only the clipboard was updated.")
            rc, out, err = terminal_call(binary, candidate,
                                         'set selected of t to true\n        set index of window id wid to 1\n        activate',
                                         TERMINAL_SELECTED + TERMINAL_KEY.replace("KEY_ACTION", 'keystroke "v" using command down'))
            if rc != 0 and not re.search(r"\(1002\)\s*$", err):  # Accessibility rejected the single keystroke before delivery.
                return command_result(rc, out, err, "pbcopy + Cmd+V", delivery_unknown=True)
            if rc == 0:
                if args.no_enter:
                    return {"ok": True, "method": "pbcopy + Cmd+V", "submitted": False}
                time.sleep(0.15)
                if not still_foreground():
                    return error_result("Paste was sent but the foreground process changed; Return was not sent.",
                                        paste_delivered=True, submitted=False)
                rc, out, err = terminal_call(binary, candidate, "", TERMINAL_SELECTED + TERMINAL_KEY.replace("KEY_ACTION", "key code 36"))
                return command_result(rc, out, err, "pbcopy + Cmd+V + Return",
                                      **({"paste_delivered": True, "delivery_unknown": True} if rc else {"submitted": True}))
    path = write_handoff(text, session_id)
    fields = {"handoff_file": str(path)}
    if args.no_enter:
        return error_result("Paste is unavailable; --no-enter does not permit sending a handoff pointer.", **fields)
    if not still_foreground():
        return error_result("Foreground CLI process changed; use the handoff file or rediscover.", **fields)
    rc, out, err = terminal_call(binary, candidate, "do script (item 4 of argv) in t", values=(pointer_text(path),))
    return command_result(rc, out, err, "Terminal.app handoff file pointer", **fields,
                          **({"delivery_unknown": True} if rc else {"submitted": True}))


def read_screen(backend, binary, candidate, lines):
    target = candidate["target"]
    if backend == "orca":
        return orca_backend.read_screen("codex", binary, target, lines=lines)
    if backend == "herdr":
        if not same_process(herdr_foreground, binary, candidate):
            return error_result("Foreground Herdr Codex CLI changed; discover again before reading.")
        if candidate["tracked"]:
            rc, out, err = run_command([binary, "agent", "read", target, "--source", "recent-unwrapped", "--lines", str(lines)])
        else:
            rc, out, err = run_command([binary, "pane", "read", target, "--source", "recent-unwrapped", "--lines", str(lines), "--raw"])
    elif backend == "tern":
        if not same_process(tern_foreground, binary, candidate):
            return error_result("Foreground Tern Codex CLI changed; discover again before reading.")
        rc, out, err = run_command([binary, "capture", target, "--surfaces"])
    else:
        if not terminal_foreground(candidate):
            return error_result("Foreground Codex CLI process changed; discover again before reading.")
        rc, out, err = terminal_call(binary, candidate, "return contents of t")
        if not rc and not terminal_foreground(candidate):
            return error_result("Foreground Codex CLI process changed during screen capture.")
    if rc:
        return command_result(rc, out, err, "read-screen")
    return {"ok": True, "screen": "\n".join(out.splitlines()[-lines:])}


def dispatch(backend, binary, candidate, text, home, session_id, cwd, args):
    if args.wait and backend not in {"herdr", "orca"}:
        return 2, error_result("--wait is available only for tracked Herdr agents or Orca --wait-submit.")
    if backend == HEADLESS:
        ownership = probe_ownership(home, session_id, cwd)
        if reason := headless_block(ownership, allow_conflict=args.allow_conflict or args.force):
            return 2, error_result(reason, ownership=ownership)
        rc, out, err = run_command([binary, "exec", "resume", session_id, "-"], text=text, timeout=None,
                                   cwd=cwd or None, env={**os.environ, "CODEX_HOME": str(home)})
        return int(bool(rc)), command_result(rc, out, err, "codex exec resume", live_tui=False,
                                             note="Headless execution is not displayed in a TUI.")
    if backend == "clipboard":
        path = handoff_file(text, session_id)
        copied, detail = copy_to_clipboard(text)
        return 0, {"ok": True, "method": "clipboard" if copied else "manual handoff", "submitted": False,
                   "clipboard_copied": copied, "clipboard_detail": detail, "handoff_file": str(path)}
    if backend == "orca":
        if args.no_enter:
            return 2, error_result("Orca prompt sends require Enter; --no-enter is unsupported.", delivery_status="not_sent")
        wait_seconds = (args.timeout_ms + 999) // 1000 if args.wait else 0
        result = orca_backend.send("codex", binary, candidate["target"], text, wait_seconds=wait_seconds)
        return int(not result["ok"]), result
    if backend == "terminal-app":
        result = terminal_send(binary, candidate, text, session_id, args)
        return int(not result["ok"]), result
    handoff = {}
    if len(text.encode("utf-8")) > 120_000 or text.startswith("-"):
        path = handoff_file(text, session_id)
        handoff = {"handoff_file": str(path)}
        text = pointer_text(path)
    if backend == "herdr":
        result = herdr_send(binary, candidate, text, args)
    else:
        target = candidate["target"]
        still_foreground = lambda: same_process(tern_foreground, binary, candidate)
        if not still_foreground():
            return 2, error_result("Foreground Tern Codex CLI process changed. Discover again before sending.", **handoff)
        result = paste_then_enter([binary, "send", target, "paste", text],
                                  [binary, "send", target, "keys", "Enter"], "tern send paste", args.no_enter, still_foreground)
    return int(not result["ok"]), {**result, **handoff}


def emit(args, result, status=0):
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif status:
        print(result["error"], file=sys.stderr)
        if result.get("handoff_file"):
            print(f"Handoff: {result['handoff_file']}", file=sys.stderr)
    elif args.cmd == "read-screen":
        print(result["screen"])
    elif args.cmd == "discover":
        print(f"Recommended: {result['recommended_backend']} (target={result['recommended_target']})")
        for backend, probe in result["probes"].items():
            targets = ", ".join(c["target"] for c in probe["candidates"])
            print(f"- {backend}: {targets or probe.get('reason', '')}")
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return status


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in ("discover", "state", "read-screen", "send"):
        p = sub.add_parser(command)
        p.add_argument("--cwd", default="")
        p.add_argument("--codex-home")
        p.add_argument("--session-id", default="")
        p.add_argument("--json", action="store_true")
        if command == "state":
            p.add_argument("--set-backend", choices=BACKENDS)
        else:
            p.add_argument("--backend", choices=LIVE if command == "read-screen" else BACKENDS)
        if command != "discover":
            p.add_argument("--target")
        if command == "read-screen":
            p.add_argument("--lines", type=positive_int, default=120)
        if command == "send":
            inputs = p.add_mutually_exclusive_group()
            inputs.add_argument("--stdin", action="store_true")
            inputs.add_argument("--spec-file")
            inputs.add_argument("--text")
            p.add_argument("--wait", action="store_true")
            p.add_argument("--timeout-ms", type=positive_int, default=120000)
            p.add_argument("--no-enter", action="store_true")
            p.add_argument("--no-paste", action="store_true")
            p.add_argument("--allow-conflict", action="store_true")
            p.add_argument("--force", action="store_true")
            p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    home = get_codex_home(args.codex_home)
    warnings = []
    session = {}
    sid = args.session_id
    if args.cmd == "state":
        if sid and not UUID_RE.fullmatch(sid):
            return emit(args, error_result("--session-id must be a full Codex CLI thread UUID for state."), 2)
        try:
            saved = record_binding(home, args.set_backend, args.target, sid.lower(), args.cwd) if args.set_backend else saved_state(home)
        except OSError as exc:
            return emit(args, error_result(str(exc)), 1)
        return emit(args, {"state_file": str(get_state_file()), "codex_home": str(home), "state": saved})
    if args.backend == HEADLESS and args.cmd == "send" and not sid:
        sid = args.target or ""
    if sid:
        session, candidates, error = resolve_session(sid, home, cwd=args.cwd or None, warnings=warnings)
        if session is None:
            return emit(args, error_result(error, candidates=candidates, warnings=warnings), 2)
    cwd = session.get("cwd") or args.cwd
    if args.cmd != "discover" and session and not session["resume_eligible"]:
        return emit(args, error_result("Target is not a verified, local and unarchived Codex CLI thread; inspect it read-only.",
                                       warnings=warnings), 2)
    info = discover(home, session, cwd, args.backend)
    if args.cmd == "discover":
        return emit(args, {**info, "warnings": warnings})
    sid = info["session_id"] or ""
    probes = info["probes"]
    backend = args.backend or (None if args.target else info["recommended_backend"])
    candidate = None
    if args.cmd == "read-screen" or backend in LIVE or backend is None:
        backend, candidate, ambiguous = pick_live(probes, sid, cwd, mapping(info["session_binding"]), info["live_order"],
                                                   backend=args.backend if args.backend in LIVE else None, target=args.target)
        if candidate is None:
            message = "Multiple Codex CLI panes match; choose --backend and --target." if ambiguous else "No matching foreground Codex CLI pane; discover again."
            if not ambiguous and args.backend in LIVE and not probes[args.backend]["available"]:
                message = f"{args.backend}: {probes[args.backend]['reason']}"
            return emit(args, error_result(message), 2)
        if backend == "orca" and args.cmd in {"read-screen", "send"} and not args.target:
            return emit(args, error_result("Orca read/send requires an explicitly confirmed --target handle.",
                                           backend="orca", target=candidate["target"]), 2)
        if args.cmd == "send" and (not sid or not args.target):
            return emit(args, error_result("Confirm the CLI thread and pane, then pass --session-id and --target.",
                                           backend=backend, target=candidate["target"]), 2)
    probe = probes[backend]
    target = candidate["target"] if candidate else (sid if backend == HEADLESS else "clipboard")
    if args.cmd == "read-screen":
        output = read_screen(backend, probe["binary"], candidate, args.lines)
        return emit(args, {"backend": backend, "target": target, **output}, int(not output["ok"]))
    if backend == HEADLESS and args.backend != HEADLESS:
        return emit(args, error_result("Choose --backend codex-exec-resume explicitly for headless execution."), 2)
    if backend == HEADLESS and (not sid or not probe["binary"] or (args.target and args.target.lower() != sid and args.session_id)):
        return emit(args, error_result("Headless resume requires one unambiguous Codex CLI thread and an installed codex binary."), 2)
    if backend == HEADLESS and (reason := headless_block(info["ownership"], info["live_related"], args.allow_conflict or args.force)):
        return emit(args, error_result(reason, backend=backend, ownership=info["ownership"]), 2)
    if backend == HEADLESS and args.no_enter:
        return emit(args, error_result("--no-enter cannot be used for headless resume."), 2)
    try:
        text = args.text if args.text is not None else read_spec_input(args)
        if not text.strip():
            raise ValueError("Spec text is empty.")
        if backend in LIVE:
            text = text.replace("\r\n", "\n")
            if any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in text):
                raise ValueError("Live terminal input may not contain control characters other than tabs and line feeds.")
        if args.dry_run:
            return emit(args, {"dry_run": True, "backend": backend, "target": target, "session_id": sid,
                               "text_chars": len(text), "state_file": str(get_state_file())})
        status, output = dispatch(backend, probe.get("binary"), candidate, text, home, sid, cwd, args)
    except (OSError, ValueError) as exc:
        return emit(args, error_result(str(exc), backend=backend, target=target), 2)
    if not status:
        try:
            record_binding(home, backend, target, sid, cwd)
        except OSError as exc:
            output["state_warning"] = f"Dispatch completed; preference could not be saved: {exc}"
    return emit(args, {"backend": backend, "target": target, **output}, status)


if __name__ == "__main__":
    raise SystemExit(main())

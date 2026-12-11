"""Terminal routing for Pi and OpenCode. Session selection and ownership belong to their hydrators."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from bridge_state import get_state_file, mapping, record_scoped_binding, scoped_state
from codex_bridge import (LIVE, command_result, decoded, error_result, handoff_file, herdr_foreground,
                          paste_then_enter, pointer_text, positive_int, result_object, rows_from,
                          terminal_call, terminal_send, tern_blocks, tern_foreground, unavailable)
from codex_runtime import run_command, same_cwd
from executor_runtime import identify, scan_processes
from omp_bridge import HERDR_PANE_ID, TERMINAL_LIST_SCRIPT, copy_to_clipboard, read_spec_input, resolve_bin
import orca_backend


def local_tui(proc):
    return bool(proc and proc["kind"] == "tui" and proc["pid"] and not (proc["remote"] or proc["caller"]))


def live_probe(binary, candidates, executor):
    if candidates:
        return {"available": True, "binary": binary, "candidates": candidates}
    return unavailable(f"No matching foreground {executor} CLI pane found.", binary)


def candidate(target, row, proc, **extra):
    return {"target": target, "pid": int(proc["pid"]), "cwd": proc["cwd"] or row.get("cwd") or "",
            "title": row.get("terminal_title_stripped") or row.get("title") or row.get("terminal_title") or "",
            "launch_session_id": proc["launch_session_id"], **extra}


def probe_herdr(executor, foreground, explicit=False):
    if not explicit and os.environ.get("HERDR_ENV") != "1":
        return unavailable("HERDR_ENV != 1; specify --backend herdr for a reachable external socket.")
    binary = resolve_bin("herdr", [str(Path.home() / ".local/bin/herdr")])
    if not binary:
        return unavailable("herdr binary not found.")
    ra, agents, ea = run_command([binary, "agent", "list"])
    rp, panes, ep = run_command([binary, "pane", "list"])
    if ra and rp:
        return unavailable((ea or ep).strip() or "Herdr socket unavailable.", binary)
    tracked = {row.get("pane_id"): row for row in rows_from(agents, "agents")} if not ra else {}
    listed = {row.get("pane_id"): row for row in rows_from(panes, "panes")} if not rp else {}
    caller = os.environ.get("HERDR_PANE_ID")
    candidates = []
    for pane in dict.fromkeys([*tracked, *listed]):
        if not isinstance(pane, str) or pane == caller or not re.fullmatch(HERDR_PANE_ID, pane):
            continue
        row = {**tracked.get(pane, {}), **listed.get(pane, {})}
        proc = foreground(binary, pane)
        if local_tui(proc):
            agent = tracked.get(pane, {})
            is_tracked = str(agent.get("agent") or "").casefold() == executor
            registered = (agent.get("agent_session_id") or agent.get("session_id") or "") if is_tracked else ""
            candidates.append(candidate(pane, row, proc, tracked=is_tracked, name=agent.get("name") if is_tracked else None,
                                        session_id=registered, status=agent.get("agent_status") or agent.get("status") or ""))
    return live_probe(binary, candidates, executor)


def probe_tern(executor, foreground):
    binary = resolve_bin("tern", ["/Applications/Tern.app/Contents/MacOS/tern"])
    if not binary:
        return unavailable("tern binary not found.")
    rc, raw, err = run_command([binary, "ls", "--json"])
    data = decoded(raw)
    if rc or data is None:
        return unavailable(err.strip() or "tern ls did not return JSON.", binary)
    callers = {str(value) for value in (os.environ.get("TERN_PANE"), mapping(data).get("caller_pane")) if value is not None}
    candidates = []
    for session, target, row in tern_blocks(data):
        qualified = f"{session}/{target}" if session and "/" not in target else target
        exited = row.get("exited")
        if (not target or target.startswith("-") or qualified.startswith("-") or target in callers
                or qualified in callers or row.get("caller") or row.get("live") is False
                or (exited is not None and exited is not False)):
            continue
        proc = foreground(binary, qualified)
        if local_tui(proc):
            candidates.append(candidate(qualified, row, proc, block_id=target))
    return live_probe(binary, candidates, executor)


def probe_terminal(executor, processes):
    if sys.platform != "darwin":
        return unavailable("Terminal.app is macOS only.")
    by_tty = {p["tty"]: p for p in processes if local_tui(p) and p["foreground"]}
    if not by_tty:
        return unavailable(f"No local foreground {executor} CLI TTY found.")
    binary = resolve_bin("osascript")
    if not binary:
        return unavailable("osascript not found.")
    rc, out, err = run_command([binary, "-e", TERMINAL_LIST_SCRIPT], timeout=4)
    if rc or out.strip() == "NOT_RUNNING":
        return unavailable(err.strip() or "Terminal.app is not running.", binary)
    candidates = []
    for line in out.splitlines():
        fields = line.split("\t", 6)
        if len(fields) != 7:
            continue
        window, tab, _, _, tty, _, title = fields
        proc = by_tty.get(tty.removeprefix("/dev/"))
        if proc and window.isdecimal() and tab.isdecimal():
            candidates.append(candidate(f"{window}:{tab}", {"title": title}, proc, tty=tty))
    return live_probe(binary, candidates, executor)


def target_matches(row, target):
    return bool(target) and target in (row["target"], row.get("block_id"), row.get("name"))


def match_strength(row, session, cwd):
    sid = session.get("session_id")
    reported = row.get("session_id")
    if sid and reported:
        return 3 if reported == sid else -1
    launched = row["launch_session_id"]
    if sid and launched:
        path = Path(launched).expanduser()
        if launched == sid or (session.get("session_path") and (path.is_absolute() or row["cwd"])
                               and same_cwd(Path(row["cwd"]) / path, session["session_path"])):
            return 2
        # A launch ID/path can predate a TUI's current session, but a contradictory
        # known target must not be silently replaced by a cwd-only inference.
        if not sid.startswith(launched):
            return -1
    if cwd and row["cwd"]:
        return 1 if same_cwd(row["cwd"], cwd) else -1
    return 0


def choose(probes, session, cwd, binding, *, backend=None, target=None):
    choices = [(name, row, strength) for name in ((backend,) if backend else LIVE)
               for row in probes[name]["candidates"] if not target or target_matches(row, target)
               if (strength := match_strength(row, session, cwd)) >= 0]
    if not choices:
        return None, None, False
    if not target:
        best = max(choice[2] for choice in choices)
        choices = [choice for choice in choices if choice[2] == best]
        for name, row, _ in choices:
            if name == binding.get("backend") and binding.get("target") == row["target"]:
                return name, row, False
    if len(choices) != 1:
        return None, None, True
    name, row, _ = choices[0]
    return name, row, False


@contextmanager
def resume_lock(executor):
    # Serializes this bridge's launches. Neither native client honors this lock.
    import fcntl

    path = get_state_file().with_name(f"{executor}-resume.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Bridge:
    def __init__(self, executor, hydrator, headless, prepare_headless, select_config=None):
        self.executor = executor
        self.hydrator = hydrator
        self.headless = headless
        self.prepare_headless = prepare_headless
        self.select_config = select_config

    def probes(self, processes, eligible, backend):
        # Caller ancestry is independent of a terminal's environment variables.
        caller_pids = {row["pid"] for row in processes if row["caller"]}

        def identity(row):
            proc = identify(self.executor, row)
            if local_tui(proc) and int(proc["pid"]) not in caller_pids:
                return proc
            return None

        foreground = {"herdr": partial(herdr_foreground, identify=identity),
                      "tern": partial(tern_foreground, identify=identity)}
        if not eligible:
            return {name: unavailable("Selected record is read-only.") for name in LIVE}, foreground
        return {"herdr": probe_herdr(self.executor, foreground["herdr"], backend == "herdr"),
                "tern": probe_tern(self.executor, foreground["tern"]),
                "terminal-app": probe_terminal(self.executor, processes),
                "orca": orca_backend.probe(self.executor, explicit=backend == "orca", binary=resolve_bin("orca"))}, foreground

    def discover(self, config, session, cwd, backend):
        sid = session.get("session_id")
        binding = mapping(scoped_state(self.executor, config.scope)["session_bindings"].get(sid))
        snapshot = scan_processes(self.executor)
        ownership = self.hydrator.probe_ownership(session, config, snapshot=snapshot)
        eligible = not sid or session.get("resume_eligible")
        probes, foreground = self.probes(snapshot[0], eligible, backend)
        name, row, ambiguous = choose(probes, session, cwd, binding, backend=backend if backend in LIVE else None)
        if not name and not ambiguous and backend in LIVE:
            name, row, ambiguous = choose(probes, session, cwd, binding)
        live = [name for name in LIVE if any(match_strength(row, session, cwd) >= 0 for row in probes[name]["candidates"])]
        binary = resolve_bin(self.executor, [str(Path.home() / ".local/bin" / self.executor)])
        if not sid or not eligible:
            headless = unavailable("Select a writable native session first.", binary)
        elif ownership["status"] != "free" or live:
            headless = unavailable(ownership.get("reason") if ownership["status"] != "free" else "A live CLI pane may own this session.", binary)
        elif not binary:
            headless = unavailable(f"{self.executor} binary not found.")
        else:
            headless = {"available": True, "binary": binary, "candidates": [{"target": sid}]}
        probes[self.headless] = headless
        probes["clipboard"] = {"available": True, "candidates": [{"target": "clipboard"}]}
        available = live + ([self.headless] if headless["available"] else []) + ["clipboard"]
        recommended = name or (available[0] if not ambiguous else None)
        if backend == "clipboard" or (backend == self.headless and headless["available"]):
            recommended, row, ambiguous = backend, None, False
        target = row["target"] if row else sid if recommended == self.headless else "clipboard" if recommended == "clipboard" else None
        return {"session_id": sid, "session_origin": session.get("origin_kind"), "resume_eligible": session.get("resume_eligible"),
                "ownership": ownership, "session_binding": binding or None, "scope": str(config.scope),
                "state_file": str(get_state_file()), "probes": probes, "available_order": available,
                "recommended_backend": recommended, "recommended_target": target, "ambiguous_targets": ambiguous}, foreground

    def still_foreground(self, backend, binary, row, foreground):
        if backend == "terminal-app":
            processes, warnings = scan_processes(self.executor)
            return not warnings and any(local_tui(p) and p["foreground"] and p["pid"] == row["pid"]
                                        and p["tty"] == row["tty"].removeprefix("/dev/") for p in processes)
        if backend == "herdr" and os.environ.get("HERDR_PANE_ID") == row["target"]:
            return False
        if backend == "tern" and os.environ.get("TERN_PANE") in {row.get("block_id"), row["target"]}:
            return False
        proc = foreground[backend](binary, row["target"])
        return bool(local_tui(proc) and int(proc["pid"]) == row["pid"]
                    and proc["launch_session_id"] == row["launch_session_id"])

    def read(self, backend, binary, row, args, still):
        if backend == "orca":
            return orca_backend.read_screen(self.executor, binary, row["target"], lines=args.lines)
        target = row["target"]
        if not still():
            return error_result("Foreground process changed. Discover the target again.")
        if backend == "herdr":
            argv = [binary, "pane", "read", target, "--source", "recent-unwrapped", "--lines", str(args.lines), "--raw"]
            rc, out, err = run_command(argv)
        elif backend == "tern":
            rc, out, err = run_command([binary, "capture", target, "--surfaces"])
        else:
            rc, out, err = terminal_call(binary, row, "return contents of t")
        if not rc and not still():
            return error_result("Foreground process changed during screen capture.")
        return command_result(rc, out, err, "read-screen") if rc else {"ok": True, "screen": "\n".join(out.splitlines()[-args.lines:])}

    def send_live(self, backend, binary, row, text, sid, args, still):
        if backend == "orca":
            if args.no_enter:
                return {"ok": False, "backend": "orca", "target": row["target"],
                        "delivery_status": "not_sent", "error": "Orca prompt sends require Enter; --no-enter is unsupported."}
            return orca_backend.send(self.executor, binary, row["target"], text)
        write_handoff = partial(handoff_file, executor=self.executor)
        if not still():
            return error_result("Foreground process changed. Discover the target again.")
        if backend == "terminal-app":
            if text.lstrip().startswith(("/", "!")):
                # Ensure an explicitly approved spec is not parsed as a TUI command.
                args.no_paste = True
            return terminal_send(binary, row, text, sid, args, still, write_handoff)
        fields = {}
        if len(text.encode("utf-8")) > 120_000 or text.lstrip().startswith(("-", "/", "!")):
            path = write_handoff(text, sid)
            fields["handoff_file"] = str(path)
            text = pointer_text(path)
        target = row["target"]
        if backend == "tern":
            if not still():
                return error_result("Foreground process changed. Discover the target again.", **fields)
            result = paste_then_enter([binary, "send", target, "paste", text],
                                      [binary, "send", target, "keys", "Enter"], "tern send paste", args.no_enter, still)
        else:
            if row["tracked"]:
                rc, raw, _ = run_command([binary, "agent", "get", target])
                info = result_object(raw)
                agent = mapping(info.get("agent", info))
                registered = agent.get("agent_session_id") or agent.get("session_id")
                if rc or str(agent.get("agent") or "").casefold() != self.executor or (
                        row["session_id"] and row["session_id"] != registered):
                    return error_result("Herdr agent or session changed. Discover the target again.", **fields)
                status = str(agent.get("agent_status") or agent.get("status") or row["status"])
                if status.casefold() == "blocked":
                    return error_result("Herdr agent is blocked by a dialog. Resolve it before sending.", **fields)
            if not still():
                return error_result("Foreground process changed. Discover the target again.", **fields)
            if row["tracked"] and not args.no_enter:
                rc, out, err = run_command([binary, "agent", "prompt", target, text], timeout=15)
                result = command_result(rc, out, err, "herdr agent prompt",
                                        **({"delivery_unknown": True} if rc else {"submitted": True}))
            else:
                result = paste_then_enter([binary, "pane", "send-text", target, text],
                                          [binary, "pane", "send-keys", target, "Enter"], "herdr pane send-text", args.no_enter, still)
        return {**result, **fields}

    def send_headless(self, config, session, text, binary):
        try:
            with resume_lock(self.executor):
                argv, env = self.prepare_headless(binary, config, session)
                sid = session["session_id"]
                current = session
                if key := session.get("session_path"):
                    current, _, error = self.hydrator.resolve_session(key, config, cwd=session["cwd"])
                    if (not current or current["session_id"] != sid or not same_cwd(current["cwd"], session["cwd"])
                            or not current["resume_eligible"]):
                        return 2, error_result(error or "Session identity or work directory changed.")
                ownership = self.hydrator.probe_ownership(current, config)
                if ownership["status"] != "free":
                    return 2, error_result(ownership["reason"], ownership=ownership)
                rc, out, err = run_command(argv, text=text, timeout=None, cwd=current["cwd"], env=env)
        except BlockingIOError:
            return 2, error_result("Another GeminiTranslator headless launch is in progress.")
        except ImportError:
            return 2, error_result("Headless resume needs POSIX lock and process inspection support.")
        return int(bool(rc)), command_result(rc, out, err, self.headless, live_tui=False,
                                             **({"delivery_unknown": True} if rc else {"submitted": True}))

    def main(self, argv=None):
        parser = argparse.ArgumentParser(description=f"GeminiTranslator bridge for {self.executor} CLI")
        sub = parser.add_subparsers(dest="cmd", required=True)
        backends = (*LIVE, self.headless, "clipboard")
        for command in ("discover", "state", "read-screen", "send"):
            p = sub.add_parser(command)
            self.hydrator.add_location_options(p)
            p.add_argument("--session-id", default="")
            p.add_argument("--json", action="store_true")
            if command == "state":
                p.add_argument("--set-backend", choices=backends)
            else:
                p.add_argument("--backend", choices=LIVE if command == "read-screen" else backends)
            if command != "discover":
                p.add_argument("--target")
            if command == "read-screen":
                p.add_argument("--lines", type=positive_int, default=120)
            if command == "send":
                inputs = p.add_mutually_exclusive_group()
                inputs.add_argument("--stdin", action="store_true")
                inputs.add_argument("--spec-file")
                inputs.add_argument("--text")
                p.add_argument("--no-enter", action="store_true")
                p.add_argument("--no-paste", action="store_true")
                p.add_argument("--dry-run", action="store_true")
        args = parser.parse_args(argv)
        try:
            return self.execute(args, self.hydrator.config_from_args(args))
        except (OSError, ValueError) as exc:
            return emit(args, error_result(str(exc)), 2)

    def execute(self, args, config):
        sid = args.session_id
        warnings = list(getattr(config, "warnings", ()))
        if error := getattr(config, "error", ""):
            return emit(args, error_result(error, warnings=warnings), 2)
        if args.cmd == "state":
            if args.set_backend:
                record_scoped_binding(self.executor, config.scope, args.set_backend, args.target, sid, args.cwd)
            return emit(args, {"state_file": str(get_state_file()), "scope": str(config.scope),
                               "state": scoped_state(self.executor, config.scope)})
        session = {}
        if sid:
            session, candidates, error = self.hydrator.resolve_session(sid, config, cwd=args.cwd or None, warnings=warnings)
            if not session:
                return emit(args, error_result(error, candidates=candidates, warnings=warnings), 2)
            sid = session["session_id"]
            if self.select_config:
                config = self.select_config(config, session)
        cwd = session.get("cwd") or args.cwd
        info, foreground = self.discover(config, session, cwd, args.backend)
        if args.cmd == "discover":
            return emit(args, {**info, "warnings": warnings})
        probes = info["probes"]
        backend = args.backend or (None if args.target else info["recommended_backend"])
        row = None
        if args.cmd == "read-screen" or backend in LIVE or backend is None:
            backend, row, ambiguous = choose(probes, session, cwd, mapping(info["session_binding"]),
                                              backend=args.backend if args.backend in LIVE else None, target=args.target)
            if not row:
                reason = "Multiple CLI panes match; choose --backend and --target." if ambiguous else (
                    probes.get(args.backend, {}).get("reason") or "No matching foreground CLI pane; discover again.")
                return emit(args, error_result(reason), 2)
            if backend == "orca" and args.cmd in {"read-screen", "send"} and not args.target:
                return emit(args, error_result("Orca read/send requires an explicitly confirmed --target handle.",
                                               backend="orca", target=row["target"]), 2)
            if args.cmd == "send" and not (sid and args.target):
                return emit(args, error_result("Confirm the session and pane, then pass --session-id and --target."), 2)
        probe = probes[backend]
        binary = probe.get("binary")
        target = row["target"] if row else sid if backend == self.headless else "clipboard"
        still = partial(self.still_foreground, backend, binary, row, foreground)
        if args.cmd == "read-screen":
            output = self.read(backend, binary, row, args, still)
            return emit(args, {"backend": backend, "target": target, **output}, int(not output["ok"]))
        if backend == self.headless:
            if args.backend != self.headless:
                return emit(args, error_result(f"Choose --backend {self.headless} explicitly for headless execution."), 2)
            if not probe["available"]:
                return emit(args, error_result(probe["reason"], ownership=info["ownership"]), 2)
            if args.no_enter or (args.target and args.target != sid):
                return emit(args, error_result("Headless execution requires the exact selected session and normal submission."), 2)
        text = args.text if args.text is not None else read_spec_input(args)
        if not text.strip():
            raise ValueError("Spec text is empty.")
        if backend in LIVE:
            text = text.replace("\r\n", "\n")
            if any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in text):
                raise ValueError("Live terminal input may not contain control characters other than tabs and line feeds.")
        if args.dry_run:
            return emit(args, {"dry_run": True, "backend": backend, "target": target, "session_id": sid, "text_chars": len(text)})
        if backend == self.headless:
            status, output = self.send_headless(config, session, text, binary)
        elif backend == "clipboard":
            path = handoff_file(text, sid, self.executor)
            copied, detail = copy_to_clipboard(text)
            status, output = 0, {"ok": True, "submitted": False, "method": "clipboard" if copied else "manual handoff",
                                 "clipboard_copied": copied, "clipboard_detail": detail, "handoff_file": str(path)}
        else:
            output = self.send_live(backend, binary, row, text, sid, args, still)
            status = int(not output["ok"])
        if not status:
            try:
                record_scoped_binding(self.executor, config.scope, backend, target, sid, cwd)
            except OSError as exc:
                output["state_warning"] = f"Delivery finished but preferences could not be saved: {exc}"
        return emit(args, {"backend": backend, "target": target, **output}, status)


def emit(args, output, status=0):
    if args.json or (not status and args.cmd != "read-screen"):
        print(json.dumps(output, indent=2, ensure_ascii=False))
    elif status:
        print(output["error"], file=sys.stderr)
        if "handoff_file" in output:
            print(f"Handoff: {output['handoff_file']}", file=sys.stderr)
    else:
        print(output["screen"])
    return status

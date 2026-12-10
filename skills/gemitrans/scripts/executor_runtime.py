"""Read-only local executable, TTY and caller identification for terminal bridges."""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

from codex_runtime import argv_of, run_command

RUNTIMES = {"node", "nodejs", "bun"}
PI_ENTRY = re.compile(r"(?:^|/)@earendil-works/pi-coding-agent/dist/(?:bundle/)?(?:cli|rpc-entry)\.js$")
OC_ENTRY = re.compile(r"(?:^|/)@opencode/cli/bin/opencode2?\.cjs$")
OC_NATIVE = re.compile(r"\.?opencode(?:2|-node|2-node)?(?:\.exe)?$")
OC_DESKTOP = re.compile(r"(?:^|/)(?:opencode(?:[ _-](?:dev|beta|desktop))?\.app"
                        r"|ai\.opencode(?:\.desktop\.(?:dev|beta))?)(?:[/\\]|$)", re.I)
OC_COMMANDS = set("acp api auth debug login machine mcp models pair plugin reload run service session stats uninstall update upgrade".split())
PI_COMMANDS = {"install", "remove", "uninstall", "update", "list", "config", "auth", "mcp"}
PI_VALUE_FLAGS = set("--agent-dir --provider --api-key --model --thinking --transport --system-prompt "
                     "--append-system-prompt --session --session-id --session-dir --fork --models --tools "
                     "--extension -e --skill --prompt-template --theme --mode".split())
OC_VALUE_FLAGS = set("--server -s --session -p --prompt -m --model --agent --replay-limit".split())
NO_TTY = {"?", "??", "-"}


def name_of(executable):
    return Path(str(executable)).name.lower()


def launcher(executor, executable):
    name = name_of(executable)
    if executor == "opencode":
        if OC_DESKTOP.search(executable) or Path(executable).name in {"OpenCode.exe", "OpenCode Dev.exe", "OpenCode Beta.exe"}:
            return "desktop"
        return "cli" if OC_NATIVE.fullmatch(name) else None
    if executor == "pi" and (name == "pi-rpc" or name == "pi-rpc.exe"):
        return "rpc"
    return "cli" if name in {executor, executor + ".exe"} else None


def identify(executor, row):
    """Identify a CLI by executable/entrypoint, never by window title or raw substring."""
    name = str(row.get("name") or row.get("program") or "")
    argv = argv_of(row.get("argv") or row.get("cmdline") or row.get("command"))
    if not argv:
        return None
    command = argv[0]
    app = launcher(executor, name) or launcher(executor, command)
    if executor == "opencode" and launcher(executor, command) == "desktop":
        app = "desktop"
    rpc_entry = app == "rpc"
    if not app and name_of(command) in RUNTIMES and len(argv) > 1:
        entry = argv[1]
        if (executor == "pi" and PI_ENTRY.search(entry) or executor == "opencode" and OC_ENTRY.search(entry)
                or launcher(executor, entry)):
            app = launcher(executor, entry) or "cli"
            rpc_entry = app == "rpc" or (executor == "pi" and name_of(entry) == "rpc-entry.js")
            argv = argv[1:]
    if not app:
        return None
    positionals = []
    launch_id = ""
    remote = False
    kind = "cli" if rpc_entry else "tui"
    if app == "desktop":
        kind = "desktop"
    else:
        values = OC_VALUE_FLAGS if executor == "opencode" else PI_VALUE_FLAGS
        i = 1
        while i < len(argv):
            arg = argv[i]
            if arg == "--":
                positionals.extend(argv[i + 1:])
                break
            flag, equal, value = arg.partition("=")
            if flag in values and not equal and i + 1 < len(argv):
                i += 1
                value = argv[i]
            if flag in {"-h", "--help", "--version", "-V"} or (
                    executor == "pi" and flag in {"-v", "--list-models", "--export"}):
                kind = "cli"
            if executor == "opencode":
                if flag == "--server":
                    remote = True  # An explicit endpoint does not prove which DB it owns.
                if flag in {"-s", "--session"}:
                    launch_id = value
            else:
                if flag in {"-p", "--print"} or (executor == "pi" and flag == "--mode" and value in {"rpc", "json"}):
                    kind = "cli"
                if executor == "pi" and flag in {"--session", "--session-id"}:
                    launch_id = value
                elif executor == "omp" and flag in {"--resume", "--session"}:
                    if equal or flag in values:
                        launch_id = value
                    elif i + 1 < len(argv) and not argv[i + 1].startswith("-"):
                        i += 1
                        launch_id = argv[i]
            if not arg.startswith("-"):
                positionals.append(arg)
            i += 1
        first = positionals[0] if positionals else ""
        if executor == "pi" and first in PI_COMMANDS or executor == "omp" and first == "session":
            kind = "cli"
        elif executor == "opencode":
            if first == "serve":
                kind = "server"
            elif first in OC_COMMANDS or first in {"attach", "web"}:  # Older clients are not v2 local TUI targets.
                kind = "cli"
    pid = str(row.get("pid"))
    return {"kind": kind, "pid": int(pid) if pid.isdecimal() else None, "cwd": str(row.get("cwd") or ""),
            "launch_session_id": launch_id, "remote": remote, "caller": bool(row.get("caller"))}


def process_table():
    rc, text, err = run_command(["ps", "-axww", "-o", "pid=,ppid=,pgid=,tpgid=,tty=,comm="])
    rows = {}
    if not rc:
        for line in text.splitlines():
            columns = line.split(maxsplit=5)
            if len(columns) != 6 or not columns[0].isdigit() or not columns[1].isdigit():
                continue
            pid, parent, group, foreground, tty, executable = columns
            tty = "" if tty in NO_TTY else tty.removeprefix("/dev/")
            rows[int(pid)] = (int(parent), group == foreground and bool(tty), tty, executable)
    warning = f"Local process inventory unavailable: {err.strip() or 'ps gave no usable ancestry'}" if os.getpid() not in rows else ""
    return rows, warning


def caller_processes(rows):
    ancestors, ttys = set(), set()
    pid = os.getpid()
    while pid in rows and pid not in ancestors:
        ancestors.add(pid)
        pid, _, tty, _ = rows[pid]
        if tty:
            ttys.add(tty)
    return ancestors, ttys


def caller_ttys():
    return caller_processes(process_table()[0])[1]


def caller_pids():
    return caller_processes(process_table()[0])[0]


def populate_cwds(rows):
    if sys.platform.startswith("linux"):
        for row in rows:
            try:
                row["cwd"] = os.readlink(f"/proc/{row['pid']}/cwd")
            except OSError:
                pass
    elif rows and (lsof := shutil.which("lsof")):
        by_pid = {str(row["pid"]): row for row in rows}
        rc, out, _ = run_command([lsof, "-nP", "-a", "-p", ",".join(by_pid), "-d", "cwd", "-Fpn"])
        pid = ""
        for line in out.splitlines():
            if line.startswith("p"):
                pid = line[1:]
            elif line.startswith("n") and pid in by_pid:
                by_pid[pid]["cwd"] = line[1:]


def scan_processes(executor):
    """Conservatively inventory all local possible writers, including non-TTY server/RPC jobs."""
    rows, warning = process_table()
    if warning:
        return [], [warning]
    ancestors, caller_devices = caller_processes(rows)
    suspects = {pid for pid, (_, _, _, exe) in rows.items()
                if launcher(executor, exe) or name_of(exe) in RUNTIMES}
    if not suspects:
        return [], []
    rc, raw, _ = run_command(["ps", "-ww", "-p", ",".join(map(str, sorted(suspects))), "-o", "pid=,args="])
    warnings = []
    processes = []
    for line in raw.splitlines():
        fields = line.split(maxsplit=1)
        if len(fields) != 2 or not fields[0].isdigit() or int(fields[0]) not in suspects:
            continue
        pid, command = int(fields[0]), fields[1]
        suspects.remove(pid)
        _, foreground, tty, exe = rows[pid]
        argv = ([exe, *(argv_of(command[len(exe):]) or command[len(exe):].split())]
                if command.startswith(exe + " ") else argv_of(command) or command.split())
        identity = identify(executor, {"name": exe, "argv": argv, "pid": pid})
        if identity:
            processes.append({**identity, "tty": tty, "foreground": foreground,
                              "caller": pid in ancestors or tty in caller_devices})
        elif name_of(exe) in RUNTIMES and (launcher_package := {
            "pi": "@earendil-works/pi-coding-agent/dist/", "opencode": "@opencode/cli/bin/",
        }.get(executor)) and launcher_package in command:
            # ps does not preserve argument boundaries, including paths containing spaces.
            warnings.append(f"A possible {executor} launcher could not be classified.")
    if rc or any(launcher(executor, rows[pid][3]) or pid in ancestors for pid in suspects):
        warnings.append(f"Some possible {executor} processes could not be identified; ownership is unknown.")
    populate_cwds(processes)
    return processes, warnings

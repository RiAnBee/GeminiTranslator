"""Read-only identification of local Codex CLI processes and thread writers."""

from __future__ import annotations

import errno
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows cannot probe Codex's POSIX writer lock this way.
    fcntl = None

UUID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
CLI_ORIGINS = {"codex-tui", "codex-cli", "codex-cli-rs", "codex-exec", "codex-exec-rs"}
NON_TUI = set("agents exec e review login logout mcp plugin app-server remote-control app completion update doctor sandbox debug apply queue archive delete migrate-rollouts migrate-nfs-db unarchive cloud exec-server features help".split())
VALUE_OPTIONS = set("-c --config -C --cd -m --model -p --profile -a --ask-for-approval -s --sandbox -i --image --enable --disable --add-dir --local-provider --remote --remote-auth-token-env".split())
CODEX_EXECUTABLE = re.compile(r"codex(?:-cli|-(?:aarch64|x86_64|arm64|x64)-[\w.-]+)?(?:\.exe)?", re.I)
GUI_TEXT = re.compile(r"codex\.app(?:[/\\]|\b)|codex[ _-]+(?:desktop|app|electron|helper)\b|\belectron\b", re.I)


def get_codex_home(override=None) -> Path:
    raw = override or os.environ.get("CODEX_HOME") or "~/.codex"
    return Path(raw).expanduser().resolve()


def origin_kind(originator, source) -> str:
    origin = str(originator or "").strip().casefold().replace("_", "-")
    if isinstance(source, str):
        try:
            source = json.loads(source)
        except ValueError:
            pass
    if isinstance(source, dict):
        source = source.get("type") or source.get("kind")
    source = str(source or "").strip().casefold().replace("_", "-")
    if GUI_TEXT.search(origin) or GUI_TEXT.search(source) or source in {"desktop", "desktop-app", "app", "gui"}:
        return "desktop"
    # Shared-daemon TUI threads reported source=vscode in Codex CLI 0.171.0.
    if origin in CLI_ORIGINS:
        return "cli"
    if "vscode" in (origin, source):
        return "desktop"
    if source in {"cli", "exec"}:
        return "cli"
    return "unknown"


def same_cwd(left, right) -> bool:
    return bool(left and right and os.path.realpath(left) == os.path.realpath(right))


def run_command(argv, *, text=None, timeout=5, cwd=None, env=None):
    try:
        p = subprocess.run(argv, input=text, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, cwd=cwd, env=env)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"{Path(argv[0]).name} timed out after {timeout}s; delivery is unknown."
    except (OSError, ValueError) as exc:
        return 1, "", str(exc)


def argv_of(value):
    if isinstance(value, list):
        return [str(arg) for arg in value]
    if not isinstance(value, str):
        return []
    try:
        return shlex.split(value)
    except ValueError:
        return []


def interactive_cli(argv, executable=""):
    """Return launch identity, not proof of which thread the TUI displays now."""
    if not argv or GUI_TEXT.search(str(executable)) or GUI_TEXT.search(argv[0]):
        return None
    binary = Path(executable or argv[0]).name
    if not CODEX_EXECUTABLE.fullmatch(binary):
        if Path(argv[0]).name not in {"node", "bun"} or len(argv) < 2 or not re.search(r"(?:^|/)@openai/codex/(?:bin/)?codex\.js$", argv[1]):
            return None
        argv = argv[1:]
    positional = []
    remote = False
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg == "--":
            positional.extend(argv[i + 1:])
            break
        if arg in {"--help", "-h", "--version", "-V"}:
            return None
        if arg.startswith("-"):
            option, equals, _ = arg.partition("=")
            remote = remote or option == "--remote"
            if not equals and option in VALUE_OPTIONS:
                i += 1
        else:
            positional.append(arg)
            if positional[0] in NON_TUI:
                return None
        i += 1
    thread = positional[1] if len(positional) > 1 and positional[0] == "resume" else ""
    return {"launch_thread_id": thread.lower() if UUID_RE.fullmatch(thread) else "", "remote": remote}


def process_identity(row):
    argv = argv_of(row.get("argv") or row.get("cmdline") or row.get("command"))
    name = str(row.get("name") or row.get("program") or "")
    launch = interactive_cli(argv, name)
    if launch is None:
        return None
    return {**launch, "pid": row.get("pid"), "cwd": str(row.get("cwd") or "")}


def scan_cli_processes():
    """Return local TUI processes and a warning if a process/cwd probe failed."""
    rc, out, err = run_command(["ps", "-axww", "-o", "pid=,pgid=,tpgid=,tty=,comm="])
    if rc:
        return [], [f"Codex CLI process inventory unavailable: {err.strip()}"]
    tty_processes = {}
    for line in out.splitlines():
        fields = line.split(maxsplit=4)
        if len(fields) != 5:
            continue
        pid, group, foreground, tty, executable = fields
        if (tty in {"?", "??", "-"} or not pid.isdigit() or GUI_TEXT.search(executable)
                or not CODEX_EXECUTABLE.fullmatch(Path(executable).name)):
            continue
        tty_processes[pid] = (group, foreground, tty.removeprefix("/dev/"), executable)
    if not tty_processes:
        return [], []
    ids = ",".join(tty_processes)
    rc, out, err = run_command(["ps", "-ww", "-p", ids, "-o", "pid=,args="])
    warnings = [f"Codex CLI arguments unavailable: {err.strip() or 'ps returned an error'}"] if rc else []
    unseen = set(tty_processes)
    processes = []
    for line in out.splitlines():
        fields = line.split(maxsplit=1)
        if len(fields) != 2 or fields[0] not in tty_processes:
            continue
        pid, command = fields
        unseen.discard(pid)
        group, foreground, tty, executable = tty_processes[pid]
        if command.startswith(executable + " "):
            tail = command[len(executable):]
            argv = [executable, *(argv_of(tail) or tail.split())]
        else:
            argv = argv_of(command) or command.split()
        info = interactive_cli(argv, executable)
        if info is not None:
            processes.append({**info, "pid": int(pid), "tty": tty, "foreground": group == foreground, "cwd": ""})
    if unseen and not warnings:
        warnings.append("Some Codex processes changed or could not be read during inventory.")
    if not processes:
        return [], warnings
    if sys.platform.startswith("linux"):
        for proc in processes:
            try:
                proc["cwd"] = os.readlink(f"/proc/{proc['pid']}/cwd")
            except OSError:
                pass
    elif lsof := shutil.which("lsof"):
        ids = ",".join(str(p["pid"]) for p in processes)
        _, out, _ = run_command([lsof, "-nP", "-a", "-p", ids, "-d", "cwd", "-Fpn"])
        paths = {}
        pid = ""
        for line in out.splitlines():
            if line.startswith("p"):
                pid = line[1:]
            elif line.startswith("n"):
                paths[pid] = line[1:]
        for proc in processes:
            proc["cwd"] = paths.get(str(proc["pid"]), "")
    return processes, warnings


def probe_writer_lock(home: Path, session_id: str):
    if not UUID_RE.fullmatch(session_id):
        return {"status": "unknown", "reason": "A thread UUID is required to check its writer lock."}
    if fcntl is None:
        return {"status": "unknown", "reason": "POSIX writer-lock probing is unavailable."}
    path = home / "thread-writer-locks" / f"{session_id.lower()}.lock"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return {"status": "free", "path": str(path)}
    except OSError as exc:
        return {"status": "unknown", "path": str(path), "reason": str(exc)}
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return {"status": "unknown", "path": str(path), "reason": "Writer lock cannot be probed as a regular POSIX file."}
        # The file can outlive its owner. Only kernel lock contention is proof.
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return {"status": "free", "path": str(path)}
    except OSError as exc:
        if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK}:
            return {"status": "held", "path": str(path)}
        return {"status": "unknown", "path": str(path), "reason": str(exc)}
    finally:
        os.close(fd)


def probe_ownership(home, session_id="", cwd="", *, snapshot=None):
    lock = probe_writer_lock(home, session_id)
    processes, warnings = scan_cli_processes() if snapshot is None else snapshot
    local = [p for p in processes if not p["remote"]]
    live = [p for p in local if (session_id and p["launch_thread_id"] == session_id) or same_cwd(p["cwd"], cwd)]
    process_status = ("unknown" if warnings or any(not p["cwd"] or not cwd for p in local if p not in live)
                      else "held" if live else "free")
    status = ("held" if "held" in (lock["status"], process_status)
              else "unknown" if "unknown" in (lock["status"], process_status) else "free")
    return {"status": status, "writer_lock": lock, "process_status": process_status,
            "live_cli": live, "warnings": warnings}

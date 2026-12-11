"""Fake terminal commands; exercise the real CLI parsers, routing and state stores."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "skills/gemitrans"
sys.path.insert(0, str(SKILL / "scripts"))

import codex_bridge
import codex_runtime
import executor_bridge
import executor_runtime
import omp_bridge
import omp_hydrate

SPEC = "Implement the reviewed spec.\n\n- Keep session identity.\n- 验证边界。\n"
CALLER = "wC:p9"
PANE = "wC:pA"


class TerminalFixture(unittest.TestCase):
    def enter(self, patch):
        value = patch.start()
        self.addCleanup(patch.stop)
        return value

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.cwd = self.root / "project"
        self.home.mkdir()
        self.cwd.mkdir()
        self.state = self.root / "state.json"
        self.env = {"HOME": str(self.home), "PATH": "", "GEMITRANS_STATE_FILE": str(self.state),
                    "GEMITRANS_HANDOFFS_DIR": str(self.root / "handoffs"),
                    "XDG_DATA_HOME": str(self.root / "data"), "XDG_STATE_HOME": str(self.root / "state")}
        self.enter(mock.patch.dict(os.environ, self.env, clear=True))
        self.enter(mock.patch.object(tempfile, "tempdir", str(self.root)))
        self.binaries = set()
        self.panes, self.agents, self.blocks = {}, {}, {}
        self.tern_caller = None
        self.terminal_tabs = []
        self.accessibility = True
        self.trace = []
        self.orca_list_data = {"result": {"terminals": []}}
        self.orca_worktree_data = {"result": {"worktrees": []}}
        self.orca_screen = ["current Orca screen"]
        self.orca_screen_source = "screen"
        self.orca_receipt = {"accepted": True, "requestId": "request-1",
                             "prompt": {"stages": ["input_accepted", "turn_started"]}}
        self.orca_send_returncode = 0
        self.orca_send_stderr = ""
        self.orca_send_timeout = False
        self.version = "2.5.1"
        self.headless_started = None
        self.before_version_reply = lambda: None
        self.on_paste = lambda: None
        self.owners = {"pi": ([], []), "opencode": ([], [])}
        self.enter(mock.patch.object(omp_hydrate, "git_root_for", return_value=str(self.cwd)))
        self.enter(mock.patch.object(executor_runtime, "process_table", return_value=(
            {os.getpid(): (0, False, "", "python3")}, "")))
        self.enter(mock.patch.object(executor_runtime, "scan_processes", side_effect=lambda name: self.owners[name]))
        self.enter(mock.patch.object(executor_bridge, "scan_processes", side_effect=lambda name: self.owners[name]))
        self.enter(mock.patch.object(codex_bridge, "scan_cli_processes", return_value=([], [])))
        self.enter(mock.patch.object(codex_runtime, "scan_cli_processes", return_value=([], [])))
        for module in (executor_bridge, codex_bridge, omp_bridge):
            self.enter(mock.patch.object(module, "resolve_bin", side_effect=self.resolve_bin))
        self.enter(mock.patch.object(codex_bridge.time, "sleep"))
        self.enter(mock.patch.object(subprocess, "run", side_effect=self.command))

    def resolve_bin(self, name, *_):
        return str(self.root / "bin" / name) if name in self.binaries else None

    def process(self, name, *flags, pid=41, cwd=None):
        return {"pid": pid, "name": Path(name).name, "argv": [name, *flags], "cwd": str(cwd or self.cwd)}

    def run_cli(self, main, *args, spec=SPEC, as_json=True):
        out, err = StringIO(), StringIO()
        argv = [*args, "--json"] if as_json else list(args)
        with redirect_stdout(out), redirect_stderr(err), mock.patch("sys.stdin", StringIO(spec)):
            rc = main(argv)
        if not as_json:
            return rc, out.getvalue(), err.getvalue()
        return rc, json.loads(out.getvalue() or err.getvalue())

    def command(self, argv, **kwargs):
        name = Path(argv[0]).name
        args = tuple(argv[1:])
        self.assertIn(name, self.binaries, f"unexpected executable: {argv}")
        self.trace.append((name, args))

        def ok(out=""):
            if not isinstance(out, str):
                out = json.dumps(out)
            return subprocess.CompletedProcess(argv, 0, out, "")
        if name == "orca":
            if args == ("terminal", "list", "--json"):
                return ok(self.orca_list_data)
            if args == ("worktree", "ps", "--json"):
                return ok(self.orca_worktree_data)
            if ("terminal", "read", "--screen") == args[:3]:
                terminal = {"tail": self.orca_screen, "status": "running"}
                if self.orca_screen_source is not None:
                    terminal["source"] = self.orca_screen_source
                return ok({"result": {"terminal": terminal}})
            if args[:2] == ("terminal", "send"):
                if self.orca_send_timeout:
                    raise subprocess.TimeoutExpired(argv, kwargs.get("timeout", 15))
                return subprocess.CompletedProcess(argv, self.orca_send_returncode,
                                                   json.dumps({"result": {"send": self.orca_receipt}}),
                                                   self.orca_send_stderr)

        if name == "herdr":
            if args == ("agent", "list"):
                return ok({"result": {"agents": list(self.agents.values())}})
            if args == ("pane", "list"):
                return ok({"result": {"panes": [{"pane_id": pane} for pane in self.panes]}})
            if args[:2] == ("pane", "process-info") and args[2] == "--pane":
                return ok({"result": {"process_info": {"foreground_processes": self.panes[args[3]]}}})
            if args[:2] == ("agent", "get"):
                return ok({"result": {"agent": self.agents[args[2]]}})
            if args[1] == "read":
                return ok("prior output\ncurrent Herdr reply\n")
            if args[:2] in (("agent", "prompt"), ("pane", "send-text"), ("pane", "send-keys")):
                if args[1] == "send-text":
                    self.on_paste()
                return ok("accepted")
        if name == "tern":
            if args == ("ls", "--json"):
                return ok({"caller_pane": self.tern_caller, "sessions": [{"name": "work", "tabs": [{
                    "blocks": [{"id": block, "live": True} for block in self.blocks],
                }]}]})
            self.assertIn(args[1].split("/")[-1], self.blocks)
            if args[0] == "process":
                return ok({"foreground": self.blocks[args[1].split("/")[-1]]})
            if args[0] == "capture":
                return ok("prior output\ncurrent Tern reply\n")
            if args[0] == "send":
                if args[2] == "paste":
                    self.on_paste()
                return ok()
        if name == "osascript":
            script = args[1]
            self.assertNotRegex(script, r'\b(?:OpenCode|Codex)\.app\b')
            if "outLines" in script:
                return ok("\n".join("\t".join(tab) for tab in self.terminal_tabs))
            if "UI elements enabled" in script:
                return ok("true" if self.accessibility else "false")
            self.assertTrue(any(args[2:5] == (row[0], row[1], row[4]) for row in self.terminal_tabs), args)
            self.assertIn("Selected tab changed", script)
            if "contents of t" in script:
                return ok("prior output\ncurrent Terminal reply\n")
            return ok()
        if name in {"pbcopy", "wl-copy"}:
            self.clipboard = kwargs["input"]
            return ok()
        if name == "omp" and args[:3] == ("session", "lease", "--json"):
            return ok({"held": [], "unknown": []})
        if name in {"pi", "opencode", "codex", "omp"}:
            if args == ("--version",):
                self.before_version_reply()
                return ok(self.version)
            self.headless_started = (name, args, kwargs)
            return ok("headless executor reply")
        raise AssertionError(f"unexpected command: {argv}")

    def sent(self, name):
        return [args for binary, args in self.trace if binary == name and
                (args[0] == "send" or len(args) > 1 and args[1] in ("prompt", "send-text", "send-keys")
                 or args[:2] == ("terminal", "send"))]

    def set_orca_terminals(self, rows, *, managed_panes=(), top_level_agents=False):
        rows = list(rows)
        host_ids = sorted({row["executionHostId"] for row in rows
                           if isinstance(row, dict) and isinstance(row.get("executionHostId"), str)
                           and row["executionHostId"]})
        self.orca_list_data = {"result": {"terminals": rows,
                                          "hostScope": {"hostIds": host_ids, "omittedHostIds": []}}}
        agents = [{"paneKey": key} for key in managed_panes]
        if top_level_agents:
            self.orca_worktree_data = {"result": {"agents": agents}}
        else:
            self.orca_worktree_data = {"result": {"worktrees": [{"id": "worktree", "agents": agents}]}}

    @staticmethod
    def orca_terminal(handle, executor, tab_id, leaf_id, *, worktree_id="worktree", cwd=None, **extra):
        return {"handle": handle, "agentIdentity": executor, "tabId": tab_id, "leafId": leaf_id,
                "worktreeId": worktree_id, "worktreePath": str(cwd) if cwd else "",
                "executionHostId": "local-host", **extra}

    def install_terminal(self, owner, *, same_harness_caller=False):
        self.enter(mock.patch.object(sys, "platform", "darwin"))
        self.binaries.update({"osascript", "pbcopy"})
        self.terminal_tabs = [("71", "2", "true", "true", "/dev/ttys005", f"zsh,{owner}", "Executor"),
                              ("72", "1", "false", "false", "/dev/ttys006", f"zsh,{owner}", "A different tab")]
        proc = executor_runtime.identify(owner, self.process(owner))
        self.owners[owner] = ([{**proc, "foreground": True, "tty": "ttys005", "caller": same_harness_caller}], [])

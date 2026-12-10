"""Offline dispatch tests with Pi's real JSONL header and native CLI contract."""

import json
import os
from pathlib import Path

import bridge_fixtures as fixture
import pi_bridge
from test_pi_hydration import SESSION, write_jsonl


class PiBridgeTests(fixture.TerminalFixture):
    def setUp(self):
        super().setUp()
        self.agent = self.home / ".pi/agent"
        self.store = self.agent / "sessions"
        self.path = write_jsonl(self.store / "--project--" / f"2026_{SESSION}.jsonl", [
            {"type": "session", "id": SESSION, "version": 3, "cwd": str(self.cwd), "timestamp": "2026-12-01T00:00:00Z"},
        ])
        self.binaries.add("pi")

    def cli(self, command, *args, sid=SESSION):
        return self.run_cli(pi_bridge.main, command, "--cwd", str(self.cwd), "--session-id", sid, *args)

    def test_herdr_tracked_dispatch_excludes_caller_and_omp(self):
        os.environ.update(HERDR_ENV="1", HERDR_PANE_ID=fixture.CALLER)
        self.binaries.add("herdr")
        self.panes = {fixture.CALLER: [self.process("pi", pid=90)], fixture.PANE: [self.process("pi")],
                      "wC:pB": [self.process("omp", pid=42)]}
        self.agents = {pane: {"pane_id": pane, "agent": "pi", "agent_session_id": SESSION, "agent_status": "idle"}
                       for pane in (fixture.CALLER, fixture.PANE)}
        rc, report = self.cli("discover")
        self.assertEqual((rc, report["recommended_backend"], report["recommended_target"]), (0, "herdr", fixture.PANE))
        self.assertEqual([row["target"] for row in report["probes"]["herdr"]["candidates"]], [fixture.PANE])
        rc, report = self.cli("send", "--backend", "herdr", "--target", fixture.CALLER, "--stdin")
        self.assertEqual(rc, 2, report)
        rc, report = self.cli("send", "--backend", "herdr", "--target", fixture.PANE, "--stdin")
        self.assertEqual((rc, report["submitted"]), (0, True))
        self.assertEqual(self.sent("herdr"), [("agent", "prompt", fixture.PANE, fixture.SPEC)])

    def test_external_herdr_without_hooks_captures_and_pastes_to_foreground(self):
        self.binaries.add("herdr")
        self.panes[fixture.PANE] = [self.process("/opt/node", "/opt/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js",
                                                 "--session", str(self.path))]
        rc, report = self.cli("discover")
        self.assertEqual((rc, report["recommended_backend"]), (0, "pi-print"))
        self.assertFalse(any(name == "herdr" for name, _ in self.trace))
        rc, report = self.cli("discover", "--backend", "herdr")
        self.assertEqual((rc, report["recommended_target"]), (0, fixture.PANE))
        rc, screen = self.cli("read-screen", "--backend", "herdr", "--target", fixture.PANE, "--lines", "1")
        self.assertEqual((rc, screen["screen"]), (0, "current Herdr reply"))
        rc, report = self.cli("send", "--backend", "herdr", "--target", fixture.PANE, "--stdin")
        self.assertEqual((rc, report["submitted"]), (0, True))
        self.assertEqual(self.sent("herdr"), [("pane", "send-text", fixture.PANE, fixture.SPEC),
                                             ("pane", "send-keys", fixture.PANE, "Enter")])

    def test_empty_herdr_yields_to_tern_and_tern_excludes_declared_caller(self):
        os.environ.update(HERDR_ENV="1", HERDR_PANE_ID=fixture.CALLER)
        self.binaries.update({"herdr", "tern"})
        self.panes = {fixture.CALLER: [self.process("pi", pid=90)], fixture.PANE: [self.process("omp")]}
        self.blocks = {"caller": self.process("pi", pid=91), "executor": self.process("pi")}
        self.tern_caller = "work/caller"
        rc, report = self.cli("discover", "--backend", "herdr")
        self.assertEqual((rc, report["recommended_backend"], report["recommended_target"]), (0, "tern", "work/executor"))
        self.assertFalse(report["probes"]["herdr"]["candidates"])
        self.assertFalse(report["probes"]["pi-print"]["available"])
        rc, rejected = self.cli("send", "--backend", "tern", "--target", "caller", "--stdin")
        self.assertEqual(rc, 2, rejected)
        rc, screen = self.cli("read-screen", "--backend", "tern", "--target", "work/executor", "--lines", "1")
        self.assertEqual((rc, screen["screen"]), (0, "current Tern reply"))
        rc, report = self.cli("send", "--backend", "tern", "--target", "executor", "--stdin")
        self.assertEqual((rc, report["submitted"]), (0, True))
        self.assertEqual(self.sent("tern"), [("send", "work/executor", "paste", fixture.SPEC),
                                            ("send", "work/executor", "keys", "Enter")])

    def test_no_herdr_binary_and_terminal_pointer_fallback(self):
        self.install_terminal("pi")
        self.accessibility = False
        rc, report = self.cli("discover")
        self.assertEqual((rc, report["recommended_backend"], report["recommended_target"]), (0, "terminal-app", "71:2"))
        rc, screen = self.cli("read-screen", "--backend", "terminal-app", "--target", "71:2", "--lines", "1")
        self.assertEqual((rc, screen["screen"]), (0, "current Terminal reply"))
        rc, report = self.cli("send", "--backend", "terminal-app", "--target", "71:2", "--stdin")
        self.assertEqual((rc, report["submitted"]), (0, True))
        handoff = Path(report["handoff_file"])
        self.assertEqual(handoff.read_text(encoding="utf-8"), fixture.SPEC)
        pointer = next(args[-1] for name, args in self.trace if name == "osascript" and "do script" in args[1])
        self.assertIn(str(handoff), pointer)
        self.assertNotIn(fixture.SPEC, pointer)

    def test_own_terminal_and_unknown_owner_never_resume(self):
        self.install_terminal("pi", same_harness_caller=True)
        rc, report = self.cli("discover")
        self.assertEqual((rc, report["recommended_backend"], report["ownership"]["status"]), (0, "clipboard", "held"))
        self.assertFalse(any(name == "osascript" for name, _ in self.trace))
        for status, snapshot in (("held", self.owners["pi"]), ("unknown", ([], ["ps unavailable"]))):
            with self.subTest(status=status):
                self.owners["pi"] = snapshot
                rc, report = self.cli("send", "--backend", "pi-print", "--stdin")
                self.assertEqual((rc, report["ownership"]["status"]), (2, status))
                self.assertIsNone(self.headless_started)

    def test_headless_preserves_cwd_store_and_input_without_omp_env(self):
        omp = self.home / ".omp/agent"
        write_jsonl(omp / "sessions" / f"2026_{SESSION}.jsonl", [
            {"type": "session", "id": SESSION, "version": 3, "cwd": str(self.cwd)},
        ])
        os.environ["PI_CODING_AGENT_DIR"] = str(omp)
        rc, report = self.cli("send", "--stdin")
        self.assertEqual(rc, 2, report)
        self.assertIsNone(self.headless_started)
        rc, report = self.cli("send", "--backend", "pi-print", "--stdin")
        self.assertEqual((rc, report["submitted"], report["live_tui"]), (0, True, False))
        name, argv, options = self.headless_started
        self.assertEqual((name, argv), ("pi", ("-p", "--session", str(self.path), "--session-dir", str(self.store))))
        self.assertEqual(options["cwd"], str(self.cwd))
        self.assertEqual(options["input"], fixture.SPEC)
        self.assertEqual(options["env"]["PI_CODING_AGENT_DIR"], str(self.agent))
        self.assertEqual(os.environ["PI_CODING_AGENT_DIR"], str(omp))
        self.assertEqual(json.loads(self.state.read_text())["pi"][str(self.store)]["last_target"], SESSION)

    def test_pid_changes_after_paste_leave_text_unsubmitted(self):
        self.binaries.add("tern")
        self.blocks["13"] = self.process("pi")
        self.on_paste = lambda: self.blocks.update({"13": self.process("zsh", pid=42)})
        rc, report = self.cli("send", "--backend", "tern", "--target", "13", "--stdin")
        self.assertEqual((rc, report["paste_delivered"], report["submitted"]), (1, True, False))
        self.assertEqual(self.sent("tern"), [("send", "work/13", "paste", fixture.SPEC)])
        self.assertFalse(self.state.exists())

    def test_manual_handoff_when_executor_and_terminal_tools_are_missing(self):
        self.binaries.clear()
        rc, info = self.cli("discover")
        self.assertEqual((rc, info["available_order"]), (0, ["clipboard"]))
        rc, report = self.cli("send", "--backend", "clipboard", "--stdin")
        self.assertEqual((rc, report["clipboard_copied"], report["submitted"]), (0, False, False))
        file = Path(report["handoff_file"])
        self.assertEqual(file.read_text(encoding="utf-8"), fixture.SPEC)
        self.assertEqual(file.stat().st_mode & 0o077, 0)

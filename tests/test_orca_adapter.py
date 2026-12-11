"""Offline Orca CLI adapter tests using pinned JSON shapes and fake commands."""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import unittest
from unittest import mock

import bridge_fixtures as fixture
import codex_bridge
import opencode_bridge
import pi_bridge
import test_codex_adapter as codex_fixture
import test_opencode_hydration as opencode_schema
import test_pi_hydration as pi_schema
import omp_bridge
import orca_backend


# stablyai/orca@03d73f1932d9edb85841a0f37ae602948c528900:
# terminal list/read/send and worktree ps paneKey joins.
# Cross-executor sessions use the pinned synthetic schemas from their hydrator suites.
PI_SESSION = "019a1234-1111-2222-3333-444455556666"
OPENCODE_SESSION = "ses_orca100"


class OrcaAdapterTests(fixture.TerminalFixture):
    def setUp(self):
        super().setUp()
        self.binaries.add("orca")
        self.orca_bin = str(self.root / "bin" / "orca")

    def terminals(self, *executors):
        rows = []
        for index, executor in enumerate(executors, start=1):
            rows.append(self.orca_terminal(f"handle-{executor}", executor, f"tab{index}", f"leaf{index}",
                                           cwd=self.cwd))
        self.set_orca_terminals(rows)
        return rows

    def test_auto_probe_is_opt_in_and_explicit_probe_is_available(self):
        self.terminals("omp")
        before = list(self.trace)
        automatic = orca_backend.probe("omp", binary=self.orca_bin)
        self.assertFalse(automatic["available"])
        self.assertEqual(self.trace, before)

        explicit = orca_backend.probe("omp", explicit=True, binary=self.orca_bin)
        self.assertEqual([row["target"] for row in explicit["candidates"]], ["handle-omp"])
        self.assertEqual([args for name, args in self.trace if name == "orca"], [
            ("terminal", "list", "--json"), ("worktree", "ps", "--json")])

    def test_host_scope_and_worktree_ownership_must_be_verifiable(self):
        rows = self.terminals("omp")
        self.assertNotIn("connected", rows[0])
        self.assertNotIn("writable", rows[0])
        result = orca_backend.probe("omp", explicit=True, binary=self.orca_bin)
        self.assertEqual([row["target"] for row in result["candidates"]], ["handle-omp"])

        self.orca_list_data["result"].pop("hostScope")
        result = orca_backend.probe("omp", explicit=True, binary=self.orca_bin)
        self.assertFalse(result["available"])
        self.assertIn("hostScope", result["reason"])
        rows = self.terminals("omp")
        rows[0]["executionHostId"] = "uncovered-host"
        self.set_orca_terminals(rows)
        self.orca_list_data["result"]["hostScope"]["hostIds"] = ["local-host"]
        result = orca_backend.probe("omp", explicit=True, binary=self.orca_bin)
        self.assertFalse(result["available"])

        rows = self.terminals("omp")
        self.orca_list_data["result"]["hostScope"]["omittedHostIds"] = ["other-host"]
        result = orca_backend.probe("omp", explicit=True, binary=self.orca_bin)
        self.assertFalse(result["available"])
        self.assertIn("incomplete hostScope coverage", result["reason"])

        rows = self.terminals("omp")
        self.orca_worktree_data = {"result": {"worktrees": [{"id": "worktree"}]}}
        result = orca_backend.probe("omp", explicit=True, binary=self.orca_bin)
        self.assertFalse(result["available"])
        self.assertIn("ownership", result["reason"])

        self.set_orca_terminals(rows)
        self.orca_worktree_data["result"]["truncated"] = True
        result = orca_backend.probe("omp", explicit=True, binary=self.orca_bin)
        self.assertFalse(result["available"])

    def test_caller_and_managed_agent_panes_are_excluded_by_pane_key(self):
        os.environ["ORCA_TERMINAL_HANDLE"] = "caller"
        rows = [
            self.orca_terminal("caller", "omp", "tab0", "leaf0", cwd=self.cwd),
            self.orca_terminal("managed", "omp", "tab1", "leaf1", cwd=self.cwd),
            self.orca_terminal("external", "omp", "tab2", "leaf2", cwd=self.cwd),
            self.orca_terminal("different-executor", "codex", "tab3", "leaf3", cwd=self.cwd),
        ]
        self.set_orca_terminals(rows, managed_panes=("tab1:leaf1",))
        probe = orca_backend.probe("omp", binary=self.orca_bin)
        self.assertEqual([row["target"] for row in probe["candidates"]], ["external"])

        self.set_orca_terminals(rows, managed_panes=("tab1:leaf1",), top_level_agents=True)
        probe = orca_backend.probe("omp", binary=self.orca_bin)
        self.assertEqual([row["target"] for row in probe["candidates"]], ["external"])

        self.set_orca_terminals(rows, managed_panes=("tab1:leaf1",))
        self.orca_worktree_data["result"]["agents"] = []
        probe = orca_backend.probe("omp", binary=self.orca_bin)
        self.assertEqual([row["target"] for row in probe["candidates"]], ["external"])

    def test_orca_markers_without_caller_handle_fail_closed(self):
        self.terminals("omp")
        for marker in ("ORCA_PANE_KEY", "ORCA_TAB_ID", "ORCA_USER_DATA_PATH"):
            with self.subTest(marker=marker):
                self.trace.clear()
                os.environ[marker] = "present"
                result = orca_backend.probe("omp", explicit=True, binary=self.orca_bin)
                self.assertFalse(result["available"])
                self.assertIn("without a reliable ORCA_TERMINAL_HANDLE", result["reason"])
                self.assertFalse(any(name == "orca" for name, _ in self.trace))

    def test_empty_or_caller_only_orca_does_not_shadow_live_omp_backends(self):
        os.environ["ORCA_TERMINAL_HANDLE"] = "caller"
        self.set_orca_terminals([self.orca_terminal("caller", "omp", "tab0", "leaf0", cwd=self.cwd)])
        matching = {"available": True, "candidates": [{"target": "real-pane", "is_omp": True}]}
        probes = (("herdr", "probe_herdr"), ("tern", "probe_tern"), ("terminal-app", "probe_terminal_app"))
        for winner, method in probes:
            with self.subTest(winner=winner):
                with mock.patch.multiple(omp_bridge, probe_herdr=mock.DEFAULT, probe_tern=mock.DEFAULT,
                                         probe_terminal_app=mock.DEFAULT) as replacements:
                    for _, candidate_method in probes:
                        replacements[candidate_method].return_value = (
                            matching if candidate_method == method else {"available": False, "candidates": []})
                    info = omp_bridge.discover_all(cwd=str(self.cwd))
                    self.assertFalse(info["probes"]["orca"]["candidates"])
                    self.assertEqual(info["recommended_backend"], winner)

    def test_orca_prompt_receipts_and_wait_submit_are_never_retried(self):
        self.terminals("omp")
        os.environ["ORCA_TERMINAL_HANDLE"] = "caller"
        self.set_orca_terminals([self.orca_terminal("caller", "omp", "tab0", "leaf0", cwd=self.cwd),
                                 self.orca_terminal("handle-omp", "omp", "tab1", "leaf1", cwd=self.cwd)])

        cases = (
            ({"accepted": True, "requestId": "r1", "prompt": {"stages": ["input_accepted", "turn_started"]}},
             0, "turn_started"),
            ({"accepted": True, "requestId": "r2", "prompt": {"stages": ["input_accepted"]}},
             0, "input_accepted"),
            ({"accepted": True, "requestId": "r3", "prompt": {"stages": ["input_accepted"],
                                                                      "observation": "permission"}},
             1, "blocked_permission"),
            ({"accepted": True, "requestId": "r3b", "prompt": {"stages": ["input_accepted"],
                                                                       "observation": "trust"}},
             1, "blocked_permission"),
            ({"accepted": True, "requestId": "r4", "prompt": {"stages": ["input_accepted"],
                                                                      "provider": "old-host",
                                                                      "observation": "unsupported"}},
             0, "input_accepted"),
            ({"accepted": False, "refusedReason": "approval-unseen"}, 1, "blocked_permission"),
            ({"accepted": False, "refusedReason": "agent_prompt_blocked: permission menu"},
             1, "blocked_permission"),
            ({"accepted": False, "refusedReason": "terminal-not-ready"}, 1, "accepted_false"),
        )
        for receipt, expected_rc, delivery_status in cases:
            with self.subTest(delivery_status=delivery_status):
                self.trace.clear()
                self.orca_receipt = receipt
                rc, report = self.run_cli(omp_bridge.main, "send", "--backend", "orca", "--target", "handle-omp",
                                          "--text", fixture.SPEC)
                self.assertEqual(rc, expected_rc, report)
                self.assertEqual(report["delivery_status"], delivery_status)
                reads = [index for index, (name, args) in enumerate(self.trace)
                         if name == "orca" and args[:3] == ("terminal", "read", "--screen")]
                sends = [index for index, (name, args) in enumerate(self.trace)
                         if name == "orca" and args[:2] == ("terminal", "send")]
                self.assertTrue(reads and sends and reads[-1] < sends[-1])
                self.assertEqual(len(self.sent("orca")), 1)
                self.assertFalse(self.sent("herdr"))
                self.assertFalse(self.sent("tern"))

        self.trace.clear()
        self.orca_send_returncode = 23
        self.orca_send_stderr = "terminal send failed"
        rc, report = self.run_cli(omp_bridge.main, "send", "--backend", "orca", "--target", "handle-omp",
                                  "--text", fixture.SPEC)
        self.assertEqual((rc, report["delivery_status"]), (1, "accepted_false"))
        self.assertEqual(len(self.sent("orca")), 1)
        self.assertFalse(self.sent("herdr"))
        self.assertFalse(self.sent("tern"))
        self.orca_send_returncode = 0
        self.orca_send_stderr = ""

        self.trace.clear()
        self.orca_receipt = {"accepted": True, "requestId": "r3", "prompt": {"stages": ["input_accepted"]}}
        rc, report = self.run_cli(omp_bridge.main, "send", "--backend", "orca", "--target", "handle-omp",
                                  "--wait", "--timeout-ms", "4000", "--text", fixture.SPEC)
        self.assertEqual((rc, report["delivery_status"], report["delivery_uncertain"]), (0, "input_accepted", True))
        send_args = self.sent("orca")[0]
        self.assertIn(("--wait-submit", "4"), tuple(zip(send_args, send_args[1:])))
        self.assertEqual(len(self.sent("orca")), 1)

        self.trace.clear()
        self.orca_send_timeout = True
        rc, report = self.run_cli(omp_bridge.main, "send", "--backend", "orca", "--target", "handle-omp",
                                  "--text", fixture.SPEC)
        self.assertEqual((rc, report["delivery_status"], report["delivery_uncertain"]), (1, "timeout", True))
        self.assertEqual(len(self.sent("orca")), 1)
        self.assertFalse(self.sent("herdr"))
        self.assertFalse(self.sent("tern"))

    def test_permission_or_trust_screen_blocks_before_send(self):
        self.terminals("omp")
        os.environ["ORCA_TERMINAL_HANDLE"] = "caller"
        self.set_orca_terminals([self.orca_terminal("caller", "omp", "tab0", "leaf0", cwd=self.cwd),
                                 self.orca_terminal("handle-omp", "omp", "tab1", "leaf1", cwd=self.cwd)])
        self.orca_screen = ["Would you like to trust this folder?", "Allow once / reject"]

        rc, report = self.run_cli(omp_bridge.main, "send", "--backend", "orca", "--target", "handle-omp",
                                  "--text", fixture.SPEC)
        self.assertEqual((rc, report["delivery_status"], report["delivery_uncertain"]),
                         (1, "blocked_permission", False))
        self.assertFalse(self.sent("orca"))
        self.assertTrue(any(name == "orca" and args[:3] == ("terminal", "read", "--screen")
                            for name, args in self.trace))

    def test_unavailable_current_screen_blocks_before_send(self):
        self.terminals("omp")
        os.environ["ORCA_TERMINAL_HANDLE"] = "caller"
        self.set_orca_terminals([self.orca_terminal("caller", "omp", "tab0", "leaf0", cwd=self.cwd),
                                 self.orca_terminal("handle-omp", "omp", "tab1", "leaf1", cwd=self.cwd)])
        for source in ("screen-unavailable", None):
            with self.subTest(source=source):
                self.trace.clear()
                self.orca_screen_source = source
                rc, report = self.run_cli(omp_bridge.main, "send", "--backend", "orca", "--target", "handle-omp",
                                          "--text", fixture.SPEC)
                self.assertEqual((rc, report["delivery_status"]), (1, "not_sent"))
                self.assertFalse(self.sent("orca"))

    def _create_codex_session(self):
        home = self.home / ".codex"
        rollout = codex_fixture.jsonl(home / "sessions/2026/12/11" /
                                      f"rollout-2026-12-11T01-02-03-{codex_fixture.THREAD}.jsonl", [
            codex_fixture.row("session_meta", id=codex_fixture.THREAD, cwd=str(self.cwd),
                              originator="codex-tui", source="cli"),
            codex_fixture.message("user", "Existing request"),
            codex_fixture.message("assistant", "Existing answer"),
        ])
        db = home / "state_5.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("""CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, cwd TEXT, model TEXT,
                reasoning_effort TEXT, title TEXT, name TEXT, first_user_message TEXT, git_branch TEXT,
                sandbox_policy TEXT, approval_mode TEXT, originator TEXT, source TEXT, archived INTEGER,
                updated_at INTEGER, attached_thread_parent_id TEXT)""")
            conn.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                codex_fixture.THREAD, str(rollout), str(self.cwd), "gpt-6.2", "high", "Orca integration",
                "Orca integration", "Existing request", "main", '{"type":"read-only"}', "on-request",
                "codex-tui", "cli", 0, 100, None))
        codex_fixture.jsonl(home / "session_index.jsonl", [{"id": codex_fixture.THREAD}])
        return home

    def _create_pi_session(self):
        store = self.home / ".pi" / "agent" / "sessions"
        pi_schema.write_jsonl(store / "--project--" / f"2026_{PI_SESSION}.jsonl", [
            {"type": "session", "id": PI_SESSION, "version": 3, "cwd": str(self.cwd),
              "timestamp": "2026-12-11T00:00:00Z"},
        ])
        return store

    def _create_opencode_session(self):
        db = Path(os.environ["XDG_DATA_HOME"]) / "opencode" / "opencode.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.executescript(opencode_schema.PROJECT_SQL + opencode_schema.SESSION_SQL +
                               opencode_schema.MESSAGE_SQL + opencode_schema.PART_SQL + opencode_schema.INBOX_SQL)
            conn.execute("INSERT INTO project (id,worktree,time_created,time_updated,sandboxes) VALUES (?,?,?,?,?)",
                         ("project", str(self.cwd), 1, 1, "[]"))
            opencode_schema.db_session(conn, OPENCODE_SESSION, self.cwd, 100, title="Orca integration")
        return db

    def test_all_four_executor_bridges_discover_read_send_and_persist_binding(self):
        self.binaries.update({"orca", "omp", "codex", "pi", "opencode"})
        handles = {name: f"handle-{name}" for name in ("omp", "codex", "pi", "opencode")}
        rows = [self.orca_terminal(handle, name, f"tab-{name}", f"leaf-{name}", cwd=self.cwd)
                for name, handle in handles.items()]
        self.set_orca_terminals(rows)
        codex_home = self._create_codex_session()
        pi_store = self._create_pi_session()
        opencode_db = self._create_opencode_session()
        sessions = {"omp": "omp-orca-session", "codex": codex_fixture.THREAD,
                    "pi": PI_SESSION, "opencode": OPENCODE_SESSION}
        commands = {"omp": (omp_bridge.main, ("--cwd", str(self.cwd))),
                    "codex": (codex_bridge.main, ("--codex-home", str(codex_home), "--cwd", str(self.cwd))),
                    "pi": (pi_bridge.main, ("--cwd", str(self.cwd))),
                    "opencode": (opencode_bridge.main, ("--cwd", str(self.cwd)))}

        for executor in ("omp", "codex", "pi", "opencode"):
            with self.subTest(executor=executor):
                main, options = commands[executor]
                sid, target = sessions[executor], handles[executor]
                rc, discovered = self.run_cli(main, "discover", *options, "--session-id", sid, "--backend", "orca")
                self.assertEqual((rc, discovered["recommended_backend"], discovered["recommended_target"]),
                                 (0, "orca", target), discovered)
                rc, screen = self.run_cli(main, "read-screen", *options, "--session-id", sid,
                                          "--backend", "orca", "--target", target)
                self.assertEqual((rc, screen["backend"], screen["screen"]), (0, "orca", "current Orca screen"), screen)
                rc, sent = self.run_cli(main, "send", *options, "--session-id", sid, "--backend", "orca",
                                        "--target", target, "--text", fixture.SPEC)
                self.assertEqual((rc, sent["backend"], sent["delivery_status"], sent["target"]),
                                 (0, "orca", "turn_started", target), sent)
                for other in ("herdr", "tern", "terminal-app"):
                    self.assertFalse(self.sent(other))

                self.trace.clear()
                self.orca_receipt = {"accepted": True, "requestId": "uncertain",
                                     "prompt": {"stages": ["input_accepted"]}}
                rc, uncertain = self.run_cli(main, "send", *options, "--session-id", sid, "--backend", "orca",
                                             "--target", target, "--text", fixture.SPEC)
                self.assertEqual((rc, uncertain["delivery_status"], uncertain["delivery_uncertain"]),
                                 (0, "input_accepted", True), uncertain)
                self.assertEqual(len(self.sent("orca")), 1)
                for other in ("herdr", "tern", "terminal-app"):
                    self.assertFalse(self.sent(other))
                self.orca_receipt = {"accepted": True, "requestId": "request-1",
                                     "prompt": {"stages": ["input_accepted", "turn_started"]}}

        saved = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(saved["session_bindings"][sessions["omp"]]["backend"], "orca")
        self.assertEqual(saved["session_bindings"][sessions["omp"]]["target"], handles["omp"])
        self.assertEqual(saved["codex_cli"][str(codex_home)]["session_bindings"][sessions["codex"]]["backend"], "orca")
        self.assertEqual(saved["pi"][str(pi_store)]["session_bindings"][sessions["pi"]]["target"], handles["pi"])
        self.assertEqual(saved["opencode"][str(opencode_db.resolve())]["session_bindings"][sessions["opencode"]]["target"],
                         handles["opencode"])

    def test_read_and_send_require_explicit_orca_target(self):
        self.terminals("omp")
        for command in ("read-screen", "send"):
            with self.subTest(command=command):
                args = [command, "--backend", "orca"]
                if command == "send":
                    args.extend(("--text", fixture.SPEC))
                rc, report = self.run_cli(omp_bridge.main, *args)
                self.assertEqual(rc, 2, report)
                self.assertIn("--target", report["error"])
        self.assertFalse(self.sent("orca"))


if __name__ == "__main__":
    unittest.main()

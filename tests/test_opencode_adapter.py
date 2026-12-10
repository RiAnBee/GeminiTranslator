"""OpenCode v2.5.1 bridge tests with a real fixture DB and no client installation."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

import bridge_fixtures as fixture
import opencode_bridge
import test_opencode_hydration as schema

SESSION = schema.MAIN


class OpenCodeBridgeTests(fixture.TerminalFixture):
    def setUp(self):
        super().setUp()
        self.data = self.root / "data" / "opencode"
        self.data.mkdir(parents=True)
        self.db = self.data / "opencode.db"
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.executescript(schema.PROJECT_SQL + schema.SESSION_SQL + schema.MESSAGE_SQL + schema.PART_SQL + schema.INBOX_SQL)
            conn.execute("INSERT INTO project (id,worktree,time_created,time_updated,sandboxes) VALUES (?,?,?,?,?)",
                         ("project", str(self.cwd), 1, 1, "[]"))
            schema.db_session(conn, SESSION, self.cwd, 100, title="Correct CLI thread")
        self.binaries.add("opencode")

    def cli(self, command, *args, sid=SESSION):
        return self.run_cli(opencode_bridge.main, command, "--cwd", str(self.cwd), "--session-id", sid, *args)

    def test_untracked_herdr_external_socket_and_non_cli_exclusion(self):
        self.binaries.add("herdr")
        os.environ["HERDR_PANE_ID"] = fixture.CALLER
        self.panes = {fixture.CALLER: [self.process("opencode", "mini", pid=99)],
                      fixture.PANE: [self.process("opencode", "mini", "-s", SESSION)],
                      "wC:pB": [self.process("/Applications/OpenCode.app/Contents/MacOS/OpenCode")],
                      "wC:pC": [self.process("opencode", "serve")],
                      "wC:pD": [self.process("opencode", "--server", "http://127.0.0.1:4")],
                      "wC:pE": [self.process("opencode", "run", "-s", SESSION)]}
        rc, report = self.cli("discover", "--backend", "herdr")
        self.assertEqual((rc, report["recommended_target"]), (0, fixture.PANE))
        self.assertEqual([row["target"] for row in report["probes"]["herdr"]["candidates"]], [fixture.PANE])
        rc, output = self.cli("read-screen", "--backend", "herdr", "--target", fixture.PANE, "--lines", "1")
        self.assertEqual((rc, output["screen"]), (0, "current Herdr reply"))
        rc, output = self.cli("send", "--backend", "herdr", "--target", fixture.PANE, "--stdin")
        self.assertEqual((rc, output["submitted"]), (0, True))
        self.assertEqual(self.sent("herdr"), [("pane", "send-text", fixture.PANE, fixture.SPEC),
                                             ("pane", "send-keys", fixture.PANE, "Enter")])

    def test_empty_herdr_and_absent_herdr_both_yield_to_local_tern(self):
        os.environ.update(HERDR_ENV="1", HERDR_PANE_ID=fixture.CALLER)
        self.binaries.update({"herdr", "tern"})
        self.panes[fixture.CALLER] = [self.process("opencode", pid=98)]
        self.blocks = {"self": self.process("opencode", pid=97), "ready": self.process("opencode", "mini"),
                       "gui": self.process("/Applications/OpenCode.app/Contents/MacOS/OpenCode")}
        os.environ["TERN_PANE"] = "work/self"
        for installed in (True, False):
            with self.subTest(herdr_installed=installed):
                if not installed:
                    self.binaries.remove("herdr")
                rc, info = self.cli("discover")
                self.assertEqual((rc, info["recommended_backend"], info["recommended_target"]), (0, "tern", "work/ready"))
                self.assertFalse(info["probes"]["herdr"]["candidates"])
        rc, output = self.cli("read-screen", "--backend", "tern", "--target", "ready", "--lines", "1")
        self.assertEqual((rc, output["screen"]), (0, "current Tern reply"))
        rc, output = self.cli("send", "--backend", "tern", "--target", "ready", "--stdin")
        self.assertEqual((rc, output["submitted"]), (0, True))
        self.assertEqual(self.sent("tern"), [("send", "work/ready", "paste", fixture.SPEC),
                                            ("send", "work/ready", "keys", "Enter")])

    def test_terminal_app_pastes_only_in_verified_terminal_cli_tab(self):
        self.install_terminal("opencode")
        rc, screen = self.cli("read-screen", "--backend", "terminal-app", "--target", "71:2", "--lines", "1")
        self.assertEqual((rc, screen["screen"]), (0, "current Terminal reply"))
        rc, output = self.cli("send", "--backend", "terminal-app", "--target", "71:2", "--stdin")
        self.assertEqual((rc, output["submitted"], self.clipboard), (0, True, fixture.SPEC))
        scripts = [args[1] for name, args in self.trace if name == "osascript"]
        self.assertEqual(sum('keystroke "v"' in script for script in scripts), 1)
        self.assertEqual(sum("key code 36" in script for script in scripts), 1)
        rc, error = self.cli("send", "--backend", "terminal-app", "--target", "72:1", "--stdin")
        self.assertEqual(rc, 2, error)

    def test_desktop_process_and_export_never_get_live_or_headless_dispatch(self):
        self.binaries.add("tern")
        self.blocks["desktop"] = self.process("/Applications/OpenCode.app/Contents/MacOS/OpenCode")
        self.owners["opencode"] = ([{"kind": "desktop", "pid": 17, "caller": False, "remote": False}], [])
        rc, report = self.cli("discover")
        self.assertEqual((rc, report["ownership"]["status"], report["recommended_backend"]), (0, "held", "clipboard"))
        self.assertEqual(report["session_origin"], "shared-store/unknown-client")
        for backend, extras in (("tern", ("--target", "desktop")), ("opencode-run", ())):
            rc, report = self.cli("send", "--backend", backend, *extras, "--stdin")
            self.assertEqual(rc, 2, report)
        self.assertIsNone(self.headless_started)
        self.assertFalse(self.sent("tern"))
        export = self.root / "export.json"
        export.write_text(json.dumps({"info": {"id": SESSION, "directory": str(self.cwd)}, "messages": []}))
        rc, report = self.cli("discover", sid=str(export))
        self.assertEqual((rc, report["session_origin"], report["resume_eligible"]), (0, "export-read-only", False))

    def test_standalone_uses_real_session_and_selected_db_but_not_auto_permissions(self):
        db = self.data / "another profile.db"
        self.db.replace(db)
        rc, report = self.cli("send", "--backend", "opencode-run", "--stdin", sid=str(db))
        self.assertEqual((rc, report["submitted"], report["live_tui"]), (0, True, False))
        name, args, options = self.headless_started
        self.assertEqual((name, args), ("opencode", ("run", "--standalone", "--session", SESSION)))
        self.assertEqual(options["env"]["OPENCODE_DB"], str(db))
        self.assertEqual((options["cwd"], options["input"]), (str(self.cwd), fixture.SPEC))
        self.assertEqual(json.loads(self.state.read_text())["opencode"][str(db)]["last_target"], SESSION)

    def test_service_and_busy_db_are_never_started_with_another_writer(self):
        service = self.root / "state" / "opencode" / "service.json"
        service.parent.mkdir(parents=True)
        service.write_text(json.dumps({"pid": os.getpid(), "url": "http://127.0.0.1:4123", "password": "fixture"}))
        rc, report = self.cli("send", "--backend", "opencode-run", "--stdin")
        self.assertEqual((rc, report["ownership"]["registrations"][0]["status"]), (2, "live"))
        self.assertNotIn("password", json.dumps(report))
        service.unlink()
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE session_v2 SET time_busy = 2, time_idle = 1 WHERE id = ?", (SESSION,))
        rc, report = self.cli("send", "--backend", "opencode-run", "--stdin")
        self.assertEqual((rc, report["ownership"]["database"]["busy_sessions"]), (2, [SESSION]))
        self.assertIsNone(self.headless_started)

    def test_version_and_underlying_session_are_rechecked_before_launch(self):
        self.version = "1.4.9"
        rc, report = self.cli("send", "--backend", "opencode-run", "--stdin")
        self.assertEqual(rc, 2, report)
        self.assertIn("2.5.x", report["error"])
        self.version = "2.5.1"

        def remove_session():
            with closing(sqlite3.connect(self.db)) as conn, conn:
                conn.execute("DELETE FROM session_v2 WHERE id = ?", (SESSION,))

        self.before_version_reply = remove_session
        rc, report = self.cli("send", "--backend", "opencode-run", "--stdin")
        self.assertEqual((rc, report["ownership"]["status"]), (2, "unknown"))
        self.assertIn("no longer exists", report["error"])
        self.assertIsNone(self.headless_started)

    def test_clipboard_is_not_submission(self):
        self.binaries.update({"pbcopy", "wl-copy"})
        rc, report = self.cli("send", "--backend", "clipboard", "--stdin")
        self.assertEqual((rc, report["clipboard_copied"], report["submitted"]), (0, True, False))
        self.assertEqual(self.clipboard, fixture.SPEC)
        self.assertEqual(Path(report["handoff_file"]).read_text(encoding="utf-8"), fixture.SPEC)

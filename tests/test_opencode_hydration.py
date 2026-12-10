"""Offline OpenCode hydration tests using pinned upstream SQLite/export shapes."""

from __future__ import annotations

import argparse
import contextlib
import errno
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/gemitrans/scripts"))

import codex_hydrate
import executor_runtime
import omp_hydrate
import opencode_hydrate as hydrate


MAIN = "ses_alpha100"
SECOND = "ses_alpha200"
CHILD = "ses_child100"
SUBDIR = "ses_subdir100"
SIBLING = "ses_sibling100"
ARCHIVED = "ses_archived100"

# OpenCode v2.5.1 d98c6c183c72d0f9aa66108721b2a27c04936df2:
# packages/core/src/database/schema.gen.ts:224-239,292-371 and session/sql.ts:28-153.
# In particular session_part has ordinal/call_id, not a synthetic id column.
PROJECT_SQL = """
CREATE TABLE project (
 id TEXT PRIMARY KEY, worktree TEXT NOT NULL, vcs TEXT, name TEXT, icon_url TEXT,
 icon_url_override TEXT, icon_color TEXT, time_created INTEGER NOT NULL,
 time_updated INTEGER NOT NULL, time_initialized INTEGER, time_active INTEGER DEFAULT 0 NOT NULL,
 time_archived INTEGER, sandboxes TEXT NOT NULL, commands TEXT
);
"""
SESSION_SQL = """
CREATE TABLE session_v2 (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL, workspace_id TEXT, parent_id TEXT,
 fork_session_id TEXT, fork_boundary TEXT, slug TEXT NOT NULL, directory TEXT NOT NULL,
 path TEXT, title TEXT, version TEXT NOT NULL, share_url TEXT, summary_additions INTEGER,
 summary_deletions INTEGER, summary_files INTEGER, summary_diffs TEXT, metadata TEXT,
 cost REAL DEFAULT 0 NOT NULL, tokens_input INTEGER DEFAULT 0 NOT NULL,
 tokens_output INTEGER DEFAULT 0 NOT NULL, tokens_reasoning INTEGER DEFAULT 0 NOT NULL,
 tokens_cache_read INTEGER DEFAULT 0 NOT NULL, tokens_cache_write INTEGER DEFAULT 0 NOT NULL,
 revert TEXT, permission TEXT, agent TEXT, model TEXT, time_created INTEGER NOT NULL,
 time_updated INTEGER NOT NULL, time_busy INTEGER, time_idle INTEGER, time_viewed INTEGER,
 idle_outcome TEXT, time_compacting INTEGER, time_archived INTEGER, time_suspended INTEGER,
 resume_attempts INTEGER DEFAULT 0 NOT NULL,
 FOREIGN KEY(project_id) REFERENCES project(id) ON DELETE CASCADE
);
"""
MESSAGE_SQL = """
CREATE TABLE session_message (
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL, type TEXT NOT NULL, seq INTEGER NOT NULL,
 time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, data TEXT NOT NULL,
 FOREIGN KEY(session_id) REFERENCES session_v2(id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX session_message_session_seq_idx ON session_message(session_id, seq);
"""
PART_SQL = """
CREATE TABLE session_part (
 message_id TEXT NOT NULL, session_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
 type TEXT NOT NULL, call_id TEXT, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL,
 data TEXT NOT NULL, PRIMARY KEY(message_id, ordinal),
 FOREIGN KEY(message_id) REFERENCES session_message(id) ON DELETE CASCADE,
 FOREIGN KEY(session_id) REFERENCES session_v2(id) ON DELETE CASCADE
);
"""
INBOX_SQL = """
CREATE TABLE session_inbox (
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL, type TEXT NOT NULL, payload TEXT NOT NULL,
 delivery TEXT NOT NULL, wake_on_restart INTEGER DEFAULT false NOT NULL,
 enqueued_seq INTEGER NOT NULL, time_created INTEGER NOT NULL,
 FOREIGN KEY(session_id) REFERENCES session_v2(id) ON DELETE CASCADE
);
"""


def run_cli(*args):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = hydrate.main([*args, "--json"])
    if stderr.getvalue():
        raise AssertionError(stderr.getvalue())
    return code, json.loads(stdout.getvalue())


def db_session(conn, sid, cwd, updated, *, title="", slug="", parent=None, archived=None,
               workspace=None, metadata=None, model=None):
    conn.execute("""INSERT INTO session_v2
        (id, project_id, workspace_id, parent_id, slug, directory, path, title, version, metadata,
         agent, model, time_created, time_updated, time_archived)
        VALUES (?, 'project', ?, ?, ?, ?, NULL, ?, '2.5.1', ?, 'build', ?, 1, ?, ?)""",
        (sid, workspace, parent, slug or sid, str(cwd), title,
         json.dumps(metadata) if metadata is not None else None,
         json.dumps(model or {"id": "model-a", "providerID": "provider-a", "variant": "default"}),
         updated, archived))


def db_message(conn, mid, sid, typ, seq, data):
    conn.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                 (mid, sid, typ, seq, seq, seq, json.dumps(data)))


def db_part(conn, mid, sid, ordinal, typ, data, call_id=None):
    conn.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                 (mid, sid, ordinal, typ, call_id, ordinal, ordinal, json.dumps(data)))


class HydrationFixture(unittest.TestCase):
    def enter(self, patch):
        value = patch.start()
        self.addCleanup(patch.stop)
        return value

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enter(mock.patch.object(tempfile, "tempdir", str(self.root)))
        self.project = self.root / "project"
        self.subdir = self.project / "nested"
        self.sibling = self.root / "sibling-worktree"
        self.other = self.root / "other"
        for path in (self.subdir, self.sibling, self.other):
            path.mkdir(parents=True)
        self.data = self.root / "data" / "opencode"
        self.data.mkdir(parents=True)
        self.db = self.data / "opencode.db"
        self.state = self.root / "state" / "opencode"
        safe_env = {"HOME": str(self.root), "PATH": "", "XDG_DATA_HOME": str(self.root / "data"),
                    "XDG_STATE_HOME": str(self.root / "state"),
                    "MAGIC_CONTEXT_DB": str(self.root / "magic.db"),
                    "CLAUDE_MEM_DB": str(self.root / "claude.db")}
        self.enter(mock.patch.dict(os.environ, safe_env, clear=True))
        self.scanner = self.enter(mock.patch.object(executor_runtime, "scan_processes", return_value=([], [])))
        self.kill = self.enter(mock.patch.object(hydrate.os, "kill"))
        self.enter(mock.patch.object(omp_hydrate, "git_root_for", side_effect=self.git_root))
        self.enter(mock.patch.object(omp_hydrate.urllib.request, "urlopen", side_effect=AssertionError("network access")))
        with self.connect(self.db) as conn:
            conn.executescript(PROJECT_SQL + SESSION_SQL + MESSAGE_SQL + PART_SQL + INBOX_SQL)
            conn.execute("INSERT INTO project (id,worktree,time_created,time_updated,sandboxes) VALUES (?,?,?,?,?)",
                         ("project", str(self.project), 1, 1, "[]"))
            db_session(conn, MAIN, self.project, 200, title="Build the adapter", slug="build-adapter")
            db_session(conn, SECOND, self.project, 100, title="Build the adapter", slug="second")
            db_session(conn, SUBDIR, self.subdir, 900, title="Nested session")
            db_session(conn, SIBLING, self.sibling, 5000, title="Sibling session")
            db_session(conn, CHILD, self.project, 10000, parent=MAIN, title="Child agent")
            db_session(conn, ARCHIVED, self.project, 20000, archived=99, title="Archived")
            # Deliberately insert in a different order from seq/ordinal.
            db_message(conn, "msg_assistant", MAIN, "assistant", 4,
                       {"model": {"id": "model-b", "providerID": "provider-b"},
                        "content": [{"type": "text", "text": "inline after split"}]})
            db_message(conn, "msg_user", MAIN, "user", 2, {"text": "first request"})
            db_message(conn, "msg_user2", MAIN, "user", 5, {"text": "second request"})
            db_message(conn, "msg_compaction", MAIN, "compaction", 6,
                       {"status": "completed", "reason": "auto", "summary": "remember this"})
            db_part(conn, "msg_assistant", MAIN, 2, "text", {"type": "text", "text": "from split"})
            db_part(conn, "msg_assistant", MAIN, 0, "reasoning", {"type": "reasoning", "text": "thinking first"})
            db_part(conn, "msg_assistant", MAIN, 1, "tool",
                    {"type": "tool", "id": "call_1", "name": "read",
                     "state": {"status": "completed", "input": {"path": "file.txt"},
                               "content": [{"type": "text", "text": "output:" + "X" * 6000}]}}, "call_1")
        self.config = hydrate.Config(self.data, self.db)

    @contextlib.contextmanager
    def connect(self, path):
        with contextlib.closing(sqlite3.connect(path)) as conn, conn:
            yield conn

    def git_root(self, path):
        value = os.path.realpath(path)
        for root in (self.project, self.sibling, self.other):
            root = str(root)
            if value == root or value.startswith(root + os.sep):
                return root
        return None

    def meta(self, sid=MAIN):
        result, _, error = hydrate.resolve_session(sid, self.config)
        self.assertFalse(error)
        return result

    def inspect(self, target=MAIN, *options):
        return run_cli("inspect", target, "--no-http", "--max-chars", "0", *options)

    def registration(self, data, name="service.json"):
        self.state.mkdir(parents=True, exist_ok=True)
        path = self.state / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path


class LocationAndResolutionTests(HydrationFixture):
    def test_database_configuration_follows_upstream_path_rules(self):
        parser = argparse.ArgumentParser()
        hydrate.add_location_options(parser)
        self.assertEqual(hydrate.config_from_args(parser.parse_args([])).scope, self.db)
        os.environ["OPENCODE_DB"] = "custom/relative.db"
        self.assertEqual(hydrate.config_from_args(parser.parse_args([])).scope, self.data / "custom/relative.db")
        os.environ["OPENCODE_DB"] = str(self.root / "absolute.db")
        self.assertEqual(hydrate.config_from_args(parser.parse_args([])).scope, self.root / "absolute.db")
        os.environ["OPENCODE_DB"] = ":memory:"
        memory = hydrate.config_from_args(parser.parse_args([]))
        self.assertTrue(memory.memory_db)
        warnings = []
        self.assertEqual(hydrate.list_sessions(memory, warnings=warnings), [])
        self.assertIn(":memory:", " ".join(warnings))
        selected = hydrate.config_from_args(parser.parse_args(["--data-dir", str(self.other), "--db", str(self.db)]))
        self.assertEqual((selected.data_dir, selected.scope, selected.memory_db), (self.other, self.db, False))

    def test_latest_exact_directory_before_worktree_and_excludes_child_archive_sibling(self):
        alias = self.root / "alias"
        alias.symlink_to(self.project, target_is_directory=True)
        code, report = run_cli("list", "--cwd", str(alias), "--limit", "20")
        self.assertEqual(code, 0)
        ids = [row["session_id"] for row in report["sessions"]]
        self.assertNotIn(SIBLING, ids)
        self.assertLess(ids.index(MAIN), ids.index(SUBDIR))
        code, report = self.inspect("latest", "--cwd", str(alias))
        self.assertEqual(code, 0)
        self.assertEqual(report["details"]["session_id"], MAIN)
        self.assertEqual(report["details"]["origin_kind"], "shared-store/unknown-client")
        self.assertTrue(report["details"]["resume_eligible"])
        self.assertIn(CHILD, [m["session_id"] for m in report["details"]["subagents"]])
        code, report = self.inspect("latest", "--cwd", str(self.other))
        self.assertEqual(code, 2)
        self.assertEqual(report["candidates"], [])

    def test_prefix_and_exact_title_collision_is_ambiguous(self):
        with self.connect(self.db) as conn:
            conn.execute("UPDATE session_v2 SET title=? WHERE id=?", ("ses_alpha1", SECOND))
        code, report = self.inspect("ses_alpha1", "--cwd", str(self.project))
        self.assertEqual(code, 2)
        self.assertEqual({row["session_id"] for row in report["candidates"]}, {MAIN, SECOND})

    def test_ambiguous_ids_titles_and_exact_slug(self):
        for query in ("ses_alpha", "Build the adapter"):
            with self.subTest(query=query):
                code, report = self.inspect(query, "--cwd", str(self.project))
                self.assertEqual(code, 2)
                self.assertIn("ambiguous", report["error"].lower())
                self.assertEqual({row["session_id"] for row in report["candidates"]}, {MAIN, SECOND})
        for query in (MAIN.upper(), "build-adapter", "nested session"):
            with self.subTest(query=query):
                code, report = self.inspect(query, "--cwd", str(self.project))
                self.assertEqual(code, 0)
                self.assertEqual(report["details"]["session_id"], SUBDIR if query == "nested session" else MAIN)

    def test_database_path_target_and_resolve_only(self):
        self.scanner.reset_mock()
        code, report = run_cli("inspect", str(self.db), "--cwd", str(self.project), "--resolve-only")
        self.assertEqual(code, 0)
        self.assertEqual(report["session"]["session_id"], MAIN)
        self.assertEqual(report["session"]["db"], str(self.db))
        self.scanner.assert_not_called()

    def test_session_cwd_override_workspace_and_bad_metadata(self):
        actual = self.project / "nested"
        with self.connect(self.db) as conn:
            conn.execute("UPDATE session_v2 SET metadata=? WHERE id=?",
                         (json.dumps({"$opencode_experimental_cwd":
                                      {"absolute": str(actual), "environment": {"id": "local"}}}), MAIN))
        meta = self.meta()
        self.assertEqual(meta["cwd"], str(actual))
        self.assertTrue(meta["resume_eligible"])
        with self.connect(self.db) as conn:
            conn.execute("UPDATE session_v2 SET workspace_id='workspace_1' WHERE id=?", (MAIN,))
        self.assertFalse(self.meta()["resume_eligible"])
        with self.connect(self.db) as conn:
            conn.execute("UPDATE session_v2 SET workspace_id=NULL, metadata='not json' WHERE id=?", (MAIN,))
        warnings = []
        meta, _, _ = hydrate.resolve_session(MAIN, self.config, warnings=warnings)
        self.assertFalse(meta["resume_eligible"])
        self.assertTrue(warnings)


class TranscriptTests(HydrationFixture):
    def test_seq_parts_inline_reasoning_compaction_model_and_folding(self):
        code, report = self.inspect()
        self.assertEqual(code, 0)
        details = report["details"]
        self.assertEqual(details["turn_count"], 2)
        self.assertEqual((details["provider"], details["model"]), ("provider-b", "model-b"))
        first = details["turns"][0]
        self.assertEqual(first["user_messages"], ["first request"])
        self.assertEqual(first["thinking"], ["thinking first"])
        self.assertEqual(first["assistant_texts"], ["from split", "inline after split"])
        self.assertEqual([event["type"] for event in first["events"]],
                         ["user", "reasoning", "tool_call", "tool_output", "assistant", "assistant"])
        self.assertIn("compacted", first["tool_events"][0]["output"])
        self.assertEqual(details["compactions"][0]["summary"], "remember this")
        code, report = self.inspect(MAIN, "--turn-range", "1:1", "--full-tools")
        self.assertEqual(code, 0)
        self.assertEqual(len(report["details"]["turns"]), 1)
        self.assertEqual(report["details"]["turns"][0]["tool_events"][0]["output"], "output:" + "X" * 6000)

    def test_json_export_v2_and_legacy_are_read_only(self):
        v2 = self.root / "export.json"
        v2.write_text(json.dumps({"info": {"id": "ses_export", "location": {"directory": str(self.project)},
                                          "title": "Export", "time": {"created": 1, "updated": 2}},
                                  "messages": [{"id": "msg_1", "type": "user", "text": "exported user"},
                                               {"id": "msg_2", "type": "assistant", "content":
                                                [{"type": "reasoning", "text": "exported reasoning"},
                                                 {"type": "text", "text": "exported answer"}]}]}), encoding="utf-8")
        code, report = self.inspect(str(v2))
        self.assertEqual(code, 0)
        self.assertEqual(report["details"]["origin_kind"], "export-read-only")
        self.assertFalse(report["details"]["resume_eligible"])
        self.assertNotEqual(report["ownership"]["status"], "free")
        self.assertEqual(report["details"]["turns"][0]["thinking"], ["exported reasoning"])
        legacy = self.root / "legacy-export.json"
        legacy.write_text(json.dumps({"info": {"id": "ses_old", "directory": str(self.project)},
                                      "messages": [{"info": {"id": "msg_old", "role": "user"},
                                                    "parts": [{"type": "text", "text": "old request"}]},
                                                   {"info": {"id": "msg_old2", "role": "assistant"},
                                                    "parts": [{"type": "text", "text": "old answer"}]}]}), encoding="utf-8")
        code, report = self.inspect(str(legacy))
        self.assertEqual(code, 0)
        turn = report["details"]["turns"][0]
        self.assertEqual((turn["user_messages"], turn["assistant_texts"]), (["old request"], ["old answer"]))

    def test_legacy_sqlite_and_early_next_sqlite(self):
        legacy = self.root / "legacy.db"
        with self.connect(legacy) as conn:
            conn.executescript(PROJECT_SQL + """
                CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT, workspace_id TEXT, parent_id TEXT,
                    slug TEXT, directory TEXT, path TEXT, title TEXT, version TEXT, model TEXT,
                    time_created INTEGER, time_updated INTEGER, time_archived INTEGER);
                CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER,
                    time_updated INTEGER, data TEXT);
                CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT,
                    time_created INTEGER, time_updated INTEGER, data TEXT);
            """)
            conn.execute("INSERT INTO project (id,worktree,time_created,time_updated,sandboxes) VALUES (?,?,?,?,?)",
                         ("project", str(self.project), 1, 1, "[]"))
            conn.execute("INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("ses_legacy", "project", None, None, "old", str(self.project), None, "Old session",
                          "1", None, 1, 2, None))
            conn.execute("INSERT INTO message VALUES (?,?,?,?,?)", ("msg_u", "ses_legacy", 1, 1, '{"role":"user"}'))
            conn.execute("INSERT INTO part VALUES (?,?,?,?,?,?)", ("prt_1", "msg_u", "ses_legacy", 1, 1,
                         json.dumps({"type": "text", "text": "legacy sqlite request"})))
        code, report = self.inspect("ses_legacy", "--db", str(legacy))
        self.assertEqual(code, 0)
        self.assertEqual(report["details"]["turns"][0]["user_messages"], ["legacy sqlite request"])
        self.assertFalse(report["details"]["resume_eligible"])
        nextdb = self.root / "opencode-next.db"
        with self.connect(nextdb) as conn:
            # v1-migration.bun.ts:139-218,826-974 uses session + session_message,
            # with assistant data.content inline and sequence order.
            conn.executescript(PROJECT_SQL + SESSION_SQL.replace("session_v2", "session")
                               + MESSAGE_SQL.replace("REFERENCES session_v2", "REFERENCES session"))
            conn.execute("INSERT INTO project (id,worktree,time_created,time_updated,sandboxes) VALUES (?,?,?,?,?)",
                         ("project", str(self.project), 1, 1, "[]"))
            conn.execute("INSERT INTO session (id,project_id,slug,directory,title,version,time_created,time_updated) VALUES (?,?,?,?,?,?,?,?)",
                         ("ses_next", "project", "next", str(self.project), "Next", "2.0", 1, 2))
            db_message(conn, "msg_next", "ses_next", "assistant", 1,
                       {"content": [{"type": "text", "text": "inline next"}]})
        code, report = self.inspect("ses_next", "--db", str(nextdb))
        self.assertEqual(code, 0)
        self.assertEqual(report["details"]["turns"][0]["assistant_texts"], ["inline next"])
        self.assertEqual(report["details"]["origin_kind"], "early-v2-read-only")
        self.assertFalse(report["details"]["resume_eligible"])

    def test_companion_memory_and_project_rules_are_hydrated_offline(self):
        (self.project / "AGENTS.md").write_text("project rules", encoding="utf-8")
        with self.connect(self.root / "magic.db") as conn:
            conn.execute("CREATE TABLE session_facts (id INTEGER PRIMARY KEY, session_id TEXT, category TEXT, content TEXT, harness TEXT)")
            conn.execute("INSERT INTO session_facts VALUES (1,?,?,?,?)", (MAIN, "decision", "Use the existing API", "opencode"))
        code, report = self.inspect()
        self.assertEqual(code, 0)
        self.assertEqual(report["magic_context"]["session_facts"][0]["content"], "Use the existing API")
        self.assertIn(str(self.project / "AGENTS.md"), report["project_docs"])


class OwnershipTests(HydrationFixture):
    def test_free_then_all_process_kinds_and_scanner_errors_block(self):
        meta = self.meta()
        self.assertEqual(hydrate.probe_ownership(meta, self.config)["status"], "free")
        for kind in ("tui", "cli", "server", "desktop"):
            with self.subTest(kind=kind):
                process = {"kind": kind, "pid": 9999, "caller": True, "cwd": str(self.other),
                           "tty": "ttys001", "foreground": True, "launch_session_id": "", "remote": True}
                status = hydrate.probe_ownership(meta, self.config, snapshot=([process], []))
                self.assertEqual(status["status"], "held")
                self.assertEqual(status["live_cli"], [process])
        status = hydrate.probe_ownership(meta, self.config, snapshot=([], ["process inventory unreadable"]))
        self.assertEqual(status["status"], "unknown")

    def test_unreadable_registration_directory_and_database_fail_closed(self):
        meta = self.meta()
        real_scandir = os.scandir
        def selective_scandir(path):
            if not isinstance(path, int) and Path(path) == self.state:
                raise PermissionError("unreadable")
            return real_scandir(path)
        with mock.patch.object(hydrate.os, "scandir", side_effect=selective_scandir):
            result = hydrate.probe_ownership(meta, self.config)
        self.assertEqual(result["status"], "unknown")
        with mock.patch.object(codex_hydrate, "open_sqlite_ro", return_value=None):
            result = hydrate.probe_ownership(meta, self.config)
        self.assertEqual(result["status"], "unknown")

    def test_service_registrations_are_pid_only_and_secrets_never_rendered(self):
        meta = self.meta()
        path = self.registration({"id": "secret-id", "pid": 12345, "version": "2.5.1",
                                  "url": "http://secret-address", "password": "secret-password"})
        status = hydrate.probe_ownership(meta, self.config)
        self.assertEqual(status["status"], "held")
        self.kill.assert_called_with(12345, 0)
        self.assertNotIn("secret-password", json.dumps(status))
        self.assertNotIn("secret-address", json.dumps(status))
        self.kill.side_effect = ProcessLookupError(errno.ESRCH, "gone")
        status = hydrate.probe_ownership(meta, self.config)
        self.assertEqual(status["status"], "free")
        self.assertEqual(status["registrations"][0]["status"], "stale")
        self.kill.side_effect = PermissionError(errno.EPERM, "denied")
        self.assertEqual(hydrate.probe_ownership(meta, self.config)["status"], "unknown")
        path.write_text("{broken", encoding="utf-8")
        self.assertEqual(hydrate.probe_ownership(meta, self.config)["status"], "unknown")

    def test_fresh_db_rechecks_busy_claims_wakes_cwd_archive_and_deletion(self):
        meta = self.meta()
        with self.connect(self.db) as conn:
            conn.execute("UPDATE session_v2 SET time_busy=20, time_idle=10 WHERE id=?", (MAIN,))
        self.assertEqual(hydrate.probe_ownership(meta, self.config)["status"], "held")
        with self.connect(self.db) as conn:
            conn.execute("UPDATE session_v2 SET time_busy=10, time_idle=20 WHERE id=?", (MAIN,))
            conn.execute("UPDATE session_v2 SET time_suspended=42 WHERE id=?", (SIBLING,))
        status = hydrate.probe_ownership(meta, self.config)
        self.assertEqual(status["status"], "held")
        self.assertIn(SIBLING, status["database"]["execution_claims"])
        with self.connect(self.db) as conn:
            conn.execute("UPDATE session_v2 SET time_suspended=NULL WHERE id=?", (SIBLING,))
            conn.execute("INSERT INTO session_inbox VALUES (?,?,?,?,?,?,?,?)",
                         ("msg_pending", SIBLING, "user", "{}", "queue", 1, 1, 1))
        status = hydrate.probe_ownership(meta, self.config)
        self.assertEqual(status["status"], "held")
        self.assertIn(SIBLING, status["database"]["restart_wakes"])
        with self.connect(self.db) as conn:
            conn.execute("DELETE FROM session_inbox")
            conn.execute("UPDATE session_v2 SET directory=? WHERE id=?", (str(self.sibling), MAIN))
        self.assertEqual(hydrate.probe_ownership(meta, self.config)["status"], "unknown")
        with self.connect(self.db) as conn:
            conn.execute("UPDATE session_v2 SET directory=?, time_archived=1 WHERE id=?", (str(self.project), MAIN))
        self.assertEqual(hydrate.probe_ownership(meta, self.config)["status"], "unknown")
        with self.connect(self.db) as conn:
            conn.execute("DELETE FROM session_v2 WHERE id=?", (MAIN,))
        status = hydrate.probe_ownership(meta, self.config)
        self.assertEqual(status["status"], "unknown")
        self.assertIn("no longer exists", status["reason"])

    def test_pending_target_inbox_blocks_even_without_restart_wake(self):
        meta = self.meta()
        with self.connect(self.db) as conn:
            conn.execute("INSERT INTO session_inbox VALUES (?,?,?,?,?,?,?,?)",
                         ("msg_pending", MAIN, "user", "{}", "queue", 0, 1, 1))
        status = hydrate.probe_ownership(meta, self.config)
        self.assertEqual(status["status"], "held")
        self.assertEqual(status["database"]["pending_inbox"], 1)

    def test_immutable_fallback_warns_and_cannot_authorize_resume(self):
        with mock.patch.object(codex_hydrate.shutil, "copyfile", side_effect=PermissionError("copy denied")):
            warnings = []
            meta, _, error = hydrate.resolve_session(MAIN, self.config, warnings=warnings)
            self.assertFalse(error)
            self.assertTrue(any("immutable" in warning for warning in warnings))
            self.assertFalse(meta["snapshot_consistent"])
            self.assertFalse(meta["resume_eligible"])
            status = hydrate.probe_ownership(meta, self.config)
            self.assertEqual(status["status"], "unknown")

    def test_wal_snapshot_reads_commits_without_changing_source_sidecars(self):
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("UPDATE session_v2 SET title='only in WAL' WHERE id=?", (MAIN,))
        conn.commit()
        paths = [self.db, Path(str(self.db) + "-wal"), Path(str(self.db) + "-shm")]
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}
        warnings = []
        meta, _, error = hydrate.resolve_session(MAIN, self.config, warnings=warnings)
        self.assertFalse(error)
        self.assertEqual(meta["title"], "only in WAL")
        self.assertTrue(meta["snapshot_consistent"])
        self.assertEqual(hydrate.probe_ownership(meta, self.config)["status"], "free")
        after = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()

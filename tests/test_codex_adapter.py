"""Offline tests for the Codex CLI adapters, with isolated sessions and terminal I/O."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/gemitrans/scripts"))

import codex_bridge as bridge
import codex_hydrate as hydrate
import codex_runtime as runtime
import omp_bridge

THREAD = "019a8c3d-1111-2222-3333-444455556666"
ARCHIVED = "019a8c3d-aaaa-bbbb-cccc-ddddeeeeffff"
DESKTOP = "019bbbbb-1111-2222-3333-444455556666"
MESSAGE = "Implement the confirmed spec.\n保留会话。\n" + "Keep this multiline input intact.\n" * 180


def row(kind, **payload):
    return {"type": kind, "timestamp": "2026-12-04T01:02:03Z", "payload": payload}


def item(kind, **payload):
    return row("response_item", type=kind, **payload)


def message(role, text):
    return item("message", role=role, content=[{"type": "input_text" if role == "user" else "output_text", "text": text}])


def jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def result(**fields):
    return 0, json.dumps({"result": fields}), ""


def cli(entry, *args, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
        rc = entry([*args, "--json"])
    if err.getvalue():
        raise AssertionError(err.getvalue())
    return rc, json.loads(out.getvalue())


class FixtureTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "codex"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.cwd = str(self.project)
        self.state = self.root / "state.json"
        self.handoffs = self.root / "handoff files"
        safe_env = {"HOME": str(self.root), "PATH": "", "CODEX_HOME": str(self.home),
                    "XDG_DATA_HOME": str(self.root / "data"), "XDG_STATE_HOME": str(self.root / "cache"),
                    "MAGIC_CONTEXT_DB": str(self.root / "context.sqlite"), "CLAUDE_MEM_DB": str(self.root / "claude.sqlite"),
                    "GEMITRANS_STATE_FILE": str(self.state), "GEMITRANS_HANDOFFS_DIR": str(self.handoffs)}
        self.enter(mock.patch.dict(os.environ, safe_env, clear=True))
        self.enter(mock.patch.object(runtime, "scan_cli_processes", return_value=([], [])))
        self.rollout = self.make_rollout(THREAD, self.cwd, source="vscode")
        self.archive = self.make_rollout(ARCHIVED, str(self.root / "old-project"), archived=True, source="cli")
        self.db = self.home / "state_5.sqlite"
        with self.connect(self.db) as conn:
            conn.executescript("""
                CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, cwd TEXT, model TEXT,
                  reasoning_effort TEXT, title TEXT, name TEXT, first_user_message TEXT, git_branch TEXT,
                  sandbox_policy TEXT, approval_mode TEXT, originator TEXT, source TEXT, archived INTEGER,
                  updated_at INTEGER, attached_thread_parent_id TEXT);
                CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT PRIMARY KEY, status TEXT);
            """)
            conn.executemany("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
                (THREAD, str(self.rollout), self.cwd, "gpt-5.4", "high", "Refactor adapter", "Live session", "Continue",
                 "main", '{"type":"read-only"}', "on-request", "codex-tui", "vscode", 0, 100, None),
                (ARCHIVED, str(self.archive), str(self.root / "old-project"), "gpt-5.4", "low", "Archived adapter", None, "Audit",
                 "main", '{"type":"read-only"}', "never", "codex-tui", "cli", 1, 200, THREAD),
            ])
            conn.execute("INSERT INTO thread_spawn_edges VALUES (?,?,?)", (THREAD, ARCHIVED, "closed"))
        jsonl(self.home / "session_index.jsonl", [{"id": THREAD, "thread_name": "Named from title index"}])

    def enter(self, patch):
        value = patch.start()
        self.addCleanup(patch.stop)
        return value

    @contextlib.contextmanager
    def connect(self, path):
        with contextlib.closing(sqlite3.connect(path)) as conn, conn:
            yield conn

    def make_rollout(self, sid, cwd, *, archived=False, source="cli", origin="codex-tui", records=None):
        base = "archived_sessions" if archived else "sessions/2026/12/04"
        path = self.home / base / f"rollout-2026-12-04T01-02-03-{sid}.jsonl"
        return jsonl(path, [row("session_meta", id=sid, cwd=cwd, originator=origin, source=source, git={"branch": "main"}),
                            *(records or [message("user", "Fixture request"), message("assistant", "Fixture answer")])])

    def inspect(self, target=THREAD, *options):
        return cli(hydrate.main, "inspect", target, "--no-http", "--max-chars", "0", *options)

    def lock_path(self):
        path = self.home / "thread-writer-locks" / f"{THREAD}.lock"
        path.parent.mkdir(exist_ok=True)
        path.touch()
        return path


class HydrationTests(FixtureTest):
    def test_list_and_latest_prefer_cwd_and_honor_home_override(self):
        os.environ["CODEX_HOME"] = str(self.root / "different-home")
        rc, report = cli(hydrate.main, "list", "--codex-home", str(self.home), "--cwd", self.cwd, "--limit", "1")
        self.assertEqual(rc, 0)
        self.assertEqual([s["thread_id"] for s in report["sessions"]], [THREAD])
        self.assertEqual(report["sessions"][0]["origin_kind"], "cli")
        rc, report = self.inspect("latest", "--codex-home", str(self.home), "--cwd", self.cwd)
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["thread_id"], THREAD)
        rc, report = self.inspect("latest", "--codex-home", str(self.home))
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["thread_id"], ARCHIVED)
        self.assertTrue(report["details"]["archived"])

    def test_identifier_name_and_archived_resolution(self):
        for query in (THREAD.upper(), THREAD[:13], "Live session", "named from title", str(self.rollout)):
            with self.subTest(query=query):
                rc, report = self.inspect(query)
                self.assertEqual(rc, 0)
                self.assertEqual(report["details"]["thread_id"], THREAD)
        rc, report = self.inspect("Archived adapter")
        self.assertEqual(rc, 0)
        self.assertTrue(report["details"]["archived"])
        self.assertEqual(report["details"]["rollout_path"], str(self.archive))

    def test_ambiguous_prefix_has_actionable_json_candidates(self):
        rc, report = self.inspect(THREAD[:8])
        self.assertEqual(rc, 2)
        self.assertIn("ambiguous", report["error"].lower())
        self.assertEqual({r["thread_id"] for r in report["candidates"]}, {THREAD, ARCHIVED})
        self.assertEqual({r["session_name"] for r in report["candidates"]}, {"Live session", "Archived adapter"})

    def test_targeted_uuid_avoids_opening_unrelated_rollouts(self):
        self.archive.write_text("{bad unrelated JSON", encoding="utf-8")
        for selector in (THREAD, THREAD[:13]):
            rc, report = self.inspect(selector)
            self.assertEqual(rc, 0)
            self.assertEqual(report["details"]["rollout_path"], str(self.rollout))
            self.assertFalse(any(str(self.archive) in w for w in report["warnings"]))

    def test_index_and_archived_filename_work_without_database(self):
        self.db.unlink()
        rc, report = self.inspect("Named from title index")
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["thread_id"], THREAD)
        self.assertTrue(any("state_5.sqlite" in w for w in report["warnings"]))
        rc, report = self.inspect(ARCHIVED)
        self.assertEqual(rc, 0)
        self.assertTrue(report["details"]["archived"])
        self.assertFalse(self.db.exists())

    def test_desktop_and_direct_external_are_identified_for_read_only(self):
        desktop = self.make_rollout(DESKTOP, self.cwd, source="vscode", origin="codex_desktop")
        outside = self.root / desktop.name
        outside.write_bytes(desktop.read_bytes())
        rc, report = self.inspect(str(outside))
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["origin_kind"], "desktop")
        self.assertTrue(report["details"]["external_file"])
        self.assertFalse(report["details"]["resume_eligible"])
        self.assertEqual(report["ownership"]["status"], "unknown")
        omp_file = jsonl(self.root / "omp.jsonl", [{"type": "session", "id": THREAD}])
        rc, report = self.inspect(str(omp_file))
        self.assertEqual(rc, 2, report)
        self.assertEqual(report["candidates"], [])

    def test_sessions_with_conflicting_rollout_header_cannot_dispatch(self):
        jsonl(self.rollout, [row("session_meta", id=THREAD, cwd=self.cwd, originator="codex_desktop", source="vscode"),
                             message("user", "Shared database GUI session")])
        for selector in (THREAD, str(self.rollout)):
            rc, report = self.inspect(selector)
            self.assertEqual(rc, 0)
            self.assertEqual(report["details"]["thread_id"], THREAD)
            self.assertTrue(report["details"]["identity_conflict"])
            self.assertFalse(report["details"]["resume_eligible"])
            self.assertTrue(report["warnings"])

    def test_rollout_filename_id_mismatch_keeps_selected_id(self):
        jsonl(self.rollout, [row("session_meta", id=DESKTOP, cwd=self.cwd, originator="codex-tui", source="cli"),
                             message("user", "Mismatched identity")])
        rc, report = self.inspect()
        self.assertEqual(rc, 0, report)
        meta = report["details"]
        self.assertEqual((meta["thread_id"], meta["header_session_id"]), (THREAD, DESKTOP))
        self.assertTrue(meta["identity_conflict"])
        self.assertFalse(meta["resume_eligible"])

    def test_direct_stale_rollout_cannot_resume_the_indexed_thread(self):
        copy = self.rollout.with_name(f"rollout-2025-01-01T00-00-00-{THREAD}.jsonl")
        copy.write_bytes(self.rollout.read_bytes())
        rc, report = self.inspect(str(copy))
        self.assertEqual(rc, 0, report)
        self.assertFalse(report["details"]["resume_eligible"])
        self.assertEqual(report["details"]["rollout_path"], str(copy))
        self.assertTrue(any("not the active store's rollout" in warning for warning in report["warnings"]))

    def test_turns_correlate_calls_and_only_compact_old_tool_output(self):
        old = "BEGIN_OLD\n" + "X" * 3900 + "\nMIDDLE_OLD\n" + "X" * 3900 + "\nEND_OLD"
        records = [row("event_msg", type="task_started", turn_id="turn1"),
                   message("developer", "UNRELATED_DEVELOPER_RULES"),
                   message("user", "<environment_context>UNRELATED_BOOTSTRAP</environment_context>"),
                   message("user", "Inspect adapter behavior"),
                   row("turn_context", turn_id="turn1", model="gpt-5.4", approval_policy="never",
                       sandbox_policy={"type": "read-only"}, collaboration_mode={"settings": {"reasoning_effort": "medium"}}),
                   item("reasoning", summary=[{"type": "summary_text", "text": "Trace read-only state"}], encrypted_content="NEVER_EXPORT"),
                   item("function_call", name="read", call_id="c1", arguments=json.dumps({"path": "fixture.txt", "secret": "OMIT_THIS"})),
                   item("custom_tool_call", name="apply_patch", call_id="c2", input="DO_NOT_EXPORT_PATCH_INPUT"),
                   item("custom_tool_call_output", call_id="c2", output="Custom result"),
                   item("function_call_output", call_id="c1", output=old), message("assistant", "Done inspecting"),
                   row("event_msg", type="item_completed", item={"type": "agentMessage", "text": "Done inspecting"}),
                   row("event_msg", type="task_complete", turn_id="turn1", duration_ms=52)]
        for n in range(2, hydrate.RECENT_FULL_TURNS + 3):
            records.extend([row("event_msg", type="task_started", turn_id=f"turn{n}"), message("user", f"Question {n}"),
                            item("function_call", name="read", call_id=f"read{n}", arguments="{}"),
                            item("function_call_output", call_id=f"read{n}", output="Recent output OK"),
                            message("assistant", f"Answer {n}"), row("event_msg", type="task_complete", turn_id=f"turn{n}")])
        self.make_rollout(THREAD, self.cwd, source="vscode", records=records)
        rc, report = self.inspect()
        self.assertEqual(rc, 0)
        details = report["details"]
        self.assertEqual(details["turn_count"], hydrate.RECENT_FULL_TURNS + 2)
        self.assertEqual(details["reasoning_effort"], "medium")
        self.assertEqual(details["approval_mode"], "never")
        self.assertEqual(details["sandbox_policy"]["type"], "read-only")
        first = details["turns"][0]
        self.assertEqual(first["user_text"], "Inspect adapter behavior")
        self.assertEqual(first["assistant_texts"], ["Done inspecting"])
        self.assertEqual(first["thinking"], ["Trace read-only state"])
        self.assertEqual(first["duration_ms"], 52)
        self.assertEqual([e["call_id"] for e in first["tool_events"]], ["c1", "c2"])
        self.assertEqual([e["call_id"] for e in first["events"] if e["type"] == "tool_output"], ["c2", "c1"])
        self.assertIn("--turn-range 1:1 --full-tools", first["tool_events"][0]["output"])
        self.assertIn("BEGIN_OLD", first["tool_events"][0]["output"])
        self.assertIn("END_OLD", first["tool_events"][0]["output"])
        self.assertNotIn("MIDDLE_OLD", first["tool_events"][0]["output"])
        self.assertEqual(first["tool_events"][1]["output"], "Custom result")
        self.assertEqual(details["turns"][-1]["tool_events"][0]["output"], "Recent output OK")
        for secret in ("NEVER_EXPORT", "OMIT_THIS", "DO_NOT_EXPORT_PATCH_INPUT", "UNRELATED_DEVELOPER_RULES", "UNRELATED_BOOTSTRAP"):
            self.assertNotIn(secret, json.dumps(report))
        rc, report = self.inspect(THREAD, "--turn-range", "1:1", "--full-tools")
        self.assertEqual(rc, 0)
        self.assertEqual([t["turn_index"] for t in report["details"]["turns"]], [1])
        self.assertEqual(report["details"]["turns"][0]["tool_events"][0]["output"], old)

    def test_memories_subagents_and_allowlisted_project_config(self):
        memories = self.home / "memories"
        summaries = memories / "rollout_summaries"
        summaries.mkdir(parents=True)
        for name, text in (("memory_summary.md", "Codex general summary"), ("MEMORY.md", "Codex durable memory"),
                           (f"rollout_summaries/{THREAD}.md", "Matching Codex summary"),
                           ("rollout_summaries/unrelated.md", "Unrelated Codex summary")):
            (memories / name).write_text(text)
        with self.connect(self.home / "memories_1.sqlite") as conn:
            conn.execute("CREATE TABLE stage1_outputs (thread_id TEXT, cwd TEXT, raw_memory TEXT, rollout_summary TEXT)")
            conn.executemany("INSERT INTO stage1_outputs VALUES (?,?,?,?)", [
                (THREAD, self.cwd, "Codex raw memory", "Recap this rollout"), ("other", "/other", "Exclude this row", "other")])
        with self.connect(Path(os.environ["MAGIC_CONTEXT_DB"])) as conn:
            conn.execute("CREATE TABLE session_facts (id INTEGER PRIMARY KEY, session_id TEXT, category TEXT, content TEXT, harness TEXT)")
            conn.execute("INSERT INTO session_facts VALUES (1,?,'constraint','Magic Context fact','codex')", (THREAD,))
        with self.connect(Path(os.environ["CLAUDE_MEM_DB"])) as conn:
            conn.execute("CREATE TABLE session_summaries (id INTEGER PRIMARY KEY, sdk_session_id TEXT, project TEXT, created_at TEXT, completed TEXT)")
            conn.execute("INSERT INTO session_summaries VALUES (1,?,?, '2026-12-04','Claude Mem result')", (f"codex-{THREAD}", self.cwd))
        for name in ("AGENTS.md", "GEMINI.md", "CLAUDE.md"):
            (self.project / name).write_text("Project instruction")
        (self.project / ".codex").mkdir()
        config = self.project / ".codex/config.toml"
        config.write_text('model = "gpt-5.4"\nsandbox_mode = "read-only"\napi_key = "SYNTHETIC_SECRET"\n[providers.mine]\napi_key = "SYNTHETIC_SECRET"\n')
        rc, report = self.inspect()
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["subagents"][0]["child_thread_id"], ARCHIVED)
        self.assertEqual(report["details"]["subagents"][0]["status"], "closed")
        self.assertEqual({r["content"] for r in report["codex_memories"]["files"]},
                         {"Codex general summary", "Codex durable memory", "Matching Codex summary"})
        self.assertEqual([r["raw_memory"] for r in report["codex_memories"]["stage1_outputs"]], ["Codex raw memory"])
        self.assertIn("Magic Context fact", json.dumps(report["magic_context"]))
        self.assertIn("Claude Mem result", json.dumps(report["claude_mem"]))
        self.assertTrue({"AGENTS.md", "GEMINI.md", "CLAUDE.md"}.issubset({Path(p).name for p in report["project_docs"]}))
        self.assertIn({"path": str(config), "values": {"model": "gpt-5.4", "sandbox_mode": "read-only"}}, report["details"]["config"])
        self.assertNotIn("SYNTHETIC_SECRET", json.dumps(report))

    def test_live_wal_is_visible_without_touching_original_sidecars(self):
        wal = self.db.with_name(self.db.name + "-wal")
        shm = self.db.with_name(self.db.name + "-shm")
        with self.connect(self.db) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("UPDATE threads SET name='Only visible in WAL' WHERE id=?", (THREAD,))
            writer.commit()
            snapshots = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (self.db, wal, shm)}
            rc, report = self.inspect("Only visible in WAL")
            self.assertEqual(rc, 0, report)
            self.assertEqual(report["details"]["session_name"], "Only visible in WAL")
            self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in snapshots}, snapshots)
            self.assertEqual(writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone(), (0, 0, 0))
        # macOS can retain empty WAL sidecars after the last connection closes.
        # Model a WAL-mode source with absent sidecars, not SQLite's close policy.
        wal.unlink(missing_ok=True)
        shm.unlink(missing_ok=True)
        self.assertFalse(wal.exists())
        self.assertFalse(shm.exists())
        rc, _ = self.inspect()
        self.assertEqual(rc, 0)
        self.assertFalse(wal.exists())
        self.assertFalse(shm.exists())

    def test_immutable_fallback_warns_on_snapshot_failure(self):
        before = self.db.read_bytes()
        with mock.patch.object(hydrate.shutil, "copyfile", side_effect=PermissionError("snapshot is blocked")):
            rc, report = self.inspect()
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["thread_id"], THREAD)
        self.assertTrue(any("immutable" in w and "snapshot is blocked" in w for w in report["warnings"]))
        self.assertEqual(self.db.read_bytes(), before)


class BridgeTests(FixtureTest):
    def setUp(self):
        super().setUp()
        self.binaries = {"codex"}
        self.enter(mock.patch.object(bridge, "resolve_bin", side_effect=lambda name, *_: name if name in self.binaries else None))
        self.ps = self.enter(mock.patch.object(bridge, "scan_cli_processes", return_value=([], [])))
        self.run = self.enter(mock.patch.object(bridge, "run_command", side_effect=AssertionError("unexpected terminal command")))
        self.copy = self.enter(mock.patch.object(bridge, "copy_to_clipboard", return_value=(True, "fixture clipboard")))
        self.enter(mock.patch.object(bridge.time, "sleep"))

    def bridge(self, command, *args, stdin="", sid=THREAD):
        session = ("--session-id", sid) if sid else ()
        return cli(bridge.main, command, "--cwd", self.cwd, *session, *args, stdin=stdin)

    def process(self, pid=41, executable="codex", args=()):
        return {"pid": pid, "name": Path(executable).name, "argv": [executable, *args], "cwd": self.cwd}

    def herdr(self, *, tracked=False, blocked=False, change=False, target="w1:p1"):
        self.binaries.add("herdr")
        trace = []
        agent = {"agent": "codex", "pane_id": target, "agent_status": "blocked" if blocked else "idle"}
        rows = [{"pane_id": target, "terminal_title": "Codex", "cwd": self.cwd},
                {"pane_id": "w1:p2", "terminal_title": "Codex from shell", "cwd": self.cwd},
                {"pane_id": "w1:p3", "terminal_title": "Omp", "agent": "omp"},
                {"pane_id": "w1:p4", "terminal_title": "Codex.app"}]

        def handle(argv, **kwargs):
            _, a, b, *rest = argv
            if (a, b) == ("agent", "list"):
                return result(agents=[agent] if tracked else [])
            if (a, b) == ("pane", "list"):
                return result(panes=rows)
            if (a, b) == ("pane", "process-info"):
                process = self.process(executable="zsh") if rest[-1] == "w1:p2" else self.process(pid=99 if change and trace else 41)
                return result(process_info={"foreground_processes": [process]})
            if (a, b) == ("agent", "get"):
                return result(agent=agent)
            if b == "read":
                return 0, "older\nCodex reply\n", ""
            if (a, b) in (("agent", "prompt"), ("pane", "send-text"), ("pane", "send-keys")):
                trace.append(argv[1:])
                return 0, "", ""
            raise AssertionError(argv)

        self.run.side_effect = handle
        return trace

    def test_herdr_untracked_requires_env_or_explicit_selection_and_sends_once(self):
        trace = self.herdr()
        rc, report = self.bridge("discover")
        self.assertEqual(rc, 0)
        self.assertFalse(report["probes"]["herdr"]["available"])
        rc, report = self.bridge("discover", "--backend", "herdr")
        self.assertEqual(rc, 0)
        self.assertEqual(report["recommended_target"], "w1:p1")
        self.assertEqual([(p["target"], p["tracked"]) for p in report["probes"]["herdr"]["candidates"]], [("w1:p1", False)])
        os.environ["HERDR_ENV"] = "1"
        rc, report = self.bridge("discover")
        self.assertEqual(rc, 0)
        self.assertEqual(report["recommended_backend"], "herdr")
        rc, report = self.bridge("send", "--backend", "herdr", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 2)
        self.assertIn("--target", report["error"])
        self.assertEqual(trace, [])
        rc, report = self.bridge("send", "--backend", "herdr", "--target", "w1:p1", "--stdin",
                                 stdin=MESSAGE, sid=None)
        self.assertEqual(rc, 2, report)
        self.assertIn("--session-id", report["error"])
        self.assertEqual(trace, [])
        rc, report = self.bridge("send", "--backend", "herdr", "--target", "w1:p1", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 0, report)
        self.assertTrue(report["submitted"])
        self.assertEqual(trace, [["pane", "send-text", "w1:p1", MESSAGE], ["pane", "send-keys", "w1:p1", "Enter"]])
        rc, report = self.bridge("read-screen", "--backend", "herdr", "--target", "w1:p1", "--lines", "1")
        self.assertEqual((rc, report["screen"]), (0, "Codex reply"))

    def test_herdr_discovers_and_dispatches_to_alphanumeric_panes(self):
        for target in ("wC:p1", "wAF:pB9"):
            with self.subTest(target=target):
                trace = self.herdr(target=target)
                rc, report = self.bridge("discover", "--backend", "herdr")
                self.assertEqual((rc, report["recommended_target"]), (0, target))
                rc, report = self.bridge("send", "--backend", "herdr", "--target", target, "--stdin", stdin=MESSAGE)
                self.assertEqual((rc, report["target"], report["submitted"]), (0, target, True))
                self.assertEqual(trace, [["pane", "send-text", target, MESSAGE], ["pane", "send-keys", target, "Enter"]])

    def test_herdr_does_not_press_enter_after_foreground_pid_changes(self):
        trace = self.herdr(change=True)
        rc, report = self.bridge("send", "--backend", "herdr", "--target", "w1:p1", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 1)
        self.assertTrue(report["paste_delivered"])
        self.assertFalse(report["submitted"])
        self.assertEqual(trace, [["pane", "send-text", "w1:p1", MESSAGE]])
        self.assertFalse(self.state.exists())

    def test_herdr_tracked_agent_uses_prompt_route(self):
        trace = self.herdr(tracked=True)
        rc, report = self.bridge("send", "--backend", "herdr", "--target", "w1:p1", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 0, report)
        self.assertEqual(report["method"], "herdr agent prompt")
        self.assertEqual(trace, [["agent", "prompt", "w1:p1", MESSAGE]])

    def test_herdr_blocked_agent_requires_force(self):
        trace = self.herdr(tracked=True, blocked=True)
        flags = ("--backend", "herdr", "--target", "w1:p1", "--text", "Proceed after manual inspection")
        rc, report = self.bridge("send", *flags)
        self.assertEqual(rc, 1)
        self.assertIn("blocked", report["error"])
        self.assertEqual(trace, [])
        rc, report = self.bridge("send", *flags, "--force", "--no-enter")
        self.assertEqual(rc, 0, report)
        self.assertFalse(report["submitted"])
        self.assertEqual(trace, [["pane", "send-text", "w1:p1", "Proceed after manual inspection"]])

    def test_tern_foreground_pane_selection_capture_and_multiline_send(self):
        self.binaries.add("tern")
        blocks = [{"id": 3, "program": "/bin/zsh", "title": "Codex", "cwd": self.cwd, "live": True},
                  {"id": 4, "program": "codex", "cwd": self.cwd, "live": True},
                  {"id": 5, "program": "/Applications/Codex.app/Contents/MacOS/Codex", "cwd": self.cwd},
                  {"id": 6, "program": "codex", "exited": 0}]
        sends = []

        def handle(argv, **kwargs):
            command = argv[1]
            if command == "ls":
                return 0, json.dumps({"caller_pane": 4, "sessions": [{"name": "work", "tabs": [{"blocks": blocks}]}]}), ""
            self.assertEqual(argv[2], "3", argv)
            if command == "process":
                return 0, json.dumps({"foreground": self.process()}), ""
            if command == "capture":
                return 0, "prior line\nCodex Tern response", ""
            if command == "send":
                sends.append(argv[3:])
                return 0, "", ""
            raise AssertionError(argv)

        self.run.side_effect = handle
        rc, report = self.bridge("discover")
        self.assertEqual(rc, 0)
        self.assertEqual([c["target"] for c in report["probes"]["tern"]["candidates"]], ["3"])
        rc, report = self.bridge("read-screen", "--backend", "tern", "--target", "work/3", "--lines", "1")
        self.assertEqual((rc, report["screen"]), (0, "Codex Tern response"))
        rc, report = self.bridge("send", "--backend", "tern", "--target", "3", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 0, report)
        self.assertTrue(report["submitted"])
        self.assertEqual(sends, [["paste", MESSAGE], ["keys", "Enter"]])

    def terminal(self, *, ax="true", paste_error=""):
        self.enter(mock.patch.object(bridge.sys, "platform", "darwin"))
        self.binaries.add("osascript")
        self.ps.return_value = ([{"pid": 41, "tty": "ttys005", "foreground": True, "cwd": self.cwd,
                                  "remote": False, "launch_thread_id": ""}], [])
        actions = []

        def handle(argv, **kwargs):
            self.assertEqual(argv[:2], ["osascript", "-e"])
            script = argv[2]
            self.assertNotIn("Codex.app", script)
            if "outLines" in script:
                return 0, "81\t1\ttrue\ttrue\t/dev/ttys005\tzsh,codex\tSession\n82\t2\tfalse\tfalse\t/dev/ttys006\tzsh\tOther", ""
            if "UI elements enabled" in script:
                return 0, ax, ""
            self.assertEqual(argv[3:6], ["81", "1", "/dev/ttys005"])
            self.assertIn("Selected tab changed", script)
            if "return contents of t" in script:
                return 0, "Previous\nTerminal Codex reply\n", ""
            if "keystroke" in script:
                actions.append("paste")
                return (1, "", paste_error) if paste_error else (0, "", "")
            if "key code 36" in script:
                actions.append("return")
                return 0, "", ""
            if "do script" in script:
                actions.append(argv[-1])
                return 0, "", ""
            raise AssertionError(script)

        self.run.side_effect = handle
        return actions

    def test_terminal_paste_and_read_use_verified_foreground_tty(self):
        actions = self.terminal()
        rc, report = self.bridge("discover", "--backend", "terminal-app")
        self.assertEqual(rc, 0)
        self.assertEqual([p["target"] for p in report["probes"]["terminal-app"]["candidates"]], ["81:1"])
        rc, report = self.bridge("read-screen", "--backend", "terminal-app", "--target", "81:1", "--lines", "1")
        self.assertEqual((rc, report["screen"]), (0, "Terminal Codex reply"))
        rc, report = self.bridge("send", "--backend", "terminal-app", "--target", "81:1", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 0, report)
        self.assertTrue(report["submitted"])
        self.copy.assert_called_once_with(MESSAGE)
        self.assertEqual(actions, ["paste", "return"])

    def test_terminal_accessibility_fallback_sends_only_safe_file_pointer(self):
        actions = self.terminal(ax="false")
        rc, report = self.bridge("send", "--backend", "terminal-app", "--target", "81:1", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 0, report)
        path = Path(report["handoff_file"])
        self.assertEqual(path.read_text(), MESSAGE)
        self.assertEqual(path.parent, self.handoffs)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(len(actions), 1)
        self.assertIn(str(path), actions[0])
        self.assertNotIn("\n", actions[0])
        self.assertNotIn("Implement", actions[0])
        self.copy.assert_not_called()

    def test_terminal_unknown_paste_delivery_does_not_submit_or_fall_back(self):
        actions = self.terminal(paste_error="Apple Events denied. (-1743)")
        rc, report = self.bridge("send", "--backend", "terminal-app", "--target", "81:1", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 1)
        self.assertTrue(report["delivery_unknown"])
        self.assertEqual(actions, ["paste"])
        self.assertFalse(self.handoffs.exists())

    def test_cli_dispatch_never_targets_desktop_or_archived_rollouts(self):
        self.make_rollout(DESKTOP, self.cwd, origin="codex_desktop", source="vscode")
        unknown = "c345abcd-2222-7222-8222-222222222222"
        self.make_rollout(unknown, self.cwd, source="unknown", origin="unknown")
        external = self.root / self.rollout.name
        external.write_bytes(self.rollout.read_bytes())
        for sid in (DESKTOP, ARCHIVED, unknown, str(external)):
            with self.subTest(sid=sid):
                rc, report = self.bridge("send", "--backend", "codex-exec-resume", "--force", "--text", "No desktop writes", sid=sid)
                self.assertEqual(rc, 2)
                self.assertIn("read-only", report["error"])
                rc, report = self.bridge("discover", sid=sid)
                self.assertIsNone(report["recommended_backend"])
                self.assertFalse(report["resume_eligible"])
                self.assertEqual(rc, 0)
                self.assertNotIn("codex-exec-resume", report["available_order"])
        self.run.assert_not_called()
        self.copy.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_headless_guard_distinguishes_held_lock_from_residual_file(self):
        flags = ("--backend", "codex-exec-resume", "--stdin")
        lock = self.lock_path()
        with lock.open("rb") as holder:
            runtime.fcntl.flock(holder.fileno(), runtime.fcntl.LOCK_EX | runtime.fcntl.LOCK_NB)
            rc, report = self.bridge("send", *flags, stdin=MESSAGE)
            self.assertEqual(rc, 2)
            self.assertEqual(report["ownership"]["writer_lock"]["status"], "held")
            self.run.assert_not_called()
        captured = []

        def executor(argv, *, text, cwd, env, **kwargs):
            captured.append((argv, text, cwd, env["CODEX_HOME"]))
            return 0, "Headless reply\n", ""

        self.run.side_effect = executor
        rc, report = self.bridge("send", *flags, stdin=MESSAGE)
        self.assertEqual(rc, 0, report)
        self.assertFalse(report["live_tui"])
        self.assertEqual(report["stdout"], "Headless reply")
        self.assertTrue(lock.is_file())
        self.assertEqual(captured, [(["codex", "exec", "resume", THREAD, "-"], MESSAGE, self.cwd, str(self.home))])

    def test_headless_refuses_live_cwd_even_without_lock_and_unknown_even_forced(self):
        self.ps.return_value = ([{"pid": 41, "tty": "ttys005", "foreground": True, "cwd": self.cwd,
                                  "launch_thread_id": "", "remote": False}], [])
        flags = ("--backend", "codex-exec-resume", "--stdin")
        rc, report = self.bridge("send", *flags, stdin=MESSAGE)
        self.assertEqual(rc, 2)
        self.assertEqual(report["ownership"]["process_status"], "held")
        self.ps.return_value = ([], ["ps is restricted"])
        rc, report = self.bridge("send", *flags, "--allow-conflict", stdin=MESSAGE)
        self.assertEqual(rc, 2)
        self.assertEqual(report["ownership"]["status"], "unknown")
        self.run.assert_not_called()

    def test_headless_override_never_starts_another_native_writer(self):
        with self.lock_path().open("rb") as holder:
            runtime.fcntl.flock(holder.fileno(), runtime.fcntl.LOCK_EX | runtime.fcntl.LOCK_NB)
            for override in ("--allow-conflict", "--force"):
                rc, report = self.bridge("send", "--backend", "codex-exec-resume", override, "--stdin", stdin=MESSAGE)
                self.assertEqual(rc, 2, report)
                self.assertEqual(report["ownership"]["writer_lock"]["status"], "held")
        self.run.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_explicit_override_only_relaxes_the_known_live_process_guard(self):
        self.ps.return_value = ([{"pid": 41, "tty": "ttys005", "foreground": True, "cwd": self.cwd,
                                  "launch_thread_id": "", "remote": False}], [])
        self.run.side_effect = None
        self.run.return_value = (0, "Headless reply", "")
        rc, report = self.bridge("send", "--backend", "codex-exec-resume", "--allow-conflict", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 0, report)
        self.assertFalse(report["live_tui"])
        self.assertEqual(self.run.call_args.args[0], ["codex", "exec", "resume", THREAD, "-"])
        self.assertEqual(self.run.call_args.kwargs["text"], MESSAGE)

    def test_clipboard_handoff_and_omp_state_coexist_per_home(self):
        omp_id = "omp-fixture-session"
        omp_bridge.record_binding("tern", "3", omp_id, self.cwd)
        rc, report = self.bridge("send", "--backend", "clipboard", "--stdin", stdin=MESSAGE)
        self.assertEqual(rc, 0, report)
        self.assertFalse(report["submitted"])
        self.assertTrue(report["clipboard_copied"])
        self.assertEqual(Path(report["handoff_file"]).read_text(), MESSAGE)
        self.copy.assert_called_once_with(MESSAGE)
        other = self.root / "other-home"
        rc, _ = cli(bridge.main, "state", "--codex-home", str(other), "--set-backend", "herdr", "--target", "w7:p9", "--session-id", THREAD)
        self.assertEqual(rc, 0)
        omp_bridge.record_binding("herdr", "w2:p3", omp_id, self.cwd)
        state = json.loads(self.state.read_text())
        self.assertEqual(state["session_bindings"][omp_id]["target"], "w2:p3")
        self.assertEqual(state["last_backend"], "herdr")
        self.assertEqual(state["codex_cli"][str(self.home)]["session_bindings"][THREAD]["backend"], "clipboard")
        self.assertEqual(state["codex_cli"][str(other)]["session_bindings"][THREAD]["target"], "w7:p9")
        self.run.assert_not_called()

    def test_dry_run_and_manual_clipboard_fallback(self):
        flags = ("--backend", "clipboard", "--stdin")
        rc, report = self.bridge("send", *flags, "--dry-run", stdin=MESSAGE)
        self.assertEqual((rc, report["text_chars"]), (0, len(MESSAGE)))
        self.assertFalse(self.handoffs.exists())
        self.assertFalse(self.state.exists())
        self.copy.assert_not_called()
        self.copy.return_value = (False, "Clipboard permission denied")
        rc, report = self.bridge("send", *flags, stdin=MESSAGE)
        self.assertEqual(rc, 0, report)
        self.assertEqual(report["method"], "manual handoff")
        self.assertFalse(report["clipboard_copied"])
        self.assertEqual(Path(report["handoff_file"]).read_text(), MESSAGE)


class RuntimeTests(FixtureTest):
    def test_writer_lock_unreadable_is_not_considered_free(self):
        lock = self.lock_path()
        with mock.patch.object(runtime.os, "open", side_effect=OSError(errno.EACCES, "permission denied", str(lock))):
            report = runtime.probe_ownership(self.home, THREAD, self.cwd)
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(report["writer_lock"]["status"], "unknown")

    def test_cli_process_signature_excludes_native_headless_and_desktop(self):
        ident = runtime.interactive_cli(["/bin/codex", "--no-daemon", "resume", THREAD])
        self.assertEqual(ident, {"launch_thread_id": THREAD, "remote": False})
        ident = runtime.interactive_cli(["codex", "resume", THREAD, "--remote", "http://127.0.0.1:1000"])
        self.assertTrue(ident["remote"])
        ident = runtime.interactive_cli(["codex", "--", "exec", "--remote"])
        self.assertEqual(ident, {"launch_thread_id": "", "remote": False})
        self.assertIsNone(runtime.interactive_cli(["codex", "exec", "resume", THREAD]))
        self.assertIsNone(runtime.interactive_cli(["codex", "app-server", "daemon"]))
        self.assertIsNone(runtime.interactive_cli(["/Applications/Codex.app/Contents/MacOS/Codex"]))
        self.assertIsNone(runtime.interactive_cli(["zsh", "-c", "echo codex"]))


if __name__ == "__main__":
    unittest.main()

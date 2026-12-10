"""Pi JSONL hydration without launching Pi or accessing a real user store."""

from __future__ import annotations

import contextlib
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

import pi_hydrate as hydrate


SESSION = "019a1234-1111-2222-3333-444455556666"
OTHER = "019a1234-aaaa-bbbb-cccc-ddddeeeeffff"


def entry(kind, ident, parent, **fields):
    return {"type": kind, "id": ident, "parentId": parent, "timestamp": "2026-12-01T00:00:00Z", **fields}


def message(ident, parent, role, content, **fields):
    return entry("message", ident, parent, message={"role": role, "content": content, **fields})


def write_jsonl(path, rows, *, newline=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)
    path.write_text(text + ("\n" if newline else ""), encoding="utf-8")
    return path


def cli(argv):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        rc = hydrate.main([*argv, "--json"])
    if stderr.getvalue():
        raise AssertionError(stderr.getvalue())
    return rc, json.loads(stdout.getvalue())


class PiHydrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.agent = self.home / ".pi" / "agent"
        self.agent.mkdir(parents=True)
        self.project = self.root / "project"
        self.project.mkdir()
        self.other_project = self.root / "other"
        self.other_project.mkdir()
        self.magic_db = self.root / "magic.sqlite"
        self.claude_db = self.root / "claude.sqlite"
        self.enter(mock.patch.dict(os.environ, {
            "HOME": str(self.home), "PATH": "", "MAGIC_CONTEXT_DB": str(self.magic_db),
            "CLAUDE_MEM_DB": str(self.claude_db), "XDG_DATA_HOME": str(self.root / "data"),
            "XDG_STATE_HOME": str(self.root / "state"),
        }, clear=True))
        self.enter(mock.patch("os.getcwd", return_value=str(self.root)))
        self.scan = self.enter(mock.patch.object(hydrate.executor_runtime, "scan_processes", return_value=([], [])))
        self.enter(mock.patch.object(hydrate.omp_hydrate, "git_root_for", return_value=None))
        self.enter(mock.patch("subprocess.check_output", side_effect=AssertionError("subprocess must be mocked")))
        self.http = self.enter(mock.patch("urllib.request.urlopen", side_effect=AssertionError("HTTP forbidden")))
        self.scope = self.agent / "sessions"
        self.long_output = "old-output-start " + "x" * 2400 + " old-output-end"
        rows = [
            {"type": "session", "version": 3, "id": SESSION, "cwd": str(self.project), "timestamp": "2026-12-01T00:00:00Z"},
            entry("model_change", "m0", None, provider="provider", modelId="first"),
            entry("thinking_level_change", "t0", "m0", thinkingLevel="high"),
            message("u1", "t0", "user", "Original unedited prompt"),
            message("a1", "u1", "assistant", [
                {"type": "thinking", "thinking": "checking"},
                {"type": "toolCall", "id": "call1", "name": "read", "arguments": {"path": "a.txt", "extra": "v"}},
                {"type": "text", "text": "The original answer"},
            ], provider="provider", model="physical"),
            message("tr1", "a1", "toolResult", [{"type": "text", "text": self.long_output}], toolCallId="call1", toolName="read", isError=False),
            entry("session_info", "n-old", "tr1", name="First title"),
            message("old", "n-old", "assistant", [{"type": "text", "text": "abandoned branch contents"}]),
            entry("session_info", "n-new", "old", name="  Latest title  "),
            entry("branch_summary", "bs", "tr1", fromId="n-new", summary="Abandoned exploration summary"),
            entry("compaction", "c1", "bs", firstKeptEntryId="u1", tokensBefore=10000, summary="Summary of old context"),
            entry("context_edit", "e1", "c1", targetId="u1", replacement={"content": "Edited model context"}),
            entry("custom", "x1", "e1", customType="sample-extension", data={"step": 4}),
        ]
        parent = "x1"
        for i in range(2, 9):
            rows.append(message(f"u{i}", parent, "user", f"Question {i}"))
            rows.append(message(f"a{i}", f"u{i}", "assistant", [{"type": "text", "text": f"Answer {i}"}]))
            parent = f"a{i}"
        self.rows = rows
        self.session = write_jsonl(self.scope / "--project--" / ("2026_" + SESSION + ".jsonl"), rows, newline=False)
        self.other = write_jsonl(self.scope / "--other--" / ("2026_" + OTHER + ".jsonl"), [
            {"type": "session", "version": 3, "id": OTHER, "cwd": str(self.other_project), "timestamp": "2026-12-01T00:00:00Z"},
            entry("session_info", "other-name", None, name="Other title"),
            message("other-user", "other-name", "user", "Other session"),
        ])
        os.utime(self.session, (100, 100))
        os.utime(self.other, (200, 200))

    def enter(self, patch):
        value = patch.start()
        self.addCleanup(patch.stop)
        return value

    def config(self, *, cwd=None, agent=None, session_dir=None):
        return hydrate.config_from_args(type("Args", (), {"cwd": str(cwd or self.project),
                                        "pi_agent_dir": str(agent or self.agent), "session_dir": session_dir})())

    def inspect(self, target=SESSION, *options):
        return cli(["inspect", target, "--pi-agent-dir", str(self.agent), "--cwd", str(self.project),
                    "--no-http", "--max-chars", "0", *options])

    def test_resolve_id_prefix_name_latest_and_ambiguity(self):
        config = self.config()
        for query in (SESSION, SESSION.upper(), SESSION[:12], "Latest title", "latest tit"):
            with self.subTest(query=query):
                meta, candidates, error = hydrate.resolve_session(query, config, str(self.project))
                self.assertEqual(error, "")
                self.assertEqual(meta["session_id"], SESSION)
                self.assertEqual(meta["session_name"], "Latest title")
                self.assertTrue(meta["resume_eligible"])
                self.assertEqual(len(candidates), 1)
        meta, _, _ = hydrate.resolve_session("latest", config, str(self.project))
        self.assertEqual(meta["session_id"], SESSION)
        meta, _, _ = hydrate.resolve_session("latest", config)
        self.assertEqual(meta["session_id"], OTHER)
        alias = self.root / "project-alias"
        alias.symlink_to(self.project, target_is_directory=True)
        meta, _, _ = hydrate.resolve_session("latest", config, str(alias))
        self.assertEqual(meta["session_id"], SESSION)
        rc, payload = self.inspect(SESSION[:8])
        self.assertEqual(rc, 2)
        self.assertIn("ambiguous", payload["error"].lower())
        self.assertEqual({item["session_id"] for item in payload["candidates"]}, {SESSION, OTHER})
        rc, listed = cli(["list", "--pi-agent-dir", str(self.agent), "--cwd", str(alias), "--limit", "1"])
        self.assertEqual(rc, 0)
        self.assertEqual(listed["sessions"][0]["session_id"], SESSION)

    def test_names_and_custom_ids_that_look_like_paths_are_resolved(self):
        records = [{**row, "name": "fix/branch"} if row.get("id") == "n-new" else row for row in self.rows]
        write_jsonl(self.session, records)
        meta, _, error = hydrate.resolve_session("fix/branch", self.config())
        self.assertEqual(error, "")
        self.assertEqual(meta["session_id"], SESSION)
        write_jsonl(self.scope / "--project--" / "custom.jsonl.jsonl", [
            {"type": "session", "version": 3, "id": "custom.jsonl", "cwd": str(self.project)},
            message("custom-user", None, "user", "Custom session ID"),
        ])
        meta, _, error = hydrate.resolve_session("custom.jsonl", self.config())
        self.assertEqual(error, "")
        self.assertEqual(meta["session_id"], "custom.jsonl")

    def test_last_session_info_across_file_and_explicit_clear(self):
        records = self.rows + [entry("session_info", "clear", "old", name="  "),
                               message("branch-return", "a8", "assistant", [{"type": "text", "text": "end"}])]
        write_jsonl(self.session, records)
        rc, report = self.inspect()
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["session_name"], "")
        self.assertEqual(report["details"]["leaf_id"], "branch-return")
        _, _, error = hydrate.resolve_session("Latest title", self.config())
        self.assertIn("not found", error)

    def test_branch_compaction_context_edit_and_tool_order(self):
        rc, report = self.inspect(SESSION, "--turn-range", "1:1", "--full-tools")
        self.assertEqual(rc, 0)
        details = report["details"]
        self.assertEqual(details["leaf_id"], "a8")
        self.assertEqual(details["active_model"], "provider/physical")
        self.assertEqual(details["thinking_level"], "high")
        self.assertEqual(details["turn_count"], 8)
        self.assertIn("in-memory navigation", details["branch_note"])
        self.assertIn("abandoned branch contents", str(details["off_branch_entries"]))
        self.assertNotIn("old", [record["id"] for record in details["history"]])
        self.assertEqual(details["compactions"][0]["firstKeptEntryId"], "u1")
        self.assertEqual(details["branch_summaries"][0]["fromId"], "n-new")
        self.assertEqual(details["context_entry_ids"][:2], ["c1", "u1"])
        self.assertEqual(details["context_edits"][0]["replacement"]["content"], "Edited model context")
        self.assertEqual(details["effective_context_edits"][0]["targetId"], "u1")
        self.assertIn("preserve raw history", details["context_note"])
        self.assertIn("sample-extension", str(details["records"]))
        first = details["turns"][0]
        self.assertEqual(first["user_text"], "Original unedited prompt")
        self.assertEqual(first["tool_events"][0]["arguments"], {"path": "a.txt", "extra": "v"})
        self.assertEqual(first["tool_events"][0]["output"], self.long_output)
        self.assertEqual([event["type"] for event in first["events"]],
                         ["user", "thinking", "tool_call", "assistant", "tool_output"])
        self.assertEqual(report["ownership"]["status"], "free")

    def test_folded_tool_output_and_turn_range_have_recovery_hint(self):
        rc, report = self.inspect()
        self.assertEqual(rc, 0)
        output = report["details"]["turns"][0]["tool_events"][0]["output"]
        self.assertIn("old-output-start", output)
        self.assertIn("old-output-end", output)
        self.assertIn("--turn-range 1:1 --full-tools --max-chars 0", output)
        self.assertLess(len(output), len(self.long_output))
        rc, report = self.inspect(SESSION, "--turn-range", "8:8")
        self.assertEqual(rc, 0)
        self.assertEqual([turn["turn_index"] for turn in report["details"]["turns"]], [8])
        self.assertEqual(report["details"]["turns"][0]["user_text"], "Question 8")

    def test_direct_bash_is_a_foldable_record_with_execution_metadata(self):
        output = "command output " + "z" * 6000
        rows = self.rows + [entry("message", "bash", "a8", message={
            "role": "bashExecution", "command": "echo example", "output": output,
            "exitCode": 1, "cancelled": False, "truncated": True, "fullOutputPath": "/tmp/full-output",
        })]
        write_jsonl(self.session, rows)
        rc, report = self.inspect(SESSION, "--turn-range", "8:8")
        self.assertEqual(rc, 0)
        call = report["details"]["turns"][0]["tool_events"][0]
        self.assertEqual(call["arguments"], {"command": "echo example"})
        self.assertTrue(call["is_error"])
        self.assertEqual(call["execution"]["fullOutputPath"], "/tmp/full-output")
        self.assertIn("--turn-range 8:8 --full-tools", call["output"])
        rc, report = self.inspect(SESSION, "--turn-range", "8:8", "--full-tools")
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["turns"][0]["tool_events"][0]["output"], output)

    def test_max_chars_preserves_conversation_and_reports_overflow(self):
        rc, report = self.inspect(SESSION, "--full-tools", "--max-chars", "200")
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["turns"][0]["user_text"], "Original unedited prompt")
        self.assertIn("--turn-range 1:1 --full-tools", report["details"]["turns"][0]["tool_events"][0]["output"])
        self.assertIn("--max-chars=200 exceeded", " ".join(report["warnings"]))

    def test_store_selection_ignores_ambient_agent_and_uses_safe_settings(self):
        os.environ["PI_CODING_AGENT_DIR"] = str(self.home / ".omp" / "agent")
        args = type("Args", (), {"cwd": str(self.project), "pi_agent_dir": None, "session_dir": None})()
        config = hydrate.config_from_args(args)
        self.assertEqual(config.agent_dir, self.agent)
        self.assertEqual(config.scope, self.scope)
        self.assertIn("ignored", " ".join(config.warnings))
        (self.agent / "settings.json").write_text(json.dumps({"sessionDir": "global-sessions"}), encoding="utf-8")
        project_pi = self.project / ".pi"
        project_pi.mkdir()
        (project_pi / "settings.json").write_text(json.dumps({"sessionDir": "project-sessions"}), encoding="utf-8")
        config = hydrate.config_from_args(args)
        self.assertEqual(config.scope, self.project / "project-sessions")
        self.assertEqual(config.scope_source, "project settings.json")
        (project_pi / "settings.json").write_text(json.dumps({"sessionDir": ""}), encoding="utf-8")
        self.assertEqual(hydrate.config_from_args(args).scope, self.scope)
        os.environ["PI_CODING_AGENT_SESSION_DIR"] = str(self.root / "env-sessions")
        self.assertEqual(hydrate.config_from_args(args).scope, self.root / "env-sessions")
        os.environ["PI_CODING_AGENT_SESSION_DIR"] = " spaced directory "
        self.assertEqual(hydrate.config_from_args(args).scope, self.project / " spaced directory ")
        args.session_dir = str(self.root / "explicit-sessions")
        self.assertEqual(hydrate.config_from_args(args).scope, self.root / "explicit-sessions")

    def test_omp_scope_symlinks_foreign_shapes_and_external_files(self):
        omp = self.home / ".omp" / "agent" / "sessions"
        omp.mkdir(parents=True)
        omp_file = write_jsonl(omp / "omp.jsonl", [
            {"type": "session", "version": 3, "id": "omp-session", "cwd": str(self.project)},
            message("user", None, "user", "A shared-format OMP session"),
        ])
        link = self.root / "linked-omp"
        link.symlink_to(omp, target_is_directory=True)
        reverse_link = self.home / ".omp" / "linked-pi-store"
        reverse_link.symlink_to(self.scope, target_is_directory=True)
        self.assertTrue(self.config(session_dir=str(reverse_link)).error)
        self.assertTrue(self.config(agent=reverse_link).error)
        self.assertTrue(self.config(cwd=reverse_link, session_dir="--project--").error)
        via_omp = reverse_link / "--project--" / self.session.name
        meta, _, error = hydrate.resolve_session(str(via_omp), self.config())
        self.assertEqual(error, "")
        self.assertEqual(meta["origin_kind"], "omp")
        self.assertFalse(meta["resume_eligible"])
        for bad in (str(omp), str(link), str(self.home)):
            with self.subTest(bad=bad):
                self.assertTrue(self.config(session_dir=bad).error)
        os.environ["PI_CODING_AGENT_SESSION_DIR"] = str(link)
        rc, result = self.inspect()
        self.assertEqual(rc, 2)
        self.assertIn(".omp", result["error"])
        del os.environ["PI_CODING_AGENT_SESSION_DIR"]
        (self.scope / "escape").symlink_to(omp, target_is_directory=True)
        (self.scope / "--project--" / "escape.jsonl").symlink_to(omp_file)
        listed = hydrate.list_sessions(self.config(), str(self.project), 20, [])
        self.assertEqual({row["session_id"] for row in listed}, {SESSION, OTHER})
        meta, _, error = hydrate.resolve_session(str(omp_file), self.config())
        self.assertEqual(error, "")
        self.assertEqual(meta["origin_kind"], "omp")
        self.assertFalse(meta["resume_eligible"])
        foreign = write_jsonl(self.scope / "--project--" / "foreign.jsonl", [
            {"type": "session", "version": 3, "id": "foreign", "cwd": str(self.project)},
            entry("context_notes", "ctx", None, text="OMP marker"),
        ])
        meta, _, error = hydrate.resolve_session(str(foreign), self.config())
        self.assertEqual(error, "")
        self.assertEqual(meta["origin_kind"], "omp")
        self.assertFalse(meta["resume_eligible"])
        self.assertNotIn("foreign", [row["session_id"] for row in hydrate.list_sessions(self.config())])
        external = write_jsonl(self.root / "external.jsonl", self.rows)
        meta, _, error = hydrate.resolve_session(str(external), self.config())
        self.assertEqual(error, "")
        self.assertEqual(meta["origin_kind"], "external")
        self.assertFalse(meta["resume_eligible"])
        self.assertEqual(hydrate.probe_ownership(meta, self.config())["status"], "unknown")

    def test_ownership_uses_every_process_and_incomplete_scan_is_unknown(self):
        meta, _, _ = hydrate.resolve_session(SESSION, self.config())
        rows = [
            {"kind": "cli", "caller": True, "pid": 123, "tty": "", "foreground": False,
             "cwd": str(self.other_project), "launch_session_id": "other", "remote": False},
            {"kind": "server", "caller": False, "pid": 124, "tty": "", "foreground": False,
             "cwd": "", "launch_session_id": "", "remote": True},
        ]
        result = hydrate.probe_ownership(meta, self.config(), snapshot=(rows, []))
        self.assertEqual(result["status"], "held")
        self.assertEqual(result["live_cli"], rows)
        self.assertIn("no per-session writer lease", result["reason"])
        self.scan.assert_not_called()
        result = hydrate.probe_ownership(meta, self.config(), snapshot=([], ["process inventory failed"]))
        self.assertEqual(result["status"], "unknown")
        self.assertIn("incomplete", result["reason"])
        result = hydrate.probe_ownership(meta, self.config(), snapshot=([], []))
        self.assertEqual(result["status"], "free")
        self.scan.side_effect = OSError("no process list")
        self.assertEqual(hydrate.probe_ownership(meta, self.config())["status"], "unknown")

    def test_resolve_only_skips_processes_memories_and_transcript(self):
        with mock.patch.object(hydrate, "reconstruct_transcript", side_effect=AssertionError("unexpected transcript")), \
             mock.patch.object(hydrate.omp_hydrate, "hydrate_magic_context", side_effect=AssertionError("unexpected memory")):
            rc, payload = self.inspect(SESSION, "--resolve-only")
        self.assertEqual(rc, 0)
        self.assertEqual(payload["session"]["session_path"], str(self.session))
        self.assertTrue(payload["session"]["resume_eligible"])
        self.scan.assert_not_called()

    def test_instructions_and_memories_are_read_without_mutating_stores(self):
        (self.agent / "AGENTS.md").write_text("Global Pi instructions", encoding="utf-8")
        (self.agent / "SYSTEM.md").write_text("Global Pi system", encoding="utf-8")
        (self.agent / "APPEND_SYSTEM.md").write_text("Global Pi appendix", encoding="utf-8")
        (self.project / "AGENTS.md").write_text("Shadowed instructions", encoding="utf-8")
        (self.project / "AGENTS.override.md").write_text("Project Pi instructions", encoding="utf-8")
        (self.project / "CLAUDE.md").write_text("Companion Claude instructions", encoding="utf-8")
        (self.project / "GEMINI.md").write_text("Companion Gemini instructions", encoding="utf-8")
        project_pi = self.project / ".pi"
        project_pi.mkdir()
        (project_pi / "SYSTEM.md").write_text("Project Pi system", encoding="utf-8")
        (project_pi / "APPEND_SYSTEM.md").write_text("Project Pi appendix", encoding="utf-8")
        magic = sqlite3.connect(self.magic_db)
        claude = sqlite3.connect(self.claude_db)
        self.addCleanup(magic.close)
        self.addCleanup(claude.close)
        for conn in (magic, claude):
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
        magic.execute("CREATE TABLE compartments (session_id TEXT, sequence INTEGER, title TEXT, content TEXT, p1 TEXT)")
        magic.execute("INSERT INTO compartments VALUES (?, 1, 'Compartment', 'stale', 'Magic WAL content')", (SESSION,))
        magic.commit()
        claude.execute("CREATE TABLE session_summaries (id INTEGER PRIMARY KEY, sdk_session_id TEXT, project TEXT, completed TEXT)")
        claude.execute("INSERT INTO session_summaries (sdk_session_id, project, completed) VALUES (?, 'fixture', 'Claude WAL content')", (SESSION,))
        claude.commit()
        watched = [self.session, self.magic_db, self.claude_db]
        watched.extend(Path(str(db) + suffix) for db in (self.magic_db, self.claude_db) for suffix in ("-wal", "-shm"))
        before = {str(path): path.read_bytes() for path in watched}
        rc, report = self.inspect()
        self.assertEqual(rc, 0)
        self.assertIn("Magic WAL content", str(report["magic_context"]))
        self.assertIn("Claude WAL content", str(report["claude_mem"]))
        instructions = report["instructions"]
        text = " ".join(item["content"] for item in instructions)
        for value in ("Global Pi instructions", "Project Pi instructions", "Global Pi system", "Project Pi system",
                      "Global Pi appendix", "Project Pi appendix"):
            self.assertIn(value, text)
        self.assertNotIn("Shadowed instructions", [item["content"] for item in instructions if item["kind"] == "context"])
        companions = {item["content"] for item in instructions if item["kind"] == "companion_rule"}
        self.assertEqual(companions, {"Shadowed instructions", "Companion Claude instructions", "Companion Gemini instructions"})
        project_system = next(item for item in instructions if item["content"] == "Project Pi system")
        self.assertIn("trusted", project_system["condition"])
        self.assertEqual(before, {str(path): path.read_bytes() for path in watched})
        self.assertFalse(self.session.read_bytes().endswith(b"\n"))
        self.http.assert_not_called()

    def test_legacy_linear_history_and_invalid_direct_file(self):
        legacy = write_jsonl(self.scope / "--project--" / "legacy.jsonl", [
            {"type": "session", "id": "legacy-session", "cwd": str(self.project)},
            {"type": "message", "message": {"role": "user", "content": "old prompt"}},
            {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "old answer"}]}},
            {"type": "compaction", "summary": "legacy summary", "firstKeptEntryIndex": 1, "tokensBefore": 300},
        ])
        before = legacy.read_bytes()
        rc, report = self.inspect(str(legacy))
        self.assertEqual(rc, 0)
        self.assertEqual(report["details"]["leaf_id"], "legacy-3")
        self.assertEqual(report["details"]["context_entry_ids"], ["legacy-3", "legacy-1", "legacy-2"])
        self.assertEqual(report["details"]["turns"][0]["user_text"], "old prompt")
        self.assertEqual(legacy.read_bytes(), before)
        invalid = write_jsonl(self.root / "invalid.jsonl", [{"type": "session_meta", "payload": {"id": SESSION}}])
        rc, result = self.inspect(str(invalid))
        self.assertEqual(rc, 2)
        self.assertIn("Not a Pi session", result["error"])


if __name__ == "__main__":
    unittest.main()

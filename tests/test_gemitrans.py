#!/usr/bin/env python3
"""Offline test suite for GeminiTranslator (omp_hydrate, omp_bridge, install.sh).

Uses temporary directories, synthetic JSONL trees, synthetic SQLite DBs, and
mock CLI binaries on PATH. Never reads or modifies real user state.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "gemitrans" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import omp_bridge  # noqa: E402
import omp_hydrate  # noqa: E402


def write_jsonl(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def make_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class HydrateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.agent_dir = self.root / "omp_agent"
        self.sessions_dir = self.agent_dir / "sessions" / "--work-demo--"
        self.project_dir = self.root / "demo_repo"
        self.project_dir.mkdir(parents=True, exist_ok=True)

        self.subagent_path = self.root / "subagent_001.jsonl"
        write_jsonl(
            self.subagent_path,
            [
                {"type": "session", "id": "sub-1", "cwd": str(self.project_dir), "timestamp": "2026-12-03T10:00:00Z"},
                {"type": "message", "id": "s1", "parentId": None, "message": {"role": "user", "content": "Audit cache keys"}},
                {"type": "message", "id": "s2", "parentId": "s1", "message": {"role": "assistant", "content": [{"type": "text", "text": "Found stale cache key in auth.ts"}]}},
            ],
        )

        self.session_id = "019a8c3d-1111-2222-3333-444455556666"
        self.session_file = self.sessions_dir / f"2026-12-03T10-00-00_{self.session_id}.jsonl"
        write_jsonl(
            self.session_file,
            [
                {"type": "session", "version": 3, "id": self.session_id, "cwd": str(self.project_dir), "timestamp": "2026-12-03T10:00:00Z"},
                {"type": "session_info", "id": "n0", "parentId": None, "name": "Payment Idempotency Refactor"},
                {"type": "model_change", "id": "m0", "parentId": "n0", "provider": "openai-codex", "modelId": "gpt-6.2-astra"},
                {"type": "thinking_level_change", "id": "t0", "parentId": "m0", "thinkingLevel": "max"},
                {"type": "compaction", "id": "c0", "parentId": "t0", "firstKeptEntryId": "u1", "tokensBefore": 180000, "tokensAfter": 24000, "summary": "Earlier turns established webhook signature verification."},
                {"type": "message", "id": "u1", "parentId": "c0", "timestamp": "2026-12-03T10:05:00Z", "message": {"role": "user", "content": "Check webhook handler"}},
                {"type": "message", "id": "a_abandoned", "parentId": "u1", "timestamp": "2026-12-03T10:06:00Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "ABANDONED_PATH_DO_NOT_USE"}]}},
                {"type": "branch_summary", "id": "bs1", "parentId": "u1", "fromId": "a_abandoned", "summary": "Abandoned naive in-memory set approach."},
                {"type": "message", "id": "a1", "parentId": "bs1", "timestamp": "2026-12-03T10:07:00Z", "message": {"role": "assistant", "content": [
                    {"type": "thinking", "thinking": "Inspecting ledger schema first"},
                    {"type": "toolCall", "id": "call_read_1", "name": "read", "arguments": {"path": "src/webhook.ts"}},
                    {"type": "toolCall", "id": "call_ctx_1", "name": "context_notes", "arguments": {"text": "Keep ledger_entries immutable."}},
                    {"type": "toolCall", "id": "call_task_1", "name": "task", "arguments": {"description": "subagent check"}},
                ]}},
                {"type": "message", "id": "tr1", "parentId": "a1", "message": {"role": "toolResult", "toolCallId": "call_read_1", "toolName": "read", "isError": False, "content": [{"type": "text", "text": "X" * 1200}]}},
                {"type": "message", "id": "tr2", "parentId": "tr1", "message": {"role": "toolResult", "toolCallId": "call_ctx_1", "toolName": "context_notes", "isError": False, "content": [{"type": "text", "text": "ok"}]}},
                {"type": "message", "id": "tr3", "parentId": "tr2", "message": {"role": "toolResult", "toolCallId": "call_task_1", "toolName": "task", "isError": False, "content": [{"type": "text", "text": f"Subagent transcript: {self.subagent_path}"}]}},
                {"type": "message", "id": "a2", "parentId": "tr3", "timestamp": "2026-12-03T10:08:00Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "Ready to add DB idempotency key without touching ledger_entries."}]}},
            ],
        )

        # Ambiguous sibling session sharing prefix "019a"
        self.other_id = "019a9999-aaaa-bbbb-cccc-dddddddddddd"
        write_jsonl(
            self.sessions_dir / f"2026-12-02T09-00-00_{self.other_id}.jsonl",
            [
                {"type": "session", "version": 3, "id": self.other_id, "cwd": "/tmp/other", "timestamp": "2026-12-02T09:00:00Z"},
                {"type": "message", "id": "x1", "parentId": None, "message": {"role": "user", "content": "Other project"}},
            ],
        )

        # Magic Context DB
        self.mc_db = self.root / "magic-context" / "context.db"
        self.mc_db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.mc_db))
        conn.executescript(
            """
            CREATE TABLE compartments (
                id INTEGER PRIMARY KEY, session_id TEXT, sequence INTEGER, start_message INTEGER,
                end_message INTEGER, title TEXT, content TEXT, p1 TEXT, importance INTEGER,
                episode_type TEXT, harness TEXT
            );
            CREATE TABLE session_facts (id INTEGER PRIMARY KEY, session_id TEXT, category TEXT, content TEXT, harness TEXT);
            CREATE TABLE notes (id INTEGER PRIMARY KEY, type TEXT, status TEXT, content TEXT, session_id TEXT, project_path TEXT, updated_at INTEGER);
            CREATE TABLE memories (id INTEGER PRIMARY KEY, project_path TEXT, category TEXT, content TEXT, source_session_id TEXT, status TEXT, importance INTEGER, verification_status TEXT, updated_at INTEGER);
            CREATE TABLE primers (id INTEGER PRIMARY KEY, project_path TEXT, question TEXT, answer TEXT, status TEXT, total_support INTEGER);
            CREATE TABLE user_memories (id INTEGER PRIMARY KEY, content TEXT, status TEXT, updated_at INTEGER);
            """
        )
        conn.execute(
            "INSERT INTO compartments (session_id, sequence, start_message, end_message, title, content, p1, importance, episode_type, harness) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (self.session_id, 1, 1, 12, "Webhook Auth Baseline", "old", "Verified HMAC SHA-256 signature verification", 85, "design", "pi"),
        )
        conn.execute(
            "INSERT INTO session_facts (session_id, category, content, harness) VALUES (?,?,?,?)",
            (self.session_id, "constraint", "Never drop ledger_entries columns", "pi"),
        )
        conn.execute(
            "INSERT INTO notes (type, status, content, session_id, project_path, updated_at) VALUES (?,?,?,?,?,?)",
            ("session", "active", "Pending rollout check on staging", self.session_id, str(self.project_dir), 100),
        )
        conn.execute(
            "INSERT INTO memories (project_path, category, content, source_session_id, status, importance, verification_status, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (str(self.project_dir), "architecture", "Idempotency keys expire after 24h", self.session_id, "active", 90, "verified", 100),
        )
        conn.execute(
            "INSERT INTO primers (project_path, question, answer, status, total_support) VALUES (?,?,?,?,?)",
            (str(self.project_dir), "Where do webhooks enter?", "src/webhook.ts:handleCallback", "active", 3),
        )
        conn.execute(
            "INSERT INTO user_memories (content, status, updated_at) VALUES (?,?,?)",
            ("Prefers concise Chinese explanations", "active", 100),
        )
        conn.commit()
        conn.close()

        # Claude Mem DB
        self.cm_db = self.root / "claude-mem.db"
        host = socket.gethostname()
        slug = f"{self.project_dir.name}-{hashlib.sha256(f'{host}:{self.project_dir}'.encode()).hexdigest()[:12]}"
        cm = sqlite3.connect(str(self.cm_db))
        cm.executescript(
            """
            CREATE TABLE session_summaries (id INTEGER PRIMARY KEY, sdk_session_id TEXT, project TEXT, created_at TEXT, completed TEXT);
            CREATE TABLE observations (id INTEGER PRIMARY KEY, sdk_session_id TEXT, project TEXT, tool_name TEXT, type TEXT, title TEXT, subtitle TEXT, narrative TEXT, text TEXT, facts TEXT, files_modified TEXT, created_at TEXT);
            CREATE TABLE user_prompts (id INTEGER PRIMARY KEY, sdk_session_id TEXT, project TEXT, prompt_number INTEGER, prompt_text TEXT, created_at TEXT);
            """
        )
        cm.execute(
            "INSERT INTO session_summaries (sdk_session_id, project, created_at, completed) VALUES (?,?,?,?)",
            (f"omp-{host}-{self.session_id}-{slug}", slug, "2026-12-03", "Mapped callback endpoints"),
        )
        cm.execute(
            "INSERT INTO observations (sdk_session_id, project, tool_name, type, title, narrative, created_at) VALUES (?,?,?,?,?,?,?)",
            (f"omp-{host}-{self.session_id}-{slug}", slug, "edit", "decision", "Use unique constraint", "Picked unique(provider, event_id) index", "2026-12-03"),
        )
        cm.commit()
        cm.close()

        # OMP native memories.db
        self.omp_mem_db = self.agent_dir / "memories.db"
        om = sqlite3.connect(str(self.omp_mem_db))
        om.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY, session_id TEXT, content TEXT)")
        om.execute("INSERT INTO facts (session_id, content) VALUES (?, ?)", (self.session_id, "OMP native memory: Redis unavailable in test env"))
        om.commit()
        om.close()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_tree_hydration_and_memories(self) -> None:
        env = {
            "PI_CODING_AGENT_DIR": str(self.agent_dir),
            "MAGIC_CONTEXT_DB": str(self.mc_db),
            "CLAUDE_MEM_DB": str(self.cm_db),
        }
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(omp_hydrate, "check_omp_lease", return_value={"status": "held", "source": "omp_cli"}):
                buf_out = []
                with mock.patch("builtins.print", side_effect=lambda *a, **k: buf_out.append(" ".join(str(x) for x in a))):
                    rc = omp_hydrate.main(["inspect", "019a8c3d", "--no-http", "--json"])
                self.assertEqual(rc, 0)
                data = json.loads("\n".join(buf_out))

        details = data["details"]
        self.assertEqual(details["session_id"], self.session_id)
        self.assertEqual(details["active_model"], "openai-codex/gpt-6.2-astra")
        self.assertEqual(details["thinking_level"], "max")
        self.assertEqual(details["session_name"], "Payment Idempotency Refactor")
        self.assertEqual(details["persisted_goal"]["status"], "none")
        self.assertEqual(details["context_notes"]["latest"], "Keep ledger_entries immutable.")
        self.assertEqual(len(details["compactions"]), 1)
        self.assertEqual(len(details["branch_summaries"]), 1)
        self.assertEqual(details["abandoned_branch_count"], 1)
        self.assertEqual(len(details["subagents"]), 1)
        self.assertIn("stale cache key", details["subagents"][0]["result_preview"])

        # Ensure abandoned branch text is NOT in active turns
        all_assistant_text = "\n".join(
            t_txt for turn in details["turns"] for t_txt in turn["assistant_texts"]
        )
        self.assertNotIn("ABANDONED_PATH_DO_NOT_USE", all_assistant_text)
        self.assertIn("Ready to add DB idempotency key", all_assistant_text)

        # Memory layers populated
        self.assertEqual(len(data["magic_context"]["compartments"]), 1)
        self.assertEqual(len(data["magic_context"]["session_facts"]), 1)
        self.assertEqual(len(data["magic_context"]["notes"]), 1)
        self.assertEqual(len(data["magic_context"]["memories"]), 1)
        self.assertEqual(len(data["magic_context"]["primers"]), 1)
        self.assertEqual(len(data["magic_context"]["user_memories"]), 1)
        self.assertEqual(len(data["claude_mem"]["observations"]), 1)
        self.assertEqual(len(data["omp_memories"]["entries"]), 1)

    def _inspect_json(self, *args):
        with mock.patch("builtins.print") as printed:
            rc = omp_hydrate.main([*args, "--sessions-dir", str(self.sessions_dir.parent), "--json"])
        return rc, json.loads(printed.call_args.args[0])

    def test_resolve_only_uses_v3_title_without_opening_unrelated_transcripts(self) -> None:
        write_jsonl(self.session_file, [
            {"type": "title", "v": 1, "title": "Updated title"},
            {"type": "session", "version": 3, "id": self.session_id, "title": "Old title", "cwd": str(self.project_dir)},
            {"type": "message", "id": "large", "parentId": None, "message": {"role": "assistant", "content": "x" * 200_000}},
            {"type": "message", "id": "user", "parentId": "large", "message": {"role": "user", "content": "After byte limit"}},
        ])
        open_path = Path.open

        def open_only_target(path, *args, **kwargs):
            if path != self.session_file:
                raise AssertionError(f"Unexpected session open: {path}")
            return open_path(path, *args, **kwargs)

        with mock.patch.object(Path, "open", open_only_target), mock.patch.object(
            omp_hydrate, "reconstruct_session_tree", side_effect=AssertionError("Unexpected transcript read")
        ):
            rc, data = self._inspect_json("inspect", self.session_id, "--resolve-only")
        self.assertEqual(rc, 0)
        self.assertEqual(data["session"]["title"], "Updated title")
        self.assertEqual(data["session"]["cwd"], str(self.project_dir))
        self.assertEqual(data["session"]["first_user_preview"], "")
        self.assertEqual(set(data["not_read"]), {"transcript", "magic_context", "claude_mem", "goal", "lease", "omp_memories", "project_docs"})
        rc, titled = self._inspect_json("inspect", "updated title", "--resolve-only")
        self.assertEqual((rc, titled["session"]["session_id"]), (0, self.session_id))

    def test_goal_status_replays_active_leaf_not_last_physical_goal(self) -> None:
        header = {"type": "session", "version": 3, "id": self.session_id}
        goal = {"id": "goal-1", "objective": "Validate handoff", "tokensUsed": 10,
                "timeUsedSeconds": 3, "createdAt": 1, "updatedAt": 2}
        active = {"type": "mode_change", "id": "active", "parentId": None, "mode": "goal",
                  "data": {"goal": {**goal, "status": "active"}}}
        paused = {"type": "mode_change", "id": "paused", "parentId": "active", "mode": "goal_paused",
                  "data": {"goal": {**goal, "status": "paused"}}}
        dropped = {"type": "mode_change", "id": "drop", "parentId": "active", "mode": "none"}
        late = {"type": "model_usage", "id": "late", "parentId": "drop", "activeLeafId": "paused"}
        def updated(status, mode):
            return {**paused, "mode": mode, "data": {"goal": {**goal, "status": status}}}

        cases = [([], "active"), ([paused, dropped, late], "paused"),
                 ([paused, dropped], "none"), ([{**late, "activeLeafId": None}], "none"),
                 ([updated("budget-limited", "goal")], "budget-limited"),
                 ([updated("complete", "goal_paused")], "complete")]
        for tail, expected in cases:
            with self.subTest(status=expected, tail=tail):
                rows = [header, active, *tail]
                write_jsonl(self.session_file, rows)
                before = self.session_file.read_bytes()
                rc, payload = self._inspect_json("goal-status", str(self.session_file))
                self.assertEqual((rc, payload["session_id"], payload["status"]), (0, self.session_id, expected))
                self.assertEqual(payload.get("goal", {}).get("objective"), goal["objective"] if expected != "none" else None)
                self.assertEqual(self.session_file.read_bytes(), before)

    def test_goal_status_distinguishes_invalid_or_missing_state(self) -> None:
        header = {"type": "session", "version": 3, "id": self.session_id}
        incomplete = {"type": "mode_change", "id": "bad", "parentId": None, "mode": "goal", "data": {"goal": {"status": "active"}}}
        for rows, expected in [([header], "none"), ([{**header, "version": 2}], "unknown"), ([header, incomplete], "unknown")]:
            with self.subTest(rows=rows):
                write_jsonl(self.session_file, rows)
                rc, payload = self._inspect_json("goal-status", self.session_id)
                self.assertEqual((rc, payload["status"]), (0, expected))
        write_jsonl(self.session_file, [header])
        with self.session_file.open("a", encoding="utf-8") as fh:
            fh.write('{"type":"mode_change"')
        rc, payload = self._inspect_json("goal-status", self.session_id)
        self.assertEqual((rc, payload["status"]), (0, "unknown"))
        rc, payload = self._inspect_json("goal-status", "latest")
        self.assertEqual(rc, 2)
        self.assertEqual(payload["candidates"], [])

    def test_ambiguous_prefix_fails_cleanly(self) -> None:
        with mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(self.agent_dir)}, clear=False):
            buf = []
            with mock.patch("builtins.print", side_effect=lambda *a, **k: buf.append(" ".join(str(x) for x in a))):
                rc = omp_hydrate.main(["inspect", "019a", "--no-http", "--json"])
            self.assertEqual(rc, 2)
            payload = json.loads("\n".join(buf))
            self.assertIn("Ambiguous", payload["error"])
            self.assertEqual(len(payload["candidates"]), 2)

    def test_latest_respects_cwd_and_markdown_render(self) -> None:
        env = {
            "PI_CODING_AGENT_DIR": str(self.agent_dir),
            "MAGIC_CONTEXT_DB": str(self.mc_db),
            "CLAUDE_MEM_DB": str(self.cm_db),
        }
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(omp_hydrate, "check_omp_lease", return_value={"status": "free", "source": "omp_cli"}):
                buf = []
                with mock.patch("builtins.print", side_effect=lambda *a, **k: buf.append(" ".join(str(x) for x in a))):
                    rc = omp_hydrate.main(["inspect", "latest", "--cwd", str(self.project_dir), "--no-http"])
                self.assertEqual(rc, 0)
                md = "\n".join(buf)
                self.assertIn("Payment Idempotency Refactor", md)
                self.assertIn("Keep ledger_entries immutable.", md)
                self.assertIn("Magic Context", md)
                self.assertIn("Claude Mem", md)


class BridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mock_bin = self.root / "bin"
        self.mock_bin.mkdir()
        self.state_file = self.root / "state.json"
        self.handoffs_dir = self.root / "handoffs"
        self.log_file = self.root / "calls.log"
        inventory = mock.patch.object(omp_bridge, "scan_processes", return_value=([], []))
        inventory.start()
        self.addCleanup(inventory.stop)

        # Mock herdr
        make_exec(
            self.mock_bin / "herdr",
            f"""#!/usr/bin/env python3
import json, os, sys
log = {str(self.log_file)!r}
args = sys.argv[1:]
with open(log, "a") as fh:
    fh.write("herdr " + json.dumps(args) + "\\n")
if args == ["agent", "list"]:
    print(json.dumps({{"agents": [{{"name": "omp-main", "pane_id": "w1:p2", "agent": "omp", "status": "idle", "cwd": "/tmp/proj"}}]}}))
elif args == ["pane", "list"]:
    print(json.dumps({{"panes": [{{"pane_id": "w1:p2", "title": "omp"}}]}}))
elif args[:2] == ["agent", "get"]:
    if os.environ.get("MOCK_HERDR_BLOCKED") == "1":
        print("status: blocked")
    else:
        print("status: idle")
elif args[:2] == ["agent", "read"]:
    print("omp> Ready for next spec")
elif args[:2] == ["agent", "prompt"]:
    print("accepted")
""",
        )

        # Mock tern
        make_exec(
            self.mock_bin / "tern",
            f"""#!/usr/bin/env python3
import json, sys
log = {str(self.log_file)!r}
args = sys.argv[1:]
with open(log, "a") as fh:
    fh.write("tern " + json.dumps(args) + "\\n")
if args == ["ls", "--json"]:
    print(json.dumps({{"sessions": [{{"name": "work", "tabs": [{{"title": "main", "panes": [{{"id": "b7", "program": "omp", "cwd": "/tmp/proj", "focused": True}}]}}]}}]}}))
elif args[:1] == ["capture"]:
    print("tern surface: omp waiting")
elif args[:1] == ["send"]:
    print("ok")
""",
        )

        # Mock omp
        make_exec(
            self.mock_bin / "omp",
            f"""#!/usr/bin/env python3
import json, os, sys
log = {str(self.log_file)!r}
args = sys.argv[1:]
with open(log, "a") as fh:
    fh.write("omp " + json.dumps(args) + "\\n")
if args[:3] == ["session", "lease", "--json"]:
    sid = args[-1]
    if os.environ.get("MOCK_OMP_HELD") == "1":
        print(json.dumps({{"held": [sid], "unknown": []}}))
    else:
        print(json.dumps({{"held": [], "unknown": []}}))
elif args[:2] == ["-p", "--resume"]:
    print("omp-resume completed")
""",
        )

        # Mock osascript + pbcopy (no real Terminal.app GUI interaction in tests)
        make_exec(
            self.mock_bin / "osascript",
            f"""#!/usr/bin/env python3
import json, os, sys
log = {str(self.log_file)!r}
script = sys.argv[-1]
with open(log, "a") as fh:
    fh.write("osascript " + json.dumps(script) + "\\n")
if "NOT_RUNNING" in script:
    print("42\\t1\\ttrue\\ttrue\\t/dev/ttys001\\tlogin,zsh,omp\\tomp — proj")
elif "contents of tab" in script:
    print("terminal screen line 1\\nterminal screen line 2")
elif "System Events" in script and os.environ.get("MOCK_ACCESSIBILITY_ERR") == "1":
    sys.stderr.write("not allowed assistive access (-1719)")
    sys.exit(1)
else:
    print("ok")
""",
        )
        make_exec(
            self.mock_bin / "pbcopy",
            f"""#!/usr/bin/env python3
import sys
data = sys.stdin.read()
with open({str(self.log_file)!r}, "a") as fh:
    fh.write("pbcopy len=" + str(len(data)) + "\\n")
""",
        )
        make_exec(
            self.mock_bin / "pgrep",
            """#!/usr/bin/env python3
import os, sys
sys.exit(1 if os.environ.get("MOCK_TERMINAL_RUNNING") == "0" else 0)
""",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _base_env(self, extra: dict) -> dict:
        env = {
            "PATH": f"{self.mock_bin}:/usr/bin:/bin",
            "GEMITRANS_STATE_FILE": str(self.state_file),
            "GEMITRANS_HANDOFFS_DIR": str(self.handoffs_dir),
            "HERDR_ENV": "",
            "TERN_COMPLETE": "",
        }
        env.update(extra)
        return env

    def test_herdr_send_and_dynamic_memory(self) -> None:
        env = self._base_env({"HERDR_ENV": "1"})
        with mock.patch.dict(os.environ, env, clear=False):
            buf = []
            with mock.patch("builtins.print", side_effect=lambda *a, **k: buf.append(" ".join(str(x) for x in a))):
                rc = omp_bridge.main(["send", "--session-id", "ses-1", "--cwd", "/tmp/proj", "--text", "Run tests", "--json"])
            self.assertEqual(rc, 0)
            res = json.loads("\n".join(buf))
            self.assertTrue(res["ok"])
            self.assertEqual(res["backend"], "herdr")
            self.assertEqual(res["target"], "omp-main")

            # Verify state persisted and subsequent discover remembers herdr
            buf2 = []
            with mock.patch("builtins.print", side_effect=lambda *a, **k: buf2.append(" ".join(str(x) for x in a))):
                rc2 = omp_bridge.main(["discover", "--session-id", "ses-1", "--cwd", "/tmp/proj", "--json"])
            self.assertEqual(rc2, 0)
            disc = json.loads("\n".join(buf2))
            self.assertEqual(disc["recommended_backend"], "herdr")
            self.assertEqual(disc["recommended_target"], "omp-main")

    def test_herdr_refuses_blocked_agent(self) -> None:
        env = self._base_env({"HERDR_ENV": "1", "MOCK_HERDR_BLOCKED": "1"})
        with mock.patch.dict(os.environ, env, clear=False):
            buf_err = []
            with mock.patch("builtins.print", side_effect=lambda *a, **k: buf_err.append(" ".join(str(x) for x in a))):
                rc = omp_bridge.main(["send", "--backend", "herdr", "--target", "omp-main", "--text", "hi", "--json"])
            self.assertEqual(rc, 1)
            self.assertIn("blocked", "\n".join(buf_err).lower())

    def test_tern_send_and_dynamic_switch(self) -> None:
        # First pretend herdr was last used, then run outside Herdr -> should adapt to tern and update memory
        omp_bridge_state = {"version": 1, "last_backend": "herdr", "last_target": "omp-main", "session_bindings": {}}
        self.state_file.write_text(json.dumps(omp_bridge_state), encoding="utf-8")

        env = self._base_env({"HERDR_ENV": "0", "TERN_COMPLETE": "1"})
        with mock.patch.dict(os.environ, env, clear=False):
            buf = []
            with mock.patch("builtins.print", side_effect=lambda *a, **k: buf.append(" ".join(str(x) for x in a))):
                rc = omp_bridge.main(["send", "--session-id", "ses-2", "--cwd", "/tmp/proj", "--text", "Line1\nLine2", "--json"])
            self.assertEqual(rc, 0)
            res = json.loads("\n".join(buf))
            self.assertEqual(res["backend"], "tern")
            self.assertEqual(res["target"], "b7")

            saved = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["last_backend"], "tern")
            self.assertEqual(saved["session_bindings"]["ses-2"]["target"], "b7")

    def test_terminal_app_multiline_accessibility_fallback(self) -> None:
        env = self._base_env({"MOCK_ACCESSIBILITY_ERR": "1"})
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(sys, "platform", "darwin"):
                buf = []
                with mock.patch("builtins.print", side_effect=lambda *a, **k: buf.append(" ".join(str(x) for x in a))):
                    rc = omp_bridge.main(["send", "--backend", "terminal-app", "--target", "42:1", "--session-id", "ses-3", "--text", "A\nB", "--json"])
                self.assertEqual(rc, 0)
                res = json.loads("\n".join(buf))
                self.assertTrue(res["ok"])
                self.assertIn("handoff file pointer", res["method"])
                self.assertTrue(Path(res["handoff_file"]).is_file())

    def test_omp_resume_respects_lease(self) -> None:
        env_held = self._base_env({"MOCK_OMP_HELD": "1"})
        with mock.patch.dict(os.environ, env_held, clear=False):
            buf = []
            with mock.patch("builtins.print", side_effect=lambda *a, **k: buf.append(" ".join(str(x) for x in a))):
                rc = omp_bridge.main(["send", "--backend", "omp-resume", "--session-id", "ses-4", "--text", "hello", "--json"])
            self.assertEqual(rc, 2)
            self.assertIn("Session lease is held", "\n".join(buf))

        env_free = self._base_env({"MOCK_OMP_HELD": "0"})
        with mock.patch.dict(os.environ, env_free, clear=False):
            buf = []
            with mock.patch("builtins.print", side_effect=lambda *a, **k: buf.append(" ".join(str(x) for x in a))):
                rc = omp_bridge.main(["send", "--backend", "omp-resume", "--session-id", "ses-4", "--text", "hello", "--json"])
            self.assertEqual(rc, 0)
            res = json.loads("\n".join(buf))
            self.assertTrue(res["ok"])

    def test_ambiguous_omp_panes_flagged_in_discover(self) -> None:
        make_exec(
            self.mock_bin / "herdr",
            """#!/usr/bin/env python3
import json, sys
if sys.argv[1:] == ["agent", "list"]:
    print(json.dumps({"agents": [
        {"name": "omp-a", "pane_id": "w1:p2", "agent": "omp", "status": "idle", "cwd": "/tmp/a"},
        {"name": "omp-b", "pane_id": "w1:p3", "agent": "omp", "status": "idle", "cwd": "/tmp/b"},
    ]}))
""",
        )
        env = self._base_env({"HERDR_ENV": "1"})
        with mock.patch.dict(os.environ, env, clear=False):
            buf = []
            with mock.patch("builtins.print", side_effect=lambda *a, **k: buf.append(" ".join(str(x) for x in a))):
                rc = omp_bridge.main(["discover", "--session-id", "new-unbound-ses", "--json"])
            self.assertEqual(rc, 0)
            disc = json.loads("\n".join(buf))
            self.assertEqual(disc["recommended_backend"], "herdr")
            self.assertTrue(disc["ambiguous_targets"])


class InstallerTests(unittest.TestCase):
    def test_install_symlink_and_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "skills_root"
            install_sh = REPO_ROOT / "scripts" / "install.sh"
            proc1 = subprocess.run(["bash", str(install_sh), "--target", str(target)], capture_output=True, text=True)
            self.assertEqual(proc1.returncode, 0, proc1.stderr)
            installed = target / "gemitrans"
            self.assertTrue(installed.is_symlink())
            self.assertTrue((installed / "SKILL.md").is_file())

            # Idempotent re-run
            proc2 = subprocess.run(["bash", str(install_sh), "--target", str(target)], capture_output=True, text=True)
            self.assertEqual(proc2.returncode, 0, proc2.stderr)

            # Copy mode with --force
            proc3 = subprocess.run(["bash", str(install_sh), "--copy", "--force", "--target", str(target)], capture_output=True, text=True)
            self.assertEqual(proc3.returncode, 0, proc3.stderr)
            self.assertFalse(installed.is_symlink())
            self.assertTrue((installed / "scripts" / "omp_hydrate.py").is_file())


if __name__ == "__main__":
    unittest.main()

"""Offline tests for the pinned T3 Code thread-show adapter; no T3 server is started."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import stat
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock


SCRIPT_DIR = Path(__file__).resolve().parents[1] / "skills" / "gemitrans" / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
import t3code_hydrate as hydrate


# pingdotgg/t3code@38576e11ca947446aa272b45154539762a926c96:
# apps/server/src/cli/thread.ts:1211-1250 (show JSON and message shape),
# packages/contracts/src/orchestratorMcp.ts:525-573 (thread detail).
THREAD_ID = "thread:delegated-task:example"
THREAD = {
    "threadId": THREAD_ID,
    "projectId": "project-1",
    "title": "Inspect checkout",
    "link": "http://127.0.0.1/thread/example",
    "createdBy": "user",
    "creationSource": "web",
    "status": "running",
    "latestRunId": "run-2",
    "activeRunId": "run-2",
    "providerInstanceId": "codex",
    "model": "sample-model",
    "runtimeMode": "full-access",
    "interactionMode": "default",
    "linkedPullRequest": None,
    "titleRegeneration": None,
    "branch": "feature/work",
    "worktreePath": "/repo/worktree space",
    "parentThreadId": None,
    "relationshipToParent": None,
    "runCount": 2,
    "itemCount": 9,
    "pendingRequestCount": 2,
    "pendingQuestionRequestIds": ["question-1"],
    "archived": False,
    "settled": False,
    "settledAt": None,
    "snoozed": False,
    "snoozedUntil": None,
    "createdAt": "2026-01-01T00:00:00.000Z",
    "updatedAt": "2026-01-02T00:00:00.000Z",
}
MESSAGES = [
    {"role": "user", "runId": "run-1", "text": "First question"},
    {"role": "assistant", "runId": "run-1", "text": "First answer"},
    {"role": "system", "runId": None, "text": "System context"},
    {"role": "assistant", "runId": "run-2", "text": "Current answer\n```\nquoted\n```"},
]


def response(thread=None, messages=None, error=None):
    return {
        "thread": copy.deepcopy(THREAD if thread is None else thread),
        "messages": copy.deepcopy(MESSAGES if messages is None else messages),
        "error": error,
    }


def completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class T3AdapterTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(hydrate.subprocess, "run", autospec=True)
        self.run = patcher.start()
        self.addCleanup(patcher.stop)
        self.run.return_value = completed(stdout=json.dumps(response()))

    def cli(self, *args, as_json=True):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = hydrate.main([*args, *( ["--json"] if as_json else [] )])
        return code, json.loads(stdout.getvalue()) if as_json else stdout.getvalue(), stderr.getvalue()

    def assert_only_thread_show(self):
        self.assertEqual(self.run.call_count, 1)
        args, kwargs = self.run.call_args
        command = args[0]
        self.assertEqual(command[1:3], ["thread", "show"])
        self.assertTrue(all("sqlite" not in str(arg).lower() for arg in command))
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])

    def test_exact_read_only_command_and_thread_worktree_pending_fields(self):
        code, report, stderr = self.cli(
            "inspect", THREAD_ID, "--base-dir", "/T3 data/base", "--t3-bin", "/tools/my t3",
            "--max-messages", "2",
        )
        self.assertEqual((code, stderr), (0, ""))
        self.assert_only_thread_show()
        self.assertEqual(self.run.call_args.args[0], [
            "/tools/my t3", "thread", "show", THREAD_ID, "--messages", "2", "--json",
            "--base-dir", "/T3 data/base",
        ])
        self.assertEqual(report["thread"], THREAD)
        self.assertEqual(report["project"], {
            "project_id": "project-1", "workspace_root": None,
            "worktree_path": "/repo/worktree space", "branch": "feature/work",
        })
        self.assertEqual(report["messages"], MESSAGES[-2:])
        self.assertEqual((report["messages_received"], report["max_messages"]), (4, 2))
        self.assertEqual(report["provider"]["provider_instance_id"], "codex")
        self.assertEqual(report["pending"]["request_count"], 2)
        self.assertTrue(report["pending"]["waiting_for_input"])
        self.assertEqual(report["pending"]["question_request_ids"], ["question-1"])
        self.assertIsNone(report["pending"]["approval_details"])
        self.assertEqual((report["read_only"], report["dispatch_eligible"], report["recommended_delivery"]),
                         (True, False, "clipboard"))

    def test_hydrator_never_opens_sqlite_or_local_files(self):
        with mock.patch("sqlite3.connect", side_effect=AssertionError("SQLite access")) as connect, \
                mock.patch("builtins.open", side_effect=AssertionError("file access")) as builtin_open, \
                mock.patch("io.open", side_effect=AssertionError("file access")) as io_open, \
                mock.patch("os.open", side_effect=AssertionError("file access")) as os_open, \
                mock.patch.object(Path, "open", side_effect=AssertionError("file access")) as path_open:
            code, report, stderr = self.cli("inspect", THREAD_ID)
            self.assertEqual((code, stderr), (0, ""))
            self.assertTrue(report["read_only"])
            self.assert_only_thread_show()
            for accessor in (connect, builtin_open, io_open, os_open, path_open):
                accessor.assert_not_called()

    def test_native_provider_session_and_commands_are_not_guessed(self):
        for instance in ("omp", "codex", "pi", "opencode", "custom-instance"):
            with self.subTest(instance=instance):
                self.run.reset_mock()
                thread = {**THREAD, "providerInstanceId": instance}
                self.run.return_value = completed(stdout=json.dumps(response(thread=thread)))
                code, report, _ = self.cli("inspect", THREAD_ID)
                self.assertEqual(code, 0)
                self.assertEqual(report["provider"]["provider_instance_id"], instance)
                self.assertIsNone(report["provider"]["driver"])
                self.assertIsNone(report["provider"]["provider_session_id"])
                self.assertIsNone(report["provider"]["native_session_id"])
                self.assertIn("neither", report["provider"]["native_session_note"])
                hydration = report["follow_up_hydration"]
                self.assertFalse(hydration["mapping_available"])
                self.assertEqual(set(hydration["commands"]), {"omp", "codex", "pi", "opencode"})
                for name, command in hydration["commands"].items():
                    self.assertIn(f"<VERIFIED_{name.upper()}_SESSION_ID>", command)
                    self.assertIn("<WORKTREE_PATH>" if name in {"omp", "pi"} else
                                  "<CODEX_HOME>" if name == "codex" else "<OPENCODE_DB>", command)
                self.assertIn("only after independently verifying", report["follow_up_note"])
                self.assert_only_thread_show()

    def test_environment_is_inherited_and_explicit_base_dir_is_forwarded(self):
        seen = []

        def run(command, **kwargs):
            seen.append((os.environ.get("T3CODE_HOME"), command, kwargs))
            return completed(stdout=json.dumps(response()))

        self.run.side_effect = run
        with mock.patch.dict(os.environ, {"T3CODE_HOME": "/env/t3 home"}):
            code, _, _ = self.cli("inspect", THREAD_ID)
            self.assertEqual(code, 0)
            self.assert_only_thread_show()
            self.assertEqual(seen[-1][0], "/env/t3 home")
            self.assertNotIn("--base-dir", seen[-1][1])
            self.assertNotIn("env", seen[-1][2])
            self.run.reset_mock()
            code, _, _ = self.cli("inspect", THREAD_ID, "--base-dir", "/explicit/home")
            self.assertEqual(code, 0)
            self.assert_only_thread_show()
            self.assertEqual(seen[-1][0], "/env/t3 home")
            self.assertEqual(seen[-1][1][-2:], ["--base-dir", "/explicit/home"])
            self.assertNotIn("env", seen[-1][2])

    def test_default_and_zero_message_limits(self):
        code, report, _ = self.cli("inspect", THREAD_ID)
        self.assertEqual(code, 0)
        self.assertEqual(report["messages"], MESSAGES)
        self.assertEqual(report["max_messages"], 10)
        self.assertEqual(self.run.call_args.args[0][4:6], ["--messages", "10"])
        self.assert_only_thread_show()
        self.run.reset_mock()
        code, report, _ = self.cli("inspect", THREAD_ID, "--max-messages", "0")
        self.assertEqual(code, 0)
        self.assertEqual(report["messages"], [])
        self.assertEqual(self.run.call_args.args[0][4:6], ["--messages", "0"])
        self.assert_only_thread_show()

    def test_latest_selector_is_rejected_and_special_characters_stay_argv_data(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as error:
                hydrate.main(["inspect", "latest"])
        self.assertEqual(error.exception.code, 2)
        self.run.assert_not_called()

        value = "thread; echo dangerous"
        self.run.return_value = completed(stdout=json.dumps(response(thread={**THREAD, "threadId": value})))
        code, report, _ = self.cli("inspect", value)
        self.assertEqual(code, 0)
        self.assertEqual(report["thread"]["threadId"], value)
        self.assertEqual(self.run.call_args.args[0][3], value)
        self.assert_only_thread_show()

    def test_option_like_identifiers_and_base_dir_remain_data(self):
        value = "--help"
        self.run.return_value = completed(stdout=json.dumps(response(thread={**THREAD, "threadId": value})))
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = hydrate.main(["inspect", "--json", "--base-dir=--other", "--", value])
        self.assertEqual((code, stderr.getvalue()), (0, ""))
        self.assertEqual(json.loads(stdout.getvalue())["thread"]["threadId"], value)
        self.assertEqual(self.run.call_args.args[0], [
            "t3", "thread", "show", "--messages", "10", "--json", "--base-dir=--other", "--", value,
        ])
        self.assert_only_thread_show()

    def test_missing_thread_and_invalid_limits_never_invoke_t3(self):
        cases = [
            ["inspect"], ["inspect", ""], ["inspect", "   "],
            ["inspect", THREAD_ID, "--max-messages", "-1"],
            ["inspect", THREAD_ID, "--max-messages", "one"],
        ]
        for args in cases:
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    hydrate.main(args)
                self.assertNotEqual(error.exception.code, 0)
                self.run.assert_not_called()

    def test_no_question_and_no_pending_request_are_distinct_from_approval_details(self):
        thread = {**THREAD, "pendingRequestCount": 0}
        del thread["pendingQuestionRequestIds"]
        thread["branch"] = None
        thread["worktreePath"] = None
        self.run.return_value = completed(stdout=json.dumps(response(thread=thread)))
        code, report, _ = self.cli("inspect", THREAD_ID)
        self.assertEqual(code, 0)
        self.assertFalse(report["pending"]["waiting_for_input"])
        self.assertEqual(report["pending"]["question_request_ids"], [])
        self.assertIsNone(report["pending"]["approval_details"])
        self.assertIsNone(report["project"]["branch"])
        self.assertIsNone(report["project"]["worktree_path"])
        self.assert_only_thread_show()

    def test_missing_pending_count_is_malformed(self):
        thread = copy.deepcopy(THREAD)
        del thread["pendingRequestCount"]
        self.run.return_value = completed(stdout=json.dumps(response(thread=thread)))
        code, report, _ = self.cli("inspect", THREAD_ID)
        self.assertEqual(code, 2)
        self.assertEqual(report["error_code"], "invalid_output")
        self.assert_only_thread_show()

    def test_markdown_contains_metadata_messages_and_limitations(self):
        self.run.return_value = completed(stdout=json.dumps(response(error="run failed")))
        code, text, stderr = self.cli("inspect", THREAD_ID, "--max-messages", "2", as_json=False)
        self.assertEqual((code, stderr), (0, ""))
        for item in ("# T3 Code thread hydration", THREAD_ID, "project-1", "feature/work",
                     "/repo/worktree space", "question-1", "System context", "Current answer",
                     "run failed", "native provider", "after independently verifying",
                     "clipboard", "````json"):
            self.assertIn(item, text)
        self.assertNotIn("First question", text)
        self.assert_only_thread_show()

    def test_missing_binary_reports_nonzero_json_error(self):
        self.run.side_effect = FileNotFoundError("not found")
        code, report, stderr = self.cli("inspect", THREAD_ID, "--t3-bin", "/missing/t3")
        self.assertEqual((code, stderr), (2, ""))
        self.assertEqual(report["error_code"], "missing_t3")
        self.assertIn("/missing/t3", report["error"])
        self.assertFalse(report["dispatch_eligible"])
        self.assert_only_thread_show()

    def test_server_thread_and_other_cli_errors_are_distinct(self):
        cases = (
            ("No running T3 Code server uses /home. Start T3 Code, then retry.", "server_not_running"),
            ("Could not reach the T3 Code server at http://127.0.0.1:3773.", "server_unreachable"),
            ("Thread thread:delegated-task:example was not found.", "thread_not_found"),
            ("The server refused the request: access denied", "t3_failed"),
        )
        for message, expected in cases:
            with self.subTest(expected=expected):
                self.run.reset_mock()
                self.run.return_value = completed(stderr=message, returncode=1)
                code, report, stderr = self.cli("inspect", THREAD_ID)
                self.assertEqual((code, stderr), (2, ""))
                self.assertEqual(report["error_code"], expected)
                self.assertEqual(report["error"], message)
                self.assert_only_thread_show()

    def test_timeout_and_os_errors_are_nonzero(self):
        cases = (
            (subprocess.TimeoutExpired(cmd=["t3"], timeout=60), "server_unreachable"),
            (PermissionError("not executable"), "t3_failed"),
            (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte"), "invalid_output"),
        )
        for exc, expected in cases:
            with self.subTest(expected=expected):
                self.run.reset_mock()
                self.run.side_effect = exc
                code, report, _ = self.cli("inspect", THREAD_ID)
                self.assertEqual(code, 2)
                self.assertEqual(report["error_code"], expected)
                self.assert_only_thread_show()

    def test_malformed_json_and_invalid_shapes_fail_without_fallback(self):
        cases = [
            "not JSON", "{", "[]", "null", "{}",
            json.dumps({**response(), "thread": None}),
            json.dumps({**response(), "thread": {**THREAD, "threadId": "wrong"}}),
            json.dumps({**response(), "thread": {"threadId": THREAD_ID}}),
            json.dumps({**response(), "thread": {**THREAD, "projectId": None}}),
            json.dumps({**response(), "thread": {**THREAD, "worktreePath": 7}}),
            json.dumps({**response(), "messages": {}}),
            json.dumps({**response(), "messages": [{"role": "user", "text": "missing runId"}]}),
            json.dumps({**response(), "messages": [{"role": "tool", "runId": None, "text": "x"}]}),
            json.dumps({**response(), "error": 13}),
            json.dumps({**response(), "thread": {**THREAD, "pendingRequestCount": -1}}),
            json.dumps({**response(), "thread": {**THREAD, "pendingRequestCount": True}}),
            json.dumps({**response(), "thread": {**THREAD, "pendingQuestionRequestIds": [7]}}),
        ]
        for output in cases:
            with self.subTest(output=output[:40]):
                self.run.reset_mock()
                self.run.return_value = completed(stdout=output)
                code, report, stderr = self.cli("inspect", THREAD_ID)
                self.assertEqual((code, stderr), (2, ""))
                self.assertEqual(report["error_code"], "invalid_output")
                self.assert_only_thread_show()

    def test_plain_errors_are_stderr_and_nonzero(self):
        self.run.return_value = completed(stderr="Thread example was not found.", returncode=1)
        code, stdout, stderr = self.cli("inspect", THREAD_ID, as_json=False)
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("Thread example was not found", stderr)
        self.assert_only_thread_show()

    def test_hydrator_has_requested_executable_mode(self):
        self.assertEqual(stat.S_IMODE((SCRIPT_DIR / "t3code_hydrate.py").stat().st_mode), 0o755)
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

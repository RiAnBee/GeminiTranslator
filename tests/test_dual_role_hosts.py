"""Dual-role host integration and optional Herdr across the existing bridges."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import unittest

import bridge_fixtures as fixture
import codex_bridge
import omp_bridge
import opencode_bridge
import pi_bridge
import test_codex_adapter as codex_fixture


class HostContractTests(unittest.TestCase):
    def test_host_loading_and_send_gate_keep_approval_explicit(self):
        body = (fixture.SKILL / "SKILL.md").read_text(encoding="utf-8")
        _, raw, instructions = body.split("---", 2)
        description = " ".join(raw.split("description: >-", 1)[1].split())
        self.assertLessEqual(len(description.encode("utf-16-le")) // 2, 500)
        for value in ("GeminiTranslator", "/gemitrans", "$gemitrans", "申请中译中", "请求中译中", "gemini 救我",
                      "gemini 救救我", "中译中", "deepseek 救我", "dsh 救我", "DSH", "Pi", "OpenCode", "Orca", "T3 Code"):
            self.assertIn(value, description)
        self.assertIn("--executor omp|codex|pi|opencode", instructions)
        self.assertRegex(instructions, r"\| OMP \|.*`/skill:gemitrans`.*`omp --plugin-dir <repo>`.*`/gemitrans:gemitrans`.*`ask`")
        self.assertRegex(instructions, r"\| Pi \|.*`/skill:gemitrans`.*Plain text")
        self.assertRegex(instructions, r"\| OpenCode 2\.x.*`skill`.*`id: gemitrans`.*`question`")
        self.assertIn("With Orca indicators but no reliable `ORCA_TERMINAL_HANDLE`, refuse Orca routing.", instructions)
        self.assertIn("external host may explicitly request `--backend orca`", instructions)
        self.assertIn("confirmed `--target`", instructions)
        self.assertRegex(instructions, r"\| T3 Code \|.*t3code_hydrate.py.*native provider session ID")
        gate = instructions.split("\n### Send Confirmation Gate\n", 1)[1].split("4. **Dispatch on", 1)[0]
        for tool in ("ask_question", "AskUserQuestion", "ask_user_question", "ask", "question"):
            self.assertIn(f"`{tool}`", gate)
        for required in (
            "A timeout, cancellation, dismissal, empty answer, or pending DSH question is not approval.",
            "`timeout: -1`",
            "`pending: true`",
            "with an empty text field and reject `timedOut`",
            'accept only a submitted single answer of `发送！` represented as `[["发送！"]]`',
            "unanswered `[]`, dismissal, timeout, cancellation, or tool failure never approves",
            "Without a picker, ask in plain text and wait for explicit `发送！` from the user for the current Spec and target",
        ):
            self.assertIn(required, gate)
        self.assertIn("`input_accepted` without `turn_started`", instructions)
        self.assertIn("fresh explicit `发送！` approval for any resend", instructions)
        manifest = json.loads((fixture.REPO / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "0.6.0")
        command = (fixture.REPO / "commands/gemitrans.md").read_text(encoding="utf-8")
        self.assertIn("--executor omp|codex|pi|opencode", command)
        self.assertIn("T3 Code", command)
        self.assertIn("Orca", command)
        reference = (fixture.SKILL / "references/orca-t3code.md").read_text(encoding="utf-8")
        self.assertIn("03d73f1932d9edb85841a0f37ae602948c528900", reference)
        self.assertIn("38576e11ca947446aa272b45154539762a926c96", reference)
        for required in ("ORCA_TERMINAL_HANDLE", "paneKey", "omittedHostIds", "turn_started", "input_accepted",
                         "blocked_permission", "clipboard", "full-access", "thread send"):
            self.assertIn(required, reference)

    def test_python_entry_point_and_helper_permissions(self):
        scripts = fixture.SKILL / "scripts"
        executable_paths = sorted(path for path in scripts.glob("*.py")
                                  if stat.S_IMODE(path.stat().st_mode) & 0o111)
        self.assertIn("t3code_hydrate.py", {path.name for path in executable_paths})
        for path in executable_paths:
            with self.subTest(script=path.name):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)
                result = subprocess.run([sys.executable, str(path), "--help"], capture_output=True,
                                        text=True, timeout=5)
                self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        for name in ("bridge_state.py", "codex_runtime.py", "executor_runtime.py", "orca_backend.py"):
            with self.subTest(helper=name):
                self.assertEqual(stat.S_IMODE((scripts / name).stat().st_mode), 0o644)



class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.env = {"HOME": str(self.home), "PATH": os.defpath}

    def install(self, *argv):
        return subprocess.run(["bash", str(fixture.REPO / "scripts/install.sh"), *argv], cwd=self.home,
                              env=self.env, text=True, capture_output=True, timeout=5)

    def test_symlink_install_uses_shared_and_native_default_roots(self):
        result = self.install("--also-pi", "--also-opencode", "--symlink")
        self.assertEqual(result.returncode, 0, result.stderr)
        for root in (".agents/skills", ".pi/agent/skills", ".config/opencode/skills"):
            target = self.home / root / "gemitrans"
            self.assertTrue(target.is_symlink())
            self.assertEqual(target.resolve(), fixture.SKILL)

    def test_copy_and_force_use_official_env_overrides(self):
        pi = self.home / "Pi profile"
        opencode = self.home / "OpenCode profile"
        xdg = self.home / "XDG config"
        shared = self.home / "shared skills"
        self.env.update(PI_CODING_AGENT_DIR=str(pi), OPENCODE_CONFIG_DIR=str(opencode), XDG_CONFIG_HOME=str(xdg))
        argv = ("--also-pi", "--also-opencode", "--target", str(shared))
        result = self.install(*argv, "--symlink")
        self.assertEqual(result.returncode, 0, result.stderr)
        refused = self.install(*argv, "--copy")
        self.assertNotEqual(refused.returncode, 0)
        result = self.install(*argv, "--copy", "--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        for base in (shared, pi / "skills", opencode / "skills"):
            dest = base / "gemitrans"
            self.assertFalse(dest.is_symlink())
            self.assertEqual((dest / "SKILL.md").read_bytes(), (fixture.SKILL / "SKILL.md").read_bytes())
            for filename in ("pi_bridge.py", "opencode_hydrate.py"):
                self.assertTrue(os.access(dest / "scripts" / filename, os.X_OK))
        self.assertFalse((xdg / "opencode").exists())

    def test_pi_refuses_omp_agent_alias_and_opencode_uses_xdg(self):
        omp = self.home / ".omp/agent"
        omp.mkdir(parents=True)
        marker = omp / "not-a-pi-profile"
        marker.touch()
        alias = self.home / "alias"
        alias.symlink_to(omp, target_is_directory=True)
        xdg = self.home / "XDG config"
        self.env.update(PI_CODING_AGENT_DIR=str(alias), XDG_CONFIG_HOME=str(xdg))
        result = self.install("--also-pi", "--also-opencode")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(omp.iterdir()), {marker})
        self.assertEqual((self.home / ".pi/agent/skills/gemitrans").resolve(), fixture.SKILL)
        self.assertEqual((xdg / "opencode/skills/gemitrans").resolve(), fixture.SKILL)


class ExistingBridgeQuadrantTests(fixture.TerminalFixture):
    def setUp(self):
        super().setUp()
        self.codex = self.home / ".codex"
        codex_fixture.jsonl(self.codex / "sessions/2026/12/04" / f"rollout-2026-12-04T01-02-03-{codex_fixture.THREAD}.jsonl", [
            codex_fixture.row("session_meta", id=codex_fixture.THREAD, cwd=str(self.cwd), originator="codex-tui", source="cli"),
            codex_fixture.message("user", "Prior request"),
        ])

    def backend_args(self, executor):
        if executor == "omp":
            return omp_bridge.main, "ses-omp"
        return codex_bridge.main, codex_fixture.THREAD

    def test_empty_and_missing_herdr_never_shadow_a_verified_tern_pane(self):
        for executor in ("omp", "codex"):
            for has_herdr in (True, False):
                with self.subTest(executor=executor, herdr_installed=has_herdr):
                    main, sid = self.backend_args(executor)
                    self.binaries = {executor, "tern"}
                    if has_herdr:
                        self.binaries.add("herdr")
                        os.environ.update(HERDR_ENV="1", HERDR_PANE_ID=fixture.CALLER)
                    else:
                        os.environ.pop("HERDR_ENV", None)
                        os.environ.pop("HERDR_PANE_ID", None)
                    self.panes = {fixture.CALLER: [self.process(executor, pid=99)], fixture.PANE: [self.process("bash")]}
                    self.blocks = {"host": self.process(executor, pid=98), "executor": self.process(executor)}
                    self.tern_caller = "work/host"
                    rc, report = self.run_cli(main, "discover", "--session-id", sid, "--cwd", str(self.cwd))
                    self.assertEqual((rc, report["recommended_backend"]), (0, "tern"))
                    self.assertFalse(report["probes"]["herdr"]["candidates"] if has_herdr else report["probes"]["herdr"]["available"])
                    self.trace.clear()
                    rc, report = self.run_cli(main, "send", "--backend", "tern", "--target", "executor",
                                              "--session-id", sid, "--cwd", str(self.cwd), "--stdin")
                    self.assertEqual(rc, 0, report)
                    expected = "work/executor" if executor == "omp" else "executor"
                    actual = self.sent("tern")
                    self.assertEqual(len(actual), 2)
                    self.assertEqual(actual[0][:3], ("send", expected, "paste"))
                    self.assertEqual(actual[0][3].rstrip(), fixture.SPEC.rstrip())
                    self.assertEqual(actual[1], ("send", expected, "keys", "Enter"))

    def test_omp_untracked_external_herdr_uses_process_not_agent_registration(self):
        self.binaries.add("herdr")
        self.panes = {fixture.PANE: [self.process("omp", "--resume", "ses-omp")],
                      fixture.CALLER: [self.process("pi")]}
        rc, report = self.run_cli(omp_bridge.main, "discover", "--backend", "herdr", "--session-id", "ses-omp")
        self.assertEqual((rc, report["recommended_target"]), (0, fixture.PANE))
        rc, report = self.run_cli(omp_bridge.main, "send", "--backend", "herdr", "--target", fixture.PANE, "--stdin")
        self.assertEqual(rc, 0, report)
        self.assertEqual(self.sent("herdr"), [("pane", "send-text", fixture.PANE, fixture.SPEC.strip()),
                                             ("pane", "send-keys", fixture.PANE, "Enter")])

    def test_omp_herdr_caller_and_mismatched_launch_are_not_valid_targets(self):
        self.binaries.add("herdr")
        self.panes = {fixture.CALLER: [self.process("omp", "--resume", "ses-host", pid=99)],
                      fixture.PANE: [self.process("omp", "--resume", "ses-other")]}
        os.environ.update(HERDR_ENV="1", HERDR_PANE_ID=fixture.CALLER)
        for pane, session in ((fixture.CALLER, "ses-host"), (fixture.PANE, "ses-host")):
            with self.subTest(pane=pane):
                rc, report = self.run_cli(omp_bridge.main, "send", "--backend", "herdr", "--target", pane,
                                          "--session-id", session, "--force", "--stdin")
                self.assertEqual(rc, 2, report)
        self.assertEqual(self.sent("herdr"), [])

    def test_no_terminal_candidates_recommend_headless_or_manual(self):
        for executor in ("omp", "codex"):
            main, sid = self.backend_args(executor)
            for has_binary in (True, False):
                with self.subTest(executor=executor, executor_installed=has_binary):
                    self.binaries = {executor} if has_binary else set()
                    rc, report = self.run_cli(main, "discover", "--session-id", sid, "--cwd", str(self.cwd))
                    resume = "omp-resume" if executor == "omp" else "codex-exec-resume"
                    self.assertEqual((rc, report["recommended_backend"]), (0, resume if has_binary else "clipboard"))

    def test_same_session_key_is_scoped_by_harness_and_store(self):
        sid = codex_fixture.THREAD
        omp_bridge.record_binding("herdr", "w1:p1", session_id=sid)
        codex_bridge.record_binding(self.codex, "tern", "codex-pane", sid, str(self.cwd))
        for i in range(2):
            pi = self.root / f"pi-{i}"
            oc = self.root / f"opencode-{i}.db"
            rc, _ = self.run_cli(pi_bridge.main, "state", "--session-dir", str(pi), "--session-id", sid,
                                 "--set-backend", "herdr", "--target", f"wP:p{i}")
            self.assertEqual(rc, 0)
            rc, _ = self.run_cli(opencode_bridge.main, "state", "--db", str(oc), "--session-id", sid,
                                 "--set-backend", "tern", "--target", f"work/oc{i}")
            self.assertEqual(rc, 0)
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["session_bindings"][sid]["target"], "w1:p1")
        self.assertEqual(state["codex_cli"][str(self.codex)]["session_bindings"][sid]["target"], "codex-pane")
        self.assertEqual([scope["session_bindings"][sid]["target"] for scope in state["pi"].values()], ["wP:p0", "wP:p1"])
        self.assertEqual([scope["session_bindings"][sid]["target"] for scope in state["opencode"].values()], ["work/oc0", "work/oc1"])

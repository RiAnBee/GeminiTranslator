"""Offline DSH host checks against the upstream contract pinned in CONTRIBUTING.md."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / "skills" / "gemitrans"
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import omp_bridge


class SkillContractTests(unittest.TestCase):
    def setUp(self):
        lines = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "---")
        closing = lines.index("---", 1)
        self.frontmatter = lines[1:closing]
        self.instructions = "\n".join(lines[closing + 1:])

    def test_skill_frontmatter_is_invocable_and_fits_dsh_catalog(self):
        # Validate this skill's YAML subset: top-level scalars and a folded description.
        # DSH's tool-skill normalizes whitespace and measures JS string length.
        fields, description_lines = {}, []
        key = None
        for line in self.frontmatter:
            if line.startswith("  "):
                self.assertEqual(key, "description")
                self.assertRegex(line, r"^ {2}\S")
                self.assertTrue(line[2:].isprintable(), line)
                description_lines.append(line[2:])
            else:
                field = re.fullmatch(r"([a-z-]+): (\S.*)", line)
                self.assertIsNotNone(field, line)
                key, value = field.groups()
                self.assertNotIn(key, fields)
                fields[key] = value
        self.assertRegex(fields["name"], r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
        self.assertEqual(fields["name"], "gemitrans")
        self.assertEqual(fields["description"], ">-")
        self.assertEqual(fields.pop("user-invocable", "true"), "true")
        self.assertEqual(fields.pop("disable-model-invocation", "false"), "false")
        self.assertEqual(set(fields), {"name", "description"})
        description = re.sub(r"\s+", " ", " ".join(description_lines)).strip()
        self.assertTrue(description)
        self.assertLessEqual(len(description.encode("utf-16-le")) // 2, 500)
        for trigger in ("/gemitrans", "$gemitrans", "GeminiTranslator", "申请中译中", "请求中译中",
                        "gemini 救我", "gemini 救救我", "中译中", "deepseek 救我", "dsh 救我", "DSH"):
            with self.subTest(trigger=trigger):
                self.assertIn(f"`{trigger}`", description)

    def step(self, number):
        return self.instructions.split(f"## Step {number}:", 1)[1].split("\n## Step ", 1)[0]

    def test_dsh_resources_and_send_gate_are_documented(self):
        self.assertRegex(self.step(0), r"DSH, use the base directory.*`<skill_resources>`.*`resourceBase\.path`.*`SKILL_DIR`")
        self.assertIn("`ask_user_question`", self.step(3))
        gate = self.step(4).split("4. **Dispatch on", 1)[0]
        self.assertIn("`ask_user_question`", gate)
        self.assertIn("`timeout: -1`", gate)
        self.assertRegex(gate, r"`timed` timeout returns `pending: true` and awaits `answer_to_pending_question`\.")
        self.assertIn("empty `selected` and no `custom` is skipped. **Neither is approval.**", gate)
        self.assertIn("explicit `发送！` from the user for the current Spec and target", gate)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.default_skill = self.home / ".dsh" / "skills" / "gemitrans"
        self.shared_skill = self.home / ".agents" / "skills" / "gemitrans"
        self.env = {"HOME": str(self.home), "PATH": os.defpath}

    def install(self, *args):
        return subprocess.run(["bash", str(REPO_ROOT / "scripts/install.sh"), *args],
                              cwd=self.root, env=self.env, capture_output=True, text=True, timeout=5)

    def test_default_shared_install_unchanged_and_also_dsh_symlinks(self):
        default = self.install()
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertTrue(self.shared_skill.is_symlink())
        self.assertEqual(self.shared_skill.resolve(), SKILL_DIR)
        self.assertFalse(self.default_skill.exists())

        both = self.install("--symlink", "--also-dsh")
        self.assertEqual(both.returncode, 0, both.stderr)
        self.assertTrue(self.default_skill.is_symlink())
        self.assertEqual((self.default_skill / "SKILL.md").resolve(), SKILL_DIR / "SKILL.md")

    def test_also_dsh_copies_into_overridden_home(self):
        dsh_home = self.root / "custom DSH home"
        self.env["DSH_HOME"] = str(dsh_home)
        result = self.install("--copy", "--also-dsh")
        self.assertEqual(result.returncode, 0, result.stderr)
        dest = dsh_home / "skills" / "gemitrans"
        self.assertFalse(dest.is_symlink())
        self.assertEqual((dest / "SKILL.md").read_bytes(), (SKILL_DIR / "SKILL.md").read_bytes())
        self.assertTrue((dest / "references" / "grill-protocol.md").is_file())
        self.assertTrue((dest / "scripts" / "omp_bridge.py").is_file())
        self.assertTrue((dest / "scripts" / "codex_bridge.py").is_file())
        self.assertFalse(self.default_skill.exists())

    def test_also_dsh_force_replaces_old_bundle(self):
        self.default_skill.mkdir(parents=True)
        obsolete = self.default_skill / "old-skill.md"
        obsolete.write_text("old", encoding="utf-8")
        refused = self.install("--also-dsh")
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertIn(str(self.default_skill), refused.stderr)
        self.assertTrue(obsolete.is_file())

        replaced = self.install("--also-dsh", "--force")
        self.assertEqual(replaced.returncode, 0, replaced.stderr)
        self.assertTrue(self.default_skill.is_symlink())
        self.assertEqual(self.default_skill.resolve(), SKILL_DIR)
        self.assertFalse(obsolete.exists())


class ExternalHerdrTests(unittest.TestCase):
    target = "wC:p1"
    session = "omp-synthetic-session"
    message = "Implement the confirmed spec.\n保留会话。"

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.state = root / "config" / "gemitrans" / "state.json"
        self.responses = {
            ("agent", "list"): (0, f"omp-local {self.target} omp idle\n", ""),
            ("pane", "list"): (0, f"{self.target} omp idle\n", ""),
            ("agent", "get", self.target): (0, "status: idle", ""),
            ("agent", "read", self.target, "--source", "recent", "--lines", "2"): (0, "OMP reply", ""),
            ("agent", "prompt", self.target, self.message): (0, "accepted", ""),
        }
        self.enter(mock.patch.dict(os.environ, {"HOME": str(root), "XDG_CONFIG_HOME": str(root / "config")}, clear=True))
        self.enter(mock.patch.object(omp_bridge, "resolve_bin", side_effect=lambda name, *_: name if name == "herdr" else None))
        self.enter(mock.patch.object(omp_bridge, "scan_processes", return_value=([], [])))
        self.run = self.enter(mock.patch.object(omp_bridge, "run_cmd", side_effect=self.mock_herdr))

    def enter(self, patch):
        value = patch.start()
        self.addCleanup(patch.stop)
        return value

    def mock_herdr(self, argv, **kwargs):
        self.assertEqual(argv[0], "herdr")
        return self.responses[tuple(argv[1:])]

    def cli(self, command, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err), mock.patch("sys.stdin", StringIO(self.message)):
            rc = omp_bridge.main([command, "--session-id", self.session, *args])
        return rc, out.getvalue(), err.getvalue()

    def test_default_discovery_does_not_probe_external_herdr_even_if_remembered(self):
        omp_bridge.record_binding("herdr", self.target, session_id=self.session)
        rc, out, err = self.cli("discover", "--json")
        self.assertEqual((rc, err), (0, ""))
        report = json.loads(out)
        self.assertEqual(report["recommended_backend"], "clipboard")
        self.assertFalse(report["probes"]["herdr"]["available"])
        self.assertIn("HERDR_ENV != 1", report["probes"]["herdr"]["reason"])
        self.run.assert_not_called()

    def test_explicit_backend_discovers_reads_and_sends_to_external_herdr(self):
        omp_bridge.record_binding("clipboard", "clipboard", session_id=self.session)
        backend = ("--backend", "herdr")
        target = ("--target", self.target)
        rc, out, err = self.cli("discover", *backend, "--json")
        self.assertEqual((rc, err), (0, ""))
        report = json.loads(out)
        self.assertEqual((report["recommended_backend"], report["recommended_target"]), ("herdr", self.target))
        self.assertEqual([pane["pane_id"] for pane in report["probes"]["herdr"]["candidates"]], [self.target])
        self.assertEqual(self.cli("read-screen", *backend, *target, "--lines", "2"), (0, "OMP reply\n", ""))

        rc, out, err = self.cli("send", *backend, *target, "--stdin", "--json")
        self.assertEqual((rc, err), (0, ""))
        report = json.loads(out)
        self.assertTrue(report["ok"])
        self.assertEqual((report["backend"], report["target"], report["method"]), ("herdr", self.target, "agent prompt"))
        self.assertEqual(json.loads(self.state.read_text())["session_bindings"][self.session]["target"], self.target)
        prompts = [call.args[0] for call in self.run.call_args_list if call.args[0][1:3] == ["agent", "prompt"]]
        self.assertEqual(prompts, [["herdr", "agent", "prompt", self.target, self.message]])

    def test_forced_raw_pane_route_accepts_alphanumeric_id(self):
        os.environ["HERDR_ENV"] = "0"
        self.responses["agent", "prompt", self.target, self.message] = (1, "", "untracked pane")
        self.responses["pane", "send-text", self.target, self.message] = (0, "", "")
        self.responses["pane", "send-keys", self.target, "Enter"] = (0, "", "")
        rc, out, err = self.cli("send", "--backend", "herdr", "--target", self.target, "--force", "--stdin", "--json")
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(json.loads(out)["method"], "pane send-text+keys")
        self.assertEqual([call.args[0][1:] for call in self.run.call_args_list[-2:]],
                         [["pane", "send-text", self.target, self.message], ["pane", "send-keys", self.target, "Enter"]])

    def test_explicit_send_does_not_fall_back_when_external_socket_is_unreachable(self):
        self.responses["agent", "list"] = self.responses["pane", "list"] = (1, "", "Herdr socket unavailable")
        rc, out, err = self.cli("send", "--backend", "herdr", "--target", self.target, "--stdin", "--json")
        self.assertEqual((rc, out), (2, ""))
        self.assertEqual(json.loads(err)["error"], "Herdr socket unavailable")
        self.assertFalse(self.state.exists())

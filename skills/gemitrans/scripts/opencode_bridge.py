#!/usr/bin/env python3
"""Discover, read and dispatch to OpenCode 2.x CLI; never automate Desktop or Web."""

from __future__ import annotations

import os
import re
from dataclasses import replace
from pathlib import Path

import opencode_hydrate
from executor_bridge import Bridge
from codex_runtime import run_command


def prepare_headless(binary, config, session):
    # Later/minor or v1 releases may implement --session or --standalone differently.
    rc, version, _ = run_command([binary, "--version"])
    if rc or not re.fullmatch(r"2\.5\.\d+(?:[-+][\w.-]+)?", version.strip()):
        raise ValueError("Headless OpenCode requires a verified 2.5.x CLI; no prompt was submitted.")
    argv = [binary, "run", "--standalone", "--session", session["session_id"]]
    return argv, {**os.environ, "OPENCODE_DB": str(config.scope)}


def select_config(config, session):
    if db := session.get("db"):
        return replace(config, scope=Path(db), memory_db=False)
    return config


main = Bridge("opencode", opencode_hydrate, "opencode-run", prepare_headless, select_config).main


if __name__ == "__main__":
    raise SystemExit(main())

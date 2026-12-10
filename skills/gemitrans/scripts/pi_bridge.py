#!/usr/bin/env python3
"""Discover, read and dispatch to Pi CLI without sharing OMP's agent directory."""

from __future__ import annotations

import os
from pathlib import Path

import pi_hydrate
from executor_bridge import Bridge
from executor_runtime import PI_ENTRY, launcher


def prepare_headless(binary, config, session):
    executable = str(Path(binary).resolve())
    if not (launcher("pi", executable) == "cli" or PI_ENTRY.search(executable)):
        raise ValueError("pi does not resolve to a Pi executable or its npm entrypoint.")
    argv = [binary, "-p", "--session", session["session_path"], "--session-dir", str(config.scope)]
    env = {**os.environ, "PI_CODING_AGENT_DIR": str(config.agent_dir)}
    return argv, env


main = Bridge("pi", pi_hydrate, "pi-print", prepare_headless).main


if __name__ == "__main__":
    raise SystemExit(main())

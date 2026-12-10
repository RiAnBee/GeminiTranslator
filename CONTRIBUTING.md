# Contributing to GeminiTranslator

Contributions for new translator hosts, executors, terminals, and memory systems are welcome.

## Extension Architecture

GeminiTranslator keeps its core workflow in `skills/gemitrans/SKILL.md` and delegates local I/O to scripts under `skills/gemitrans/scripts/`:

1. **Frontend translator hosts**: Discover and invoke the skill, run its helper scripts, and present questions. Keep host integration separate from executor adapters. Pending or skipped answers never approve dispatch.
2. **Executor / Memory Hydrators** (`omp_hydrate.py`, `codex_hydrate.py`):
   - Must be **strictly read-only** (`mode=ro` for SQLite, non-mutating CLI probes).
   - Expose `list` and `inspect <target> [--json]`, and report permission/sandbox warnings rather than crashing on restricted paths.
   - Treat Codex Desktop-origin records as read-only; do not capture or inject desktop windows.
3. **Terminal / UI Bridges** (`omp_bridge.py`, `codex_bridge.py`):
   - Provide discovery, screen reading, and dispatch while respecting executor ownership. To recommend headless resume, both the native writer lock and local CLI ownership must be known free. Unknown states block it.
   - Prefer confirmed live CLI targets. A cwd match alone cannot identify a thread: confirm the exact pane and pass `--target`. Never retry via another backend automatically after an uncertain send.
   - Persist preferences through `bridge_state.py` in `~/.config/gemitrans/state.json` (override `GEMITRANS_STATE_FILE`), preserving OMP bindings and Codex bindings per home under `codex_cli`. Handoffs use `~/.local/state/gemitrans/handoffs/` or `GEMITRANS_HANDOFFS_DIR`, never the repository.
4. **Codex runtime** (`codex_runtime.py`): share home resolution, CLI-origin classification, and ownership probing between the Codex hydrator and bridge.

## Engineering Guidelines

1. **Keep runtime scripts zero-dependency (Python 3.9+ stdlib only)**: Users should be able to clone or install the skill without `pip install` or Node build steps.
2. **Respect executor ownership**: Preserve OMP's session lease behavior. Codex `--allow-conflict` and `--force` can override a known live-pane/process match only when the native writer lock is free. They never bypass read-only origin or identity checks; queue is not a dispatch backend.
3. **Add offline fixture tests**: Cover the affected contract in `tests/test_dsh_host.py`, `tests/test_gemitrans.py`, or `tests/test_codex_adapter.py` with temporary synthetic fixtures and mocked commands. Never depend on or mutate production sessions or running GUI apps.

## DeepSeek Harness Host Contract

DSH support is based on official [`deepseek-ai/deepseek-harness` `master` at `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`](https://github.com/deepseek-ai/deepseek-harness/commit/da0d9842537f4ce472691d53ad9467eaa5a0b0a8). Recheck [skill discovery and invocation](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/skills.md), [question results](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/user-questions.md), and [shell confinement](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/sandbox.md) when updating the integration. DSH is not installed or launched by the offline suite.

## Running Tests

```bash
python3 -m py_compile skills/gemitrans/scripts/*.py tests/*.py
bash -n scripts/install.sh
python3 -m unittest discover -s tests -v
```

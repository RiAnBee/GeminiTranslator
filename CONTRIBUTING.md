# Contributing to GeminiTranslator

Contributions, bug reports, and new adapters for additional executors, terminals, IDEs, and memory systems are very welcome!

## Extension Architecture

GeminiTranslator keeps its core workflow in `skills/gemitrans/SKILL.md` and delegates host-specific I/O to modular scripts under `skills/gemitrans/scripts/`:

1. **Executor / Memory Hydrators** (`omp_hydrate.py`, `codex_hydrate.py`):
   - Must be **strictly read-only** (`mode=ro` for SQLite, non-mutating CLI probes).
   - Expose `list` and `inspect <target> [--json]`, and report permission/sandbox warnings rather than crashing on restricted paths.
   - Treat Codex Desktop-origin records as read-only; do not capture or inject desktop windows.
2. **Terminal / UI Bridges** (`omp_bridge.py`, `codex_bridge.py`):
   - Provide discovery, screen reading, and dispatch while respecting executor ownership. To recommend headless resume, both the native writer lock and local CLI ownership must be known free. Unknown states block it.
   - Prefer confirmed live CLI targets. A cwd match alone cannot identify a thread: confirm the exact pane and pass `--target`. Never retry via another backend automatically after an uncertain send.
   - Persist preferences through `bridge_state.py` in `~/.config/gemitrans/state.json` (override `GEMITRANS_STATE_FILE`), preserving OMP bindings and Codex bindings per home under `codex_cli`. Handoffs use `~/.local/state/gemitrans/handoffs/` or `GEMITRANS_HANDOFFS_DIR`, never the repository.
3. **Codex runtime** (`codex_runtime.py`): share home resolution, CLI-origin classification, and ownership probing between the Codex hydrator and bridge.

## Engineering Guidelines

1. **Keep runtime scripts zero-dependency (Python 3.9+ stdlib only)**: Users should be able to clone or install the skill without `pip install` or Node build steps.
2. **Respect executor ownership**: Preserve OMP's session lease behavior. Codex `--allow-conflict` and `--force` can override a known live-pane/process match only when the native writer lock is free. They never bypass read-only origin or identity checks; queue is not a dispatch backend.
3. **Add offline fixture tests**: Cover both `tests/test_gemitrans.py` and `tests/test_codex_adapter.py` as relevant, using temporary synthetic fixtures and mock binaries — never depend on or mutate production sessions or running GUI apps.

## Running Tests

```bash
python3 -m py_compile skills/gemitrans/scripts/*.py tests/*.py
python3 -m unittest discover -s tests -v
```

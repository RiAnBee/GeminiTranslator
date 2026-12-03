# Contributing to GeminiTranslator

Contributions, bug reports, and new adapters for additional executors, terminals, IDEs, and memory systems are very welcome!

## Extension Architecture

GeminiTranslator keeps its core workflow in `skills/gemitrans/SKILL.md` and delegates host-specific I/O to modular scripts under `skills/gemitrans/scripts/`:

1. **Executor / Memory Hydrators** (like `omp_hydrate.py`):
   - Must be **strictly read-only** (`mode=ro` for SQLite, non-mutating CLI probes).
   - Should expose `--list`, `inspect <target> [--json]`, and graceful permission/sandbox warnings rather than crashing on restricted paths.
2. **Terminal / UI Bridges** (like `omp_bridge.py`):
   - Should implement `probe_<backend>`, `read_screen`, and `send` while respecting host concurrency/locking rules (e.g., `omp session lease`).
   - Persist user preference and session bindings under XDG paths (`~/.config/gemitrans/state.json`, `~/.local/state/gemitrans/handoffs/`) or env overrides (`GEMITRANS_STATE_FILE`, `GEMITRANS_HANDOFFS_DIR`) — never inside the repository.

## Engineering Guidelines

1. **Keep runtime scripts zero-dependency (Python 3.9+ stdlib only)**: Users should be able to clone or install the skill without `pip install` or Node build steps.
2. **Respect Session Lease safety**: Never dispatch non-interactive resume commands into a session actively owned by a live TUI unless explicitly authorized (`--allow-fork`).
3. **Add offline fixture tests**: Every parser or adapter change must include tests under `tests/` using temporary synthetic fixtures and mock binaries — never depend on live user sessions or running GUI apps.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

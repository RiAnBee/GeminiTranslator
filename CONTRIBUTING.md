# Contributing to GeminiTranslator

Contributions, bug reports, and new terminal/memory adapters are welcome!

## Guidelines

1. **Keep runtime scripts zero-dependency (Python 3.9+ stdlib only)**: Users should be able to clone or install the skill without `pip install` or Node build steps.
2. **Respect Session Lease safety**: Never dispatch `omp -p --resume` into a session whose lease is actively held unless explicitly requested by the user (`--allow-fork`).
3. **Never write user state inside the repository**: Runtime preferences and handoff files must live under XDG directories (`~/.config/gemitrans/`, `~/.local/state/gemitrans/`) or explicit env overrides (`GEMITRANS_STATE_FILE`, `GEMITRANS_HANDOFFS_DIR`).
4. **Add offline fixture tests**: Every parser or adapter change should include tests under `tests/` using temporary synthetic fixtures — never depend on live user sessions or running GUI apps.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

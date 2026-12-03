# Changelog

## 0.1.0 (2026-12-03)

- Initial public release of **GeminiTranslator (`/gemitrans`)**.
- Added `omp_hydrate.py` for read-only deep hydration of `omp` JSONL trees (`parentId` active branch, compactions, branch summaries, `context_notes`, subagents) plus Magic Context, Claude Mem, and OMP native memories.
- Added `omp_bridge.py` with dynamic backend memory (`~/.config/gemitrans/state.json`) and adapters for Herdr, Tern, macOS Terminal.app, lease-safe `omp -p --resume`, and clipboard/handoff fallback.
- Added `SKILL.md` with adaptive `grill-me`, GPT-6.x spec compilation, mandatory confirmation prompt gate, and 4-part downstream Chinese translation contract.
- Added `scripts/install.sh`, bilingual READMEs, MIT license, and offline fixture test suite.

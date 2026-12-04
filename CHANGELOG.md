# Changelog

## 0.2.0 (2026-12-04)

- Added read-only Codex CLI session and memory hydration, including rollout/name/ID resolution and origin and ownership reporting. GUI-origin records are inspectable only; Codex Desktop App is not a supported dispatch or screen-capture target.
- Added Codex CLI live-pane bridging for Herdr, Tern, and Terminal.app, guarded headless `codex exec resume`, and optional clipboard handoff. Native queue is not a selectable backend because delivery depends on daemon mode.
- Share bridge state through `bridge_state.py`, retaining OMP bindings and separating Codex bindings by home; retain the existing OMP CLI contracts.
- Added offline adapter tests and documented isolated Codex CLI 0.171.0 live-paste, queue, and writer-lock behavior. Terminal.app verification was limited to mocked tests and AppleScript compilation.
- Replaced the bilingual triad diagrams with GitHub-native Mermaid flowcharts.

## 0.1.0 (2026-12-03)

- Initial public release of **GeminiTranslator (`/gemitrans`)**.
- Added `omp_hydrate.py` for read-only deep hydration of `omp` JSONL trees (`parentId` active branch, compactions, branch summaries, `context_notes`, subagents) plus Magic Context, Claude Mem, and OMP native memories.
- Added `omp_bridge.py` with dynamic backend memory (`~/.config/gemitrans/state.json`) and adapters for Herdr, Tern, macOS Terminal.app, lease-safe `omp -p --resume`, and clipboard/handoff fallback.
- Added `SKILL.md` with adaptive `grill-me`, GPT-6.x spec compilation, mandatory confirmation prompt gate, and 4-part downstream Chinese translation contract.
- Added `scripts/install.sh`, bilingual READMEs, MIT license, and offline fixture test suite.

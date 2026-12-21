# Changelog

## 0.7.0 (2026-12-21)

- Speed up OMP session lookup by full UUID and bound v3 header scans. Add metadata-only `inspect --resolve-only` and read-only `goal-status`, which replays the active branch.
- Separate `Evidence / Observed Clues` from requirements. Name unread or incomplete layers in Context Sync, and retain the exact Spec or a link to its handoff file even on pre-authorized sends.
- Rewrite the Skill guidance and both READMEs in a more natural voice.

## 0.6.0 (2026-12-21)

- Preserve the user's exact words in the `Input Ledger` and separate them from active requirements. The translator clarifies goals, constraints, and acceptance; stack and implementation choices stay with the executor by default.
- Put an `Autonomy boundary` in every Spec: resolve in-scope issues, pause only when a defined blocker affects acceptance, and avoid speculative design and unrelated security audits.
- Check Goal separately for long-running tasks and use the [host-specific Goal contract](skills/gemitrans/references/goal-adapters.md). Users can waive repeat confirmations for the same action in the current session. Send and Goal permissions stay separate, and neither is saved to disk.
- Sync the Chinese and English READMEs and update the `Send Confirmation Gate` test anchor without changing the approval checks.

## 0.5.0 (2026-12-11)

- Added the shared Orca terminal backend to OMP, Codex, Pi, and OpenCode bridges. It probes only with a reliable caller handle or explicit backend selection, excludes caller and Orca-managed panes, and reports uncertain receipts without retrying.
- Added read-only T3 Code thread hydration through the existing local server. The pinned output has no native provider session ID, so dispatch remains ineligible and clipboard is recommended.
- Added pinned Orca/T3 Code contract guidance and offline CLI fixtures. No GUI automation, Orca agent messaging, T3 writes, server startup, or SQLite parsing was added.


## 0.4.0 (2026-12-10)

- Added Pi and OpenCode 2.x as translator hosts and CLI executors, and OMP as a translator host. Retained explicit `发送！` approval across native questions and Pi's plain-text confirmation.
- Added read-only Pi JSONL and OpenCode SQLite hydration, guarded headless resumes, live terminal routing, and independent bridge bindings. OpenCode Desktop and Web windows are not capture or dispatch targets.
- Added `--also-pi` and `--also-opencode`. Pi adapters ignore ambient `PI_CODING_AGENT_DIR` so an OMP host cannot accidentally select the OMP session store.
- Herdr remains optional across all executors. An empty or caller-only Herdr probe no longer shadows a matching Tern or Terminal.app pane.

## 0.3.0 (2026-12-10)

- Added DeepSeek Harness (DSH Desktop App, Web UI, and CLI) as a translator host for `/gemitrans`. The send gate requires an explicit `发送！`; timed-out and skipped answers cannot approve dispatch.
- Added `--also-dsh` for installing the skill payload into DSH's user skill directory. The default shared install is unchanged.
- Enabled explicit Herdr discovery, screen reading, and dispatch for OMP from standalone hosts, without changing automatic detection. Both bridges now accept alphanumeric Herdr pane IDs such as `wC:p1`.
- Verified DSH compatibility offline against the [pinned upstream contract](CONTRIBUTING.md#deepseek-harness-host-contract) and added installer and bridge regression tests.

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

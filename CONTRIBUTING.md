# Contributing to GeminiTranslator

Contributions for new translator hosts, executors, terminals, and memory systems are welcome.

## Extension Architecture

GeminiTranslator keeps its core workflow in `skills/gemitrans/SKILL.md` and delegates local I/O to scripts under `skills/gemitrans/scripts/`:

1. **Frontend translator hosts**: Discover and invoke the skill, run its helper scripts, and present questions. Keep host integration separate from executor adapters. Pending or skipped answers never approve dispatch.
2. **Executor / Memory Hydrators** (`omp_hydrate.py`, `codex_hydrate.py`, `pi_hydrate.py`, `opencode_hydrate.py`):
   - Provide `list` and `inspect <target> [--json]`. Remain read-only, including source SQLite sidecars. Report permission and snapshot limits.
   - Do not infer the executor or writer from readable history. Codex GUI records and OpenCode exports, legacy stores, and nonlocal workspaces are read-only.
3. **Terminal Bridges** (`omp_bridge.py`, `codex_bridge.py`, `pi_bridge.py`, `opencode_bridge.py`):
   - Prefer a confirmed, non-caller CLI pane. Herdr is optional: support tracked agents and untracked foreground processes, and use another live backend when Herdr has no match. Never retry via another backend after uncertain delivery.
   - Recommend headless execution only with free ownership. Use the native lease or writer lock when one exists. Require an explicit headless backend for Pi, Codex CLI and OpenCode. Never automate executor Desktop or Web windows.
   - Persist preferences in `bridge_state.py`: OMP keeps the top-level keys; `codex_cli`, `pi`, and `opencode` keep separate mappings by home, session directory, and DB path. State uses `GEMITRANS_STATE_FILE`; handoffs use `GEMITRANS_HANDOFFS_DIR`. Neither belongs in the repository.
4. **Shared runtime**: `codex_runtime.py` supplies process invocation and Codex ownership; `executor_runtime.py` and `executor_bridge.py` identify non-caller CLI foreground processes and route Pi/OpenCode dispatch.

## Engineering Guidelines

1. **Keep runtime scripts zero-dependency (Python 3.9+ stdlib only)**: Users should be able to clone or install the skill without `pip install` or Node build steps.
2. **Respect executor ownership**: Preserve OMP's session lease behavior. Codex `--allow-conflict` and `--force` can override a known live-pane/process match only when the native writer lock is free. They never bypass read-only origin or identity checks; queue is not a dispatch backend.
3. **Add offline fixture tests**: Use temporary synthetic stores and mocked binaries. Never depend on or mutate production sessions, homes, or running GUI apps.

## DeepSeek Harness Host Contract

DSH support is based on official [`deepseek-ai/deepseek-harness` `master` at `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`](https://github.com/deepseek-ai/deepseek-harness/commit/da0d9842537f4ce472691d53ad9467eaa5a0b0a8). Recheck [skill discovery and invocation](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/skills.md), [question results](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/user-questions.md), and [shell confinement](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/sandbox.md) when updating the integration. DSH is not installed or launched by the offline suite.

## Pinned Dual-Role Contracts

| Harness | Inspected source | Contract to recheck |
|---|---|---|
| Pi `main` | [`57f0438162a9f7a1de1e0f0e2f877c06bfa613df`](https://github.com/earendil-works/pi/commit/57f0438162a9f7a1de1e0f0e2f877c06bfa613df) | [Skills](https://github.com/earendil-works/pi/blob/57f0438162a9f7a1de1e0f0e2f877c06bfa613df/packages/coding-agent/docs/skills.md), [CLI](https://github.com/earendil-works/pi/blob/57f0438162a9f7a1de1e0f0e2f877c06bfa613df/packages/coding-agent/src/main.ts), [session format](https://github.com/earendil-works/pi/blob/57f0438162a9f7a1de1e0f0e2f877c06bfa613df/packages/coding-agent/docs/session-format.md), [writer](https://github.com/earendil-works/pi/blob/57f0438162a9f7a1de1e0f0e2f877c06bfa613df/packages/coding-agent/src/core/session-manager.ts) |
| OpenCode `v2.5.1` and `dev` | [`d98c6c183c72d0f9aa66108721b2a27c04936df2`](https://github.com/anomalyco/opencode/commit/d98c6c183c72d0f9aa66108721b2a27c04936df2), [`e160cfd4488c3f75e425267d35228d0c5f1e4340`](https://github.com/anomalyco/opencode/commit/e160cfd4488c3f75e425267d35228d0c5f1e4340) | [DB path](https://github.com/anomalyco/opencode/blob/d98c6c183c72d0f9aa66108721b2a27c04936df2/packages/cli/src/database-path.ts), [schema](https://github.com/anomalyco/opencode/blob/d98c6c183c72d0f9aa66108721b2a27c04936df2/packages/core/src/database/schema.gen.ts), [session selection](https://github.com/anomalyco/opencode/blob/d98c6c183c72d0f9aa66108721b2a27c04936df2/packages/cli/src/session-target.ts), [server selection](https://github.com/anomalyco/opencode/blob/d98c6c183c72d0f9aa66108721b2a27c04936df2/packages/cli/src/services/server-connection.ts), [question](https://github.com/anomalyco/opencode/blob/d98c6c183c72d0f9aa66108721b2a27c04936df2/packages/core/src/tool/plugin/question.ts) |
| Installed OMP `v19.4.11` | [`466650e50829dfbc461ec28540dc2394d9cabe0f`](https://github.com/can1357/oh-my-pi/commit/466650e50829dfbc461ec28540dc2394d9cabe0f) | [`ask`](https://github.com/can1357/oh-my-pi/blob/466650e50829dfbc461ec28540dc2394d9cabe0f/packages/coding-agent/src/tools/ask.ts), [plugin commands and skills](https://github.com/can1357/oh-my-pi/blob/466650e50829dfbc461ec28540dc2394d9cabe0f/packages/coding-agent/src/discovery/claude-plugins.ts) |
| Orca `v1.4.305` | [`03d73f1932d9edb85841a0f37ae602948c528900`](https://github.com/stablyai/orca/commit/03d73f1932d9edb85841a0f37ae602948c528900) | [terminal JSON, identity and receipt contract](https://github.com/stablyai/orca/blob/03d73f1932d9edb85841a0f37ae602948c528900/docs/site/content/docs/cli/reference.mdx#terminals), [worktree pane mapping](https://github.com/stablyai/orca/blob/03d73f1932d9edb85841a0f37ae602948c528900/skill-guides/orca-cli.md#worktrees) |
| T3 Code `main` snapshot | [`38576e11ca947446aa272b45154539762a926c96`](https://github.com/pingdotgg/t3code/commit/38576e11ca947446aa272b45154539762a926c96); `v0.1.15` is earlier at `4a68c84103da3859d8b363a009216590b1b795ed` | [host CLI guide](https://github.com/pingdotgg/t3code/blob/38576e11ca947446aa272b45154539762a926c96/docs/user/outside-agents.md), [`thread show` source](https://github.com/pingdotgg/t3code/blob/38576e11ca947446aa272b45154539762a926c96/apps/server/src/cli/thread.ts#L1211-L1250), [result contract](https://github.com/pingdotgg/t3code/blob/38576e11ca947446aa272b45154539762a926c96/packages/contracts/src/orchestratorMcp.ts#L525-L573) |
| Orca/T3 Code boundary | [Integration reference](skills/gemitrans/references/orca-t3code.md) | Keep Orca routing to verified external CLI panes; T3 hydration is `thread show` only and does not reveal a native provider session ID. |

See the [hydration reference](skills/gemitrans/references/session-hydration.md#8-pi-hydration-and-terminal-bridge) and [Orca/T3 Code contract reference](skills/gemitrans/references/orca-t3code.md) for working commands and ownership boundaries. The Pi and OpenCode suites use offline fixtures rather than installed clients.

### Orca and T3 Code Extension Notes

- Keep the Orca helper shared by all four executor bridges. Recheck terminal host scope, worktree pane identity, caller exclusion, managed-pane exclusion, and receipt outcomes with offline fixtures. Read the current screen before sending; refuse stream fallback or screen-unavailable results, and treat input without `turn_started` as uncertain.
- Keep T3 Code hydration read-only and bound to an exact thread ID. Its supported CLI can create a temporary local MCP session with full-access scope for the read, while the result lacks a provider-native session ID. Reject `latest`; do not add `thread send`, server startup, or direct SQLite parsing.
- Keep live app permissions and dispatch timing out of offline tests; update the pinned source references before changing these boundaries.

## Running Tests

```bash
python3 -m py_compile skills/gemitrans/scripts/*.py tests/*.py
bash -n scripts/install.sh
python3 -m unittest discover -s tests -v
```

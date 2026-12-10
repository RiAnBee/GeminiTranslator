# Deep Session & Memory Hydration Reference

Use this reference when attaching to an existing `omp` or Codex CLI session. Read the Codex sections before choosing a Codex CLI bridge.

---

## 1. How `omp_hydrate.py` Works

`omp_hydrate.py` is strictly read-only and reconstructs full context across 5 layers:

1. **Session Resolution (`omp_hydrate.py list` / `inspect`)**
   - Accepts a full UUID, ID prefix, direct `.jsonl` path, or `"latest"` (filtered by `--cwd`).
   - Searches `$PI_CODING_AGENT_DIR/sessions` (default `~/.omp/agent/sessions`).
2. **Lease Check (`omp session lease --json -- <id>`)**
   - `held`: An active `omp` TUI currently owns this session. **Do not** dispatch via `omp -p --resume`, because `omp` will fork a new sibling session file instead of updating the open TUI. Use `herdr`, `tern`, or `terminal-app` (or clipboard).
   - `free`: Safe for `omp -p --resume` if no live TUI is preferred.
   - `unknown`: `omp` CLI wasn't accessible (e.g., sandbox restriction); check `omp_bridge.py discover` to see if an open pane owns it.
3. **JSONL Tree Reconstruction**
   - `omp` stores sessions as a tree via `id` and `parentId`, not a flat array.
   - Walking `parentId` backward from the latest leaf ensures abandoned `/tree` branches are separated from the active conversation branch.
   - Extracts:
     - `model_change` / `thinking_level_change`
     - `compaction` summaries (`tokensBefore -> tokensAfter`)
     - `branch_summary` nodes
     - `context_notes` notebook (latest non-cleared revision)
     - `todo` state
     - Numbered turns (`User`, `Thinking` preview, `Tools`, `Assistant`)
     - Linked subagent `.jsonl` transcripts referenced in tool results
4. **External Memory & Context Stores**
   - **Magic Context** (`~/.local/share/cortexkit/magic-context/context.db` and `store.db`):
     - `compartments` (historian summaries of older compressed turns!)
     - `session_facts`
     - `notes` (session & project notes)
     - `memories` (project memories, prioritizing `source_session_id`)
     - `primers` & `user_memories`
   - **Claude Mem** (`~/.claude-mem/claude-mem.db` + fallback `http://127.0.0.1:37728/api/search`):
     - Matches both `sdk_session_id LIKE '%<session_id>%'` and `omp`'s project slug (`<basename>-<sha256(hostname:path)[:12]>`).
     - Extracts `session_summaries`, `observations`, and `user_prompts`.
   - **OMP Native Memory** (`~/.omp/agent/memories*.db`):
     - Read-only introspection of matching project/session rows if enabled.

---

## 2. Inspecting Very Long Sessions

By default, `omp_hydrate.py inspect` preserves **all** user prompts, assistant responses, compactions, and memory records, while compacting huge older tool outputs (>6 turns ago) with an explicit pointer:

```text
... [14200 chars compacted rerun with --turn-range 12:12 --full-tools] ...
```

Use targeted follow-ups whenever an older turn's raw tool output or full thinking is needed:

```bash
# Inspect turns 10..15 with complete tool arguments, outputs, and thinking
python3 "$SKILL_DIR/scripts/omp_hydrate.py" inspect "<SESSION>" --turn-range 10:15 --full-tools --max-chars 0

# Machine-readable JSON output
python3 "$SKILL_DIR/scripts/omp_hydrate.py" inspect "<SESSION>" --json
```

---

## 3. Terminal Adapter Notes & Dynamic Memory (`omp_bridge.py`)

`omp_bridge.py` remembers the most recently used backend and per-session bindings in `~/.config/gemitrans/state.json` (or `$XDG_CONFIG_HOME/gemitrans/state.json`, overrideable via `GEMITRANS_STATE_FILE`).

Backend priority during `discover`:
1. Remembered per-session binding (if that backend is currently alive/available)
2. Globally remembered `last_backend` (if currently available)
3. Auto-detected live environment order: `herdr` (`HERDR_ENV=1`) -> `tern` (`tern ls --json`) -> `terminal-app` (macOS `Terminal.app`) -> `omp-resume` (only if lease is free) -> `clipboard`

A reachable backend named with `discover --backend` takes priority over those defaults.

### Terminal-Specific Caveats
- **Herdr**: Auto-probes only with `HERDR_ENV=1`. From a standalone host such as DSH Desktop App or Web UI, add `--backend herdr` to `discover`, `read-screen`, and `send` to probe a reachable external socket. Uses `herdr agent prompt <target> <text>` and `herdr agent read <target>`. Refuses if agent state is `blocked` unless `--force`.
- **Tern**: Uses `tern ls --json`, `tern capture <block> --surfaces`, and `tern send <block> paste <text>` + `tern send <block> keys Enter`.
- **macOS Terminal.app**: Uses `osascript` to discover tabs/processes/TTY. For multi-line specs, copies to clipboard and attempts `Cmd+V` + `Return`; when Accessibility blocks paste, it can write a handoff `.md` and send a single-line `do script` pointer to the confirmed tab. Both routes need working Apple Events.
- **Sandboxed Hosts (e.g., Antigravity CLI)**: Standard terminal sandboxes deny reads under `~/.omp/` / `~/.local/share/cortexkit/` / `~/.claude-mem/` and daemon sockets (`Tern`, `Herdr`). Running `omp_hydrate.py` / `omp_bridge.py` in those hosts requires sandbox bypass permission (`BypassSandbox`) or allowlisting those commands.

---

## 4. Codex CLI Hydration and Ownership

`codex_hydrate.py` is read-only. It resolves a full thread ID, unique ID prefix, exact/matching session name, direct rollout path, or `latest` from `CODEX_HOME` (default `~/.codex`; override with the environment or `--codex-home PATH`). A duplicate match needs user selection. It reads the thread index `state_5.sqlite`, `session_index.jsonl`, active and archived rollouts, linked subthreads and native memories, plus available Magic Context, Claude Mem and project rules. SQLite is opened read-only; permission, WAL and immutable-fallback limits are reported as warnings.

```bash
python3 "$SKILL_DIR/scripts/codex_hydrate.py" list --cwd "$PWD" --limit 10
python3 "$SKILL_DIR/scripts/codex_hydrate.py" inspect "<SESSION_OR_PATH>" --cwd "$PWD"
python3 "$SKILL_DIR/scripts/codex_hydrate.py" inspect "<SESSION_OR_PATH>" --turn-range 10:15 --full-tools --max-chars 0 --json
```

The report includes origin, model, cwd, archived status and ownership evidence. Only a verified active-store CLI rollout has `resume_eligible: true`. GUI, unknown, archived, external or conflicting records can be inspected, not dispatched to. **Codex Desktop App is not a supported execution, screen-capture or injection target**.

## 5. Codex CLI Terminal Bridge

`codex_bridge.py` uses the shared `bridge_state.py` state file (`GEMITRANS_STATE_FILE`, default `~/.config/gemitrans/state.json`); its `codex_cli` bindings are separated by Codex home and coexist with OMP state. Handoff files use `GEMITRANS_HANDOFFS_DIR` or `~/.local/state/gemitrans/handoffs/`.

```bash
python3 "$SKILL_DIR/scripts/codex_bridge.py" discover --session-id "<SESSION_ID>" --cwd "$PWD" --json
# Explicitly probe Herdr from outside HERDR_ENV
python3 "$SKILL_DIR/scripts/codex_bridge.py" discover --session-id "<SESSION_ID>" --cwd "$PWD" --backend herdr --json
python3 "$SKILL_DIR/scripts/codex_bridge.py" read-screen --session-id "<SESSION_ID>" --cwd "$PWD" --backend herdr --target "<CONFIRMED_PANE>"
```

Prefer a live Codex CLI terminal. Neither a cwd match nor a saved binding proves which thread the pane currently shows. Confirm the exact pane in the skill's `发送！` gate and pass `--target` for live reads and sends. Check that the Codex composer is ready, with no draft input or approval dialog. Do not automatically try another backend after an uncertain send.

- **Herdr**: automatic discovery still follows `HERDR_ENV`; `discover --backend herdr` explicitly probes a reachable Herdr outside it. Herdr v0.9.5 inferred the Codex agent during the first real experiment even without its Codex integration hook. For an untracked pane, use the `pane list` and `pane process-info --pane ID` fallback; send using `pane send-text` and `pane send-keys` with Enter, and read using `pane read`. Tracked agents use the agent route, respecting blocked-state checks.
- **Tern v0.9.43**: discover with `tern ls`, use `tern process` when `ls` reports a shell as the program, capture with `tern capture`, and send with paste + Enter.
- **Terminal.app**: Live paste requires macOS Apple Events and Accessibility permissions. If paste is unavailable, the bridge can send a one-line pointer to the handoff `.md` file in the confirmed tab, provided Apple Events is authorized. Verification covered offline mock tests and AppleScript compilation; live GUI dispatch was not tested end to end for this release.
- **`codex-exec-resume`**: by default, `codex exec resume <SESSION_ID> -` requires a free native writer lock and no live pane/process match. Manual `--allow-conflict` or `--force` overrides only a known pane/process match, never a held/unknown native lock, unknown process status, or ineligible thread.
- **`clipboard`**: optional handoff-file and clipboard route for manual delivery.

## 6. Observed Codex CLI Runtime Boundary

These are observations from Codex CLI **0.171.0**, an isolated `CODEX_HOME` and a loopback provider, not guarantees for every version or environment. Bracketed multiline input of **5799 characters / 7089 bytes** arrived intact in both daemon and `--no-daemon` modes. Herdr and Tern displayed replies to long multiline input in the same open TUI.

| Condition | Native queue and `codex exec resume` observed |
|---|---|
| Daemon-backed TUI held the thread | Queue with and without `--resume` returned RC 0, drained, and appeared in the still-open TUI. `exec resume` returned RC 1 with active-writer error `-32600`. |
| `--no-daemon` TUI held the thread | Queue returned RC 0 but items stayed pending; `--resume` warned that no daemon was running, and no live reply appeared. `exec resume` returned the same active-writer error. |
| TUI exited after daemon use | The daemon retained the native writer lock. Only after the lock released did `exec resume` return RC 0 with stdout and write to the same rollout. |
| TUI closed, no daemon | Plain queue persisted pending; `--resume` returned RC 0 with a no-daemon warning. |
| TUI closed, daemon running | Plain queue persisted until `queue --resume`; then both queued messages ran headlessly without a TUI, and the lock persisted. |

Queue is **not** a selectable bridge backend: an RC 0 can mean enqueued rather than delivered, and live visibility depends on mode. Use a confirmed live pane first; headless execution is not visible in a closed TUI.

## 7. DSH Host Permissions

DSH Desktop App uses the shared Web host; `dsh web` runs that host for a browser. The scripts run where the DSH shell runs, not on the browser machine. Use a local host with access to the executor sessions and terminal, or use the displayed Spec for a manual handoff.

| DSH shell mode | What the adapters need |
|---|---|
| `read-only` | Hydrate from `~/.omp`, `~/.codex` (or `CODEX_HOME`), Magic Context, and Claude Mem when readable. DSH's file-effect policy restricts writes; it does not itself confine reads to the workspace. |
| `workspace-write` | Writes are limited to the workspace, the backend's temp area, and extra writable roots where supported. Before dispatch, check access to the XDG state and handoff paths; use authorized roots or set `GEMITRANS_STATE_FILE` / `GEMITRANS_HANDOFFS_DIR` to writable locations outside the repo. A headless executor also needs write access to its own session store. |
| `danger-full-access` | Bypasses DSH process confinement, not OS permissions. Use only when the exact action needs it and the user authorizes it. |

Herdr / Tern sockets must be reachable from the DSH host; shell mode alone does not establish that. From outside `HERDR_ENV=1`, pass `--backend herdr` explicitly to either bridge. Terminal.app requires Apple Events and, for live paste, Accessibility. If a command is denied, use DSH's permission prompt for the narrowest sufficient access where available. If delivery is uncertain, inspect the pane before requesting a resend. Sandbox approval never replaces the skill's `发送！` gate.

Upstream: [process sandbox](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/sandbox.md) and [Desktop host](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/apps/desktop/README.md).

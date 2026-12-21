# Deep Session & Memory Hydration Reference

Use this reference when attaching to an OMP, Codex CLI, Pi, or OpenCode 2.x executor. Orca routing and T3 Code host hydration are covered in [Orca and T3 Code contracts](./orca-t3code.md). Select the store and verify the terminal target separately.

---

## 1. How `omp_hydrate.py` Works

`omp_hydrate.py` is strictly read-only and reconstructs full context across 5 layers:

1. **Session Resolution (`omp_hydrate.py list` / `inspect`)**
   - Accepts a full UUID, unique ID prefix, exact title, direct `.jsonl` path, or `"latest"` (prefers `--cwd` matches; otherwise returns global latest). A full UUID with a matching native filename and header does not read other transcripts. Metadata previews are bounded to the first 82 lines and 128 KiB per file.
   - Searches `$PI_CODING_AGENT_DIR/sessions` (default `~/.omp/agent/sessions`).
2. **Lease Check (`omp session lease --json -- <id>`)**
   - `held`: An active `omp` TUI currently owns this session. **Do not** dispatch via `omp -p --resume`, because `omp` will fork a new sibling session file instead of updating the open TUI. Use `herdr`, `tern`, or `terminal-app` (or clipboard).
   - `free`: Safe for `omp -p --resume` if no live TUI is preferred.
   - `unknown`: `omp` CLI wasn't accessible (e.g., sandbox restriction); check `omp_bridge.py discover` to see if an open pane owns it.
3. **JSONL Tree Reconstruction**
   - `omp` stores sessions as a tree via `id` and `parentId`, not a flat array.
   - Walking `parentId` backward from the active leaf (respecting OMP's `activeLeafId` on late entries) separates abandoned `/tree` branches from the active conversation.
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

If deep inspection is slow or times out, use the exact session UUID or path and run:

```bash
python3 "$SKILL_DIR/scripts/omp_hydrate.py" inspect "<SESSION>" --resolve-only --json
python3 "$SKILL_DIR/scripts/omp_hydrate.py" goal-status "<SESSION>" --json  # Long-running handoff
```

`--resolve-only` returns metadata and `not_read`; it skips transcript reconstruction, lease checks, all memory stores, project rules, and Goal. `goal-status` reads only the selected JSONL for persisted Goal state; it does not establish live state or ownership. Use independent bridge discovery for the live target. In Context Sync, report which layers were read and which were skipped, inaccessible, or incomplete; do not treat a timeout or access warning as an empty store.

For older turn details, use targeted output. `--turn-range` and `--max-chars` limit rendered output, not the cost of reading the underlying transcript or memory stores:

```bash
# Inspect turns 10..15 with complete tool arguments, outputs, and thinking
python3 "$SKILL_DIR/scripts/omp_hydrate.py" inspect "<SESSION>" --turn-range 10:15 --full-tools --max-chars 0

# Machine-readable JSON output
python3 "$SKILL_DIR/scripts/omp_hydrate.py" inspect "<SESSION>" --json
```

---

## 3. Terminal Adapter Notes & Dynamic Memory (`omp_bridge.py`)

`omp_bridge.py` remembers the most recently used backend and per-session bindings in `~/.config/gemitrans/state.json` (or `$XDG_CONFIG_HOME/gemitrans/state.json`, overrideable via `GEMITRANS_STATE_FILE`).

Only backends with matching non-caller panes rank as live targets. Among them, OMP prefers a backend specified to `discover`, a per-session binding, the last successful live backend, then Herdr, Tern, and Terminal.app. With no matching pane, it checks the OMP lease before recommending `omp-resume`; otherwise use `clipboard`.

### Terminal-Specific Caveats
- **Herdr**: Auto-probes only with `HERDR_ENV=1`; outside it, pass `--backend herdr` to `discover`, `read-screen`, and `send`. Tracked agents use `herdr agent prompt` and `herdr agent read`; untracked panes require foreground OMP from `herdr pane process-info --pane ID`. Exclude `HERDR_PANE_ID`. Resolve blocked dialogs before dispatch.
- **Tern**: Uses `tern ls --json`, `tern capture <block> --surfaces`, and `tern send <block> paste <text>` + `tern send <block> keys Enter`.
- **macOS Terminal.app**: Uses `osascript` to discover tabs/processes/TTY. For multi-line specs, copies to clipboard and attempts `Cmd+V` + `Return`; when Accessibility blocks paste, it can write a handoff `.md` and send a single-line `do script` pointer to the confirmed tab. Both routes need working Apple Events.
- **Orca CLI**: Uses only the documented terminal and worktree JSON CLI. Automatic probing requires `ORCA_TERMINAL_HANDLE`; explicit `--backend orca` is available from an external host. Recheck the explicit target, exclude caller and Orca-managed panes, and treat `input_accepted` as uncertain. See [Orca and T3 Code contracts](./orca-t3code.md).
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
| `read-only` | Hydrate the selected executor store, Magic Context, and Claude Mem when readable. DSH's file-effect policy restricts writes; it does not itself confine reads to the workspace. |
| `workspace-write` | Writes are limited to the workspace, the backend's temp area, and extra writable roots where supported. Before dispatch, check access to the XDG state and handoff paths; use authorized roots or set `GEMITRANS_STATE_FILE` / `GEMITRANS_HANDOFFS_DIR` to writable locations outside the repo. A headless executor also needs write access to its own session store. |
| `danger-full-access` | Bypasses DSH process confinement, not OS permissions. Use only when the exact action needs it and the user authorizes it. |

Herdr / Tern sockets must be reachable from the DSH host; shell mode alone does not establish that. From outside `HERDR_ENV=1`, pass `--backend herdr` explicitly to the executor bridge. Terminal.app requires Apple Events and, for live paste, Accessibility. If a command is denied, use DSH's permission prompt for the narrowest sufficient access where available. If delivery is uncertain, inspect the pane before requesting a resend. Sandbox approval never replaces the skill's `发送！` gate.

Upstream: [process sandbox](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/sandbox.md) and [Desktop host](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/apps/desktop/README.md).

## 8. Pi Hydration and Terminal Bridge

Source: [`earendil-works/pi` `main` at `57f0438162a9f7a1de1e0f0e2f877c06bfa613df`](https://github.com/earendil-works/pi/commit/57f0438162a9f7a1de1e0f0e2f877c06bfa613df), especially [session format](https://github.com/earendil-works/pi/blob/57f0438162a9f7a1de1e0f0e2f877c06bfa613df/packages/coding-agent/docs/session-format.md), [configuration](https://github.com/earendil-works/pi/blob/57f0438162a9f7a1de1e0f0e2f877c06bfa613df/packages/coding-agent/docs/configuration.md), and [session manager](https://github.com/earendil-works/pi/blob/57f0438162a9f7a1de1e0f0e2f877c06bfa613df/packages/coding-agent/src/core/session-manager.ts).

```bash
python3 "$SKILL_DIR/scripts/pi_hydrate.py" list --cwd "$PWD" --limit 10 --json
python3 "$SKILL_DIR/scripts/pi_hydrate.py" inspect "<SESSION>" --cwd "$PWD" --no-http
python3 "$SKILL_DIR/scripts/pi_bridge.py" discover --session-id "<SESSION_ID>" --cwd "$PWD" --json
```

- Resolve by full ID, unique ID prefix, `session_info` display name, `.jsonl` path, or `latest` (prefers matching cwd). A duplicate selector returns exit `2` and candidate metadata. `inspect --resolve-only --json` does not hydrate transcript or memory. `--turn-range 10:15 --full-tools --max-chars 0` expands selected turns.
- Default: `~/.pi/agent/sessions/`, grouped by cwd. To isolate OMP, the adapters ignore ambient `PI_CODING_AGENT_DIR`; select a Pi root with `--pi-agent-dir`. Session-directory precedence is `--session-dir`, `PI_CODING_AGENT_SESSION_DIR`, project/agent `sessionDir`, then the Pi default. Known OMP paths or aliases cannot act as Pi stores. Keep the same store flags for `discover`, `state`, `read-screen`, and `send`.
- Walk `parentId` from the last **persisted** entry; report off-branch entries separately, plus compactions, branch summaries, model and thinking changes, names, custom entries, and tool calls/results. Moving around the tree without appending is not observable on disk. Companion layers include Magic Context, Claude Mem, project rules, and Pi's `SYSTEM.md` / `APPEND_SYSTEM.md`.
- Use a confirmed live Pi CLI pane. `pi-print` is explicitly selected and runs `pi -p --session <resolved-path> --session-dir <store>` with the Spec on stdin and `PI_CODING_AGENT_DIR` set to that Pi agent root. External or known OMP transcripts are not resumable. Pi exclusively creates a new file, then appends without a native writer lease. Any visible Pi process or incomplete ownership evidence blocks headless execution. The bridge serializes its own launches and checks again before starting; it cannot prevent an independent client from starting concurrently.

Pi loads `gemitrans` through `/skill:gemitrans` from [its Agent Skills roots](https://github.com/earendil-works/pi/blob/57f0438162a9f7a1de1e0f0e2f877c06bfa613df/packages/coding-agent/docs/skills.md): `~/.pi/agent/skills`, `.pi/skills`, `~/.agents/skills`, and `.agents/skills`. `scripts/install.sh --also-pi` honors `PI_CODING_AGENT_DIR` for installation except paths in or resolving into the OMP tree. Core Pi has `read`, `write`, `edit`, and `bash`, but no question picker; wait for plain-text `发送！`.

## 9. OpenCode 2.x Hydration and Terminal Bridge

Sources: [`anomalyco/opencode` `v2.5.1` at `d98c6c183c72d0f9aa66108721b2a27c04936df2`](https://github.com/anomalyco/opencode/commit/d98c6c183c72d0f9aa66108721b2a27c04936df2) and [`dev` at `e160cfd4488c3f75e425267d35228d0c5f1e4340`](https://github.com/anomalyco/opencode/commit/e160cfd4488c3f75e425267d35228d0c5f1e4340). See the [pinned source entry points](../../../CONTRIBUTING.md#pinned-dual-role-contracts).

```bash
python3 "$SKILL_DIR/scripts/opencode_hydrate.py" list --cwd "$PWD" --limit 10 --json
python3 "$SKILL_DIR/scripts/opencode_hydrate.py" inspect "<SESSION>" --db /absolute/opencode.db --no-http
python3 "$SKILL_DIR/scripts/opencode_bridge.py" discover --session-id "<SESSION_ID>" --db /absolute/opencode.db --json
```

- The standard local DB is `$XDG_DATA_HOME/opencode/opencode.db` (default `~/.local/share/opencode/opencode.db`). `OPENCODE_DB` is absolute or relative to OpenCode's data directory; `:memory:` is unavailable to an external reader. For a custom channel DB (`opencode-<channel>.db`), specify `--db`; `--data-dir` points directly at the OpenCode data directory.
- Read `session_v2`, `session_message`, `session_part`, and the project worktree. The transcript orders messages by `seq` and parts by `ordinal`; it includes model/provider, tool I/O, reasoning, summaries/compactions and related child sessions. Companion context includes matching Magic Context, Claude Mem SQLite, and project instructions.
- Resolve ID, prefix, title/slug, and `latest` in the requested cwd/worktree; a direct SQLite path selects `latest` in that DB. An OpenCode `info`/`messages` JSON export, legacy v1 SQLite (`session`, `message`, `part`) and early v2 storage can be inspected but not resumed. Never guess a legacy path or run a migration to read it.
- Read a private DB/WAL snapshot with SQLite `mode=ro`, leaving the source DB, `-wal`, and `-shm` unchanged. If a consistent snapshot cannot be opened, immutable reading may omit WAL changes and is ineligible for dispatch. Restrict reads with `--turn-range START:END --full-tools`; use `--resolve-only --json` for candidate matching.
- The CLI/TUI, Desktop, and Web clients can share a local service and DB. The DB cannot prove which client wrote a session; only a confirmed foreground **local CLI** pane can be captured or sent to. Never capture GUI or browser windows. `--server` can attach to an explicit endpoint; such panes do not establish local DB identity and are excluded.
- `opencode-run` explicitly runs the 2.5.x CLI as `opencode run --standalone --session <id>` with the selected absolute `OPENCODE_DB` and the Spec on stdin. A normal `run` can reuse a managed service; `--standalone` starts a private server. The bridge blocks headless execution on a local OpenCode process (including Desktop/server), live or unreadable service registration, busy session or restartable work in the DB, or unreadable ownership evidence. It rechecks the exact session just before launch: upstream can create a session when the requested ID disappears. The probe is not an atomic lease. Headless `run` cancels interactive questions and does not opt into auto-approving permissions.

OpenCode uses the `skill` tool (`id: gemitrans`), not a native `/skill:gemitrans` command. [Global roots](https://github.com/anomalyco/opencode/blob/d98c6c183c72d0f9aa66108721b2a27c04936df2/services/site/src/docs/content/skills.mdx): `~/.config/opencode/skills`, `~/.agents/skills`, `~/.claude/skills`; project roots are `.opencode/skills`, `.agents/skills`, `.claude/skills`. `scripts/install.sh --also-opencode` uses `OPENCODE_CONFIG_DIR/skills` or `$XDG_CONFIG_HOME/opencode/skills`. Interactive clients expose `question`; the send gate accepts only a submitted exact `发送！`, never a dismissed or unanswered form.

## 10. Translator and Terminal Selection

OMP host support targets installed `19.4.11`, upstream [`466650e50829dfbc461ec28540dc2394d9cabe0f`](https://github.com/can1357/oh-my-pi/commit/466650e50829dfbc461ec28540dc2394d9cabe0f). The shared skill install (`~/.agents/skills/gemitrans`) exposes `/skill:gemitrans`; `omp --plugin-dir <repo>` also registers the namespaced command `/gemitrans:gemitrans`. Use bare `/gemitrans` when registered separately. OMP's interactive `ask` can submit defaults on a timeout. Use an empty text field for the `发送！` gate and reject `timedOut`, missing, skipped, or cancelled answers.

For every executor, Herdr is optional:

| Translator's environment | Matching executor CLI pane | Action |
|---|---|---|
| In Herdr | In Herdr | Auto-probe `agent list` and `pane list` / `pane process-info`; exclude the caller pane. |
| Outside Herdr | In Herdr | Pass `--backend herdr` explicitly to use a reachable socket. |
| In Herdr | Outside Herdr | An empty Herdr probe does not outrank an actual matching Tern or Terminal.app pane. |
| Outside Herdr | Outside Herdr | Probe Tern then Terminal.app, guarded headless, and clipboard; Herdr need not be installed. |

Use `discover` then `read-screen --backend <live> --target <pane-or-tab>` to check the exact session and ready composer. Terminal.app refers to a CLI in a verified terminal tab, not an executor GUI. Scope Pi bindings by session directory and OpenCode bindings by canonical DB path; neither overwrites `codex_cli` or OMP state. The Pi and OpenCode clipboard backends write a private `.md` for manual handoff even without a clipboard utility.

Orca terminal identity, caller and managed-pane exclusion, screen-source checks, and delivery receipts are pinned in the [Orca/T3 Code contract reference](orca-t3code.md). For a T3 Code translator host, hydrate only the exact thread ID with `t3code_hydrate.py`; the read-only result cannot select an executor without a separately verified native provider session ID.

Before compiling a long-running handoff, read the selected host's Goal phase with its native status surface when one exists. A session-scoped send authorization does not resolve an active or paused Goal, target ambiguity, permission dialog, or uncertain receipt; those cases still require a fresh decision.

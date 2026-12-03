# Deep Session & Memory Hydration Reference

Use this reference when attaching to an existing `omp` session — especially a long-running session where `/gemitrans` is invoked for the first time.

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

### Terminal-Specific Caveats
- **Herdr**: Requires `HERDR_ENV=1` (running inside a Herdr workspace). Uses `herdr agent prompt <target> <text>` and `herdr agent read <target>`. Refuses if agent state is `blocked` unless `--force`.
- **Tern**: Uses `tern ls --json`, `tern capture <block> --surfaces`, and `tern send <block> paste <text>` + `tern send <block> keys Enter`.
- **macOS Terminal.app**: Uses `osascript` to discover tabs/processes/TTY. For multi-line specs, copies to clipboard and attempts `Cmd+V` + `Return`; if macOS Accessibility blocks `System Events`, automatically falls back to saving a clean handoff `.md` file and sending a single-line `do script` pointer so multi-line specs never break TUI composers.
- **Sandboxed Hosts (e.g., Antigravity CLI)**: Standard terminal sandboxes deny reads under `~/.omp/` / `~/.local/share/cortexkit/` / `~/.claude-mem/` and daemon sockets (`Tern`, `Herdr`). Running `omp_hydrate.py` / `omp_bridge.py` in those hosts requires sandbox bypass permission (`BypassSandbox`) or allowlisting those commands.

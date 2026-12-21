![Gemini translates between GPT and a frustrated programmer while DeepSeek looks on](assets/illustrations/gemini-translator-comic.png)

# GeminiTranslator (`/gemitrans`)

[中文](README.md) | English

**Put a two-way translator between you and GPT: nail down fuzzy ideas before dispatching, and turn wall-of-jargon replies back into plain language.**

Built first for **Gemini** hosts (Antigravity, Gemini CLI, and friends). Prefer **DeepSeek**? You can now run **[DSH (DeepSeek Harness)](https://github.com/deepseek-ai/deepseek-harness)** (**Desktop App / Web UI / CLI**) in the exact same translator seat—the onlooker in the cover comic has officially joined the team. Multi-model coding harnesses like **OMP**, **Pi**, and **OpenCode 2.x** go a step further: they work on **both sides**—as the translator running Gemini/DeepSeek, or as the executor running GPT. In multi-agent setups, it also routes live CLI panes through **[Orca](https://github.com/stablyai/orca)** and inspects **[T3 Code](https://github.com/pingdotgg/t3code)** threads read-only.

---

## Why Put a Translator in the Middle?

High-ceiling models like **GPT-6.x (e.g. GPT-6.3 Astra / GPT-6.2 Sol)** are formidable builders, yet collaborating with them directly often creates friction on both ends:

* **Leave one detail unsaid, and it starts freelancing**: Any unstated assumption invites quiet scope creep, unsolicited refactors, or edits outside the files you meant to touch.
* **Finish a task, get a wall of jargon**: Replies often leap over reasoning steps and stack dense engineering terms—leaving you squinting at three screens just to figure out what actually changed and whether tests really ran.

On the other side, **Gemini** (and **DeepSeek** running inside **DSH**) excels at catching up on messy context, poking at blind spots, and explaining complex diffs like a human teammate. **GeminiTranslator (`/gemitrans`)** locks in a clean three-way split:

```mermaid
flowchart LR
    U["User (decision-maker)"] <-->|"1. Align & approve"| G["Translator (Gemini / DSH)"]
    G -->|"2. Send approved spec"| P["GPT (heavy execution)"]
    P -->|"3. Read context & translate"| G
    U <-->|"4. Watch live / step in anytime"| P
```

* **You own the intent and the final call**: Business trade-offs, red lines, and whether a spec gets dispatched stay firmly in your hands.
* **The translator aligns, compiles, and explains**:
  * **Upstream (you → GPT)**: Reads the session and memory, asks only about ambiguities that affect the result, and writes a verifiable spec. By default, it shows the full spec and target and waits for `发送！` (“Send!”).
  * **Downstream (GPT → you)**: Inspects the live terminal screen, session transcript, and workspace diff, then strips out padding and jargon to report what changed, where the risks are, and what to decide next.
* **GPT focuses purely on execution**: With a crisp work order and explicit acceptance criteria, it spends its compute implementing and verifying instead of guessing what you meant.

Because the translator host is decoupled from executors, terminal bridges, and memory stores, you can freely mix and match hosts and executors across `omp`, Codex CLI, Pi, and OpenCode 2.x.

---

## What It Feels Like in Practice

1. **Catch Up Fast, and Stay Honest About Gaps (Deep Hydration)**
   Even halfway through a 50-turn, 50 MB session, the translator locates exact UUIDs directly, reads the active branch history, compaction summaries, external memories (Magic Context / Claude Mem), and project rules—and explicitly calls out any skipped or unavailable layer in `Context Sync` instead of pretending everything loaded.
2. **Never Ask What the Repo Already Knows (Adaptive `grill-me`)**
   The translator checks the codebase and session history first. Small changes take 0–2 sharp questions; big ones stay at 1–2 high-leverage questions per turn with recommended defaults. Say “enough” or “go with your default” to wrap up questioning immediately—without silently skipping the Goal check or send confirmation.
3. **Keep Your Words Intact, Leave Engineering Calls to the Engineer (`Input Ledger` & Clues Split)**
   Long spoken or messy prompts stay verbatim in `Source Layer`, while active requirements live in `Requirement Layer`—so offhand examples and venting never sneak in as hard specs. Anything the translator digs up during investigation goes into `Evidence / Observed Clues`, keeping stack, architecture, and implementation calls with the executor by default.
4. **Keep Pushing Within Scope, Pause Only on Real Red Lines (`Autonomy boundary`)**
   Every outgoing Spec carries an explicit autonomy boundary: the executor resolves in-scope errors, regressions from its own edits, and local trade-offs on its own; unrelated legacy warnings get a one-line note instead of derailing into unsolicited refactors or security audits. It pauses only the blocked slice when hitting real walls like unauthorized destructive actions, conflicting requirements, missing credentials, public contract changes, or exhausted local paths.
5. **Separate Gates for Long-Running Goals and Dispatch—With Session-Scoped Trust**
   Long-running tasks get a separate Goal check that inspects existing Goal state via [host-specific adapters](skills/gemitrans/references/goal-adapters.md) (including fast read-only `goal-status` for OMP) so active or paused Goals are never silently overwritten. Dispatch still waits for explicit `发送！` by default, while letting you grant revocable, in-session shortcuts for same-action sends or Goal creation—never saved to disk, always keeping a full Spec audit trail, and never bypassing target checks, Goal conflicts, approval dialogs, or uncertain receipts.
6. **Get a Human Debrief, Not a Robot Status Dump**
   Downstream translation reads the live pane and diff, strips away GPT's jargon, weird storytelling, and boilerplate disclaimers, and talks to you like a sharp teammate—leading with what actually happened, what changed, whether tests really ran, and only offering choices when there's still a real decision left.

---

## Quick Start: Install & Trigger

### Install

Requires only **Python 3.9+** (standard library only—no `pip install`, no Node build) and Bash:

```bash
git clone https://github.com/RiAnBee/GeminiTranslator.git
cd GeminiTranslator
./scripts/install.sh
```

Common flags:

```bash
# Default: symlink into ~/.agents/skills/gemitrans (updates automatically on git pull)
./scripts/install.sh

# Using DSH (DeepSeek Harness) as your translator? Also install into ~/.dsh/skills
./scripts/install.sh --also-dsh

# Using Pi or OpenCode 2.x? Optionally install into their dedicated skill roots too
./scripts/install.sh --also-pi --also-opencode

# Copy files and also install for Claude, Codex, and Gemini
./scripts/install.sh --copy --also-claude --also-codex --also-gemini

# Overwrite an existing installation
./scripts/install.sh --force
```

> **Good to know**:
> - **One default install covers most hosts**: DSH, OMP, Pi, OpenCode 2.x, and **Orca** all scan `~/.agents/skills` out of the box, and **T3 Code** delegates to its underlying provider roots—so plain `./scripts/install.sh` is usually enough with no extra flags. Use `--also-dsh` (`$DSH_HOME/skills`), `--also-pi` (`~/.pi/agent/skills`, automatically avoiding OMP's tree), or `--also-opencode` (`$OPENCODE_CONFIG_DIR/skills` or `~/.config/opencode/skills`) only if you also want their dedicated roots. If DSH uses a custom `DSH_AGENTS_HOME`, pass `--target "$DSH_AGENTS_HOME/skills"`.
> - **Codex CLI users**: Driving Codex CLI from another host only needs the default install; `--also-codex` is only for installing the skill inside Codex itself.
> - **OMP plugin debug**: Run `omp --plugin-dir ./GeminiTranslator` (also registers `/gemitrans:gemitrans`).

### Everyday Invocation

In any supported Agent Skills translator host:

* **Slash command / skill loader**: Start with `/gemitrans` (or `$gemitrans` where supported; **OMP** and **Pi** use `/skill:gemitrans`; **OpenCode 2.x** loads `id: gemitrans` via its `skill` tool), followed by a session ID, prefix, name, or path plus your request or pasted GPT output. Add `omp`, `codex`, `pi`, `opencode`, or `--executor <name>` when you want to pick an executor explicitly.
* **Natural language**: Say `GeminiTranslator`, `申请中译中`, `请求中译中`, `中译中`, `gemini 救我`, `gemini 救救我`—or in DSH, `deepseek 救我`, `dsh 救我`, or `DSH` alongside your request.
* **How DSH loads it**: Leading a message with `/gemitrans` loads the skill directly; natural-language triggers let the model load it via `skill({ name: "gemitrans" })`.

```text
# Scenario 1: Join an in-progress session by ID and align on a new requirement
/gemitrans 019a8c3d
I want to add an idempotency check to the payment callback, without touching the accounting table schema.

# Scenario 2: Decode a dense executor update into plain language
申请中译中 019a8c3d
It just dumped a huge state-machine migration summary—tell me what actually changed and whether it's safe.

# Scenario 3: Use DeepSeek in DSH to oversee a Codex CLI session
/gemitrans codex 019a8c3d
Inspect the current implementation first, then let's agree on the exact scope.
```

You rarely need to name the executor explicitly—when a path, ID, or name matches a single session, the translator resolves it automatically and only asks if multiple executors collide.

---

## Architecture & Support Matrix

To keep adding new hosts, executors, terminals, and memory stores without tangling them together, the workflow protocol and local helper scripts sit on four independent axes:

| Axis | Role | Built In (`v0.7.0`) | Contributions Welcome |
|---|---|---|---|
| **Frontend translator host** | Load `/gemitrans` and show interactive confirmation | **Gemini** (Antigravity / Gemini CLI), **DSH** (Desktop App / Web UI / CLI), **OMP**, **Pi**, **OpenCode 2.x** (also usable inside **Orca / T3 Code** via supported hosts) | Native triggers and confirmation UIs for more desktop apps & IDEs |
| **Executor hydrator** | Read long-session history, branches, and subagents (read-only) | **`omp` (`oh-my-pi`)**, **Codex CLI**, **Pi**, **OpenCode 2.x** (SQLite), **T3 Code** (read-only via running server) | `Claude Code` and other executors |
| **Memory & context** | Pull in long-term memory and compacted history | **Magic Context**, **Claude Mem**, **OMP & Codex native memory**, Pi `SYSTEM.md` | Other local SQLite / MCP memory stores |
| **Terminal / UI bridge** | Locate live panes, dispatch safely, read screen, save prefs | **Herdr** (optional), **Tern**, **Orca** (optional, external CLI panes), **macOS Terminal.app**, lock/ownership-guarded headless resumes, **clipboard fallback** | `iTerm2`, `WezTerm`, `tmux`, `Zellij`, Linux terminals |

### Who Can Sit on Which Side?

Because multi-model coding harnesses let you log into Gemini, DeepSeek, or GPT freely, several tools work cleanly on either side of the bridge:

| Platform | As Translator Host (Frontend) | As Executor (Backend) | Notes |
|---|---|---|---|
| **Antigravity / Gemini CLI** | Yes (`/gemitrans`, `ask_question`) | — | Primary Gemini hosts |
| **DSH (DeepSeek Harness)** | Yes (Desktop App / Web UI / CLI, `ask_user_question`) | — | Built for DeepSeek-first workflows |
| **OMP (`oh-my-pi`)** | Yes (`/skill:gemitrans`, built-in `ask` form) | Yes (`omp_hydrate.py` / `omp_bridge.py`) | Auto-excludes caller pane in OMP → OMP sessions |
| **Pi (`pi-coding-agent`)** | Yes (`/skill:gemitrans`, plain-text `发送！`) | Yes (`pi_hydrate.py` / `pi_bridge.py`) | Isolates `PI_CODING_AGENT_DIR` so OMP's store never collides |
| **OpenCode 2.x** | Yes (`skill` tool + single-select `question`) | Yes (`opencode_hydrate.py` / `opencode_bridge.py`) | Local CLI/TUI targets only; Desktop & Web windows untouched |
| **Codex CLI** | — (optional `--also-codex` self-install) | Yes (`codex_hydrate.py` / `codex_bridge.py`) | Targets Codex CLI only; Desktop App logs are read-only |
| **Orca** | Yes (scans `~/.agents/skills` / OMP roots; auto-excludes caller pane) | Live terminal bridge (`--backend orca`) for external CLI panes | Non-Orca-managed CLI panes only; no GUI or orchestration writes |
| **T3 Code** | Yes (via underlying Claude / Codex / Antigravity / ACP hosts) | Read-only hydration (`t3code_hydrate.py`) + clipboard handoff | Uses `t3 thread show` on a running server; no `thread send` or SQLite reads |

Want to add a new adapter? Follow the script interfaces under `skills/gemitrans/scripts/` and add offline fixture tests—see [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Under the Hood

> Built-in executor adapters cover **OMP**, **Codex CLI**, **Pi**, and **OpenCode 2.x**. Desktop and Web GUI windows are never captured or injected; readable GUI-origin histories are strictly read-only.

### 1. Read-Only Deep Hydrators

* **OMP (`omp_hydrate.py`)**
  * Resolves exact UUIDs directly without scanning every transcript, bounds header previews to 82 lines / 128 KiB (supporting OMP v3 title slots), and provides lightweight `--resolve-only` metadata plus read-only `goal-status` on the active branch.
  * Checks live ownership via `omp session lease --json`.
  * Walks `activeLeafId` / `parentId` backward to reconstruct the active JSONL branch (separating abandoned `/tree` branches), extracting `compaction` summaries, `branch_summary`, persisted Goal state, latest `context_notes`, `todo` state, model/reasoning changes, and linked subagents.
  * Preserves user prompts, assistant replies, and memories in full while collapsing oversized tool outputs from older turns with exact `--turn-range START:END --full-tools` pointers.
  * Pulls in **Magic Context** (`~/.local/share/cortexkit/magic-context/`), **Claude Mem** (`~/.claude-mem/claude-mem.db` with local port `37728` fallback), **OMP native memory** (`~/.omp/agent/memories*.db`), and workspace rules (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`).

* **Codex CLI (`codex_hydrate.py`)**
  * Reads `$CODEX_HOME` (default `~/.codex`, overridable via `--codex-home`) strictly read-only: `state_5.sqlite`, `session_index.jsonl`, active and archived `rollout-*.jsonl` files, and linked subthreads—reconstructing cwd, model, approval/sandbox policy, reasoning summaries, and tool calls (with `--turn-range START:END --full-tools`).
  * Inspects native writer locks (`thread-writer-locks`), live CLI processes, and session origin so read-only desktop logs never mix with dispatchable CLI sessions.
  * Loads Codex native memories (`memories/` and `memories_1.sqlite`), **Magic Context**, **Claude Mem**, and workspace rules.

* **Pi (`pi_hydrate.py`)**
  * Reads `~/.pi/agent/sessions/` strictly read-only (overridable via `--pi-agent-dir` / `--session-dir`), intentionally ignoring ambient `PI_CODING_AGENT_DIR` so an OMP host never points Pi lookups at `~/.omp/agent`.
  * Walks `parentId` to reconstruct the active JSONL branch—extracting `compaction`, `branch_summary`, `session_info` display names, model/thinking changes, and tool calls alongside **Magic Context**, **Claude Mem**, project rules, and Pi's `SYSTEM.md`.

* **OpenCode 2.x (`opencode_hydrate.py`)**
  * Reads `$XDG_DATA_HOME/opencode/opencode.db` (default `~/.local/share/opencode/opencode.db`, overridable via `--db` / `--data-dir`) via a private snapshot + SQLite `mode=ro` without modifying `-wal` / `-shm` sidecars—extracting `session_v2`, `session_message`, `session_part`, worktrees, and child sessions, with read-only inspection for legacy v1 DBs and JSON exports.

* **T3 Code (`t3code_hydrate.py`)**
  * Takes an explicit thread ID and calls only `t3 thread show --json` against an already-running local server to inspect thread metadata, worktree/branch, bounded messages, and pending request counts—never starting a server, calling `t3 thread send`, or parsing SQLite directly. Because the pinned output does not expose a native provider session ID, it stays read-only and recommends clipboard handoff (see [orca-t3code.md](skills/gemitrans/references/orca-t3code.md)).

### 2. Multi-Terminal Live Bridges

Whenever an executor terminal is already open, the bridge dispatches straight into that live pane so you can watch GPT work in place without restarting the session. **Herdr is completely optional**: whether the host or executor is inside Herdr, outside Herdr, or Herdr isn't installed at all, discovery prioritizes backends with real matching panes—an empty Herdr probe inside `HERDR_ENV=1` never shadows a live Tern or Terminal.app pane.

Backend preferences and per-session bindings live in `~/.config/gemitrans/state.json` via `bridge_state.py`, with `omp`, `codex_cli`, `pi`, and `opencode` isolated in separate sections.

#### OMP Bridge (`omp_bridge.py`)

`omp` holds an OS-level write lock (Session Lease) on open sessions—running `omp -p --resume` in the background while a TUI is active forks a new session and hides the reply from the window you're watching:

| Backend | When It Applies | Screen Reading | Dispatch Method |
|---|---|---|---|
| **`herdr`** | Auto-detected inside Herdr (`HERDR_ENV=1`); pass `--backend herdr` from standalone hosts | `herdr agent read` / `pane read` | `herdr agent prompt` (skips agents waiting in `blocked` state by default) |
| **`tern`** | Active Tern daemon and pane detected | `tern capture --surfaces` | `tern send paste` + `Enter` (auto-excludes the caller's own pane) |
| **`orca`** | Auto-detected inside Orca (`ORCA_TERMINAL_HANDLE`); pass `--backend orca` externally | `orca terminal read --screen` | `orca terminal send --enter` (excludes caller & Orca-managed panes; checks permission/trust prompts first; never retries uncertain receipts) |
| **`terminal-app`** | Running `Terminal.app` on macOS | `osascript` tab `contents` | `pbcopy` + `Cmd+V` + `Return`; falls back to a handoff `.md` + one-line `do script` pointer if Accessibility is off |
| **`omp-resume`** | `omp session lease` confirms free | Read `.jsonl` directly | `omp -p --resume <id>` (refuses by default while a live TUI holds the lease) |
| **`clipboard`** | Universal fallback | — | Saves handoff `.md` and copies to the system clipboard |

#### Codex CLI, Pi & OpenCode 2.x Bridges

* **Live terminal panes (primary)**: `codex_bridge.py`, `pi_bridge.py`, and `opencode_bridge.py` all support **Herdr** (including external `--backend herdr` and untracked process/pane discovery), **Tern**, **Orca** (via shared `orca_backend.py`, non-Orca-managed external CLI panes only), and **macOS Terminal.app**, automatically excluding the caller's own pane so same-harness sessions never send to themselves. The `Terminal.app` route is covered by offline mocks and AppleScript compilation checks; live macOS use needs Apple Events and Accessibility permissions.
* **Why `codex queue` isn't a default backend**: Isolated checks on **Codex CLI 0.171.0** showed `codex queue` depends heavily on background daemon state—returning exit code `0` even when `--no-daemon` or a closed TUI leaves items stuck pending—so it is omitted to avoid mistaking enqueueing for delivery.
* **Headless resumes & fallback**: `codex-exec-resume`, `pi-print` (`pi -p --session`), and `opencode-run` (`opencode run --standalone --session`) must be selected explicitly and only run when ownership/lock checks confirm free; **`clipboard`** handoff `.md` files work anywhere. Full observed boundaries live in [session-hydration.md](skills/gemitrans/references/session-hydration.md) and [orca-t3code.md](skills/gemitrans/references/orca-t3code.md).

---

## Testing, Permissions & Layout

### Running Tests & Manual Probes

The test suite runs completely offline using temporary fixtures and mock CLIs—never touching real sessions or databases (DSH, Pi, OpenCode 2.x, Orca, and T3 Code compatibility are verified offline against [pinned upstream commits](CONTRIBUTING.md#pinned-dual-role-contracts)):

```bash
python3 -m py_compile skills/gemitrans/scripts/*.py tests/*.py
bash -n scripts/install.sh
python3 -m unittest discover -s tests -v
```

Probe your local setup directly:

```bash
# OMP: list sessions / hydrate / read persisted Goal / discover terminals (add --backend herdr outside Herdr)
python3 skills/gemitrans/scripts/omp_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/omp_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"
python3 skills/gemitrans/scripts/omp_hydrate.py goal-status "<SESSION_ID>" --json
python3 skills/gemitrans/scripts/omp_bridge.py discover --cwd "$PWD" --json

# Codex CLI: list sessions / hydrate / discover terminals (override with --codex-home)
python3 skills/gemitrans/scripts/codex_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/codex_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"
python3 skills/gemitrans/scripts/codex_bridge.py discover --cwd "$PWD" --json

# Pi / OpenCode 2.x: same list / inspect / discover workflow
python3 skills/gemitrans/scripts/pi_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/pi_bridge.py discover --cwd "$PWD" --json
python3 skills/gemitrans/scripts/opencode_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/opencode_bridge.py discover --cwd "$PWD" --json

# Orca / T3 Code: explicitly probe external Orca CLI panes, or inspect a T3 thread read-only
python3 skills/gemitrans/scripts/omp_bridge.py discover --cwd "$PWD" --backend orca --json
python3 skills/gemitrans/scripts/t3code_hydrate.py inspect "<THREAD_ID>" --json
```

### Permissions at a Glance

If your translator runs inside a sandboxed host (such as Antigravity CLI or DSH Desktop App / Web UI), three things need access:

* **Reading context**: Read access to executor stores (`~/.omp`, `~/.codex` / `CODEX_HOME`, `~/.pi/agent/sessions/`, `~/.local/share/opencode/opencode.db`), Magic Context, and Claude Mem.
* **Bridge state & terminals**: Read/write access to `~/.config/gemitrans/` and `~/.local/state/gemitrans/handoffs/` (XDG user directories, never inside your repo), plus Herdr / Tern sockets, executor CLIs, or `osascript` (macOS `Terminal.app` live paste also needs Accessibility).
* **DSH Desktop App / Web UI**: Helper scripts run on the machine hosting DSH under its configured sandbox mode; add `--backend herdr` when calling bridges from outside Herdr. Mode-by-mode details live in [DSH host permissions](skills/gemitrans/references/session-hydration.md#7-dsh-host-permissions).

### Directory Structure

```text
GeminiTranslator/
├── .claude-plugin/plugin.json
├── .gitattributes
├── .gitignore
├── assets/illustrations/
│   ├── NOTICE
│   └── gemini-translator-comic.png
├── commands/gemitrans.md
├── skills/gemitrans/
│   ├── SKILL.md
│   ├── references/
│   │   ├── goal-adapters.md
│   │   ├── gpt-spec-guide.md
│   │   ├── grill-protocol.md
│   │   ├── orca-t3code.md
│   │   └── session-hydration.md
│   └── scripts/
│       ├── bridge_state.py
│       ├── codex_bridge.py
│       ├── codex_hydrate.py
│       ├── codex_runtime.py
│       ├── executor_bridge.py
│       ├── executor_runtime.py
│       ├── omp_bridge.py
│       ├── omp_hydrate.py
│       ├── opencode_bridge.py
│       ├── opencode_hydrate.py
│       ├── orca_backend.py
│       ├── pi_bridge.py
│       ├── pi_hydrate.py
│       └── t3code_hydrate.py
├── scripts/install.sh
├── tests/
│   ├── bridge_fixtures.py
│   ├── test_codex_adapter.py
│   ├── test_dsh_host.py
│   ├── test_dual_role_hosts.py
│   ├── test_gemitrans.py
│   ├── test_opencode_adapter.py
│   ├── test_opencode_hydration.py
│   ├── test_orca_adapter.py
│   ├── test_pi_adapter.py
│   ├── test_pi_hydration.py
│   └── test_t3code_adapter.py
├── CHANGELOG.md
├── CONTRIBUTING.md
├── LICENSE
├── README.md
└── README.en.md
```

---

## License

[MIT](LICENSE)

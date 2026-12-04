![Gemini translates between GPT and a frustrated programmer while DeepSeek looks on](assets/illustrations/gemini-translator-comic.png)

# GeminiTranslator (`/gemitrans`)

[中文](README.md) | English

**Put Gemini between you and GPT to probe your requirements and translate in both directions.**

**v0.2.0 includes Codex CLI and OMP adapters. Codex Desktop App is not supported**: GUI-origin sessions are available for read-only inspection only; desktop windows are neither captured nor injected.

---

## Why This Project Exists: The User, Gemini, and GPT

Models such as **GPT-6.x (e.g. GPT-6.2 Astra)** can tackle demanding work, but communication is often difficult in both directions:

* **Hard-to-specify inputs**: Leave even one assumption unstated, and GPT may quietly expand the scope, refactor code, or even break code outside the requested boundaries.
* **Hard-to-decode outputs**: Replies often skip intermediate reasoning and pile on abstract terms or engineering jargon, making it hard to see what GPT actually did or quickly identify where the risks are.

**Gemini** is good at taking the time to establish context, asking about ambiguities, organizing information, and explaining it in plain language. **GeminiTranslator (`/gemitrans`)** gives each of the three participants a defined role:

```mermaid
flowchart LR
    U["User (decision-maker)"] <-->|"1. Discuss and confirm"| G["Gemini (two-way translator)"]
    G -->|"2. Send approved spec"| P["GPT (execution engine)"]
    P -->|"3. Read context and translate"| G
    U <-->|"4. Watch and intervene when needed"| P
```

* **The user owns intent and final decisions**: You decide the business rules and trade-offs you have worked out, and whether to send the work to GPT.
* **Gemini clarifies, compiles, and interprets**:
  * **Upstream (user → GPT)**: Get up to speed on the situation, resolve ambiguities through `grill-me`-style follow-up questions, and compile a concise, tightly constrained engineering spec with little room for interpretation. **Send it only after the user confirms in a dialog.**
  * **Downstream (GPT → user)**: Read the live execution UI, session history, and code changes; strip out lengthy preambles and jargon; and explain what was done, what risks remain, and what to decide next.
* **GPT does the execution**: With a work order that sets clear boundaries and acceptance criteria, GPT can spend its compute on implementation and verification instead of guessing what you want.

This collaboration model **does not depend on any particular terminal, CLI, or desktop app**. The same two-way translation and review process works whether you run Gemini and GPT in a CLI, an IDE, or a standalone client.

---

## Core Workflow (Platform-Agnostic)

1. **Take Over and Hydrate Context (Deep Hydration)**
   When Gemini first joins a session that's already been running for a long time, it must first read as much as it can of the session history, compaction summaries, branch state, and attached external memory and context stores before asking questions or translating.
2. **Adaptive Requirements Interview (Adaptive `grill-me`)**
   Check the codebase and existing session records first. **Don't ask about anything you can learn from context.** Adjust to the risk of the task: for small changes, move ahead after 0–2 questions; for complex changes, follow the decision tree and ask 1–2 high-impact questions per round, with recommended defaults. The user can end the interview at any time by saying “that's enough” or “go with your recommendation.”
3. **Spec Compilation and Confirmation (Spec Compile & Send Gate)**
   Turn the agreement into a concise engineering spec: objective, what is in and out of scope, core invariants, verification commands that must pass, and what to include in the report. **Show the complete spec first, then send only after the user personally selects “Send!” (`发送！`) in the confirmation dialog.**
4. **Plain-Language Interpretation and Risk Review (Output Interpreter)**
   When asked to interpret GPT's output or check the latest execution progress, report back in four sections: **bottom line in plain language → jargon explained → spec compliance and shortcuts checked → next decisions**.

---

## Open Architecture and Plans for Multi-Platform Support

To support more terminals, execution engines, and memory backends, the project separates the **core prompt protocol** from the **local adapter scripts** across four independent extension points:

| Extension Point | Responsibility | Built In (`v0.2.0`) | Where Contributions Are Welcome |
|---|---|---|---|
| **Gemini host** | Trigger `/gemitrans` and offer an interactive confirmation dialog | Clients that support `SKILL.md` and slash commands (e.g. Antigravity CLI / App, Gemini CLI, T3 Code) | IDE and desktop app integrations |
| **Executor hydrator** | Read long-session histories, branches, and subagent records without modifying them | **`omp` (`oh-my-pi`)** JSONL tree and **Codex CLI** rollouts and indexes | `OpenCode`, `Claude Code`, `Pi`, etc. |
| **Memory / context reader** | Read long-term memory and compacted context | **Magic Context**, **Claude Mem**, **OMP and Codex native memory** | Other memory backends / SQLite databases |
| **Terminal / UI bridge** | Identify the open UI, safely send instructions, read the screen, and remember preferences | **Herdr**, **Tern**, **macOS Terminal.app**, guarded **OMP / Codex CLI headless resume**, **clipboard fallback** | `iTerm2`, `WezTerm`, `tmux`, `Zellij`, Linux terminals |

To add an adapter for another terminal or executor, follow the existing interfaces under `skills/gemitrans/scripts/` and add offline tests. See [CONTRIBUTING.md](CONTRIBUTING.md).

---

## How to Invoke and Use It

In Gemini clients that support Agent Skills:

* **Command**: Use `/gemitrans` (or `$gemitrans`), optionally followed by `codex` or `omp`, a session ID, ID prefix, name or path, and your request.
* **Natural language**: Say `GeminiTranslator`, `申请中译中`, `请求中译中`, `gemini 救我`, or `gemini 救救我`.

```text
# Scenario 1: Join an in-progress session by ID and work through a requirement
/gemitrans 019a8c3d
I want to add an idempotency check to the payment callback. Do not change the existing accounting table schema.

# Scenario 2: Make sense of output the executor just produced
申请中译中 019a8c3d
It just gave me a long explanation of a state machine migration. I couldn't tell what changed or whether it's safe.

# Scenario 3: Attach to a Codex CLI session and prepare a spec
/gemitrans codex 019a8c3d
Inspect the existing implementation first, then help me agree on the scope.
```

`/gemitrans codex <id>` and `--executor codex|omp` are skill inputs, not flags to Codex or the adapter scripts. Without an explicit executor, the skill infers one from an unambiguous rollout path, name, or ID and asks you to choose only when there are multiple matches.

---

## Current Reference Implementation (OMP, Codex CLI + Multi-Terminal Support)

> `v0.2.0` includes OMP and Codex CLI adapters. Codex Desktop App is excluded from terminal discovery, capture, and dispatch.

### 1. Deep Hydrators (Read-Only)

**OMP: `omp_hydrate.py`**

When `/gemitrans` first joins an `omp` session that has been running for a long time, the script gathers the following in one pass:
* **Session Lease status**: Use `omp session lease --json` to check whether an active TUI owns the session.
* **Active JSONL branch tree**: Follow `parentId` backward to reconstruct the active chain. Exclude branches left via `/tree` or otherwise abandoned, and report them separately. Extract compaction summaries, `branch_summary`, latest `context_notes` revisions, todo state, changes to models and reasoning effort, and associated subagent records.
* **Output limits and targeted re-reading**: Keep all user requests, assistant responses, and memory content by default. Collapse only unusually long tool outputs in older turns, and provide `--turn-range START:END --full-tools` for targeted lookups.
* **Companion memory and context stores**:
  * **Magic Context** (`~/.local/share/cortexkit/magic-context/context.db` / `store.db`): `compartments`, `session_facts`, active `notes`, `memories`, `primers`, `user_memories`
  * **Claude Mem** (`~/.claude-mem/claude-mem.db`, with `http://127.0.0.1:37728` as a fallback): `session_summaries`, `observations`, `user_prompts`
  * **OMP native memory** (`~/.omp/agent/memories*.db`) and workspace rule files (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`)

**Codex CLI: `codex_hydrate.py`** reads thread indexes, rollouts, archived sessions, subthreads, and native Codex memories from `CODEX_HOME` (default `~/.codex`, overridable with `--codex-home`), plus Magic Context, Claude Mem, and project rules. It reports session origin, model, working directory, writer lock, and local process status. Desktop-origin sessions are read-only.

### 2. Multi-Terminal Bridges and Saved Preferences

`omp` holds an OS-level write lock (Session Lease) on active sessions. If the session is already open in the `omp` TUI, running `omp -p --resume` in the background will fork it, and the new messages won't appear in the UI you're looking at.

The OMP bridge prefers a live terminal and remembers backends and session bindings in `~/.config/gemitrans/state.json`. OMP and Codex share `bridge_state.py` and the same state file; Codex bindings are stored under `codex_cli`, separated by `CODEX_HOME`, without clobbering OMP state.

| Backend | When It Applies | Screen Reading | Safe Dispatch |
|---|---|---|---|
| **`herdr`** | In a Herdr pane (`HERDR_ENV=1`) | `herdr agent read` / `pane read` | `herdr agent prompt` (skips sessions waiting for approval in `blocked` state) |
| **`tern`** | Tern daemon and an active pane detected | `tern capture --surfaces` | `tern send paste` + `tern send keys Enter` (excludes the caller's own pane) |
| **`terminal-app`** | `Terminal.app` is running on macOS | Read tab `contents` with `osascript` | `pbcopy` + Cmd+V + Return; without Accessibility permission, save a handoff `.md` and pass its path in a one-line `do script` command |
| **`omp-resume`** | `omp session lease` confirms the session is **not owned** | Read the `.jsonl` file directly | Run `omp -p --resume <id>` (refuse by default if a live TUI owns the lease, to prevent unintended forks) |
| **`clipboard`** | General-purpose fallback | — | Write a handoff `.md` and copy it to the system clipboard |

**Codex CLI: `codex_bridge.py`** prefers a confirmed live pane in Herdr, Tern, or Terminal.app. By default, `codex-exec-resume` requires a free native writer lock and no matching live pane or process. `--allow-conflict` and `--force` override only a known pane or process match, never the native lock, unknown states, or read-only restrictions. A cwd match does not identify the open thread. Confirm the exact pane and that its composer is ready before passing `--target`. An uncertain send does not trigger an automatic retry.

Outside `HERDR_ENV`, use `codex_bridge.py discover --backend herdr` to explicitly discover Herdr. When its integration hook is absent, pane and process inspection can still find Codex CLI. Tern uses paste + Enter. Terminal.app paste requires macOS Apple Events and Accessibility permissions. If paste is unavailable, the bridge can send a one-line handoff-file pointer to the confirmed tab as long as Apple Events is authorized. Clipboard handoff is also available.

**Isolated testing with Codex CLI 0.171.0:** Herdr and Tern displayed replies to long multiline input in the same TUI, and a bracketed paste of 5,799 characters / 7,089 bytes remained intact with and without the daemon. Terminal.app passed offline mock tests and AppleScript compilation checks; live GUI dispatch was not tested end to end for this release.

Native `queue` depends on mode: it executed and appeared in an open daemon-backed TUI, but stayed pending under `--no-daemon`, with a no-daemon warning from `--resume`. With the TUI closed, items stayed pending without a daemon; with a daemon running, `queue --resume` started them headlessly. `codex exec resume` conflicts with an active writer, and the daemon may retain the lock after the TUI exits; wait for release. The bridge does not expose queue as a backend, so enqueueing is not mistaken for delivery. See the [session hydration reference](skills/gemitrans/references/session-hydration.md) for the full observations.

---

## Installation

Requires **Python 3.9+** (standard library only; no `pip install` or Node build required).

```bash
git clone https://github.com/RiAnBee/GeminiTranslator.git
cd GeminiTranslator
./scripts/install.sh
```

Common installation options:

```bash
# By default, symlink into ~/.agents/skills/gemitrans (updates with git pull)
./scripts/install.sh

# Copy the files and also install for Claude, Codex, and Gemini
./scripts/install.sh --copy --also-claude --also-codex --also-gemini

# Overwrite an existing installation
./scripts/install.sh --force
```

`--also-codex` only installs this skill into Codex as a **host**. It is not required to dispatch to an installed Codex CLI from another host.

You can also load the project directly as a plugin for debugging:

```bash
omp --plugin-dir ./GeminiTranslator
```

---

## Local Testing and Debugging

The project includes offline tests using temporary synthetic fixtures and mock CLIs; they do not read or modify real user sessions, state, or databases. Run the full checks:

```bash
python3 -m py_compile skills/gemitrans/scripts/*.py tests/*.py
python3 -m unittest discover -s tests -v
```

Inspect the local environment and sessions manually:

```bash
# List recent omp sessions
python3 skills/gemitrans/scripts/omp_hydrate.py list --cwd "$PWD"

# Deep hydration (including Magic Context / Claude Mem)
python3 skills/gemitrans/scripts/omp_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"

# Detect the available terminal backends and current saved preferences
python3 skills/gemitrans/scripts/omp_bridge.py discover --cwd "$PWD" --json

# List and read-only inspect Codex CLI sessions (use --codex-home for another home)
python3 skills/gemitrans/scripts/codex_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/codex_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"

# Inspect Codex CLI targets; add --backend herdr outside HERDR_ENV if needed
python3 skills/gemitrans/scripts/codex_bridge.py discover --cwd "$PWD" --json
```

### Sandbox and Permissions

If Gemini runs in a sandboxed terminal client (for example, Antigravity CLI's default sandbox):
* Hydrators need to read OMP sessions, `CODEX_HOME`, Magic Context, and Claude Mem outside the workspace.
* Bridges need access to Herdr / Tern sockets, `osascript` (Terminal.app), or the `omp` / `codex` executables.

Grant the relevant access in the client when prompted (or add it to the allowlist). Runtime state and handoff files live in the user's XDG directories (`~/.config/gemitrans/` and `~/.local/state/gemitrans/handoffs/`), not in the repository.

---

## Directory Structure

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
│   │   ├── gpt-spec-guide.md
│   │   ├── grill-protocol.md
│   │   └── session-hydration.md
│   └── scripts/
│       ├── bridge_state.py
│       ├── codex_bridge.py
│       ├── codex_hydrate.py
│       ├── codex_runtime.py
│       ├── omp_bridge.py
│       └── omp_hydrate.py
├── scripts/install.sh
├── tests/
│   ├── test_codex_adapter.py
│   └── test_gemitrans.py
├── CHANGELOG.md
├── CONTRIBUTING.md
├── LICENSE
├── README.md
└── README.en.md
```

---

## License

[MIT](LICENSE)

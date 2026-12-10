![Gemini translates between GPT and a frustrated programmer while DeepSeek looks on](assets/illustrations/gemini-translator-comic.png)

# GeminiTranslator (`/gemitrans`)

[中文](README.md) | English

**Use Gemini or DeepSeek to clarify requirements and explain GPT's output. Keep execution in `omp` or Codex CLI.**

Prefer DeepSeek? Run `/gemitrans` in [DSH (DeepSeek Harness)](https://github.com/deepseek-ai/deepseek-harness) **Desktop App / Web UI / CLI**. It uses the same GeminiTranslator skill as Gemini hosts such as Antigravity and Gemini CLI.

---

## Why Two-Way Translation: User, Translator, and GPT

Models such as **GPT-6.x (e.g. GPT-6.2 Astra)** can tackle demanding work, but communication is often difficult in both directions:

* **Hard-to-specify inputs**: Leave even one assumption unstated, and GPT may quietly expand the scope, refactor code, or even break code outside the requested boundaries.
* **Hard-to-decode outputs**: Replies often skip intermediate reasoning and pile on abstract terms or engineering jargon, making it hard to see what GPT actually did or quickly identify where the risks are.

**GeminiTranslator (`/gemitrans`)** gives requirements, explanation, and execution distinct roles:

```mermaid
flowchart LR
    U["User (decision-maker)"] <-->|"1. Discuss and confirm"| G["Translator (Gemini or DeepSeek)"]
    G -->|"2. Send approved spec"| P["GPT (execution engine)"]
    P -->|"3. Read context and translate"| G
    U <-->|"4. Watch and intervene when needed"| P
```

* **The user owns intent and final decisions**: You decide the business rules and trade-offs you have worked out, and whether to send the work to GPT.
* **The translator clarifies, compiles, and interprets**:
  * **Upstream (user → GPT)**: Read the session, resolve ambiguities through `grill-me` follow-up questions, and capture the agreed boundaries in an engineering spec.
  * **Downstream (GPT → user)**: Read the live execution UI, session history, and code changes; strip out lengthy preambles and jargon; and explain what was done, what risks remain, and what to decide next.
* **GPT does the execution**: With a work order that sets clear boundaries and acceptance criteria, GPT can spend its compute on implementation and verification instead of guessing what you want.

The translator host is independent of the executor, terminal, and memory backend. Switching to DSH keeps the same `omp` and Codex CLI adapters and works with future adapters as they are added.

---

## Core Workflow (Platform-Agnostic)

1. **Take Over and Hydrate Context (Deep Hydration)**
   On first attach, read the session history, compaction summaries, branch state, and available external memory before asking questions or interpreting output. This also applies to long-running sessions.
2. **Adaptive Requirements Interview (Adaptive `grill-me`)**
   Check the codebase and existing session records first. **Don't ask about anything you can learn from context.** Adjust to the risk of the task: for small changes, move ahead after 0–2 questions; for complex changes, follow the decision tree and ask 1–2 high-impact questions per round, with recommended defaults. The user can end the interview at any time by saying “that's enough” or “go with your recommendation.”
3. **Spec Compilation and Confirmation (Spec Compile & Send Gate)**
   Turn the agreement into a spec with clear acceptance criteria. **Show the full spec and send only after the user explicitly selects or replies `发送！` (“Send!”).** A timed-out or skipped question does not authorize a send.
4. **Plain-Language Interpretation and Risk Review (Output Interpreter)**
   When asked to interpret GPT's output or check the latest execution progress, report back in four sections: **bottom line in plain language → jargon explained → spec compliance and shortcuts checked → next decisions**.

---

## Open Architecture and Plans for Multi-Platform Support

To support more terminals, execution engines, and memory backends, the project separates the **core prompt protocol** from the **local adapter scripts** across four independent extension points:

| Extension Point | Responsibility | Built In (`v0.3.0`) | Where Contributions Are Welcome |
|---|---|---|---|
| **Frontend translator host** | Load `/gemitrans` and present interactive confirmation | **Gemini** (Antigravity / Gemini CLI), **DSH (DeepSeek Harness)** (Desktop App / Web UI / CLI) | Skill invocation and confirmation UI for more desktop apps and IDEs |
| **Executor hydrator** | Read long-session histories, branches, and subagent records without modifying them | **`omp` (`oh-my-pi`)** JSONL tree and **Codex CLI** thread index & rollouts | `OpenCode`, `Claude Code`, `Pi`, etc. |
| **Memory / context reader** | Read long-term memory and compacted context | **Magic Context**, **Claude Mem**, **OMP & Codex native memory** | Other memory backends / SQLite databases |
| **Terminal / UI bridge** | Identify the open UI, safely send instructions, read the screen, and remember preferences | **Herdr**, **Tern**, **macOS Terminal.app**, lock-guarded **OMP / Codex CLI headless resume**, **clipboard fallback** | `iTerm2`, `WezTerm`, `tmux`, `Zellij`, Linux terminals |

To add an adapter for another terminal or executor, follow the existing interfaces under `skills/gemitrans/scripts/` and add offline tests. See [CONTRIBUTING.md](CONTRIBUTING.md).

---

## How to Invoke and Use It

In Gemini or DSH clients that support Agent Skills:

* **Command**: Use `/gemitrans` (or `$gemitrans` where supported), followed by a session ID, ID prefix, name, or path, and your request or pasted output. Add `codex`, `omp`, or `--executor codex|omp` to pick an executor explicitly.
* **Natural language**: Use phrases such as `GeminiTranslator`, `申请中译中`, `请求中译中`, `中译中`, `gemini 救我`, `gemini 救救我`, `deepseek 救我`, `dsh 救我`, or `DSH` with your request.
* **DSH**: Start a chat message with `/gemitrans` to load the skill directly. For matching natural-language requests, the model loads it via `skill({ name: "gemitrans" })`.

```text
# Scenario 1: Join an in-progress session by ID and work through a requirement
/gemitrans 019a8c3d
I want to add an idempotency check to the payment callback. Do not change the existing accounting table schema.

# Scenario 2: Make sense of output the executor just produced
申请中译中 019a8c3d
It just gave me a long explanation of a state machine migration. I couldn't tell what changed or whether it's safe.

# Scenario 3: Target a Codex CLI session explicitly
/gemitrans codex 019a8c3d
Inspect the existing implementation first, then help me agree on the scope.
```

You don't need to specify `codex` or `omp` when a rollout path, name, or ID identifies a single session. If multiple sessions match, the translator asks which one to use.

---

## Current Reference Implementation (OMP, Codex CLI + Multi-Terminal Support)

> **OMP** and **Codex CLI** executor adapters are built in. Records from **Codex Desktop App** are read-only; the adapters do not capture or dispatch to its windows.

### 1. Deep Hydrators (Read-Only)

#### OMP: `omp_hydrate.py`

When `/gemitrans` first joins an `omp` session that has been running for a long time, the script gathers the following in one pass:
* **Session Lease status**: Use `omp session lease --json` to check whether an active TUI owns the session.
* **Active JSONL branch tree**: Follow `parentId` backward to reconstruct the active chain. Exclude branches left via `/tree` or otherwise abandoned, and report them separately. Extract compaction summaries, `branch_summary`, latest `context_notes` revisions, todo state, changes to models and reasoning effort, and associated subagent records.
* **Output limits and targeted re-reading**: Keep all user requests, assistant responses, and memory content by default. Collapse only unusually long tool outputs in older turns, and provide `--turn-range START:END --full-tools` for targeted lookups.
* **Companion memory and context stores**:
  * **Magic Context** (`~/.local/share/cortexkit/magic-context/context.db` / `store.db`): `compartments`, `session_facts`, active `notes`, `memories`, `primers`, `user_memories`
  * **Claude Mem** (`~/.claude-mem/claude-mem.db`, with `http://127.0.0.1:37728` as a fallback): `session_summaries`, `observations`, `user_prompts`
  * **OMP native memory** (`~/.omp/agent/memories*.db`) and workspace rule files (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`)

#### Codex CLI: `codex_hydrate.py`

Reads Codex CLI sessions from `$CODEX_HOME` (default `~/.codex`, overridable with `--codex-home`) strictly read-only:
* **Index and rollouts**: Reads `state_5.sqlite`, `session_index.jsonl`, active and archived `rollout-*.jsonl` files, and linked subthreads—reconstructing cwd, model, approval/sandbox policy, reasoning summaries, and tool calls (supporting `--turn-range START:END --full-tools` for long tool outputs).
* **Ownership and origin**: Checks native writer locks (`thread-writer-locks`) and live CLI processes, while reporting session origin—records created in **Codex Desktop App** can be inspected read-only, never dispatched to.
* **Memory and context**: Reads native Codex memories (`memories/` and `memories_1.sqlite`), alongside workspace **Magic Context**, **Claude Mem**, and rule files.

### 2. Multi-Terminal Bridges and Saved Preferences

For both `omp` and **Codex CLI**, dispatching straight into an open terminal pane is preferred so you can watch the run live without closing and re-entering the session. Preferences and per-session bindings live in `~/.config/gemitrans/state.json` via shared `bridge_state.py`; Codex bindings are kept under a separate `codex_cli` section keyed by `CODEX_HOME`, keeping OMP state untouched.

#### OMP Bridge (`omp_bridge.py`)

`omp` holds an OS-level write lock (Session Lease) on active sessions. If the session is already open in the `omp` TUI, running `omp -p --resume` in the background will fork it, and the new messages won't appear in the UI you're looking at.

| Backend | When It Applies | Screen Reading | Safe Dispatch |
|---|---|---|---|
| **`herdr`** | Auto-probe with `HERDR_ENV=1`; use `--backend herdr` from outside Herdr | `herdr agent read` / `pane read` | `herdr agent prompt` (refuses to send to an agent in `blocked` state by default) |
| **`tern`** | Tern daemon and an active pane detected | `tern capture --surfaces` | `tern send paste` + `tern send keys Enter` (excludes the caller's own pane) |
| **`terminal-app`** | `Terminal.app` is running on macOS | Read tab `contents` with `osascript` | `pbcopy` + Cmd+V + Return; without Accessibility permission, save a handoff `.md` and pass its path in a one-line `do script` command |
| **`omp-resume`** | `omp session lease` confirms the session is **not owned** | Read the `.jsonl` file directly | Run `omp -p --resume <id>` (refuse by default if a live TUI owns the lease, to prevent unintended forks) |
| **`clipboard`** | General-purpose fallback | — | Write a handoff `.md` and copy it to the system clipboard |

#### Codex CLI Bridge (`codex_bridge.py`)

* **Live terminal panes (primary)**: Works with **Herdr**, **Tern**, and **macOS Terminal.app**. Even outside `HERDR_ENV`, pass `--backend herdr` to discover a running Herdr instance explicitly; when Herdr's Codex integration hook is absent, panes are still identified via process info and working directory (confirm the exact `--target` when multiple sessions share a directory).
  * `Terminal.app` passed offline mocked tests and AppleScript compilation checks, though live GUI delivery wasn't run end-to-end on this release; on macOS it requires Apple Events (for single-line handoff pointers) and Accessibility permissions (for direct paste).
* **Why `codex queue` is omitted**: Isolated tests on **Codex CLI 0.171.0** showed that `codex queue` depends heavily on background daemon state—under `--no-daemon` or with the TUI closed, it can exit `0` while leaving items pending and unexecuted—so the bridge excludes it to avoid mistaking enqueueing for delivery.
* **Headless resume (`codex-exec-resume`) & fallback**: Headless `codex exec resume` runs only when both native writer locks and matching CLI processes are free, refusing whenever an active writer could conflict; **`clipboard`** handoff `.md` files remain available anytime. Full runtime observations live in [session-hydration.md](skills/gemitrans/references/session-hydration.md).

---

## Installation

Requires **Python 3.9+** (standard library only) and Bash for the installer.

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

# Also install into DSH's dedicated skill directory (default: ~/.dsh/skills)
./scripts/install.sh --also-dsh

# Overwrite an existing installation
./scripts/install.sh --force
```

DSH scans `~/.agents/skills` by default, so plain `./scripts/install.sh` is enough. `--also-dsh` also installs into `$DSH_HOME/skills` (default `~/.dsh/skills`). If DSH uses a custom `DSH_AGENTS_HOME`, target the shared root with `--target "$DSH_AGENTS_HOME/skills"`. `--also-codex` installs the skill in Codex as a host; it isn't needed to drive Codex CLI.

You can also load the project directly as a plugin for debugging:

```bash
omp --plugin-dir ./GeminiTranslator
```

---

## Local Testing and Debugging

DSH integration is checked offline against a [pinned upstream revision](CONTRIBUTING.md#deepseek-harness-host-contract), without running a DSH client.

The project includes offline tests using temporary synthetic fixtures and mock CLIs; they do not read or modify real user sessions, state, or databases. Run the full checks:

```bash
python3 -m py_compile skills/gemitrans/scripts/*.py tests/*.py
bash -n scripts/install.sh
python3 -m unittest discover -s tests -v
```

Inspect the local environment and sessions manually:

```bash
# List recent omp sessions
python3 skills/gemitrans/scripts/omp_hydrate.py list --cwd "$PWD"

# Deep hydration (including Magic Context / Claude Mem)
python3 skills/gemitrans/scripts/omp_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"

# Show available terminals (either bridge can add --backend herdr from outside Herdr)
python3 skills/gemitrans/scripts/omp_bridge.py discover --cwd "$PWD" --json

# List and read-only inspect Codex CLI sessions (use --codex-home for another home)
python3 skills/gemitrans/scripts/codex_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/codex_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"

# Inspect Codex CLI targets (add --backend herdr if calling outside HERDR_ENV)
python3 skills/gemitrans/scripts/codex_bridge.py discover --cwd "$PWD" --json
```

### Sandbox and Permissions

Hydrators need read access to `~/.omp`, `~/.codex` (or `CODEX_HOME`), Magic Context, and Claude Mem. Before dispatching, check that the bridge can reach the selected terminal and write its XDG state (default `~/.config/gemitrans/`) and any handoff files (default `~/.local/state/gemitrans/handoffs/`).

**DSH Desktop App / Web UI**: Access is evaluated where the DSH host runs. `read-only` restricts writes; `workspace-write` allows the workspace, sandbox temp, and supported extra writable roots. `danger-full-access` removes DSH confinement but does not grant OS permissions. Both bridges accept `--backend herdr` from outside Herdr if the socket is reachable. Terminal.app still needs Apple Events and, for live paste, Accessibility. Request only the access the action needs, or hand off the displayed spec manually. See [DSH host permissions](skills/gemitrans/references/session-hydration.md#7-dsh-host-permissions).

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
│   ├── test_dsh_host.py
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

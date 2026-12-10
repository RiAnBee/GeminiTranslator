![Gemini translates between GPT and a frustrated programmer while DeepSeek looks on](assets/illustrations/gemini-translator-comic.png)

# GeminiTranslator (`/gemitrans`)

[中文](README.md) | English

**Put a two-way translator between you and GPT: nail down fuzzy ideas before dispatching, and turn wall-of-jargon replies back into plain language.**

Built first for **Gemini** hosts (Antigravity, Gemini CLI, and friends). Prefer **DeepSeek**? You can now run **[DSH (DeepSeek Harness)](https://github.com/deepseek-ai/deepseek-harness)** (**Desktop App / Web UI / CLI**) in the exact same translator seat—the onlooker in the cover comic has officially joined the team.

---

## Why Put a Translator in the Middle?

High-ceiling models like **GPT-6.x (e.g. GPT-6.2 Astra)** are formidable builders, yet collaborating with them directly often creates friction on both ends:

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
  * **Upstream (you → GPT)**: Reads the live session and memory first, runs a sharp `grill-me` interview to surface hidden ambiguity, and compiles a tight, verifiable engineering spec. **Shows the full spec and sends only after you explicitly confirm `发送！` (“Send!”).**
  * **Downstream (GPT → you)**: Inspects the live terminal screen, session transcript, and workspace diff, then strips out padding and jargon to report what changed, where the risks are, and what to decide next.
* **GPT focuses purely on execution**: With a crisp work order and explicit acceptance criteria, it spends its compute implementing and verifying instead of guessing what you meant.

Because the translator host is decoupled from executors, terminal bridges, and memory stores, switching between Gemini and DSH works seamlessly across `omp`, Codex CLI, and every adapter added next.

---

## What It Feels Like in Practice

1. **Catch Up Before Asking (Deep Hydration)**
   Even if you call the translator halfway through a 50-turn session, it reads the active branch history, compaction summaries, external memories (Magic Context / Claude Mem), and project rules first—never asking blind questions.
2. **Never Ask What the Repo Already Knows (Adaptive `grill-me`)**
   Facts living in the codebase or transcript are checked automatically. Small tweaks take 0–2 quick checks; larger changes walk the decision tree 1–2 high-leverage questions at a time, always with recommended defaults. Say “enough” or “go with your recommendation” anytime to wrap up immediately.
3. **Nothing Ships Until You Confirm (Spec Compile & Send Gate)**
   Turns agreed decisions into a concise engineering spec (objective, allowed/off-limits files, core invariants, required verification). You review the full spec first, and **nothing dispatches until you explicitly select or reply `发送！` (“Send!”)**—in hosts like DSH that support timed prompts, a timeout or skipped prompt never triggers a send.
4. **Four-Part Plain-Language Debrief (Output Interpreter)**
   Staring at a cryptic GPT summary? Ask the translator to check the live session and report back in four parts:
   **Plain-language bottom line → Jargon decoded → Spec compliance & shortcut audit → Next decisions**.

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

# Copy files and also install for Claude, Codex, and Gemini
./scripts/install.sh --copy --also-claude --also-codex --also-gemini

# Overwrite an existing installation
./scripts/install.sh --force
```

> **Good to know**:
> - **DSH users**: DSH already scans `~/.agents/skills` out of the box, so plain `./scripts/install.sh` works immediately; `--also-dsh` adds a higher-precedence copy/link in `$DSH_HOME/skills` (default `~/.dsh/skills`). If you customize `DSH_AGENTS_HOME`, pass `--target "$DSH_AGENTS_HOME/skills"`.
> - **Codex CLI users**: Driving Codex CLI from Gemini or DSH only needs the default install. `--also-codex` is only for installing the skill inside Codex itself.
> - **Quick plugin debug**: Run `omp --plugin-dir ./GeminiTranslator`.

### Everyday Invocation

In any Agent Skills–compatible Gemini client or **DSH (Desktop App / Web UI / CLI)**:

* **Slash command**: Start with `/gemitrans` (or `$gemitrans` where supported), followed by a session ID, prefix, name, or path plus your request or pasted GPT output. Add `codex`, `omp`, or `--executor codex|omp` when you want to pick the executor explicitly.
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

You rarely need to type `codex` or `omp`—when a path, ID, or name matches a single session, the translator resolves it automatically and only asks if both sides collide.

---

## Architecture & Support Matrix

To keep adding new hosts, executors, terminals, and memory stores without tangling them together, the workflow protocol and local helper scripts sit on four independent axes:

| Axis | Role | Built In (`v0.3.0`) | Contributions Welcome |
|---|---|---|---|
| **Frontend translator host** | Load `/gemitrans` and show interactive confirmation | **Gemini** (Antigravity / Gemini CLI), **DSH (DeepSeek Harness)** (Desktop App / Web UI / CLI) | Native triggers and confirmation UIs for more desktop apps & IDEs |
| **Executor hydrator** | Read long-session history, branches, and subagents (read-only) | **`omp` (`oh-my-pi`)** JSONL tree, **Codex CLI** index & rollouts | `OpenCode`, `Claude Code`, `Pi`, etc. |
| **Memory & context** | Pull in long-term memory and compacted history | **Magic Context**, **Claude Mem**, **OMP & Codex native memory** | Other local SQLite / MCP memory stores |
| **Terminal / UI bridge** | Locate live panes, dispatch safely, read screen, save prefs | **Herdr**, **Tern**, **macOS Terminal.app**, lock-guarded **OMP / Codex CLI headless resume**, **clipboard fallback** | `iTerm2`, `WezTerm`, `tmux`, `Zellij`, Linux terminals |

Want to add a new adapter? Follow the script interfaces under `skills/gemitrans/scripts/` and add offline fixture tests—see [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Under the Hood

> Built-in executor adapters target **OMP** and **Codex CLI**. Records from **Codex Desktop App** can be inspected read-only; the adapters never capture or control its desktop windows.

### 1. Read-Only Deep Hydrators

* **OMP (`omp_hydrate.py`)**
  * Checks live ownership via `omp session lease --json`.
  * Walks `parentId` backward to reconstruct the active JSONL branch (separating abandoned `/tree` branches), extracting `compaction` summaries, `branch_summary`, latest `context_notes`, `todo` state, model/reasoning changes, and linked subagents.
  * Preserves user prompts, assistant replies, and memories in full while collapsing oversized tool outputs from older turns with exact `--turn-range START:END --full-tools` pointers.
  * Pulls in **Magic Context** (`~/.local/share/cortexkit/magic-context/`), **Claude Mem** (`~/.claude-mem/claude-mem.db` with local port `37728` fallback), **OMP native memory** (`~/.omp/agent/memories*.db`), and workspace rules (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`).

* **Codex CLI (`codex_hydrate.py`)**
  * Reads `$CODEX_HOME` (default `~/.codex`, overridable via `--codex-home`) strictly read-only: `state_5.sqlite`, `session_index.jsonl`, active and archived `rollout-*.jsonl` files, and linked subthreads—reconstructing cwd, model, approval/sandbox policy, reasoning summaries, and tool calls (with `--turn-range START:END --full-tools`).
  * Inspects native writer locks (`thread-writer-locks`), live CLI processes, and session origin so read-only desktop logs never mix with dispatchable CLI sessions.
  * Loads Codex native memories (`memories/` and `memories_1.sqlite`), **Magic Context**, **Claude Mem**, and workspace rules.

### 2. Multi-Terminal Live Bridges

Whenever an executor terminal is already open, the bridge dispatches straight into that live pane so you can watch GPT work in place without restarting the session. Backend preferences and per-session bindings are stored in `~/.config/gemitrans/state.json` via `bridge_state.py` (Codex bindings live in a separate `codex_cli` section keyed by `CODEX_HOME`).

#### OMP Bridge (`omp_bridge.py`)

`omp` holds an OS-level write lock (Session Lease) on open sessions—running `omp -p --resume` in the background while a TUI is active forks a new session and hides the reply from the window you're watching:

| Backend | When It Applies | Screen Reading | Dispatch Method |
|---|---|---|---|
| **`herdr`** | Auto-detected inside Herdr (`HERDR_ENV=1`); pass `--backend herdr` from standalone hosts | `herdr agent read` / `pane read` | `herdr agent prompt` (skips agents waiting in `blocked` state by default) |
| **`tern`** | Active Tern daemon and pane detected | `tern capture --surfaces` | `tern send paste` + `Enter` (auto-excludes the caller's own pane) |
| **`terminal-app`** | Running `Terminal.app` on macOS | `osascript` tab `contents` | `pbcopy` + `Cmd+V` + `Return`; falls back to a handoff `.md` + one-line `do script` pointer if Accessibility is off |
| **`omp-resume`** | `omp session lease` confirms free | Read `.jsonl` directly | `omp -p --resume <id>` (refuses by default while a live TUI holds the lease) |
| **`clipboard`** | Universal fallback | — | Saves handoff `.md` and copies to the system clipboard |

#### Codex CLI Bridge (`codex_bridge.py`)

* **Live terminal panes (primary)**: Supports **Herdr**, **Tern**, and **macOS Terminal.app**. Works from outside Herdr via `--backend herdr` and identifies panes by process + working directory even without Herdr's Codex hook (confirm `--target` when multiple sessions share a folder). The `Terminal.app` route is covered by offline mocks and AppleScript compilation checks; live macOS use needs Apple Events and Accessibility permissions.
* **Why `codex queue` isn't a default backend**: Isolated checks on **Codex CLI 0.171.0** showed `codex queue` depends heavily on background daemon state—returning exit code `0` even when `--no-daemon` or a closed TUI leaves items stuck pending—so it is omitted to avoid mistaking enqueueing for delivery.
* **Headless resume & fallback**: `codex exec resume` runs only when both native writer locks and matching CLI processes are verified free; **`clipboard`** handoff `.md` files work anywhere. Full observed boundaries are documented in [session-hydration.md](skills/gemitrans/references/session-hydration.md).

---

## Testing, Permissions & Layout

### Running Tests & Manual Probes

The test suite runs completely offline using temporary fixtures and mock CLIs—never touching real sessions or databases (DSH compatibility is verified offline against a [pinned upstream commit](CONTRIBUTING.md#deepseek-harness-host-contract)):

```bash
python3 -m py_compile skills/gemitrans/scripts/*.py tests/*.py
bash -n scripts/install.sh
python3 -m unittest discover -s tests -v
```

Probe your local setup directly:

```bash
# OMP: list sessions / hydrate / discover terminals (add --backend herdr outside Herdr)
python3 skills/gemitrans/scripts/omp_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/omp_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"
python3 skills/gemitrans/scripts/omp_bridge.py discover --cwd "$PWD" --json

# Codex CLI: list sessions / hydrate / discover terminals (override with --codex-home)
python3 skills/gemitrans/scripts/codex_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/codex_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"
python3 skills/gemitrans/scripts/codex_bridge.py discover --cwd "$PWD" --json
```

### Permissions at a Glance

If your translator runs inside a sandboxed host (such as Antigravity CLI or DSH Desktop App / Web UI), three things need access:

* **Reading context**: Read access to `~/.omp`, `~/.codex` (or `CODEX_HOME`), Magic Context, and Claude Mem.
* **Bridge state & terminals**: Read/write access to `~/.config/gemitrans/` and `~/.local/state/gemitrans/handoffs/` (XDG user directories, never inside your repo), plus Herdr / Tern sockets, `omp` / `codex`, or `osascript` (macOS `Terminal.app` live paste also needs Accessibility).
* **DSH Desktop App / Web UI**: Helper scripts run on the machine hosting DSH under its configured sandbox mode; add `--backend herdr` when calling either bridge from outside Herdr. Mode-by-mode details live in [DSH host permissions](skills/gemitrans/references/session-hydration.md#7-dsh-host-permissions).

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

# GeminiTranslator (`/gemitrans`)

[简体中文](README.md) | English

**Put Gemini between you and GPT as a requirement architect and bidirectional translator.**

---

## Why This Exists: The User · Gemini · GPT Triad

High-ceiling reasoning models such as **GPT-6.x (e.g., GPT-6.2 Astra)** are extraordinarily capable, yet come with steep bidirectional communication friction:

* **High input precision bar**: Leave even small implicit constraints unstated and GPT may silently invent requirements or over-refactor unrelated code.
* **Dense output decoding cost**: Responses often skip intermediate context and pack abstract engineering jargon, making it hard to tell at a glance what actually changed, what was assumed, or what needs your sign-off.

**Gemini**, on the other hand, excels at patient context alignment, iterative questioning, and plain-language synthesis. **GeminiTranslator (`/gemitrans`)** formalizes that collaboration loop:

```text
                 [ 1. Discuss / Clarify / Confirm Dispatch ]
  ┌────────┐ ◀────────────────────────────────────────────────▶ ┌──────────┐
  │  User  │                                                    │  Gemini  │
  │ (Owner)│                                                    │(Translator)
  └────────┘                                                    └──────────┘
       ▲                                                             │ ▲
       │ [ 4. Watch the execution UI live anytime;                   │ │
       │      ask Gemini first when confused, intervene if needed ]  │ │
       │                                                             ▼ │
       │                        [ 2. Compile tight Spec (gated by user) ]
       │                        [ 3. Hydrate history & translate output ]
       ▼                                                               │
  ┌────────────────────────────────────────────────────────────────────┘
  │
  ▼
┌────────────────────────────┐
│            GPT             │
│  (High-Ceiling Executor)   │
└────────────────────────────┘
```

- **You own intent and final sign-off**: You keep decision authority over business boundaries, trade-offs, and when a Spec is ready to dispatch.
- **Gemini owns alignment, compilation, and decoding**:
  - **Upstream (`User -> GPT`)**: Hydrates existing context, runs an adaptive `grill-me` interview to resolve ambiguities, compiles a tight GPT-ready engineering Spec, and **pops up an explicit confirmation choice (`发送！`) before dispatching**.
  - **Downstream (`GPT -> User`)**: Reads live execution output, session logs, and diffs, then translates them into plain conclusions, jargon unpacked, spec-compliance risks, and concrete next choices.
- **GPT owns heavy execution**: Receives unambiguous, constrained work orders with explicit verification criteria rather than guessing your intent.

This interaction model is **agnostic to any specific terminal, IDE, or agent harness**—the protocol stays the same while thin adapters bridge each environment.

---

## Platform-Agnostic Core Workflow

1. **Deep Session & Memory Hydration**: Even when joining a long-running session mid-flight for the first time, Gemini inspects the active conversation branch, compactions, branch summaries, and attached memory/context stores before asking questions or translating.
2. **Adaptive `grill-me` Interview**: Checks the repo and session history before asking anything; scales from 0–2 quick checks on small tasks to branch-by-branch structural grilling with recommended defaults and instant escape hatches.
3. **Spec Compilation & Confirmation Gate**: Compiles a strict Spec (`Objective`, `Scope & Boundaries`, `Invariants`, `Required Verification`, `Response Contract`) and waits for explicit confirmation via an interactive option box before sending.
4. **Output Interpreter ("中译中")**: Translates GPT output into 4 crisp sections: plain conclusion, jargon unpacked, spec/risk audit, and actionable next options.

---

## Extensible Adapter Architecture

GeminiTranslator separates its **conversation & translation protocol** from **pluggable local adapters** so contributors can extend support to more tools:

| Extension Layer | Responsibility | Built-in Today (`v0.1.0`) | Open for Contributions |
|---|---|---|---|
| **Gemini Host Surface** | Trigger `/gemitrans` & confirmation picker | Skill-compatible harnesses (`SKILL.md` / slash commands: Antigravity CLI/App, Gemini CLI, T3 Code, etc.) | Dedicated IDE / desktop plugins |
| **Executor Hydration** | Read-only parsing of long session logs & trees | **`omp` (`oh-my-pi`)** JSONL tree hydrator | `Codex CLI`, `OpenCode`, `Claude Code`, `Pi`, etc. |
| **Memory & Context Stores** | Read companion long-term / compressed context | **Magic Context**, **Claude Mem**, **OMP native memories** | Other SQLite / MCP memory backends |
| **Terminal / UI Bridge** | Target discovery, live screen read, dispatch & remembered preference | **Herdr**, **Tern**, **macOS Terminal.app**, **`omp -p --resume`** (lease-checked), **Clipboard** | `iTerm2`, `WezTerm`, `tmux`, `Zellij`, Linux terminals, direct desktop RPC |

See [CONTRIBUTING.md](CONTRIBUTING.md) if you want to add a new executor, memory, or terminal adapter.

---

## Triggers

- Slash / skill command: `/gemitrans` (or `$gemitrans`) followed by a session ID, ID prefix, session file path, or prompt.
- Chinese trigger phrases: `GeminiTranslator`, `申请中译中`, `请求中译中`, `gemini 救我`, `gemini 救救我`.

---

## Current Reference Implementation (`v0.1.0`: `omp` + Multi-Terminal)

- **Deep Hydrator (`skills/gemitrans/scripts/omp_hydrate.py`)**: Read-only Python 3.9+ stdlib script that resolves `omp` sessions, checks `omp session lease --json`, walks the active `parentId` branch, reads compactions / `context_notes` / subagents, and queries Magic Context (`context.db` / `store.db`), Claude Mem (`~/.claude-mem/claude-mem.db` + `127.0.0.1:37728`), and OMP native memory DBs.
- **Terminal Bridge (`skills/gemitrans/scripts/omp_bridge.py`)**: Dynamically remembers your last-used backend and per-session targets in `~/.config/gemitrans/state.json` across **Herdr** (`HERDR_ENV=1`), **Tern** (`tern ls/capture/send`), **macOS Terminal.app** (`pgrep` + `osascript`, with safe handoff-file pointer fallback when Accessibility is disabled), lease-guarded **`omp -p --resume`**, and **Clipboard + handoff `.md`**.

---

## Installation & Testing

Requires **Python 3.9+** (standard library only; zero external dependencies).

```bash
git clone https://github.com/RiAnBee/GeminiTranslator.git
cd GeminiTranslator
./scripts/install.sh
```

Options: `--symlink` (default), `--copy`, `--target DIR` (default `~/.agents/skills`), `--also-claude`, `--also-codex`, `--also-gemini`, `--force`.

Run the offline fixture test suite:

```bash
python3 -m unittest discover -s tests -v
```

---

## License

[MIT](LICENSE)

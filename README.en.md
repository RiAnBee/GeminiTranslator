# GeminiTranslator (`/gemitrans`)

[简体中文](README.md) | English

**Put Gemini in front of `omp` (GPT-6.x / Astra) as your requirement interviewer, spec compiler, and bidirectional translator.**

GPT-6.x models (such as GPT-6.2 Astra) have a high capability ceiling, yet high communication friction: small ambiguities trigger silent over-engineering, and responses can read like dense internal abstractions. **GeminiTranslator (`/gemitrans`)** packages the community translator workflow into a portable Agent Skill:

- **Upstream (`User -> GPT`)**: Runs an adaptive `grill-me` interview (checking codebase & session facts first), compiles a tight GPT-6.x engineering spec, and **pops up an explicit confirmation choice (`发送！`) before dispatching**.
- **Downstream (`GPT -> User`)**: Reads your live `omp` session / terminal screen / git diff and translates GPT's output into plain language: what happened, jargon unpacked, spec-compliance risks, and concrete next choices.
- **Deep First-Attach Hydration**: When attaching mid-way to a long-running `omp` session, walks the `parentId` JSONL tree (active branch, compactions, branch summaries, `context_notes`, linked subagents) and queries **Magic Context**, **Claude Mem**, and **OMP native memories** read-only.
- **Multi-Terminal Dispatch with Dynamic Memory**: Supports **Herdr**, **Tern**, **macOS Terminal.app**, **`omp -p --resume`** (lease-checked to avoid accidental session forks), and **Clipboard + handoff file** fallback, remembering your last-used backend in `~/.config/gemitrans/state.json`.

---

## Triggers

In Gemini-capable harnesses (Antigravity CLI / App, Gemini CLI, T3 Code, etc.):

- Slash / skill command: `/gemitrans` (or `$gemitrans`) followed by an `omp` session ID, ID prefix, `.jsonl` path, or prompt.
- Chinese trigger phrases: `GeminiTranslator`, `申请中译中`, `请求中译中`, `gemini 救我`, `gemini 救救我`.

---

## Installation

Requires **Python 3.9+** (standard library only; zero external dependencies).

```bash
git clone https://github.com/RiAnBee/GeminiTranslator.git
cd GeminiTranslator
./scripts/install.sh
```

Options:
- `--symlink` (default) or `--copy`
- `--target DIR` (default `~/.agents/skills`)
- `--also-claude` / `--also-codex` / `--also-gemini`
- `--force`

---

## Testing

All tests run offline against synthetic fixtures without touching real user state or sessions:

```bash
python3 -m unittest discover -s tests -v
```

---

## License

[MIT](LICENSE)

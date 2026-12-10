# Adaptive `grill-me` Protocol

This protocol prevents two opposite failure modes:
- **Under-grilling**: sending a vague prompt to GPT-6.x, causing it to hallucinate requirements and over-refactor unrelated code.
- **Over-grilling**: torturing the user with 8 rounds of trivia when the task is small or already answered by the repo.

## 1. Pre-Question Homework (Mandatory)

Before asking the user ANY question:
1. Read the hydrated executor transcript and matching compaction summaries, notes, Magic Context, and Claude Mem entries.
2. Check the current workspace (`git status`, `git diff`, relevant files via search/read).
3. Eliminate every question whose answer is already determined by existing code, prior turns, or project `AGENTS.md` rules.

## 2. Complexity Triage

| Task Shape | Depth | Max Questions per Turn | Total Turns Target |
|---|---|---|---|
| **Quick lane** (single-file fix, clear repro, follow-up nudge, or user says "直接发") | Light | 0–2 | 0–1 turn |
| **Standard feature / refactor** | Medium | 1–2 | 1–3 turns |
| **Deep grill lane** (new architecture, cross-module contract, high-risk migration, vague goal) | Thorough | 1–2 | Until decision tree is resolved or user exits |

## 3. Questioning Discipline

1. **Follow the dependency tree**: Ask upstream structural decisions (e.g., data model, compatibility boundary, failure policy) before downstream details (e.g., naming, formatting).
2. **One to two sharp questions per turn**: Never dump a 10-item questionnaire wall.
3. **Provide recommended defaults**: Every question should include a crisp default recommendation so the user can answer effortlessly (`1a, 2 按默认` or `都按推荐`).
4. **Use interactive choice UI wisely**:
   - Use `ask_question`, `AskUserQuestion`, DSH's `ask_user_question`, OMP's interactive `ask` (HTML form), or OpenCode 2.x's `question` for discrete choices. Use stable labels in DSH; an unanswered, skipped, dismissed, or timed-out question is not a choice.
   - Pi has no core picker. Ask in concise numbered plain text there, in any host without a picker, or when the answer needs free-form details.
5. **Respect the escape hatch**: If the user says `够了`, `直接出`, `按默认走`, or `skip`, stop interviewing immediately, state the remaining assumptions explicitly in the Spec's `Assumptions` block, and proceed to Step 4.
6. **Separate defaults from send approval**: Present the final Spec and the exact executor, session, and target before asking for `发送！`. Never preselect approval. DSH timed questions use `timeout: -1` for this gate; OMP `ask` uses an initially empty text field and rejects `timedOut`; OpenCode `question` requires a submitted, nonempty answer. With no picker, wait for `发送！` in a new user message. Skipping the interview does not approve dispatch.

## 4. Done Criteria Before Leaving `grill-me`

You are ready to compile the Spec when these 5 items are locked down (either explicitly answered or covered by inspected facts/agreed defaults):
1. **Target behavior & non-goals** (what must change AND what must NOT change)
2. **Affected boundary / files / interfaces**
3. **Failure & edge-case behavior** (how errors/conflicts/empty states behave)
4. **Verification criterion** (exact test, build, or command GPT must pass before stopping)
5. **Constraints from project rules and the executor's memory**

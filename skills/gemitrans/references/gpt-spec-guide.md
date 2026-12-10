# GPT-6.x / Astra Spec Compilation & Output Translation Guide

GPT-6.x models (including GPT-6.2 Astra) have a high reasoning ceiling but respond poorly to conversational fluff, unstated constraints, and open-ended "improve this" phrasing. Compile every upstream prompt like a strict engineering work order.

---

## 1. Upstream Spec Template (Translator Host → Executor)

Adapt length to the task (omit unused sections for tiny fixes, keep every relevant constraint explicit):

```markdown
### Objective
<One concrete sentence stating the exact end-state and why.>

### Context Anchors (from repo / session / memory)
- Existing behavior & key files: `<path>:<symbol>`
- Prior decision / constraint carried over: <...>

### Scope & Boundaries
- **Allowed / Target files**: `<paths>`
- **Non-goals (DO NOT touch / DO NOT refactor)**: <explicitly forbid drive-by rewrites>

### Requirements & Invariants
1. <Exact behavior / contract / edge case>
2. <Compatibility / error-handling rule>
3. <Any explicit assumption agreed with the user>

### Required Verification
- Run `<exact command(s)>` after final edit and report exact observed pass/fail counts.
- Do not claim verified unless executed after the last edit.

### Response Contract (Mandatory at end of your reply)
End your response with 3 concise bullets:
1. **Changes**: files edited and what changed.
2. **Assumptions / Risks**: any assumption made or edge case left unverified.
3. **Next Decision**: whether anything requires user sign-off.
```

### Style Rules for Upstream Specs
- **Imperative and falsifiable**: Replace `"make it clean and fast"` with `"extract helper X; keep p95 < Y or zero extra queries"`.
- **Pin negative boundaries**: GPT-6.x loves unrequested abstraction or reformatting surrounding code. Explicitly state what NOT to refactor.
- **Carry context forward**: If the executor already tried Approach A and failed (observed during hydration), explicitly state `"Approach A already failed because X; do not retry A."`
- **Language**: Write the Spec in clear technical English or crisp Chinese matching the codebase/session language (English specs with exact identifiers/paths often reduce ambiguity on code-heavy GPT-6.x tasks, while preserving Chinese domain terms literally in quotes).
- **Name the execution boundary**: Record the selected executor and session, not just the translator host or model. A headless dispatch returns in the bridge rather than an open pane. No dispatch until the user approves the current Spec and exact target with `发送！`.

---

## 2. Downstream Output Translation Contract (GPT -> User)

When translating GPT's output back to the user ("中译中"), strip away defensive padding and verbose reasoning chains. Structure your translation into 4 parts:

1. **人话结论**：
   - 一句话说清：这轮成功了吗？改完能跑吗？还差什么？
2. **实际动作与黑话翻译**：
   - 把 GPT 的长篇抽象描述（如架构术语、类型推导、多轮自言自语）转成具体的**“哪个文件、改了什么逻辑、为什么这么改”**。
3. **Spec 对账与风险审计**：
   - 对照上一版 Spec 逐条核对：
     - 是否只读到了存档、旧版本或共享数据库？能否从已确认的 CLI 窗格核对当前输出？
     - 要求的验证命令到底跑了没有？（区分“真跑了全过”与“只跑了部分/仅静态检查”）
     - 有没有擅自扩大改动范围或引入未商量过的假设？
4. **下一步建议（选择题）**：
   - 给出 2–3 个清晰可执行的选择（例如：直接采纳并结束 / 让它补跑某某测试 / 我起草一条纠偏 Spec 让它回退某处过度设计）。

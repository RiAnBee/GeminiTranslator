# 跨宿主 Goal 适配参考

> 这份文档只管 Goal 怎么安全交接——不另造第二套 Goal 状态，也不拿纯文本冒充宿主已经开了原生 Goal。所有 Goal 状态都归属目标宿主自己的会话；翻译官这边记住的“自动开 Goal”只限当前翻译会话，不跨 session，也不跨动作类型。

## 1. 通用交接步骤

认出长程任务后，先单拎出来问一次开不开 Goal。动手前先查目标会话当前的 Goal 状态：

- **无 Goal**：可以按用户选择正常开启或交接。
- **`active`**：把正在跑的旧目标亮出来，让用户决定继续、换目标还是先不开，别悄悄盖掉。
- **`paused` / `budget-limited`**：说明旧 Goal 还没收尾，让用户定怎么处理，别直接新建或替换。
- **`completed` / `dropped`**：可以开新的，确认目标会话对得上就行。
- **未知**：别瞎猜，先报不清楚，不建也不换。

交给执行端的 Goal 内容保持精炼统一：

```text
Goal objective: <最终要做成什么>
Done when: <能直接验收的完成条件>
Preserve: <不能改坏的约束>
Use: <允许动用的仓库、资料和工具边界>
If blocked: <真撞红线时停下来报清报错、试过的路和最小所需决策>
```

宿主核实过原生 Goal 的，就走它的原生入口；没核实到的，把上面几行放进普通 Spec 的 `Long-running objective` 区块里，绝不凭印象瞎编 `/goal` 命令。

## 2. 各宿主原生 Goal 核实矩阵

| 宿主 | 已核实的原生能力 | 状态冲突与替换规则 | GeminiTranslator 怎么接 |
| --- | --- | --- | --- |
| **OMP 19.8.6** | 内部 `goal` tool 支持 `get/create/pause/resume/complete/drop`；外部 TUI 支持 `/goal`、`show`、`pause`、`resume`、`budget`、`set`、`drop`。 | 内部 `create` 不能在 `active`/`paused` 上硬建，`drop` 后同一轮不能立刻再 `create`；外部 `/goal set` 会替换 `active` Goal 并重置计数，但 `paused` 必须先 `resume` 或 `drop`。 | 分清内部 tool 和外部 TUI。桥接时只给已确认的 OMP 窗格交接，不把 `drop + create` 做成自动连招。 |
| **Codex CLI** | 官方文档确认线程级持久 Goal：`/goal`、`/goal pause`、`/goal resume`、`/goal clear`。 | 文档没给全跨客户端替换矩阵；Goal 绑在当前 thread 上，暂停、预算和阻塞都会改变后续推进。 | 只在确认的 Codex CLI 会话里发原生命令文本；headless 或不明客户端不冒充已开 Goal。 |
| **OpenCode 2.x** | v2.2.1 起支持会话级 `/goal <objective>`、`/goal pause`、`/goal resume`、`/goal clear`。 | Changelog 确认了 pause/resume/clear，但多客户端共用服务和数据库，单看 DB 行不能证明谁正在写；具体替换行为以目标版本为准，摸不准先查状态。 | 先确认本地 CLI/TUI 活窗格；Desktop/Web 只读记录不能发，不把共享 DB 当归属证明。 |
| **DSH** | `dsh-goal` 带 `active/paused/blocked/complete` 持久阶段；用户 `/goal` 可创建、编辑、暂停、恢复、清除；模型工具提供 `get_goal/create_goal/update_goal`。 | `/goal <objective>` 可新建或替换已完成的 Goal，`edit` 拒绝直接替换未完成的；`paused` 恢复走用户命令，模型工具要带精确 `goal_id + revision` 且受直连人工权限约束。 | DSH 当翻译宿主时只用它自己的交互面，别把 DSH 的 revision 规则套成 OMP 命令；没对应入口就退回纯文本。 |
| **Antigravity** | 官方 `/goal <objective>` 作用于当前对话，支持持续推进、完成审计和取消。 | 同一个对话同一时间只能有一个 `active` Goal，开新的会取消旧的；开 Goal 不改变工具权限和审批策略。 | 交接前先说清会顶掉旧 Goal，不把开 Goal 当成放开工具权限。 |
| **Gemini CLI** | 官方文档核实了 `/plan`、`write_todos` 和实验性 `tracker_*`（状态按 session 存在 `.gemini/tmp/tracker/<session-id>`）。 | 没核实到统一的原生 `/goal` 生命周期。 | 不发 `/goal`，用 `Long-running objective` 纯文本；用户明确要任务图时再走它自己的 tracker/plan。 |
| **Pi** | 核查过的固定版本资料里没有统一的原生 Goal 生命周期，会话 JSONL 追加也没有写锁。 | Goal 状态、暂停与替换语义未证实。 | 不瞎编 `/goal`，用纯文本目标，照旧守好 Pi 归属检查和活窗格优先。 |
| **Orca** | Orca Chat UI 会展示底层 Codex Goal，也会把 agent 自带的 `/goal` 透传给支持的 agent。 | 没核实到独立的跨 Agent Orca Goal API；Orca 终端桥不是编排写入接口。 | Orca 只管终端路由和宿主展示，底层 Goal 仍按具体 Agent 自己的规矩来，不拿 UI 显示当底层真相。 |
| **T3 Code** | 已合并的 PR #15592 给 Codex/Claude 做了原生 Goal UI 和 Codex app-server `thread/goal/*` 调用。 | 现行只读 `thread show` 拿不到通用原生会话 ID 映射，`thread send` 还可能误答挂起问题。 | T3 水合器继续只读，不拿 `thread send` 充当通用 Goal 投递，也不把 T3 的 thread/run/providerInstanceId 当原生会话 ID。 |

## 3. OMP 的两套入口别混为一谈

### 会话内部 `goal` tool
`create` 只能在当前没 Goal 时调用；`get` 看状态；`pause` / `resume` 管暂停恢复；`complete` 只有交付物真验完了才能调；`drop` 弃掉当前 Goal 后，同一轮里不能紧接着再 `create`。所以碰上 `active` 或 `paused`，翻译官别自作主张先 `drop` 再 `create`，先让用户拿主意，需要换就分两步走。

### 外部 TUI `/goal`
OMP v19.8.6 的 `/goal set <objective>` 走的是 `replaceGoal`：`active` 时可以直接换新目标并重置计数和预算；`paused` 时会拦下来提示先 `resume` 或 `drop`。

在目标会话里可以直接用内部 `goal` 的 `get` 或敲 `/goal show`。翻译官在外部需要只读摸底时，直接跑：

```bash
python3 "$SKILL_DIR/scripts/omp_hydrate.py" goal-status "<SESSION_UUID_OR_JSONL_PATH>" --json
```

这条命令只读你指定的那一份 JSONL，按 [OMP v19.8.6 的持久化格式](https://github.com/can1357/oh-my-pi/blob/v19.8.6/packages/coding-agent/src/session/agent-session.ts#L3628-L3645) 沿活跃分支找到最后一条 `mode_change`。原生状态可能是 `active`、`paused`、`budget-limited`、`complete`，drop 后会落成 `mode: none`。要注意：`none` 只说明落盘分支里没看到 Goal，`unknown` 说明判不出来；读磁盘终究替代不了活 TUI 的实时状态，目标还开着且要改 Goal 时，以窗格里的实时状态为准。

## 4. 桥接守则

1. **先查状态再动手**：Goal 状态和 session 归属分开核实，缺一不可。
2. **原生归原生，文本归文本**：开了原生 Goal 才算开，普通 Prompt 里的 `Long-running objective` 绝不冒充已进 Goal 模式。
3. **发送授权管发送，不管 Goal**：用户说“直接发过去”不能绕过 Goal 询问、旧 Goal 冲突、目标歧义、审批弹窗或不确定回执。
4. **不确定回执绝不自动重试或换后端**：`input_accepted` 不等于已经开跑，先看屏再说。
5. **只读探状态，不包写操作**：`omp_hydrate.py goal-status` 只负责把持久化状态读清楚，新建、替换、暂停、恢复一律走宿主自己的原生入口。

## 5. Sources

- OMP v19.8.6 Goal tool：<https://raw.githubusercontent.com/can1357/oh-my-pi/v19.8.6/packages/coding-agent/src/prompts/tools/goal.md>；runtime：<https://raw.githubusercontent.com/can1357/oh-my-pi/v19.8.6/packages/coding-agent/src/goals/runtime.ts>；检索日 2026-12-20。
- Codex Goals：<https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex>；检索日 2026-12-20。
- OpenCode v2.2.1 Goal changelog：<https://opencode.ai/changelog/v2.2.1>；2026-10-29。
- OpenCode command surface：<https://opencode.ai/docs/commands/>；检索日 2026-12-20。
- DSH same-session goals：<https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/goal.md>；检索日 2026-12-20。
- DSH human `/goal` command：<https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/goal/command-goal/README.md>；检索日 2026-12-20。
- DSH model-facing tools：<https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/goal/tool-goal/README.md>；检索日 2026-12-20。
- Antigravity Goal：<https://antigravity.google/docs/commands/goal/>；检索日 2026-12-20。
- Gemini CLI tracker：<https://geminicli.com/docs/tools/tracker/>；检索日 2026-12-20。
- Gemini CLI commands：<https://geminicli.com/docs/reference/commands/>；检索日 2026-12-20。
- T3 Code PR #15592：<https://github.com/pingdotgg/t3code/pull/15592>；2026-10-04。
- Orca Native Chat：<https://raw.githubusercontent.com/stablyai/orca/main/docs/site/content/docs/agents/native-chat.mdx>；检索日 2026-12-20。
- Pi pinned source：<https://github.com/earendil-works/pi/commit/57f0438162a9f7a1de1e0f0e2f877c06bfa613df>；检索日 2026-12-20。

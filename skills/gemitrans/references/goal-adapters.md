# GeminiTranslator Goal adapters

> 这份 reference 只描述 Goal 的交接边界。它不替宿主实现第二套 Goal 状态，也不把普通文本伪装成原生 Goal。所有状态都属于当前宿主会话；GeminiTranslator 的“自动”授权只属于当前翻译会话，不能跨 session 或跨动作类型。

## 1. 统一交接协议

识别长程任务后，先独立询问是否启用 Goal。发送前先读取目标宿主的 Goal 状态：

- **无 Goal**：可以创建或交接。
- **active**：展示当前目标，先让用户选择继续、换目标或暂不启用；不能静默覆盖。
- **paused**：先让用户选择恢复、放弃后换目标或暂不启用；不能直接创建。
- **completed / dropped**：可以创建新 Goal，但仍要确认属于当前会话。
- **未知**：不猜状态，不创建，不替换。

统一的目标内容：

```text
Goal objective: <最终结果>
Done when: <可检查的完成条件>
Preserve: <不能回归的约束>
Use: <允许使用的仓库、资料和工具边界>
If blocked: <停止并报告已尝试路径、证据和最小所需输入>
```

宿主有原生 Goal 时，使用它的命令或 tool；没有核实到原生 Goal 时，把上述内容作为普通 Spec 的 `Long-running objective` 区块。不要猜命令名。

## 2. 宿主矩阵

| 宿主 | 已核实的原生能力 | 状态冲突和替换 | GeminiTranslator 交接 |
| --- | --- | --- | --- |
| **OMP 19.8.6** | 内部 `goal` tool 支持 `get/create/pause/resume/complete/drop`。外部 TUI 支持 `/goal`、`show`、`pause`、`resume`、`budget`、`set`、`drop`。 | 内部 `create` 不能在 active/paused Goal 上创建；`drop` 后同一轮不能再 `create`。外部 `/goal set` 会替换 active Goal 并重置计数；paused Goal 必须先 resume 或 drop。 | 先区分内部 tool 和外部 TUI。桥接时只向已确认的 OMP 目标交接；不能把 `drop + create` 做成自动快捷路径。 |
| **Codex CLI** | 官方文档确认线程级持久 Goal：`/goal`、`/goal pause`、`/goal resume`、`/goal clear`。 | 文档没有给出完整的跨客户端替换矩阵。Goal 属于当前 thread；停止、预算和阻塞会改变继续条件。 | 只在确认的 Codex CLI 会话中交接原生命令文本。headless 或不明客户端不能声称已进入 Goal。 |
| **OpenCode 2.x** | v2.2.1 起有会话级 `/goal <objective>`、`/goal pause`、`/goal resume`、`/goal clear`。 | 公开 changelog 证明有 pause/resume/clear，但不同客户端共享服务和数据库；数据库记录不能证明当前写入者。替换语义以目标版本实际命令为准，未知时先查状态。 | CLI/TUI 目标必须先确认。Desktop/Web 只读记录不能作为发送目标；不把共享 DB 当 ownership 证据。 |
| **DSH** | `dsh-goal` 有 `active/paused/blocked/complete` durable phase；用户 `/goal` 支持创建、编辑、暂停、恢复、清除；模型工具支持 `get_goal/create_goal/update_goal`。 | `/goal <objective>` 可创建，或替换已完成 Goal；`edit` 拒绝直接替换未完成 Goal。用户命令负责 durable paused 的恢复；模型工具要求精确 `goal_id + revision`，并受 direct-human authority 限制。 | DSH 是翻译宿主时只使用当前 DSH 的交互面。不要把 DSH tool 的 revision 规则简化成 OMP 命令；无对应 UI/tool 时使用纯文本回退。 |
| **Antigravity** | 官方 `/goal <objective>` 作用于当前 conversation；支持持续执行、审计完成和取消。 | 一个 conversation 只有一个 active Goal；新 `/goal` 会取消旧 Goal。Goal 不改变 tool permission 或审批策略。 | 交接前说明会替换旧 Goal；不把“Goal”当作权限授权。 |
| **Gemini CLI** | 官方文档核实了 `/plan`、`write_todos` 和实验性 `tracker_*`。Tracker 状态保存在 `.gemini/tmp/tracker/<session-id>`，按 session 隔离。 | 本次没有核实统一原生 `/goal` 生命周期。 | 不发送 `/goal`。使用 `Long-running objective` 文本；如果用户要求任务图，再按 Gemini CLI 自己的 tracker/plan 能力处理。 |
| **Pi** | 已核实的 pinned session、配置和 skill 资料没有给出统一原生 Goal 生命周期；Pi 的 session JSONL 追加也没有 writer lease。 | Goal 状态、替换和暂停语义未证实。 | 不编造 `/goal`。使用纯文本目标；保持现有 Pi ownership guard 和 live pane 优先。 |
| **Orca** | Orca Chat UI 能展示底层 Codex Goal，也会把 agent-owned `/goal` 传给支持的 agent。 | 没有核实独立、跨 Agent 的 Orca Goal 状态或替换 API。Orca 的终端 bridge 不是 orchestration 写入接口。 | Orca 只提供路由和宿主 UI。对底层 Agent 的 Goal 仍按该 Agent 的契约；不能用 Orca 的显示状态替代 provider-native 状态。 |
| **T3 Code** | 已合并的 PR #15592 为 Codex/Claude 提供 provider-native Goal UI 和 Codex app-server `thread/goal/*` 调用。 | 当前只读 `thread show` 合约不提供通用 native provider session 映射；`thread send` 可能回答 pending question。 | T3 hydrator 只读；不使用 `thread send` 做通用 Goal 投递，也不把 T3 thread/run/providerInstanceId 当成 native session ID。 |

## 3. OMP 的两个契约必须分开

### 内部 `goal` tool

`create` 只能在没有 current Goal 时调用；`get` 返回 active/paused 状态；`pause` 停止 continuation；`resume` 重新激活；`complete` 只在交付物已经按证据完成时调用；`drop` 放弃 Goal，并且 tool 离开后不能在同一轮创建新的 Goal。

如果发现 active 或 paused Goal，Translator 不能自动 `drop` 再 `create`。让用户先决定；需要换目标时分两步完成。

### 外部 TUI `/goal`

OMP v19.8.6 的 TUI `/goal set <objective>` 走 `replaceGoal`：active Goal 可以被新目标替换，并重置计数和预算；paused Goal 先提示 resume，不允许直接 set。外部 `/goal`、`pause`、`resume`、`drop` 还受 TUI 自身运行状态和用户确认影响。

因此，不能只看到“存在 `/goal set`”就把它当成内部 tool 的 `create`，也不能把内部 tool 的禁止替换规则写成所有 OMP 入口的行为。

## 4. Bridge 策略

1. **先读状态，再写命令**。Goal 状态和 session ownership 都要独立核实。
2. **原生 Goal 只交给原生入口**。不要用普通 Prompt 宣称已开启 Goal。
3. **纯文本回退要说清楚**。文本只能表达目标，不能伪造宿主的 active 状态、自动续轮或完成回执。
4. **发送授权不等于 Goal 授权**。用户说“以后直接发”不能自动覆盖旧 Goal 冲突、目标歧义、权限弹窗或不确定回执。
5. **不自动换后端**。原生命令发送后只报告真实 receipt；`input_accepted` 不等于 turn started。
6. **不新增 Goal wrapper**。只有宿主有已核实的原生状态接口，且外层适配能减少误判时，才考虑独立脚本；当前文档和现有 bridge 足够，保持零依赖。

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

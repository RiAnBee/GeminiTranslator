![Gemini 给 GPT 和困惑的程序员做双向翻译，DeepSeek 在一旁围观](assets/illustrations/gemini-translator-comic.png)

# GeminiTranslator (`/gemitrans`)

中文 | [English](README.en.md)

**在你和 GPT 之间放一位双向翻译官：先把模糊想法聊透再派活，再把满屏黑话翻成人话带回来。**

最初为 **Gemini**（Antigravity / Gemini CLI 等）打造；如果你平时更顺手 **DeepSeek**，现在也可以直接请 **[DSH（DeepSeek Harness）](https://github.com/deepseek-ai/deepseek-harness)**（Desktop App / Web UI / CLI）上场当翻译官——封面里在一旁围观的那位，正式入伙了。而像 **OMP**、**Pi**、**OpenCode 2.x** 这类多模型编程代理更灵活：既能挂上 Gemini / DeepSeek 坐在翻译官这一侧，也能挂上 GPT 当后端执行引擎。在多智能体编排环境里，现在还支持把 **[Orca](https://github.com/stablyai/orca)** 作为活终端投递桥，并只读查阅 **[T3 Code](https://github.com/pingdotgg/t3code)** 的线程上下文。

---

## 为什么需要一位翻译官？

以 **GPT-6.x（如 GPT-6.3 Astra / GPT-6.2 Sol）** 为代表的高上限模型干重活很猛，但日常合作往往两边都累：

* **需求少写半句，它就开始自己加戏**：只要有一条隐含前提没钉死，GPT 很容易顺手扩写范围、顺便重构周边代码，甚至改到你根本不想动的边界。
* **干完活吐出一篇论文，你只想知道改了啥**：它的回复常跳过关键推理，堆满抽象术语和工程黑话，扫完三屏还是拿不准它到底改对没有、有没有偷懒跳测试。

另一边，**Gemini**（以及跑在 **DSH** 里的 **DeepSeek**）恰恰擅长耐心对齐语境、顺着追问盲点，把一团复杂的变更揉碎讲成人话。**GeminiTranslator (`/gemitrans`)** 做的事很纯粹——把三方的分工定死：

```mermaid
flowchart LR
    U["用户 (拿主意)"] <-->|"1. 聊清需求并拍板"| G["翻译官 (Gemini / DSH)"]
    G -->|"2. 确认后投递 Spec"| P["GPT (重型执行)"]
    P -->|"3. 读取现场并翻译"| G
    U <-->|"4. 实时旁观 / 随时插手"| P
```

* **你负责定意图、拍最终板**：业务取舍、红线边界，以及这份工单到底发不发，决定权始终留在你手里。
* **翻译官负责对需求、写工单、讲人话**：
  * **上行（人 → GPT）**：先读现场和记忆，只追问会影响结果的歧义，再整理成可验收的 Spec。默认展示完整 Spec 和目标，等你确认「发送！」后投递。
  * **下行（GPT → 人）**：读取执行侧的实时画面、会话历史与代码变更，剥掉套话和黑话，直接讲清「到底做了什么、有没有埋坑或越界、下一步选什么」。
* **GPT 负责闷头干重活**：拿到的是没有废话、验收标准明确的工单，把算力全花在实现与验证上，不用再猜你的心思。

翻译宿主与底层执行端、终端桥、记忆库彼此独立——换一位翻译官，或者把执行端在 `omp`、Codex CLI、Pi、OpenCode 2.x 之间切换，工作流都照样无缝衔接。

---

## 用起来是什么体验？

1. **先摸清现场，缺什么老实说（深度水合 + 秒级定位）**
   哪怕会话已经跑了几十轮、JSONL 滚到五六十 MB，第一次介入也会优先按 UUID 秒级定位并通读活跃分支历史、压缩摘要、外部记忆（Magic Context / Claude Mem）和项目规则；万一哪一层没读到或跳过，会在 `Context Sync` 里明说，绝不装作全读完了瞎问。
2. **能自己查到的事，绝不烦你（自适应 `grill-me`）**
   代码库和会话记录里找得到的事实，翻译官自己翻。小改动 0–2 句快进；大改动顺着依赖每轮只丢 1–2 个真会影响结果的问题，并附推荐默认。聊够了一句「够了 / 按推荐走」立刻收口——但喊停追问不会顺手跳过 Goal 检查或发送确认。
3. **保住你的原话，不替工程师瞎拍板（`Input Ledger` + 线索隔离）**
   你的大段口述或语音输入会原封不动留在 `Source Layer`，生效要求单列在 `Requirement Layer`，随口举的例子和吐槽不会被当成新指令；翻译官自己查出来的代码线索和建议单独放进 `Evidence / Observed Clues`，技术栈、架构和实现路径默认留给执行端拍板。
4. **遇到小问题自己推，真撞红线才停下（`Autonomy boundary`）**
   每份发出去的 Spec 都自带清晰的自主边界：范围内的报错、改出来的测试失败和小取舍，执行端自己解决往前推；无关的历史告警记一句就好，别借“安全审计”或“代码整洁”的名义跑偏加戏；只有撞上未授权的不可逆操作、需求真打架、缺权限、必须改公开接口或合理路子全走不通时，才暂停受阻那一块来问你。
5. **长程 Goal 和发送分两道门，信得过了也能放权**
   长程任务会单独问一句开不开 Goal，按[各宿主 Goal 适配规则](skills/gemitrans/references/goal-adapters.md)查清旧 Goal 冲突再动手（OMP 支持 `goal-status` 秒级只读探查）。发送默认等你亲手回「发送！」；磨合顺了也可以在本会话里分别放权“写好直接发”或“长程直接开 Goal”——只在当前会话生效、随时能撤、不落盘，也照样留底完整 Spec，绝不越过目标核对、旧 Goal 冲突、审批弹窗或不确定回执。
6. **像个靠谱队友一样讲人话（下行“中译中”）**
   翻译官直接读现场和 diff，把 GPT 满屏的黑话、诡异口语 story 和套话免责全剥掉，也不端着冷冰冰的机器战报腔——一开口先说成了没、动了啥、验没验过、有没有埋坑，真有事要你拍板才给选项。

---

## 30 秒上手：安装与触发

### 安装

只需 **Python 3.9+**（纯标准库，不用 `pip install`，也不用装 Node）和 Bash：

```bash
git clone https://github.com/RiAnBee/GeminiTranslator.git
cd GeminiTranslator
./scripts/install.sh
```

常用参数：

```bash
# 默认软链到 ~/.agents/skills/gemitrans（以后 git pull 自动更新）
./scripts/install.sh

# 用 DSH（DeepSeek Harness）当翻译官？额外装一份到 ~/.dsh/skills
./scripts/install.sh --also-dsh

# 用 Pi 或 OpenCode 2.x？按需额外装进各自的专用技能目录
./scripts/install.sh --also-pi --also-opencode

# 复制安装，并同步装到 Claude / Codex / Gemini 配置目录
./scripts/install.sh --copy --also-claude --also-codex --also-gemini

# 覆盖已有旧安装
./scripts/install.sh --force
```

> **几个小提示**：
> - **默认目录就能通吃多数客户端**：DSH、OMP、Pi、OpenCode 2.x 以及 **Orca** 默认都会扫描 `~/.agents/skills`，**T3 Code** 则直接复用底层 provider 的技能目录，通常直接跑 `./scripts/install.sh` 即可，均无需额外安装参数；`--also-dsh`（`$DSH_HOME/skills`）、`--also-pi`（`~/.pi/agent/skills`，自动避开 OMP 目录防串线）、`--also-opencode`（`$OPENCODE_CONFIG_DIR/skills` 或 `~/.config/opencode/skills`）只在你想放进对应客户端专用目录时才需要。如果 DSH 自定义了 `DSH_AGENTS_HOME`，用 `--target "$DSH_AGENTS_HOME/skills"` 即可。
> - **Codex CLI 用户**：用其他宿主驱动 Codex CLI 时，直接跑默认安装就行；`--also-codex` 只是把技能装到 Codex 自身里。
> - **OMP 插件调试**：也可以直接 `omp --plugin-dir ./GeminiTranslator`（会同时注册 `/gemitrans:gemitrans`）。

### 日常触发方式

在支持 Agent Skills 的翻译宿主中，两种方式都行：

* **斜杠命令 / 技能调用**：输入 `/gemitrans`（支持 `$gemitrans` 的客户端也可用；**OMP** 与 **Pi** 走 `/skill:gemitrans`；**OpenCode 2.x** 通过 `skill` 工具按 `id: gemitrans` 加载），后面跟会话 ID / 前缀 / 名称 / 路径，再加上你的需求或想翻译的输出；需要显式指定执行端时加上 `omp`、`codex`、`pi`、`opencode` 或 `--executor <name>`。
* **自然语言**：直接喊 `GeminiTranslator`、`申请中译中`、`请求中译中`、`中译中`、`gemini 救我`、`gemini 救救我`，或者在 DSH 里喊 `deepseek 救我`、`dsh 救我`、`DSH`（带上具体问题）。
* **DSH 里的加载机制**：消息首行写 `/gemitrans` 会直接加载技能；自然语言命中时，模型会自动调用 `skill({ name: "gemitrans" })`。

```text
# 场景 1：带着跑了一半的会话 ID，先读透现场再聊新需求
/gemitrans 019a8c3d
我想给支付回调加个幂等校验，但千万别动现有的账务表结构。

# 场景 2：看不懂执行侧刚吐出来的一堆黑话，请求中译中
申请中译中 019a8c3d
它刚才改完写了一大堆状态机迁移说明，我没看懂到底改了啥、安不安全。

# 场景 3：在 DSH 里用 DeepSeek 帮我盯着一个 Codex CLI 会话
/gemitrans codex 019a8c3d
先帮我看看它现在的实现，再对齐接下来要改的范围。
```

平时不用特意注明执行端——只要路径、ID 或名称能唯一对上，翻译官会自动认出来；只有多个执行端刚好撞名或撞前缀时，才会请你挑一下。

---

## 开放架构与支持矩阵

为了方便继续接更多客户端、执行引擎和记忆库，项目把**工作流协议**与**本地脚本**拆成了四个正交扩展面：

| 扩展面 | 负责什么 | 当前已内置（`v0.7.0`） | 欢迎共建的方向 |
|---|---|---|---|
| **前端翻译宿主** | 加载 `/gemitrans`、展示交互式确认 | **Gemini**（Antigravity / Gemini CLI）、**DSH**（Desktop App / Web UI / CLI）、**OMP**、**Pi**、**OpenCode 2.x**（亦可在 **Orca / T3 Code** 内通过受支持宿主使用） | 更多桌面端 / IDE 原生入口与确认 UI |
| **执行端水合器** | 只读解析长会话历史、分支与子代理 | **`omp` (`oh-my-pi`)**、**Codex CLI**、**Pi**、**OpenCode 2.x**（SQLite）、**T3 Code**（通过运行中 server 只读） | `Claude Code` 等更多执行引擎 |
| **记忆与上下文** | 补读长期记忆与历史压缩片段 | **Magic Context**、**Claude Mem**、**OMP / Codex 原生记忆**、Pi `SYSTEM.md` | 其他本地 SQLite / MCP 记忆库 |
| **终端 / UI 投递桥** | 识别活窗口、安全投递、抓屏与记住偏好 | **Herdr**（完全可选）、**Tern**、**Orca**（可选，外部 CLI 窗格）、**macOS Terminal.app**、加锁/进程保护的无头恢复、**剪贴板兜底** | `iTerm2`、`WezTerm`、`tmux`、`Zellij`、Linux 终端等 |

### 平台角色速览：谁能站哪边？

很多现代 Coding Agent 都能自由登录并切换不同模型，因此既可以当翻译官，也可以当执行端：

| 平台 | 担任翻译官（前端宿主） | 担任执行端（后端被驱动） | 备注 |
|---|---|---|---|
| **Antigravity / Gemini CLI** | 支持（`/gemitrans`、`ask_question`） | — | Gemini 主力宿主 |
| **DSH（DeepSeek Harness）** | 支持（Desktop App / Web UI / CLI、`ask_user_question`） | — | 适合偏好 DeepSeek 的用户 |
| **OMP (`oh-my-pi`)** | 支持（`/skill:gemitrans`、内置 `ask` 表单） | 支持（`omp_hydrate.py` / `omp_bridge.py`） | 同框架自译自执时自动排除自身窗格 |
| **Pi (`pi-coding-agent`)** | 支持（`/skill:gemitrans`、纯文本 `发送！` 确认） | 支持（`pi_hydrate.py` / `pi_bridge.py`） | 自动隔离 `PI_CODING_AGENT_DIR`，不与 OMP 串线 |
| **OpenCode 2.x** | 支持（`skill` 工具 + `question` 单选确认） | 支持（`opencode_hydrate.py` / `opencode_bridge.py`） | 面向本地 CLI/TUI；不操作 Desktop / Web 窗口 |
| **Codex CLI** | —（可选 `--also-codex` 自装） | 支持（`codex_hydrate.py` / `codex_bridge.py`） | 仅针对 Codex CLI；桌面 App 记录只读 |
| **Orca** | 支持（扫描 `~/.agents/skills` / OMP 目录，自动排除自身终端） | 通过 `--backend orca` 桥接其内的外部 CLI 执行端 | 仅针对非 Orca 托管外部 CLI 窗格；不碰 GUI 或编排写入 |
| **T3 Code** | 支持（复用底层 Claude / Codex / Antigravity / ACP 宿主） | 只读水合（`t3code_hydrate.py`）+ 剪贴板交接 | 仅通过运行中 server 调 `t3 thread show`；不调用 `thread send` 或直读 SQLite |

想新增适配器，照着 `skills/gemitrans/scripts/` 的接口补上模块和离线测试就行，详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

---

## 幕后是怎么实现的？

> 当前内置 **OMP**、**Codex CLI**、**Pi** 与 **OpenCode 2.x** 四套执行端适配器。所有桌面端 / Web 窗口均不抓屏、不注入；可读的桌面端历史仅作只读检查。

### 1. 只读深度水合器

* **OMP（`omp_hydrate.py`）**
  * 完整 UUID 优先直定位单文件，读头限定 82 行 / 128 KiB 并兼容 OMP v3 标题槽，数十 MB 的长会话也能秒级定位；另提供 `--resolve-only` 轻量元数据模式和 `goal-status` 活跃分支只读 Goal 探查。
  * 通过 `omp session lease --json` 识别会话是否正被活 TUI 占用。
  * 沿 `activeLeafId` / `parentId` 反向还原 JSONL 活跃主链（自动剥离 `/tree` 切走的废弃分支并另行提示），提取 `compaction` 摘要、`branch_summary`、持久化 Goal、最新 `context_notes`、`todo`、模型/思考档位变化及关联子代理。
  * 完整保留用户提问、助手回复和记忆，只折叠较早轮次里的超长工具输出，并给出 `--turn-range START:END --full-tools` 精确回溯参数。
  * 一并读取 **Magic Context**（`~/.local/share/cortexkit/magic-context/`）、**Claude Mem**（`~/.claude-mem/claude-mem.db` 及本地 `37728` 端口回退）、**OMP 原生记忆**（`~/.omp/agent/memories*.db`）和工作区规则文件（`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`）。

* **Codex CLI（`codex_hydrate.py`）**
  * 只读解析 `$CODEX_HOME`（默认 `~/.codex`，可用 `--codex-home` 覆盖）下的 `state_5.sqlite`、`session_index.jsonl`、活跃与归档 `rollout-*.jsonl` 及子线程，还原工作目录、模型、审批/沙箱策略、推理摘要与工具调用（同样支持 `--turn-range START:END --full-tools`）。
  * 检查原生写锁（`thread-writer-locks`）、活跃 CLI 进程与会话来源，把只读桌面记录和可投递 CLI 会话清清楚楚分开。
  * 同步读取 Codex 原生记忆（`memories/` 与 `memories_1.sqlite`）、**Magic Context**、**Claude Mem** 及项目规则。

* **Pi（`pi_hydrate.py`）**
  * 默认只读扫描 `~/.pi/agent/sessions/`（可用 `--pi-agent-dir` / `--session-dir` 覆盖），刻意忽略环境里可能由 OMP 带入的 `PI_CODING_AGENT_DIR`，防止串读 OMP 会话库。
  * 沿 `parentId` 还原 JSONL 活跃分支，提取 `compaction`、`branch_summary`、`session_info` 显示名、模型/思考档位变化与工具调用，并汇入 **Magic Context**、**Claude Mem**、项目规则及 Pi 的 `SYSTEM.md`。

* **OpenCode 2.x（`opencode_hydrate.py`）**
  * 以私有快照 + SQLite `mode=ro` 只读解析 `$XDG_DATA_HOME/opencode/opencode.db`（默认 `~/.local/share/opencode/opencode.db`，支持 `--db` / `--data-dir` 覆盖），不触碰原库 `-wal` / `-shm` 文件；读取 `session_v2`、`session_message`、`session_part`、工作树与子会话，同时兼容对 v1 旧库及 JSON 导出的只读查阅。

* **T3 Code（`t3code_hydrate.py`）**
  * 显式传入线程 ID，仅通过已运行中的本地 server 调用官方 `t3 thread show --json` 读取线程元数据、worktree/分支、受限条数的消息及待处理请求计数；不启动 server、不调用 `t3 thread send`、也不直读 SQLite。由于固定版本输出不包含底层原生 provider 会话 ID，默认保持只读并推荐走剪贴板交接（详见 [orca-t3code.md](skills/gemitrans/references/orca-t3code.md)）。

### 2. 多终端实时投递桥

只要执行端的终端还开着，桥接器优先直接往活窗格里投递——发完不用退出重进，就在原界面实时围观 GPT 干活。**Herdr 始终是可选的**：无论翻译官和执行端是否在 Herdr 里（或者机器压根没装 Herdr），桥接器都会按实际匹配到的活窗格来路由——就算宿主跑在 Herdr 里，空的 Herdr 探针也不会盖过 Tern 或 Terminal.app 里的真活窗格。

最近用过的终端后端和会话绑定保存在 `~/.config/gemitrans/state.json`（由 `bridge_state.py` 统一管理；`omp`、`codex_cli`、`pi`、`opencode` 各自独立分区，互不覆盖）。

#### OMP 桥接（`omp_bridge.py`）

`omp` 会给活跃会话加 OS 级写锁（Session Lease），后台强跑 `omp -p --resume` 会分叉出新会话，眼前窗口也看不到回复，因此默认优先走活终端：

| 后端 | 适用场景 | 抓屏读取 | 投递方式 |
|---|---|---|---|
| **`herdr`** | Herdr 窗格内自动探测（`HERDR_ENV=1`）；独立 App 等外部宿主加 `--backend herdr` | `herdr agent read` / `pane read` | `herdr agent prompt`（目标处于 `blocked` 审批态时默认避让） |
| **`tern`** | 检测到 Tern 守护进程与活跃窗格 | `tern capture --surfaces` | `tern send paste` + `Enter`（自动排除调用方自身窗格） |
| **`orca`** | Orca 终端内自动探测（`ORCA_TERMINAL_HANDLE`），外部宿主加 `--backend orca` | `orca terminal read --screen` | `orca terminal send --enter`（自动排除自身与 Orca 托管窗格，发前检查权限/信任弹窗，不确定回执绝不重试） |
| **`terminal-app`** | macOS 上运行中的 `Terminal.app` | `osascript` 读取标签页内容 | `pbcopy` + `Cmd+V` + `Return`；未开辅助功能时改写交接 `.md` 并送单行 `do script` 指针 |
| **`omp-resume`** | `omp session lease` 确认空闲 | 直接读 `.jsonl` | `omp -p --resume <id>`（会话被占用时默认拒绝，防误分叉） |
| **`clipboard`** | 跨环境通用兜底 | — | 写出交接 `.md` 并复制到系统剪贴板 |

#### Codex CLI / Pi / OpenCode 2.x 桥接

* **活终端直投（首选）**：`codex_bridge.py`、`pi_bridge.py` 与 `opencode_bridge.py` 全部支持 **Herdr**（含外部 `--backend herdr` 与无 hook 窗格进程探测）、**Tern**、**Orca**（通过共享 `orca_backend.py`，仅针对非 Orca 托管的外部 CLI 窗格）和 **macOS Terminal.app**，并自动排除调用方自身窗格（同框架自译自执也不会误投给自己）。其中 `Terminal.app` 路径已通过离线模拟与 AppleScript 编译检查，真机使用需开启 Apple Events 与辅助功能权限。
* **为什么不用 `codex queue`**：在 **Codex CLI 0.171.0** 的隔离实测里，`codex queue` 强依赖后台 `daemon`——在 `--no-daemon` 或界面已关时命令依然返回 `0`，消息却悬在队列里不动，很容易把「排进队」误判成「已送达」，因此不作为默认后端。
* **无头恢复与兜底**：`codex-exec-resume`、`pi-print`（`pi -p --session`）和 `opencode-run`（`opencode run --standalone --session`）均需显式指定且确认本地无活跃写入进程/锁冲突后才放行；其余情况随时可以走 **`clipboard`** 写出 `.md` 交接文件并复制。各执行端的详细边界记录见 [session-hydration.md](skills/gemitrans/references/session-hydration.md) 与 [orca-t3code.md](skills/gemitrans/references/orca-t3code.md)。

---

## 本地测试、权限与目录结构

### 运行测试与手动探测

全套测试基于临时目录与 mock CLI，纯离线运行，绝不碰你的真实会话和数据库（其中 DSH、Pi、OpenCode 2.x、Orca 与 T3 Code 均按[官方源码固定版本](CONTRIBUTING.md#pinned-dual-role-contracts)做离线契约校验）：

```bash
python3 -m py_compile skills/gemitrans/scripts/*.py tests/*.py
bash -n scripts/install.sh
python3 -m unittest discover -s tests -v
```

想手动探一下本机环境和会话，直接跑对应脚本即可：

```bash
# OMP：列出会话 / 深度水合 / 仅查持久化 Goal / 探测终端（Herdr 外调用可加 --backend herdr）
python3 skills/gemitrans/scripts/omp_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/omp_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"
python3 skills/gemitrans/scripts/omp_hydrate.py goal-status "<SESSION_ID>" --json
python3 skills/gemitrans/scripts/omp_bridge.py discover --cwd "$PWD" --json

# Codex CLI：列出会话 / 深度水合 / 探测终端（可用 --codex-home 指定目录）
python3 skills/gemitrans/scripts/codex_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/codex_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"
python3 skills/gemitrans/scripts/codex_bridge.py discover --cwd "$PWD" --json

# Pi / OpenCode 2.x：同样支持 list / inspect / discover
python3 skills/gemitrans/scripts/pi_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/pi_bridge.py discover --cwd "$PWD" --json
python3 skills/gemitrans/scripts/opencode_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/opencode_bridge.py discover --cwd "$PWD" --json

# Orca / T3 Code：显式探测 Orca 外部 CLI 窗格，或只读查阅 T3 线程
python3 skills/gemitrans/scripts/omp_bridge.py discover --cwd "$PWD" --backend orca --json
python3 skills/gemitrans/scripts/t3code_hydrate.py inspect "<THREAD_ID>" --json
```

### 权限速查

如果翻译官跑在带沙箱的客户端里（比如 Antigravity CLI 或 DSH Desktop App / Web UI），通常涉及三处放行：

* **读会话与记忆**：允许读取对应执行端存储（`~/.omp`、`~/.codex` / `CODEX_HOME`、`~/.pi/agent/sessions/`、`~/.local/share/opencode/opencode.db`），以及 Magic Context 与 Claude Mem。
* **写桥接状态与连终端**：允许读写 `~/.config/gemitrans/` 和 `~/.local/state/gemitrans/handoffs/`（均在用户 XDG 目录，不污染项目仓库），以及访问 Herdr / Tern socket、执行端 CLI 或 `osascript`（macOS `Terminal.app` 实时粘贴另需辅助功能权限）。
* **DSH 桌面端 / Web UI**：脚本运行在 DSH Host 所在机器并受其沙箱模式约束；在 Herdr 外部调用桥接器时加上 `--backend herdr` 即可。各沙箱档位的具体细节见 [DSH 宿主权限说明](skills/gemitrans/references/session-hydration.md#7-dsh-host-permissions)。

### 目录结构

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

## 许可

[MIT](LICENSE)

![Gemini 给 GPT 和困惑的程序员做双向翻译，DeepSeek 在一旁围观](assets/illustrations/gemini-translator-comic.png)

# GeminiTranslator (`/gemitrans`)

中文 | [English](README.en.md)

**把 Gemini 放在你和 GPT 之间，担任需求审讯官与双向翻译官。**

---

## 为什么做这件事：用户 · Gemini · GPT 的三角关系

以 **GPT-6.x（如 GPT-6.2 Astra）** 为代表的高上限模型能力极强，但在实际协作中往往存在极高的**双边沟通摩擦**：

* **输入门槛高**：只要需求里有一点隐含前提没写死，GPT 就容易按自己的假设悄然扩写、重构甚至改坏边界之外的代码。
* **输出解码难**：它的回复常常跳过中间推理、堆满抽象术语或大段工程黑话，让人既看不清它到底做了什么，也难以快速判断哪里埋了坑。

而 **Gemini** 在另一侧恰恰擅长耐心对齐语境、追问模糊点、做结构化归纳与人话解释。**GeminiTranslator (`/gemitrans`)** 的核心目的，就是把三者的分工固定下来：

```mermaid
flowchart LR
    U["用户 (决策者)"] <-->|"1. 讨论需求并确认"| G["Gemini (双向翻译官)"]
    G -->|"2. 确认后投递 Spec"| P["GPT (执行引擎)"]
    P -->|"3. 读取上下文并翻译"| G
    U <-->|"4. 旁观并按需直接介入"| P
```

* **用户负责意图与拍板**：把真正想清楚的业务规则、取舍偏好和“要不要发给 GPT 执行”的决定权留在自己手里。
* **Gemini 负责对齐、编译与解读**：
  * **上行（人 → GPT）**：先读懂已有现场，再通过类似 `grill-me` 的追问把歧义榨干，最后编译成结构紧凑、低歧义、强约束的工程 Spec；**弹出确认选择后才发送**。
  * **下行（GPT → 人）**：读取执行侧的实时画面、会话历史与代码变更，剔除冗长铺垫与黑话，翻译成“做了什么 / 有哪些风险 / 下一步选什么”。
* **GPT 负责硬核执行**：拿到的是边界清晰、验收标准明确的工作单，把算力集中花在实现和验证上，而不是猜用户想要什么。

这个协作模型**本身不绑定任何特定终端、CLI 或桌面软件**——无论你用哪一家的命令行、IDE 还是独立客户端来运行 Gemini 与 GPT，这套双向翻译与把关流程都成立。

---

## 核心工作流（平台无关）

1. **接管与深度水合（Deep Hydration）**
   哪怕是在一个已经跑了很久的长会话中途首次请 Gemini 介入，Gemini 也必须先尽可能完整地读懂这个会话已经走过的所有历史、压缩摘要、分支状态，以及挂接的外部记忆/上下文库，再开口提问或翻译。
2. **自适应需求审讯（Adaptive `grill-me`）**
   先自行查阅代码库与已有会话记录，**不问能从现场查出来的事实**。根据任务风险自动切换深度：小改动 0–2 个问题快进；复杂改动顺着决策依赖树每轮抛 1–2 个高杠杆问题并附推荐默认值，用户随时可以说“够了 / 按推荐走”立即收口。
3. **规格编译与确认门禁（Spec Compile & Send Gate）**
   把对齐后的共识压成无废话的工程规格（目标、允许/禁止触碰范围、核心不变量、边缘情况、必须跑通的验证命令、输出汇报契约）。在发送给执行侧之前，**先完整展示 Spec，并通过交互式选项框让用户亲自确认「发送！」**。
4. **下行“中译中”与风险审计（Output Interpreter）**
   当你把 GPT 的输出扔给 Gemini，或让它直接查看执行侧最新进展时，固定按四段回传人话解读：**人话结论 → 黑话拆解 → Spec 履行与偷懒审计 → 下一步决策选项**。

---

## 开放架构与多平台适配规划

为了让这套工作流可以不断覆盖更多终端、执行引擎与记忆后端（也方便更多朋友一起往里加适配器），项目把**提示词协议核心**与**本地适配器脚本**拆成四个正交扩展面：

| 扩展面 | 职责 | 当前已内置（`v0.2.0`） | 欢迎共建的适配方向 |
|---|---|---|---|
| **前端 Gemini 宿主** | 触发 `/gemitrans`、提供交互式确认框 | 兼容 `SKILL.md` 与斜杠命令的客户端（如 Antigravity CLI / App、Gemini CLI、T3 Code 等） | 更多桌面端 / IDE 插件原生触发与弹窗封装 |
| **执行端水合器** | 只读解析长会话历史、分支与子代理记录 | **`omp` (`oh-my-pi`)** JSONL 树、**Codex CLI** 会话索引与 rollout 记录 | `OpenCode`、`Claude Code`、`Pi` 等 |
| **记忆 / 上下文读取** | 补充读取长期记忆与历史压缩片段 | **Magic Context**、**Claude Mem**、**OMP / Codex 原生记忆** | 其他本地 SQLite / MCP 记忆库 |
| **终端 / UI 投递桥** | 识别打开中的界面、安全投递、抓屏与记忆偏好 | **Herdr**、**Tern**、**macOS Terminal.app**、加锁保护的 **OMP / Codex CLI 无头恢复**、**剪贴板兜底** | `iTerm2`、`WezTerm`、`tmux`、`Zellij`、Linux 终端等 |

如果你或朋友想新增某个终端或代理工具的适配，只需参照 `skills/gemitrans/scripts/` 的现有适配器接口补上对应模块与离线测试即可（详见 [CONTRIBUTING.md](CONTRIBUTING.md)）。

---

## 触发与日常用法

在支持 Agent Skills 的 Gemini 客户端中：

* **命令触发**：输入 `/gemitrans`（或 `$gemitrans`），后面可跟目标会话 ID / 前缀 / 名称 / 路径，以及你的需求或想翻译的输出；如需显式指定执行端，加上 `codex`、`omp` 或 `--executor codex|omp` 即可。
* **自然语言触发**：直接说 `GeminiTranslator`、`申请中译中`、`请求中译中`、`gemini 救我` 或 `gemini 救救我`。

```text
# 场景 1：带着一个跑了一半的会话 ID，让 Gemini 先读透现场再一起讨论新需求
/gemitrans 019a8c3d
我想给支付回调加一个幂等校验，但千万别动现有的账务表结构。

# 场景 2：看不懂执行侧刚刚吐出来的一堆输出，请求中译中
申请中译中 019a8c3d
它刚才改完后写了一大堆状态机迁移说明，我没看懂到底改了啥、安不安全。

# 场景 3：显式指定 Codex CLI 会话，让 Gemini 读取现场并准备规格
/gemitrans codex 019a8c3d
先检查现有实现，再和我对齐要改的范围。
```

平时不用特意写明 `codex` 或 `omp`——只要路径、ID 或名称能唯一对应，Gemini 会自动判断；只有两边的历史记录刚好撞前缀或重名时，才会请你挑一下。

---

## 当前参考实现细节（OMP、Codex CLI + 多终端适配）

> `v0.2.0` 已内置 **OMP** 与 **Codex CLI** 两套执行端适配器。其中 Codex 适配仅针对命令行里的 **Codex CLI**，不支持也不接管桌面版 Codex App 窗口。

### 1. 深度水合器（只读）

#### OMP：`omp_hydrate.py`

针对“已经跑过很长时间的 `omp` session 中途首次接入 `gemitrans`”场景，脚本会一次性读取并汇总：
* **Session Lease 状态**：通过 `omp session lease --json` 判断当前会话是否被活 TUI 占用。
* **JSONL 活跃分支树**：沿 `parentId` 反向追溯完整主链（自动剥离 `/tree` 切走或废弃分支，并另行提示），完整提取 `compaction` 压缩摘要、`branch_summary`、`context_notes` 最新修订、`todo` 状态、模型/思考档位变化及关联子代理记录。
* **防超限与精读回溯**：默认保留全部用户提问、助手正文与记忆内容，仅折叠较早轮次中的超长工具输出，并标注 `--turn-range START:END --full-tools` 精确回查参数。
* **伴生记忆与上下文库**：
  * **Magic Context**（`~/.local/share/cortexkit/magic-context/context.db` / `store.db`）：`compartments`、`session_facts`、活跃 `notes`、`memories`、`primers`、`user_memories`
  * **Claude Mem**（`~/.claude-mem/claude-mem.db` 及 `http://127.0.0.1:37728` 回退）：`session_summaries`、`observations`、`user_prompts`
  * **OMP 原生记忆库**（`~/.omp/agent/memories*.db`）与工作区规则文件（`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`）

#### Codex CLI：`codex_hydrate.py`

从 `$CODEX_HOME`（默认 `~/.codex`，可用 `--codex-home` 覆盖）只读解析 Codex CLI 会话：
* **索引与 Rollout 历史**：读取 `state_5.sqlite` 线程索引、`session_index.jsonl` 名称、活跃与归档的 `rollout-*.jsonl` 及关联子线程，还原工作目录、模型、审批与沙箱策略、每轮推理摘要与工具调用（同样支持 `--turn-range START:END --full-tools` 回溯超长工具输出）。
* **写锁与来源识别**：检查原生写锁（`thread-writer-locks`）和活跃 CLI 进程状态，同时标出会话来源——桌面端 Codex App 留下的历史可以只读查阅，但不会作为可投递的执行会话。
* **记忆与上下文库**：读取 Codex 原生记忆（`memories/` 与 `memories_1.sqlite`），并按工作区一并读取 **Magic Context**、**Claude Mem** 及项目规则文件。

### 2. 多终端桥接与动态记忆

无论是 `omp` 还是 **Codex CLI**，只要终端窗口正开着，优先都直接往活窗格里投递——发完不用退出重进，就能在原界面实时看到运行场面。桥接脚本会把最近使用的后端与会话绑定存在 `~/.config/gemitrans/state.json`（通过 `bridge_state.py` 统一管理，Codex 的绑定按 `CODEX_HOME` 存放在独立的 `codex_cli` 分区，不会覆盖你原有的 OMP 偏好）。

#### OMP 桥接（`omp_bridge.py`）

`omp` 对活跃会话持有 OS 级写锁（Session Lease）：如果后台强行跑 `omp -p --resume`，会触发分叉（fork 出新会话），当前窗口也看不到新消息。

| 后端 | 触发条件 / 适用场景 | 抓屏读取 | 安全投递方式 |
|---|---|---|---|
| **`herdr`** | 运行在 Herdr 窗格内（`HERDR_ENV=1`） | `herdr agent read` / `pane read` | `herdr agent prompt`（自动避开 `blocked` 审批阻塞态） |
| **`tern`** | 检测到 Tern 守护进程与活跃窗格 | `tern capture --surfaces` | `tern send paste` + `tern send keys Enter`（自动过滤调用方自身窗格） |
| **`terminal-app`** | macOS 系统且 `Terminal.app` 正在运行 | `osascript` 读取标签页 `contents` | `pbcopy + Cmd+V + Return`；若未授权辅助功能，自动保存手递 `.md` 文件并用单行 `do script` 指针投递 |
| **`omp-resume`** | `omp session lease` 确认当前**未被占用** | 直接读 `.jsonl` | 执行 `omp -p --resume <id>`（若已被活 TUI 占用则默认拒绝，防止误分叉） |
| **`clipboard`** | 跨环境通用兜底 | — | 写入手递 `.md` 文件并复制到系统剪贴板 |

#### Codex CLI 桥接（`codex_bridge.py`）

* **活终端实时投递（首选）**：支持 **Herdr**、**Tern** 与 **macOS Terminal.app**。即使在 Herdr 外部运行，也能加 `--backend herdr` 显式探测；没有安装 Herdr 的 Codex hook 时，依然能通过窗格进程和工作目录认出候选窗格（同一目录开着多个终端时，需要确认好具体目标 `--target`）。
  * `Terminal.app` 目前只跑过离线模拟与 AppleScript 编译检查，尚未在真机桌面做端到端实投；真机使用需要 macOS 授予 Apple Events（发送交接文件指针）与辅助功能（直接粘贴）权限。
* **为什么不走 `codex queue`**：基于本机 **Codex CLI 0.171.0** 的隔离实测，`codex queue` 高度依赖后台 `daemon` 状态——在 `--no-daemon` 或界面已关闭的情况下命令照样返回 `0`，消息却一直悬在队列里不跑，容易把“入队”误判成“已送达”，因此未纳入默认投递后端。
* **无头恢复（`codex-exec-resume`）与兜底**：只有确认原生写锁与活跃进程都空闲时，才允许在后台走 `codex exec resume`（存在活跃写入者会直接拒绝，不与前台 TUI 撞车）；其余情况均可用 **`clipboard`** 写出 `.md` 手递文件并复制。更完整的实测边界见 [session-hydration.md](skills/gemitrans/references/session-hydration.md)。

---

## 安装

依赖要求：**Python 3.9+**（仅使用标准库，无需 `pip install` 或 Node 构建）。

```bash
git clone https://github.com/RiAnBee/GeminiTranslator.git
cd GeminiTranslator
./scripts/install.sh
```

常用安装参数：

```bash
# 默认软链到 ~/.agents/skills/gemitrans（后续 git pull 即自动更新）
./scripts/install.sh

# 复制安装，并同步安装到 Claude / Codex / Gemini 配置目录
./scripts/install.sh --copy --also-claude --also-codex --also-gemini

# 覆盖已存在的旧安装
./scripts/install.sh --force
```

> 平时从 Antigravity、Gemini CLI 等客户端驱动 Codex CLI 时，直接运行 `./scripts/install.sh` 即可；`--also-codex` 只用于把本 skill 安装到 Codex 自身来触发 `/gemitrans`。

也可直接以插件目录方式调试：

```bash
omp --plugin-dir ./GeminiTranslator
```

---

## 本地测试与调试

项目自带基于临时目录与 mock CLI 的纯离线测试，不会读取或修改真实用户会话、状态文件和数据库。跑一遍完整校验：

```bash
python3 -m py_compile skills/gemitrans/scripts/*.py tests/*.py
python3 -m unittest discover -s tests -v
```

手动探测本机环境与会话：

```bash
# 列出最近的 omp 会话
python3 skills/gemitrans/scripts/omp_hydrate.py list --cwd "$PWD"

# 深度水合指定会话（含 Magic Context / Claude Mem）
python3 skills/gemitrans/scripts/omp_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"

# 查看可用终端后端与当前动态记忆偏好
python3 skills/gemitrans/scripts/omp_bridge.py discover --cwd "$PWD" --json

# 列出并只读检查 Codex CLI 会话（可加 --codex-home 指向其他 home）
python3 skills/gemitrans/scripts/codex_hydrate.py list --cwd "$PWD"
python3 skills/gemitrans/scripts/codex_hydrate.py inspect "<SESSION_ID>" --cwd "$PWD"

# 查看 Codex CLI 投递候选（如从 Herdr 外部调用，可追加 --backend herdr）
python3 skills/gemitrans/scripts/codex_bridge.py discover --cwd "$PWD" --json
```

### 沙箱与权限提示

如果 Gemini 运行在启用了终端沙箱的客户端（例如 Antigravity CLI 默认沙箱）中：
* 水合器需要读取工作区外的 OMP 会话、`CODEX_HOME`、Magic Context 和 Claude Mem 目录；
* 桥接器需要访问 Herdr / Tern socket、`osascript`（Terminal.app）、`omp` 或 `codex` 可执行文件。

按客户端提示授权放行对应命令（或加入允许列表）即可；运行时生成的 `~/.config/gemitrans/state.json` 与 `~/.local/state/gemitrans/handoffs/` 均位于用户 XDG 目录，不会污染项目仓库。

---

## 目录结构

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

## 许可

[MIT](LICENSE)

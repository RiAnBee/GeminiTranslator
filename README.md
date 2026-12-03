# GeminiTranslator (`/gemitrans`)

中文 | [English](README.en.md)

**让 Gemini 站在 `omp`（GPT-6.x / Astra）前面，当你的需求审讯官与双向翻译官。**

GPT-6.x 系列模型（如 GPT-6.2 Astra）能力上限很高，但交互摩擦也极大：需求只要有一点隐含前提没写死，它就容易按自己的理解过度重构；而它的输出又经常堆满抽象术语和跳跃结论。  
**GeminiTranslator (`/gemitrans`)** 把这个社区最佳实践固化成一个可跨 CLI / App / 终端复用的 Agent Skill：

- **上行翻译（人话 → GPT 硬规格）**：先用自适应 `grill-me` 把你的模糊想法、约束和边界问透，再编译成结构紧凑、无歧义的 GPT-6.x 工程规格。
- **下行翻译（GPT 黑话 → 人话决策）**：当你看不懂 `omp` 界面里吐出的内容时，优先问 Gemini，它会读取 `omp` 会话与终端现场，翻成“做了什么 / 哪里有风险 / 下一步选什么”。
- **深度水合（接管已跑很久的 `omp` 会话）**：首次接入一个跑了很久的 `omp` session 时，自动按 `parentId` 树结构提取活跃分支、compaction 摘要、`context_notes`、子代理记录，并同时读取 **Magic Context**、**Claude Mem** 与 **OMP 原生记忆**。
- **先确认弹窗、再投递**：编译好 Spec 后先展示给你审阅，并弹出交互式选择框（`发送！`），确认后才送进 `omp`。
- **多终端适配 + 动态记忆**：支持 **Herdr**、**Tern**、**macOS Terminal.app**、**`omp -p --resume`** 与 **剪贴板兜底**，并自动记住你上次使用的终端偏好。

---

## 触发方式

在支持 Agent Skills 的 Gemini 客户端（如 Antigravity CLI / App、Gemini CLI、T3 Code 等）中：

* 斜杠 / Skill 调用：`/gemitrans`（或 `$gemitrans`），后面直接粘贴 `omp` 的 **session ID / 前缀 / `.jsonl` 路径**，以及你的需求或想翻译的内容。
* 自然语言触发词：`GeminiTranslator`、`申请中译中`、`请求中译中`、`gemini 救我`、`gemini 救救我`。

示例：

```text
/gemitrans 019a8c3d
我想给支付回调加一个幂等校验，但别动旧的账务表结构。
```

```text
申请中译中 019a8c3d
帮我看下 omp 刚才最后这轮到底改了啥，我没看懂它说的那个 state machine。
```

---

## 工作流一览

```text
用户输入 /gemitrans <session> ...
   │
   ▼
[1] 深度水合 (omp_hydrate.py, 只读)
    ├─ 检查 omp session lease 状态（是否被活跃 TUI 占用）
    ├─ 沿 parentId 走完 JSONL 活跃分支 + compactions + context_notes + subagents
    └─ 读取 Magic Context (context.db/store.db) + Claude Mem + OMP native memories
   │
   ▼
[2] 路由判断
    ├─ 新需求 / 纠偏 ──▶ [3] 自适应 grill-me（先查代码与历史，1~2 问/轮，可随时跳过）
    │                        │
    │                        ▼
    │                    [4] 编译 GPT-6.x Spec ──▶ 交互式确认弹窗「发送！」
    │                        │
    │                        ▼
    │                    [5] 多终端桥接投递 (omp_bridge.py)
    │                        Herdr / Tern / Terminal.app / omp-resume / Clipboard
    │
    └─ 看不懂输出 ──────▶ [6] 中译中审计：人话结论 / 黑话拆解 / Spec 对账 / 下一步选项
```

---

## 终端适配器与 Session Lease 保护

`omp` 对正在运行的会话持有 OS 级写锁（Session Lease）。如果你已经开着 `omp` 界面，直接从后台跑 `omp -p --resume <id>` 会触发分叉（fork 出新文件），你眼前的界面也看不到新消息。

因此 `omp_bridge.py` 按以下方式工作，并在 `~/.config/gemitrans/state.json` 动态记住你上次使用的后端与目标：

| 后端 | 适用场景 | 屏幕读取 | 投递方式 |
|---|---|---|---|
| **`herdr`** | 运行在 Herdr 窗格内（`HERDR_ENV=1`） | `herdr agent read` / `pane read` | `herdr agent prompt`（自动避开 `blocked` 审批态） |
| **`tern`** | 运行在 Tern 窗格或能连上 Tern 守护进程 | `tern capture --surfaces` | `tern send paste` + `tern send keys Enter` |
| **`terminal-app`** | macOS 自带 `Terminal.app` | AppleScript 读取标签页 `contents` | `pbcopy + Cmd+V + Return`；若无辅助功能权限则自动降级为单行 `do script` 指向手递规格文件 |
| **`omp-resume`** | 目标 session **未被**活跃 TUI 占用时 | 读取 `.jsonl` | 先查 `omp session lease`，确认空闲后跑 `omp -p --resume` |
| **`clipboard`** | 无终端控制权限或跨端迁移兜底 | — | 写入手递 `.md` 文件并复制到系统剪贴板 |

---

## 安装

依赖要求：**Python 3.9+**（仅使用标准库，无需额外 `pip install`）。

```bash
git clone https://github.com/RiAnBee/GeminiTranslator.git
cd GeminiTranslator
./scripts/install.sh
```

常用参数：

```bash
# 仅装到 ~/.agents/skills/gemitrans（默认软链接，后续 git pull 即更新）
./scripts/install.sh

# 改为复制文件，并同时安装到 Claude / Codex / Gemini 配置目录
./scripts/install.sh --copy --also-claude --also-codex --also-gemini

# 已存在旧版本时覆盖
./scripts/install.sh --force
```

也可以作为插件直接挂载调试：

```bash
omp --plugin-dir ./GeminiTranslator
```

---

## 本地调试与验证

项目自带基于合成 Fixture 的纯离线测试套件（不会触碰你真实的 `~/.omp`、`~/.config/gemitrans` 或在线数据库）：

```bash
python3 -m unittest discover -s tests -v
```

常用手动调试命令：

```bash
# 列出最近的 omp 会话
python3 skills/gemitrans/scripts/omp_hydrate.py list --cwd "$PWD"

# 深度水合某个会话（含 Magic Context / Claude Mem）
python3 skills/gemitrans/scripts/omp_hydrate.py inspect <SESSION_ID> --cwd "$PWD"

# 探测可用终端后端与当前记住的默认偏好
python3 skills/gemitrans/scripts/omp_bridge.py discover --cwd "$PWD" --json
```

---

## 权限与沙箱说明

在开启终端沙箱的客户端（如 Antigravity CLI 默认沙箱）中：
* `omp_hydrate.py` 需要读取 `~/.omp/agent/sessions/`、`~/.local/share/cortexkit/`、`~/.claude-mem/` 等路径；
* `omp_bridge.py` 需要访问 Herdr / Tern socket、`osascript`（macOS Terminal.app）或 `omp` 二进制。

如果宿主启用了严格沙箱，执行这两条脚本时按提示放行（或加入命令白名单）即可；**绝不要**把 `~/.config/gemitrans/state.json` 或个人会话日志提交到仓库中。

---

## 目录结构

```text
GeminiTranslator/
├── .claude-plugin/plugin.json
├── commands/gemitrans.md
├── skills/gemitrans/
│   ├── SKILL.md
│   ├── references/
│   │   ├── gpt-spec-guide.md
│   │   ├── grill-protocol.md
│   │   └── session-hydration.md
│   └── scripts/
│       ├── omp_hydrate.py
│       └── omp_bridge.py
├── scripts/install.sh
├── tests/test_gemitrans.py
├── CHANGELOG.md
├── CONTRIBUTING.md
├── LICENSE
├── README.md
└── README.en.md
```

---

## 许可

[MIT](LICENSE)

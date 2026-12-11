---
description: "GeminiTranslator (/gemitrans)：梳理需求、确认后投递 Spec，翻译 OMP、Codex CLI、Pi 和 OpenCode 2.x 的执行结果；支持 Orca、T3 Code、DSH 等翻译宿主。申请中译中 / 请求中译中 / gemini 救我 / deepseek 救我 / dsh 救我"
argument-hint: "[omp|codex|pi|opencode] [--executor omp|codex|pi|opencode] [会话 ID / 名称 / 路径；T3 Code 使用 thread ID] [需求或待解读的输出]"
---

加载 `gemitrans` skill，遵照其中的会话水合、需求澄清、`发送！` 确认和结果解读流程。通过插件加载时可读取 `${CLAUDE_PLUGIN_ROOT}/skills/gemitrans/SKILL.md`。

显式执行端优先；多个会话或执行端匹配时先让用户选定。OMP、Pi、OpenCode 2.x 均可担任翻译宿主或执行端；DSH、Orca、T3 Code 是翻译宿主。Orca 只读取已确认的外部执行端 CLI 面板；T3 Code 线程只读检查且不直接投递。不会捕获或向执行端的桌面应用或 Web 窗口投递。

待处理输入：

$ARGUMENTS

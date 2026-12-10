---
description: "GeminiTranslator (/gemitrans)：用 Gemini 或 DeepSeek（DSH Desktop App / Web UI / CLI）作双向翻译官与需求架构师，对接 omp / Codex CLI。申请中译中 / 请求中译中 / gemini 救我 / deepseek 救我 / dsh 救我"
argument-hint: "[codex|omp] [--executor codex|omp] [会话 ID / 名称 / 路径 / 窗格标识] [你的需求或要翻译的 GPT 输出]"
---

读取并严格执行 `skills/gemitrans/SKILL.md` 中的工作流、深度会话水合、需求审讯（grill-me）、发送确认弹窗与中译中解读规则。

执行端与 `--executor` 由 skill 解析；DSH 是翻译宿主，不是执行端。Codex Desktop 来源只可检查，不向桌面应用投递。

待处理输入：

$ARGUMENTS

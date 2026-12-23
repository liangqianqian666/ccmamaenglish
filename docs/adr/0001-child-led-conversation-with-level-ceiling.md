# 孩子主导对话，Level 作为难度上限

## Status

Accepted

## Context

真机验证发现：把 LLM 回复按 Level 句型重写，会反复替换成固定句子，造成"背书 + 循环提问"；每轮强行注入目标句型则让孩子感到被考试，兴趣下降。对 3–6 岁孩子，持续开口和对英语的兴趣比命中某个句型更重要。

## Decision

线上会话以孩子的话题为主。孩子有 Child Topic 时只跟随，不注入预设主题，也不要求每轮命中 Level 句型。Level 只作为 Level Ceiling，约束用词难度、句子长度和语速。Seed Theme 只在孩子没有话题、或长时间沉默需要重抛时使用。目标语言允许作为 Opportunistic Teaching 偶发示范，但不作为每轮任务。

Child Topic 是一个粘性标签：只在孩子显式引入话题时更新，颜色、大小、时间等细节不覆盖它；识别不确定时宁可不更新。具体跟随由 LLM 的对话历史完成，标签只用于兜底判断、沉默重提和日志。

## Considered Options

- **严格重写**：被真机验证否定——LLM 的温暖回复被替换成固定句型，并循环提问。
- **每轮在孩子话题中注入一个 Level 目标**：会把对话变成测试，放弃。
- **孩子主导 + Level 上限**：采纳。

## Consequences

- Engagement 成为首要验收指标；句型命中率降为诊断指标。
- `noncompliant` 计数不再代表失败，只表示回复未命中预设句型。
- `topic_hint` 与 `reprompt` 需要区分 Child Topic 与 Seed Theme；有 Child Topic 时不得用活动池主题覆盖。
- Conversation Stage 简化为 warm-up 与 conversation；不再保留 bridge/lesson 作为独立阶段。
- 会话报告应从"句型命中"转向词汇暴露、输入复杂度、孩子主动话题次数等指标。
- 语言难度仍由 prompt 引导；网关的 Guard 只观测，不在线上改写。

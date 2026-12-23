# 低延迟交互策略

## Status

Accepted（2026-12-21）

## Context

真机反馈开场白和回复「慢」：孩子说完一句话到听见 AI 回复要 1.2–1.8 秒（目标 < 800 ms），本地 demo 开场白还要白等约 1 秒。拆开看，回复路径上是几处串行等待叠加：

- VAD 端点 `min_delay` 0.5 s + ASR `max_sentence_silence` 500 ms——「判断孩子说完」这段沉默是干等（真机量到：Silero VAD 的 `min_silence_duration` 默认 0.55 s 才是 ~577 ms `end_of_turn_delay` 的实际地板，比 `endpointing.min_delay` 更底层）；
- LLM 首 token 0.2–0.5 s，TTS 首帧 0.3–1.1 s；
- 网关的按句 guard 把回复攒成完整一句才交给 TTS，首句还要多等一会儿；
- 难度检查历史上有「线上重写」的顾虑，但 ADR-0001 已定「Guard 只观测、不在线上改写」，`ChildEnglishProfile` 现在 `guard_mode=off`，难度只靠 prompt 的 Level Ceiling 引导。

同时，「判断说完」与「想回复」本来可以并行：孩子还在说时 ASR 已经出临时文字，LiveKit 也内置了提前生成（先想回复、甚至先合成声音，最终文字变了就丢掉重来）。

## Decision

- **打开提前生成（含提前合成声音）**：`preemptive_generation` 启用并 `preemptive_tts=True`，把「判断说完」的沉默变成「边确认边想边合成」；保留 `max_retries`（3）与 `max_speech_duration`（10 s）上限，防止孩子停顿导致无节制生成。
- **端点收紧**：`endpointing.min_delay` 0.5→约 0.3 s，Silero VAD `min_silence_duration` 0.55→约 0.3 s（真机发现这才是 `end_of_turn_delay` 的瓶颈），ASR `max_sentence_silence` 500→约 300 ms。这是起点，真机用 ADR-0008 的 `turn latency` 校准，不拍脑袋定死。
- **首句流式**：回复第一句随词进 TTS，不再攒完整句；「防复读」只在句子边界之后、非首句生效，接受首句放弃「说前防复读」的极小风险。
- **难度保持纯 prompt 控制**：不重写、不替换，`guard_mode=off` 现状不变。
- **本地启动去空等**：房间元数据为空时不再白等约 1 秒。
- **浪费可统计**：记录「提前生成被丢弃」次数，结合 token 差额估算浪费，并入用量/报告上报，供成本核算与调参。

## Considered Options

- **换更快的 LLM/TTS 模型 vs 只做不花钱的管线优化**：前者是另一笔成本投入且改音色/模型有质量风险，先做后者、量完再决定要不要换模型。
- **端点调到 0 vs 留 0.3 s**：0 会在孩子还没说完时抢话，体验更糟；0.3 s 是「够快且基本不误判」的平衡点，真机再往小调。
- **转写继续整句定稿 vs 流式**：流式反转了 spec 0004 的「不做流式」非目标，但真机确认监护人要实时看到 AI 在听在说，选流式（详见 spec 0005）。

## Consequences

- 提速换来的是成本：提前生成被丢掉的 LLM/TTS 调用已计费，需要「浪费统计」持续观察，必要时收紧 `max_retries` / `max_speech_duration`。
- 端点收紧会提高「孩子中间停顿被误判为说完」的概率，需要真机校准，并观察 False Interruption 与打断自然度信号（ADR-0008）是否退化。
- 转写下发新增 `final` 标志与流式消息，H5 静态契约仍须满足（`textContent`、无动画、`height:50vh`）。
- `specs/0004` 的「流式转写」非目标由 `specs/0005` 取代；其余 0004 契约不变。

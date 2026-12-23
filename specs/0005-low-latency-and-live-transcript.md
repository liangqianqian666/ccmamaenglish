# Spec: 低延迟交互 + 实时转写（回复提速与下半屏流式显示）

> 状态：已实现（v0.7.0）｜ 关联 ADR：`docs/adr/0001-child-led-conversation-with-level-ceiling.md`、`docs/adr/0005-parent-supervision-panel.md`、`docs/adr/0008-telemetry-startup-chain-and-interaction-quality.md` ｜ 词汇表：`GLOSSARY.md`（Transcript / Interaction Quality 章节）
>
> 修订：本 spec 取代 `specs/0004` 里「流式转写」的非目标（原文把「流式（逐字/partial）转写」列为不做范围）；0004 的其余契约不变。

## Problem Statement

真机体验反馈三个问题：① 开场白和回复「慢」——孩子说完一句话到听见 AI 回复要 1.2–1.8 秒（目标 < 800 ms），开场白在本地模式还会白等约 1 秒；② 下半屏转写区「缺字」——开场白、思考停顿的鼓励、静默再提醒、告别语这些主动语音从不显示，监护人只能看到孩子的原话和 AI 的普通回复；③ 被打断的句子显示成半截病句，看不出是被打断还是 AI 说错了。

根因都在网关：回复路径上「判断孩子说完」和「整句攒完再合成」两处串行等待叠加；主动语音走 `add_to_chat_ctx=False` 的 `session.say`，不进 `conversation_item_added`，所以转写下发不到；打断时 LiveKit 给的 `interrupted=True` 文本没做任何标记就原样下发。

## Solution

- **回复提速（不改模型）**：打开 LiveKit 的提前生成（含提前合成声音），把「判断孩子说完」的那段沉默变成「边确认边想回复边合成」；两处静默等待（ASR 吐最终字、VAD 判断说完）从 0.5 秒收紧到约 0.3 秒；回复第一句不再攒完整句，第一个词出来就进语音合成；本地模式不再空等房间元数据。难度仍只靠 prompt 的 Level Ceiling 控制（`guard_mode=off`），不重写不替换。
- **实时转写**：下半屏转写区改成流式——孩子原话边说边显示（词滞后 2 个词、定稿替换成完整原文）、AI 回复逐字显示（只增不改）、主动语音全部作为 AI 行显示；被打断的 AI 句在断处补「…」。
- **浪费可统计**：提前生成被丢掉的次数记下来，结合 token 差额估算浪费，接进用量/报告一起上报，为后续调参和成本核算留依据。

## User Stories

### 监护人 —— 回复更快

1. 作为监护人，我想要孩子说完一句话后 AI 更快开始回复，以便对话不像隔一拍才接上。
2. 作为监护人，我想要开场白更快响起（尤其是本地 demo），以便孩子点开始后不必干等。
3. 作为监护人，我想要 AI 回复的第一句不必等整句写完才出声，以便体感更跟手。

### 监护人 —— 转写区流式显示

4. 作为监护人，我想要孩子说话时原话在转写区逐渐出现，以便实时看到 ASR 有没有在听。
5. 作为监护人，我想要孩子原话的中间识别文字不要剧烈跳动，以便看得不头晕。
6. 作为监护人，我想要孩子一句话定稿后，转写区显示完整准确的原话，以便和中间版本区分开。
7. 作为监护人，我想要 AI 的回复逐字显示，以便知道 AI 正在说、说到哪了。
8. 作为监护人，我想要开场白也显示在转写区，以便一开始就能看到 AI 说了什么。
9. 作为监护人，我想要 AI 的思考停顿鼓励、静默再提醒、告别语也显示在转写区，以便不遗漏 AI 说过的话。
10. 作为监护人，我想要被打断的 AI 句子在断处带「…」，以便看得出是被打断而非说了一半的病句。

### 监护人 —— 原有能力不回退

11. 作为监护人，我想要转写区仍保留「隐藏文本 / 显示文本」开关和自动滚动，以便照常使用。
12. 作为监护人，我想要难度数字、难度±、退出聊天照旧工作，以便监督能力不受这次改动影响。
13. 作为监护人，我想要会话报告里的「孩子原话 + AI 回复」仍成对、只含定稿内容，以便报告不被流式中间文字污染。
14. 作为监护人，我想要主动语音只显示、不进报告配对，以便报告的成对结构不被打乱。

### 运营方 —— 成本可核算

15. 作为运营方，我想要知道「提前生成被丢掉」浪费了多少次、大致多少 token/成本，以便判断提速的代价划不划算。
16. 作为运营方，我想要浪费统计随用量记录/报告一起上报，以便长期观察而不是一次性打印。

### 开发者 —— 接缝与可测性

17. 作为开发者，我想要孩子流式转写复用 LiveKit 现成的 `user_input_transcribed` 事件（带 `is_final`），以便不新增事件源。
18. 作为开发者，我想要 AI 回复流式复用喂给语音合成的那条文字流，以便转写与朗读保持一致。
19. 作为开发者，我想要新的转写消息类型沿用现有 `cc-parent` 数据通道、best-effort 发送失败不影响会话，以便离线测试不需要真实房间。
20. 作为开发者，我想要词滞后、打断补「…」都发生在网关侧，H5 页面只照显示、不做计算，以便 H5 保持「静态、傻瓜」的契约。
21. 作为开发者，我想要主动语音的「显示」与报告的 `on_assistant_utterance` 彻底分离，以便互不干扰。
22. 作为开发者，我想要 H5 仍满足静默屏契约（`textContent` 而非 `innerHTML`、无动画、`height:50vh`），以便现有守护测试仍通过。
23. 作为开发者，我想要 `StubProfile` / `EchoProfile` 不因这次改动破坏 `isinstance(..., AgentProfile)` 兼容，以便 seam 不被污染。
24. 作为开发者，我想要难度只由 prompt 控制、线上不重写这一现状保持不变，以便 ADR-0001 的口径不被回退。

## Implementation Decisions

### 回复提速（网关 turn handling）

- 打开提前生成：`preemptive_generation` 启用并 `preemptive_tts=True`（提前合成声音），保留 `max_retries`（默认 3）与 `max_speech_duration`（默认 10 s）作上限，防止孩子说话中间停顿导致无节制地反复生成。
- 端点收紧：VAD `endpointing.min_delay` 从 0.5 s 收到约 0.3 s；ASR `max_sentence_silence` 从 500 ms 收到约 300 ms。这两个值是起点，真机用 ADR-0008 的 `turn latency` 日志校准；留成常量便于现场调。
- 打断相关参数（`interruption`、`min_words`、`false_interruption_timeout`）不动。
- 第一句流式：`ConstraintGuard` 不再等整句边界才放行——回复的第一句随词流式交给 TTS；「防复读」仍在句子边界之后、非首句上生效。首句放弃「说前防复读」，接受极少数首句复读的风险（主动语音本就不走这条 guard 路径，不受影响）。
- 本地模式启动：房间元数据为空（本地 open-source 模式）时不再空等约 1 秒；云端元数据到达即返回，不额外加时。可选：在等待元数据的空档并发预热 CosyVoice 引擎，让开场白首帧更早（实现时对阿里云 TTS 验证预热可行性，不行则只做「去空等」）。

### 转写下发（网关事件桥，复用 `publisher` seam）

- 新/改 wire 协议（`gateway/parent_channel.py`，同一 `cc-parent` topic，JSON）：
  - 网关 → H5：`{"type":"child_transcript","text":"...","final":true|false}`；`{"type":"assistant_transcript","text":"...","final":true|false}`。`final` 缺省视为 `true`（向后兼容 0004 的旧消息）。
  - 打断的 AI 句在 `final=true` 时由网关把「…」拼进 `text` 尾部（或等价地加 `truncated: true` 标志，由 H5 渲染成「…」），实现时二选一并写进协议。
- 孩子侧：新增 `on_user_input_transcribed(event)`——`is_final=False` 时对中间文字做「词滞后 N=2 词」后下发 `final=false`；`is_final=True` 记为本轮已定稿句子。整轮完成（`on_user_turn_completed`）下发 `final=true` 的完整原文，替换之前的中间行。
- AI 侧：把喂给 TTS 的那条（经 guard 处理后的）文字流同时下发 `assistant_transcript final=false`；整轮 `on_conversation_item` 下发 `final=true`，其中 `item.interrupted` 时拼「…」。
- 主动语音：`_say_proactive` 在朗读前把 `proactive_text` 作为 `assistant_transcript final=true` 下发——只进转写、不调 `profile.on_assistant_utterance`，报告配对不受影响。
- 词滞后在网关侧做（下发前扣掉最后 N 个词），H5 不做任何文本处理。

### H5（`web/h5/index.html`）

- 转写渲染：区分 `final=false`（更新当前进行中的行）与 `final=true`（定格该行、开启新行）。用 `textContent` 原地更新，不用 `innerHTML`。
- 保持静默屏契约：无 `@keyframes` / `requestAnimationFrame` / `innerHTML`、静态文字白名单、`height:50vh`、既有 id 与退出按钮写法不变。
- 孩子侧说话人标签沿用 `child_name` 逻辑，不变。

### 浪费统计（`gateway/telemetry.py` + 用量/报告）

- 新增「提前生成丢弃」计数信号，best-effort：优先用 LiveKit 暴露的信号（span 事件）计数；若框架不提供干净计数，则用「已计费 LLM token − 落进定稿回复的 token」差额估算浪费。
- 浪费信号并入用量记录/会话报告的既有上报链路（与 `UsageRecord` 同批、会话结束一次），不再单开通道。具体字段名与口径实现时定，并在报告 schema 里写清。

### Profile seam

- 不改 `AgentProfile`；流式转写与主动语音显示都是网关职责。`StubProfile` / `EchoProfile` 保持兼容。

## Testing Decisions

**原则**：只测外部行为，全部离线、确定性、无真实音频/网络/等待；沿用 0004 的 Seam 2 为主接缝，不新增接缝。

- **Seam 2 — `GatewayAgent` 事件桥（注入 `publisher` / `speaker` / `clock` / `sleep`）**：主动语音（开场白/鼓励/静默提醒/告别）下发 `assistant_transcript` 且不调 `on_assistant_utterance`；`on_user_input_transcribed` 中间文字按词滞后下发、定稿替换；AI 回复流式下发与打断补「…」；坏/未知消息安静忽略。先例：`test_gateway_agent.py`、`test_parent_panel.py`、`test_parent_commands.py`、`test_gateway_lifecycle.py`。
- **`ConstraintGuard` 单测（注入假 rewriter / async iterable）**：首句随词流式、后续句仍按句防复读。先例：`test_constraint_guard.py`。
- **wire 协议单测**：新字段 `final` 的解析/编码、缺省视为 `true`。先例：`test_parent_panel.py`。
- **turn handling 配置纯函数断言**：`preemptive_generation`（含 `preemptive_tts=True`）与 `endpointing.min_delay`、ASR `max_sentence_silence` 的取值。先例：`test_gateway_agent.py`。
- **H5 静态契约**：`test_h5_demo.py`——新消息处理仍满足静默屏契约（无 `innerHTML`、无动画、`height:50vh`、文字白名单）。
- **浪费统计**：计数/差额估算随会话结束上报一次。先例：`test_telemetry.py`、`test_usage_record.py`。
- H5 的滚动/更新 UI 交互不写单测（仓库无 JS 测试脚手架），真机手工验收。

## Out of Scope

- 换更快的 LLM / TTS 模型（那是另一笔成本投入，先做完不花钱的这几项再量）。
- 翻译、显示「识别到的语言」标签（仍沿用 0004 的不做范围）。
- 独立设备 / 云端账号端（仍属 `ccmama-cloud`）。
- 把流式中间文字送进会话报告或云端 DB（报告仍只用定稿内容）。
- 词滞后 N 的真机最优值、0.3 s 端点最优值——真机校准后回填，不在本 spec 内定死。
- `ccmama-cloud` 侧对用量/报告新字段的同步（私有仓另行更新）。

## Further Notes

- 本 spec 取代 `specs/0004` 的「流式转写」非目标；0004 其余契约（难度、退出、成对报告、H5 一级界面）不变。
- 建议配套落一份 `ADR-0010`（低延迟交互策略）记下「快了但多花 token」这笔权衡，并更新 `GLOSSARY.md`：区分「定稿转写 / 流式转写」、新增「提前生成 / 浪费生成」。
- 验收标尺：ADR-0008 的 `startup chain` 与 `turn latency` 日志。先量基线，改完复测对比；「点开始 → 听见问候」「孩子说完 → 听见回复」的真机预算阈值等有数据再定。
- 真机确认网关 token 仍允许 publish data（沿用 0004 口径）。

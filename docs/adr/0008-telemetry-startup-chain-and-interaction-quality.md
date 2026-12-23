# 轻量埋点架构：启动链路与交互质量监控

## Status

Accepted（2026-12-19）

## Context

真机反馈两个体验问题：① 从网页打开到点开始、直到 cc 妈妈开口打招呼，感觉偏慢；② 打断是否自然、回答够不够快，需要持续观察。想先定位「慢在哪儿」，后面好优化，而不是盲目调参。

现状事实：

- **回答速度**已有逐轮采集：`gateway/metrics.py` 的 `TurnLatencyCollector` 从 LiveKit `ChatMessage.metrics` 取 `e2e_latency`（TTFT）、`llm_node_ttft`、ASR/TTS 分项，滚动 20 轮打分布，并喂 `avg_response_latency_ms` 进会话报告。但只写 `logger.info`，**无落库 / 聚合 / 告警**。
- **启动链路是盲区**：问候语是 `on_enter` 里 `add_to_chat_ctx=False` 的主动语音（`_say_proactive` → `session.say`），不走 `ChatMessage.metrics`，所以现有采集器测不到启动。`web/h5/index.html` 客户端没有任何时间标记。
- **客户端启动段采不到**：`页面加载 → 点开始 → fetch('/token') → WebRTC 建连` 发生在连上房间**之前**、且都在浏览器里，网关日志没有这些事件。这些时间戳在连上房间前没有通道能出去（唯一出路是 `sendBeacon` POST 一个新端点）。
- **打断**只有 `TurnLatency.interrupted` 布尔 + `AgentFalseInterruptionEvent`（False Interruption 恢复），没有可量化的「自然」指标。
- 已有可复用的 seam：`cc-parent` 数据通道（客户端 → 网关）与 `parse_parent_command`；`UsageReporter`（会话结束云上报，默认 Noop）；`SessionIdentity.session_id` 贯穿三段。

## Decision

- **用途：轻量可演进**。先落地「span + 结构化日志」的标准化埋点，这次能定位启动慢，以后要接仪表盘 / 告警时不用重来；不引入 OpenTelemetry / Prometheus（独立开发者 MVP 太重）。
- **客户端埋点**：`performance.now()` 打启动链路各段 mark；连上房间前的 mark **先在内存缓冲**，`room.connect` 成功后经**现有 `cc-parent` 数据通道**发一条 `{type:'cc.telemetry', spans:[...]}` 给网关。连接失败则拿不到归因——连接失败本身就是「session 没起来」的异常信号，不需要额外通道。
- **网关埋点**：启动链路打自己的 span（`ctx.connect` → `wait_room_metadata` → `load_profile` → `AgentSession.start` → 问候 TTS 首帧）；收到客户端 telemetry 后按 `session_id` 合并，输出一条「启动链路」结构化日志。
- **格式**：沿用 `logger.info(..., extra={...})` 套路，每条 span 含 `name + duration_ms`，用 `session_id` 关联客户端 / 网关 / 私有云三段。
- **启动预算：先量后定阈值**。先把每段真实耗时量出来，真机跑几遍拿到数据，再设「点开始 → 听见问候」的目标（例如 < 3 秒）；不拍脑袋定数字。
- **打断自然度**拆两个可测信号：**误打断**（`AgentFalseInterruptionEvent(resumed=True)` 计数，越少越自然）+ **真打断响应**（`on_barge_in` 提交、AI 停得快不快，越快越自然），计数入日志 / 报告。

## Considered Options

- **一次性诊断 vs 长期生产监控 vs 轻量可演进**：一次性不够（实时语音硬指标会反复退化），长期监控太重，选轻量可演进。
- **客户端埋点回传：数据通道 vs `sendBeacon` POST vs 仅 console**：数据通道零新端点、OSS 仓库自包含；POST 要新增端点（本地 demo + 私有云各加一个），唯一优势是连接失败也能采，而连接失败本身就是要修的异常；仅 console 不可长期监控。选数据通道。
- **全 OTel / Prometheus**：否，先结构化日志，需要时再接采集器。
- **启动阈值拍脑袋**：否，先量。

## Consequences

- `web/h5/index.html` 增加打点与 telemetry 消息发送；改前须读 `tests/test_h5_demo.py`，遵守静默屏契约（无 `requestAnimationFrame` / `innerHTML` 等约束）。
- `gateway/parent_channel.py` 增加 telemetry 消息类型（或旁路处理），与现有 `parse_parent_command` 的 EXIT / LEVEL_ADJUST 并存。
- 网关新增启动 span 打点与「启动链路」合并日志；客户端 span 与网关 span 按 `session_id` 对齐。
- 打断自然度两个信号接入日志 / 会话报告，`avg_response_latency_ms` 继续复用现有 TTFT 采集。
- 后续演进：把这些结构化 `extra` 字段接到日志采集器即可出仪表盘 / 告警，无需改动埋点本身。
- GLOSSARY 新增「Startup Chain / Barge-in Naturalness / False Interruption」三个词。

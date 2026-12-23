# LiveKit Agents 1.8.x 生命周期与事件注意点

版本基线：`livekit-agents==1.8.12` / `livekit-plugins-aliyun==1.8.10`（`pyproject.toml` 锁定）。
升级这些依赖前先复核下面几条，网关事件桥与启动链路埋点（ADR-0008）依赖它们。

## `AgentSession.start()` 不等待 `on_enter`

`AgentSession.start(room=..., agent=...)` 只是创建 activity 任务并返回；内部
`_update_activity_task` 调用 `_update_activity(..., wait_on_enter=False)`。
`agent.on_enter()`（含开场问候 `session.say`）在后台异步执行。

因此 `await session.start(...)` 返回时问候**可能还没开始**；需要"问候首帧"的埋点必须监听
`agent_state_changed`，不能把 `start` 返回当作启动完成。

## `session.say()` 的 await 等播完

`SpeechHandle.__await__` 走 `wait_for_playout()`，所以 `await session.say(...)` 会等到
整句播放结束，而不是首帧。`GatewayAgent._session_say` 因此会阻塞 `on_enter` 直到问候说完。

## 事件时序

| 事件 | 时机 / 含义 |
|---|---|
| `user_state_changed` (`new_state="speaking"`) | VAD 检测到孩子说话起始（`created_at` 为说话开始时间）。打断只是候选，尚未提交。 |
| `agent_state_changed` (`new_state="speaking"`) | agent 首帧音频播放（`_AudioOutput.first_frame_fut` 完成回调）。可用作问候/回复的"首帧"时刻。 |
| `agent_state_changed` (`old_state="speaking"` → 非 speaking) | 打断/暂停时 agent 停止说话；barge-in 响应时间到此为止。 |
| `on_user_turn_completed` | 该轮真正提交，此时才上报 `profile.on_barge_in()`。 |
| `agent_false_interruption` (`resumed=True`) | 暂停的回复在 `false_interruption_timeout` 后恢复播放：噪声/假打断，计数作 False Interruption；`resumed=False` 不计数。 |
| `speech_created` | `session.say()` / `generate_reply` 生成 SpeechHandle 时触发，早于首帧；`source="generate_reply"` 也包括提前生成的尝试（浪费统计据此计数）。 |
| `user_input_transcribed` | ASR 中间/定稿文字（`is_final` 区分）；网关据此下发带词滞后的 `child_transcript final=false`，整轮在 `on_user_turn_completed` 下发 `final=true`。 |

其它：

- 房间元数据在云端随 token 的 room config 一起写入，重连时即可读到；本地模式为空时 `wait_for_room_metadata` 直接返回、不再空等（ADR-0010）。
- `session.on(event, callback)` 同一事件可注册多个回调（内部按回调字典存）。
- `interruption.mode="vad"` 且启用 pause 时，VAD 打断先把 agent 状态切到 `"listening"` 并暂停输出；
  仅当轮次提交才真正打断，否则超时恢复（`resumed=True`）。
- `GatewayAgent.on_enter` 中 `await _say_proactive(...)` 在 `_publish_level` 之前，所以 `level`
  数据通道消息在问候播完后才发出。

## 低延迟 / 提前生成（ADR-0010、spec 0005）

- `TurnHandlingOptions["preemptive_generation"]` 字段：`enabled`、`preemptive_tts`
  （默认 `False`）、`max_speech_duration`（默认 10 s）、`max_retries`（默认 3）；
  `endpointing` 为 `{"mode": "fixed", "min_delay", "max_delay"}`（`min_delay` 默认 0.5 s）。
- `SpeechCreatedEvent.source`：`"generate_reply"` 同时覆盖提前生成尝试与正式回复
  （`session.say()` 为 `"say"`）。提前生成丢弃在框架里只有 OTel span 事件
  `preemptive_generation_discarded`，没有干净的会话事件；浪费计数因此用
  「`generate_reply` 次数 − 定稿 assistant 会话项」估算。
- `user_input_transcribed` 事件带 `transcript` 与 `is_final`；网关据此做词滞后
  下发，整轮在 `on_user_turn_completed` 才下发 `final=true`。
- 会话项 `ChatMessage.interrupted` 标记被打断的 assistant 回复；喂给 TTS 的文字流
  在 `agent.tts_node` 里可镜像为 `assistant_transcript final=false`。
- Aliyun STT 的 `max_sentence_silence` 默认 500 ms，网关收紧到 300 ms
  （`ASR_MAX_SENTENCE_SILENCE_MS`）。
- Silero VAD 的 `min_silence_duration` 默认 **0.55 s**——它才是「判断孩子说完」
  的 `end_of_turn_delay` 地板（真机量到 ~577 ms）。`endpointing.min_delay` 只是
  VAD 触发 END_OF_SPEECH 之后的再等量，改它不如改 VAD。网关把
  `min_silence_duration` 收到 0.3 s（`VAD_MIN_SILENCE_DURATION`）。
- **提前生成对 Aliyun STT 基本无效**：框架只在 `FINAL_TRANSCRIPT` 和
  `PREFLIGHT_TRANSCRIPT` 两种事件上触发 `on_preemptive_generation`
  （`audio_recognition.py`）；Aliyun STT 只发 `INTERIM_TRANSCRIPT` +
  `FINAL_TRANSCRIPT`，不支持 preflight 模式。于是提前生成只能等 FINAL 转写
  （≈语音结束 + `max_sentence_silence`）才启动，而此刻 VAD 也刚好判定说完，
  没有可重叠的窗口——真机 `preemptive_lead_time` 只有 10–90 ms。换支持
  preflight 的 STT 或让 Aliyun 发 preflight 转写才能真正用上提前生成。
- 查框架行为优先 `inspect.signature` / `grep -n` 定位到具体方法再读，避免整文件
  dump 源码挤占上下文。

## Adaptive interruption（`interruption.mode="adaptive"`，2026-12 调研）

- 音频模型判断「AI 说话时的插话是真打断，还是应答声/噪声/背景声」，约 30 ms 推理；
  官方称可滤掉约 51% 的 VAD 误打断。**只门控 AI 说话时的打断**：AI 静默时旁人
  说话仍会提交成一轮，不能靠它区分说话人。
- 凭证沿用 `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET`（或 `LIVEKIT_INFERENCE_*`）。
- 计费：自建 agent 按请求计费（约 $1.20 / 1000 请求，开发期有免费额度）；Cloud 托管
  agent 免费。不可用时自动回退 VAD。
- 当前选 `"vad"`（ADR-0010）。复评方案：只改 `interruption.mode` 做真机验证，
  不行就退回；改动前同步 ADR-0010 与 README「Barge-in 与 TTFT」。

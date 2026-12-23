# Spec: 监督区（主屏手动难度 + 下半屏实时转写）

> 状态：ready-for-agent（已实现）｜ 关联 ADR：`docs/adr/0004-manual-level-control.md`、`docs/adr/0005-parent-supervision-panel.md` ｜ 词汇表：`GLOSSARY.md`（Parent Supervision / Transcript 章节）
>
> 修订：最初设计为「默认静默 + 监护人入口展开面板」；真机实测后监护人希望识别文本、难度、退出直接在一级界面可见，改为「一级界面监督区」（顶部难度/退出、中间开始按钮、下半屏转写滚动区）。

## Problem Statement

监护人需要知道 AI 到底“听对”了孩子没有：ASR 识别出来的原话是什么、AI 怎么回的、当前难度是多少。现在这些信息只在会话结束后的会话报告 JSON 里（`turns[].child_text` / `ai_text`），会话过程中完全看不到；难度由 `signal_classifier` 连续两轮流利后自动升档，监护人不能现场干预；结束只能靠静默或 30 分钟上限。MVP 没有第二台设备，监督只能发生在孩子同一块 H5 屏上——所以监督控件直接摆在孩子屏一级界面上。

## Solution

孩子 H5 屏一级界面直接放监督控件：

- **顶部一排**：`当前难度` + **难度+ / 难度-** + **退出聊天**（仅当页面从上一页跳入、有 `document.referrer` 时显示；扫码独立打开时隐藏）。Level 改由手动 ±1（L1–L5 封底封顶），去掉自动升级；每次调整记为 `level_change_event(kind=parent_adjust)`。
- **中间**：开始/暂停大按钮 + 静止画面。
- **下半屏**：转写滚动区（默认显示，带「隐藏文本 / 显示文本」开关，每次会话重置），自动滚动列表，成对显示「孩子原话（Transcript）+ AI 回复」，不生成翻译；监护人上滑翻历史、滑回底部恢复自动滚动。
- **退出聊天**：AI 先说一句温柔告别，再断开连接，`end_reason=parent_exit`；agent 离开房间即回到开始状态，有上一页时 `history.back()` 回去。

难度调整与「退出」通过 LiveKit 数据通道（H5 → 网关）送达；网关把「孩子原话 / AI 回复 / 当前难度」通过同一通道下发给 H5。报告删除事后降级建议（`suggested_action` / `suggested_level` / `parent_action`），保留 `metrics` 与 `level_change_events`。

## User Stories

### 监护人 —— 主屏监督区

1. 作为监护人，我想要打开页面就看到中间的开始按钮和静止画面，以便孩子照常使用。
2. 作为监护人，我想要当前难度、难度± 直接摆在屏幕顶部一级界面（退出聊天仅从上一页跳入时显示），以便不用翻菜单。
3. 作为监护人，我想要识别文本在屏幕下半屏的滚动控件里直接可见，以便随时看识别对不对。
4. 作为监护人，我想要转写区有一个「隐藏文本 / 显示文本」小开关，以便需要时能一键收起。

### 监护人 —— 看到识别结果

5. 作为监护人，我想要孩子每一句话的识别原话（孩子说英文显英文、说中文显中文）实时出现在下半屏，以便判断 ASR 有没有听对。
6. 作为监护人，我想要每次进入会话时转写区从空白开始，以便不残留上一次会话内容。
7. 作为监护人，我想要看到 AI 的英文回复跟孩子原话成对出现，以便判断 AI 接得对不对。
8. 作为监护人，我想要新的一对自动滚到最新，以便不用手动往下滑。
9. 作为监护人，我想要上滑查看历史时不被打断，滚回底部后恢复自动滚动，以便回看前面聊了什么。
10. 作为监护人，我想要看到「当前难度」Level 数字，以便知道孩子现在在 L 几。

### 监护人 —— 手动调难度

12. 作为监护人，我想要点「难度+」把 Level 升一档（上限 L5），以便当场把对话调难。
13. 作为监护人，我想要点「难度-」把 Level 降一档（下限 L1），以便当场把对话调简单。
14. 作为监护人，我想要的难度改动立刻作用于 AI 的下一句回复（prompt、语速、句长上限都按新 Level），以便不用重启会话。
15. 作为监护人，我想要难度只能由我手动控制——孩子连续答对不再自动升级——以便我完全掌控节奏。
16. 作为监护人，我想要在 L5 再点「难度+」、在 L1 再点「难度-」时什么也不发生（不记虚假事件），以便报告里的难度变化如实。
17. 作为监护人，我想要每次手动调级都记进报告的 `level_change_events`（reason=`parent_adjust`、from/to/at），以便事后回顾。
18. 作为监护人，我想要面板上的难度数字在调整后立即更新，以便确认刚才那一下生效了。

### 监护人 —— 退出聊天

19. 作为监护人，我想要点「退出聊天」后 AI 先说一句告别，再结束会话断开连接，以便孩子不会突然失声。
20. 作为监护人，我想要退出结束后的用量记录里 `end_reason=parent_exit`，以便和静默告别/上限结束区分开。
21. 作为监护人，我想要退出期间即使别的结束路径同时触发也只结束一次，以便不会重复告别或重复生成报告。

### 开发者 —— 接缝与可测性

22. 作为开发者，我想要监护人指令通过一个新的可选 Profile 能力接口接入（`ParentCommandAware`），以便 Stub/Echo 这类最小 Profile 保持 `isinstance(..., AgentProfile)` 兼容。
23. 作为开发者，我想要网关把「孩子原话 / AI 回复 / 当前难度」通过数据通道下发，并且发送失败不影响会话（best-effort），以便离线测试不需要真实 LiveKit 房间。
24. 作为开发者，我想要 H5 的 token 允许 publish data（仍只允许 microphone 作为媒体源），以便孩子在孩子端能发监护人指令。
25. 作为开发者，我想要网关收到格式错误/未知的监护人指令时安静忽略并记日志，以便坏数据不会打断会话。
26. 作为开发者，我想要会话快照（dump_state/load_state）在删掉自动升级与监护人决策后仍可 JSON 往返，并保留手动调级产生的 Level 与事件。

## Implementation Decisions

### Profile seam（`profiles/base.py`）

- 新增可选 `@runtime_checkable` Protocol `ParentCommandAware`（不并入 `AgentProfile`，与 `SessionCapAware` / `ParentReportAware` 同款）：
  - `on_parent_level_adjust(delta: int) -> TurnInstruction`：按 `delta` 调整 Level 并返回下一条指令（新 Level 的 prompt/voice/level）。
  - `on_parent_exit() -> TurnInstruction`：返回带 `proactive_text` 告别与 `end_session=True` 的指令。
- `ChildEnglishProfile` 实现该 Protocol；`StubProfile` / `EchoProfile` 不实现。
- 非法 `delta`（非 int 或 bool）抛 `TypeError`；`delta == 0` 不产生事件、返回当前指令。

### 手动难度（ADR-0004）

- `signal_classifier`：删除自动升级（`_track_fluent_streak`、`_fluent_streak`、`SignalConfig.consecutive_fluent_for_upgrade`、`CC_FLUENT_UPGRADE_STREAK`）。分类本身不变。
- 新增 `adjust_level(delta, at) -> LevelChangeEvent | None`：目标 Level 夹在 1–5；目标等于当前则不产生事件返回 `None`；否则记录 `LevelChangeEvent(reason="parent_adjust")`。
- `LevelChangeEvent.reason` 默认值改为 `parent_adjust`；删除 `record_parent_downgrade`。
- `ChildEnglishProfile.on_parent_level_adjust(delta)` 调用 `adjust_level(..., at=self._clock())`，日志 `level parent_adjust: X -> Y`，返回 `_instruction()`。
- `ChildEnglishProfile.on_parent_exit()` 复用手动告别文案，返回 `proactive_text=goodbye, end_session=True`（与 `on_session_cap` 同形）。
- 报告删除：`session.suggested_action` / `session.suggested_level`、顶层 `parent_action`、`ReportConfig`、`suggested_action()`、`apply_parent_decision`、`ParentDecision`。顶层固定四块：`session` / `metrics` / `level_change_events` / `turns`。

### 网关数据通道（ADR-0005）

- 新模块 `gateway/parent_channel.py` 定义 wire 协议（同一 topic `cc-parent`，JSON）：
  - H5 → 网关：`{"type": "parent.level_adjust", "delta": 1|-1}`、`{"type": "parent.exit"}`。
  - 网关 → H5：`{"type": "level", "level": N}`、`{"type": "child_name", "name": "..."}`、`{"type": "child_transcript", "text": "..."}`、`{"type": "assistant_transcript", "text": "..."}`。
  - `parse_parent_command(bytes|str)` 对未知/坏 JSON 返回 `None`。
- `GatewayAgent` 新增注入点 `publisher: Callable[[dict], None]`（缺省为通过 `session.room_io.room.local_participant.publish_data(..., reliable=True, topic=...)` 发送，失败只记日志、best-effort）。
- `GatewayAgent.handle_parent_command(command)`：`level_adjust` → 调用 `ParentCommandAware.on_parent_level_adjust` → `apply_instruction` → 下发 `level`；`exit` → 调用 `ParentCommandAware.on_parent_exit` → `_apply_and_react(..., end_reason=END_PARENT_EXIT)`。Profile 不实现 `ParentCommandAware` 时忽略。
- `GatewayAgent.on_parent_data(data)`：解析并调度 `handle_parent_command`（无运行中 loop 时忽略）。
- 下发时机：`on_enter` 下发当前 `level`，且会话上下文带有孩子名字时下发 `child_name`（本地模式无名字则不发）；`on_user_turn_completed` 下发 `child_transcript`；`on_conversation_item` 的 assistant 文本下发 `assistant_transcript`。
- 入口 `entrypoint` 监听 `room.on("data_received", ...)` 转发到 `agent.on_parent_data(packet.data)`。
- `usage.py`：`EndReason` 增加 `parent_exit`，`END_REASONS` 五元组。

### H5（`web/h5/index.html`）

- 一级界面：顶部 `#topbar`（当前难度数字、难度− / 难度+、退出聊天——`#exit-chat` 带 `hidden`，仅 `document.referrer` 有值时显示）、中间开始/暂停按钮、下半屏 `#transcript-area`（`height: 50vh` 转写滚动区 + 「隐藏文本 / 显示文本」开关）；没有「监护人」入口和隐藏面板。
- 转写区默认显示；列表行用 `textContent` 渲染（不用 `innerHTML`）；自动滚到底，用户上滑离开底部后暂停自动滚动、回到底部恢复；隐藏时区域收起。
- 孩子侧说话人标签默认显示 `User`；收到 `child_name` 后改成孩子的名字，并把名字写入 `localStorage`（键 `ccmama.child_name`），下次打开直接显示缓存的名字。
- `RoomEvent.ParticipantDisconnected`（agent 离开房间）→ 断开并回到开始状态；点过退出且 `document.referrer` 有值时 `history.back()`。
- 数据收发使用 `room.on(RoomEvent.DataReceived, ...)` 与 `room.localParticipant.publishData(encoded, { reliable: true, topic: 'cc-parent' })`；`topic` 不符或 JSON 解析失败则忽略。
- token：`tools/h5_demo.py` 里 `can_publish_data=True`（媒体源仍只允许 microphone）；每次 `/token` 请求签发一个新房间（每次开始/刷新都派发新 agent 会话）。

### 工具与文档

- `tools/demo_evidence.py`：去掉 auto_upgrade 脚本，改为显式 `on_parent_level_adjust(1)` 产生 `parent_adjust` 事件；summary 键改为 `level_change`。重新生成 `docs/examples/parent-report-synthetic.json`。
- `docs/DEMO.md` 与 `ARCHITECTURE.md` §7.1 的报告字段同步为新 schema。

## Testing Decisions

**原则**：只测外部行为，全部离线、确定性、无真实音频/网络/等待。

- **Seam 1 — `AgentProfile` seam（`FakeGatewayEventSource` / 直接 profile 调用）**：手动调级（±1、封顶封底、无事件、`parent_adjust` 事件形状）、答对流利不再自动升级、`on_parent_exit` 的告别指令、`ParentCommandAware` 的 `isinstance` 兼容（ChildEnglish 是、Stub 否）、报告四块结构与 `level_change_events`、状态 dump/load 往返保留手动 Level。先例：`test_signal_classifier.py`、`test_parent_report.py`、`test_agent_profile_seam.py`。
- **Seam 2 — `GatewayAgent` 事件桥（注入 speaker / request_session_end / publisher / clock）**：`handle_parent_command` 的调级与退出（`end_reason=parent_exit`、告别一次、结束一次）、非 `ParentCommandAware` 的 profile 忽略、`on_parent_data` 坏 JSON 忽略、转写/难度的下发内容、`on_enter` 下发 level。先例：`test_gateway_agent.py`、`test_usage_record.py`、`test_session_lifecycle.py`。
- **Seam 3 — HTTP token handler**：`canPublishData` 为 True；页面默认静默（转写区 `hidden`、无 `innerHTML`、仍无动画/`requestAnimationFrame`/`<video>`）。先例：`test_h5_demo.py`。
- H5 的 UI 交互（面板开合、自动滚动）不写单测：仓库无 JS 测试脚手架，与现状一致，手工验收。

## Out of Scope

- 翻译（原文与 AI 回复的机器翻译）；显示「识别到的语言」标签。
- 流式（逐字/partial）转写与打字机效果——现状是每轮定稿后推送一次。
- 独立设备 / 云端账号端。
- 进度面板显示余额、每日上限、孩子档案切换等云端信息。
- `ccmama-cloud` 侧对 `parent_exit` 的 `VALID_END_REASONS` 同步（私有仓另行更新）。
- 会话中途改变「显示/隐藏」状态跨会话记忆。

## Further Notes

- `ARCHITECTURE.md` 决策 #5 / #18 / #19 已在 ADR-0004/0005 后更新表述。
- 网关 token（LiveKit server 颁发给 agent）需允许 publish data 才能下发；若部署侧默认不允许，需要在 token 配置里放开（实现验收时真机确认）。
- 当前「实时」= 每轮定稿后推送，不是逐字流式。
- 已知遗留文档（历史清单 `specs/0002`、旧样例）不再回改语义，以本 spec 为新口径。

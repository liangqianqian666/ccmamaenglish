# 孩子屏默认静默 + 可展开的家长监督面板

## Status

Accepted

## Context

产品定位「无屏/静默屏」（ARCHITECTURE 决策 #18/#19）：孩子 H5 屏只放大开始/暂停按钮与静止画面，不显示对话文字。但家长需要实时看到识别结果（验证 ASR 是否正确）、控制难度、结束会话，而 MVP 没有独立家长设备。于是把监督能力放在孩子同一块 H5 屏上，默认保持静默。

## Decision

- 孩子屏默认静默（大开始/暂停按钮 + 静止画面）；点右上角「家长」入口展开监督面板。
- 面板内容：当前难度、难度+、难度-、显示/隐藏识别文本、退出聊天。
- 识别文本显示「孩子原话 + AI 回复」成对对照，不生成翻译；自动滚动列表，最新一对滚到底，家长上滑翻历史、滑回底恢复自动滚。
- 显示/隐藏识别文本默认隐藏，每次会话重置。
- 退出聊天 = 温柔告别后断开，`end_reason=parent_exit`（与 `away_goodbye` / `session_cap` / `completed` 并列）。

## Considered Options

- **常驻控制台（不默认静默）**：否——自毁「无屏」卖点，真实孩子会看到文字。
- **独立家长设备 / 云端家长端**：否——MVP 无第二设备，且属私有仓 `ccmama-cloud` 范围。
- **默认静默 + 展开**：采纳。

## Consequences

- 孩子屏从「纯静默」变为「默认静默 + 可展开面板」；「无屏」仍是默认体验，卖点保留。
- 需要客户端 ↔ 网关的命令/下发通道：孩子 token 需放开 `can_publish_data`，网关把「孩子原话 + AI 回复」下发给 H5、接收 H5 的命令。
- `AgentProfile` seam 新增一个可选 Protocol（`ParentCommandAware`：`on_parent_level_adjust(delta)` / `on_parent_exit()`），保持 Stub/Echo 的 `isinstance` 兼容。
- 实时显示不新增持久化；会话报告仍按现有口径存 `child_text` / `ai_text`。

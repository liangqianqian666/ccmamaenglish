# 监护人自选音色：6 个 CosyVoice 系统音色，默认龙星

## Status

Accepted（2026-12-19）

## Context

MVP 最初只有单一温和女声（`longyuan_v3`，龙媛）。Sisi 真机试听后觉得该音色「怪怪的」，于是对 `cosyvoice-v3-flash` 官方音色表里支持中英混读的成年女声与童声做了两轮试听（repo 外 `ccmamaenglish-notes/voice_auditions/`），并确认希望让监护人在多个音色间自由选择。

事实：

- CosyVoice 按**输入字符数**计费（`cosyvoice-v3-flash` 1 元/万字符），与选哪个音色无关；6 个音色同属一个模型，多音色不增加成本。
- `rate`（语速）与 `pitch`（音调）独立；现有 L1–L5 语速映射对任何音色都适用。
- 音色选择来自云端 `ccmama-cloud`（私有账号端），网关经 LiveKit room metadata 读取；两个仓库无法共享代码。

## Decision

- 选定 6 个 `cosyvoice-v3-flash` 音色供监护人自选（目录在 `profiles/child_english/voice_config.py`）：
  - **成年女声**：龙应桃 `longyingtao_v3`、龙星 `longxing_v3`（**默认**）、龙婉君 `longwanjun_v3`
  - **童声**：龙杰力豆 `longjielidou_v3`、龙呼呼 `longhuhu_v3`、龙闪闪 `longshanshan_v3`
- 默认音色从 `longyuan_v3` 改为 `longxing_v3`（`config.py:DEFAULT_TTS_VOICE_ID`）；`longyuan_v3` 不在可选清单内。`TTS_VOICE` 仍可覆盖本地默认。
- 音色是 **Child Profile** 的档案级设置：监护人在 `ccmama-cloud` 的 `/account` 档案表单选择（一个下拉框，两个分组），**下次开聊生效**；会话中的 Parent Panel 不提供实时切换。
- 云端把所选音色放进 room metadata 的 `child.voice_id`；网关解析到 `ChildProfileInfo.voice_id` 并构造 `VoiceConfig`。
- 网关用白名单校验音色；空值用默认，未知值（旧数据/篡改）回退默认并记 warning，不拒绝会话。云端表单同样只接受目录内 6 个 id（双端校验）。
- 所有音色共用现有 L1–L5 语速映射（0.65 / 0.75 / 0.8 / 0.9 / 1.0），不为童声单独标定。

## Considered Options

- **继续单一音色 / 只换默认音色**：否——Sisi 明确希望监护人自由选择。
- **网关不做白名单、云端传什么播什么**：否——直调 token API 或坏数据会把不存在的音色送进 TTS；双端校验更稳。
- **云端与网关共享一份音色清单**：仓库分离，无法共享；改为各自维护并写 ADR 记录，两边测试覆盖。
- **会话中在 Parent Panel 实时切换**：本期不做；档案级选择已满足需求，避免复杂化会话状态。
- **童声单独一套语速映射**：本期不做；先共用，真机听感不佳再调。

## Consequences

- `ChildProfileInfo` 新增 `voice_id` 字段（默认空串），旧元数据与测试构造保持兼容；未知值逐字段降级。
- `ccmama-cloud` 的 `children` 表新增 `voice_id` 列（迁移自动补列，旧档案回填 `longxing_v3`）；`/account` 表单增加音色下拉。
- 需同步维护两份 6 音色清单（网关 `voice_config.py` 与云端配置）；新增/下线音色时要同时改两边。
- 计费不变：成本只随对话字符量变化，与可选音色数量无关。

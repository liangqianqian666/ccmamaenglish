# Spec: 跨会话记忆（上次会话摘要 Session Memo）

> 状态：ready-for-agent（设计已对齐，待实现）｜ 关联 ADR：`docs/adr/0001-child-led-conversation-with-level-ceiling.md`、`docs/adr/0004-manual-level-control.md`、`docs/adr/0002-account-and-entitlement-model.md`、`docs/adr/0003-operations-backend-in-private-repo.md`、`docs/adr/0007-selectable-voices.md` ｜ 词汇表：`GLOSSARY.md`（本 spec 新增 Session Memo 词条；沿用 Child Topic / Seed Theme / Conversation Stage / Child Profile / Transcript）

## Problem Statement

孩子每次开聊，AI 英语教练都像第一次见面：

1. **没有关系感**：3–6 岁孩子最吃「你上次跟我说你喜欢恐龙，我们今天接着聊恐龙好不好？」这一套，但现在每次会话开场都用 Seed Theme（活动池）随机冷启动，不区分第一次还是第五次。
2. **缺少连续性**：上次孩子聊过的话题、说过的英文词，这次不会先复习再扩一点（i+1），每次都从零开始。
3. **但不该存原文**：完整对话原文存档价值低、隐私负担重，且与现有「不持久化对话原文」的底线冲突。

需要的是一条**很轻**的跨会话记忆通道：只记「上次大概聊了什么」，不记原话。

## Solution

- **Session Memo（上次会话摘要）**：每场会话结束时，网关从已有会话状态里按规则提取一段很小的摘要——最后的 Child Topic（不含 Seed Theme）+ 最多 5 个孩子说过的英文词——随现有用量上报一起传给 `ccmama-cloud`，云端覆盖写在该 Child Profile 上（只留最近一次）。
- **下次开聊带入**：云端生成 room metadata 时把 `child.memo` 带上；网关解析进 `ChildProfileInfo`，只用在开场问候后的 warm-up 阶段 system prompt 里作为**软提示**（「之前好像聊过 X」）。孩子换话题立刻跟，不粘旧话题；进入 conversation 后不再注入。
- **监护人可见可清空**：成员档案编辑页显示「上次聊过」摘要与更新时间，提供「清空」按钮；成员档案删除时随之消失。
- **守住的边界**：不存孩子原话句子、不存 AI 回复、不存音频、不调用模型生成摘要；难度仍只由监护人手动调（ADR-0004），记忆不改变 Level。

## User Stories

### 孩子 —— 教练记得我

1. 作为孩子，我想要 AI 英语教练在开场时隐约记得我上次聊过什么，以便一开聊就像老朋友继续聊。
2. 作为孩子，我想要我自己说了别的话题时教练马上跟着我走，以便不被上次的话题拽回去。
3. 作为孩子，我想要教练只是「好像记得」而不是拿上次的话考我，以便不觉得被检查。
4. 作为孩子，我想要第一次来（没有上次记录）时教练照常从活动池破冰，以便新孩子体验不变。

### 监护人 —— 可见可控

5. 作为监护人，我想要在成员档案里看到「上次聊过」摘要是哪几个话题和词，以便知道教练会记得什么。
6. 作为监护人，我想要一键清空这个摘要，以便不想要教练带着旧信息开聊时能删掉。
7. 作为监护人，我想要清空后下一场会话不再提旧话题，且这场会话结束时重新生成新的摘要（除非再次清空），以便清空是有效操作。
8. 作为监护人，我想要摘要里不含孩子的原话句子、不含对话全文、不含音频，以便隐私底线不破。
9. 作为监护人，我想要这个摘要在成员档案删除后一起消失，以便不残留孩子的数据。
10. 作为监护人，我想要多人共用一台设备时每个 Child Profile 各自记各自的，以便不串台。

### 运营方 —— 成本与稳定

11. 作为运营方，我想要摘要生成不额外调用任何模型、不增加单场成本，以便这条功能零边际费用。
12. 作为运营方，我想要摘要随用量上报顺带送达，不新增独立接口，以便少一条要维护的通道。
13. 作为运营方，我想要云端记录最近的摘要更新时间，以便排查「上次聊过」是否新鲜。

### 开发者 —— 接缝与兼容

14. 作为开发者，我想要复用 room metadata（`child` 对象）和用量上报（usage record）这两条已有跨仓契约，只各加一个可选字段，以便不新增接口。
15. 作为开发者，我想要旧网关不带 `session_memo` 时云端什么都不做，旧云端收到多余字段也不报错，以便两仓可以分开滚动发布。
16. 作为开发者，我想要 `SessionContext` 对缺失、畸形、超长的 memo 字段逐项丢弃并退化为空，以便坏数据永远不阻止会话开始（与现有 metadata 解析口径一致）。
17. 作为开发者，我想要 memo 只经 `ChildProfileInfo` 进入 Profile（不新增 Profile 构造参数），以便 `AgentProfile` / `StubProfile` / `EchoProfile` 的 `isinstance` 兼容和 seam 不被污染。
18. 作为开发者，我想要网关侧用现有假事件源/固定时钟驱动会话结束，断言用量记录里的 `session_memo`，以便全离线可测。
19. 作为开发者，我想要云端侧经现有 HTTP 路由层测试（用量入库、元数据生成、档案页清空 + CSRF + 归属校验），以便风格与既有测试一致。
20. 作为开发者，我想要新增的 `children` 列沿用启动时 `ALTER TABLE` 自动迁移，以便老库升级不用手工迁移。
21. 作为开发者，我想要 `GLOSSARY.md` 增加 Session Memo 词条，以便命名一致（避免「记忆 / 历史对话 / 聊天记录」等漂移词）。
22. 作为开发者，我想要发布说明写明本次改动了 room metadata 与用量上报两条跨仓契约、需同步 `ccmama-cloud` 到某个 commit，以便账号端不错位。

## Implementation Decisions

### 领域模型（`GLOSSARY.md` 新增词条）

- **Session Memo（上次会话摘要）**：某个 Child Profile 最近一次会话的规则提取小摘要——最后一个 Child Topic 与最多 5 个孩子说过的英文词；不含孩子原话句子、AI 回复或音频。仅作下次开场 warm-up 的软提示。
  _Avoid_: 记忆、历史对话、聊天记录、对话存档

### 摘要内容与提取（网关）

- **提取时机**：会话结束上报用量时，从 `ChildEnglishProfile` 的已有状态提取（不新增模型调用）：
  - `topics`：最后一个 Child Topic（**不含** Seed Theme；本场没出现 Child Topic 则为空列表）。
  - `words`：孩子 FLUENT 轮次英文转写里的小写英文词，去重，最多 5 个（复用报告词汇口径的正则提取思路）。
- 形状（JSON，两处契约同一形状）：

```
{"topics": ["dinosaur"], "words": ["cat", "dog"]}
```

- 上限：`topics` 最多 1 项、`words` 最多 5 项，每项截断到 32 字符；为空时不上报（不发送 `session_memo` 字段或发送 `null`）。
- 提取文件分层：提取逻辑与 Prompt 注入逻辑分开（避免把摘要规则和编排器混在一起），由现有 Profile 编排器在需要时调用。

### 跨仓契约（两处各加一个可选字段，向后兼容）

1. **room metadata（云端 → 网关）**：`child` 对象新增可选 `memo` 字段，形如 `{"topics": [...], "words": [...]}`；云端读取 Child Profile 上的最新摘要填入；没有则不填或填 `null`。
2. **usage record（网关 → 云端）**：用量上报新增可选 `session_memo` 字段，形状同上；云端只在该 `child_profile_id` 归属该账号时写入。

两仓发布顺序容忍：旧网关不发该字段 → 云端跳过写入；旧云端遇到未知字段 → 忽略（payload 校验模型需容忍额外字段）；旧网关解析 metadata 时忽略未知键（现状即如此）。

### 云端存储与展示（`ccmama-cloud`，私有仓）

- `children` 表新增两列（启动时自动迁移，沿用现有 `_migrate_*` 模式）：`last_memo TEXT NULL`（JSON 字符串）、`last_memo_at REAL NULL`（会话结束时间）。
- 用量入库时：若 payload 带合法 `session_memo`，覆盖写 `last_memo` 并更新 `last_memo_at`；畸形/超长字段截断或丢弃，不失败入库。
- 生成会话 room metadata 时：把 `last_memo` 解析后填入 `child.memo`。
- 成员档案编辑页：显示「上次聊过」——话题（若有）与词列表、以及上次时间；无摘要时显示「暂无」；提供「清空」按钮。
- 清空路由：登录 + CSRF + 归属校验（非本人 → 404）；清空置 `last_memo = NULL`、`last_memo_at = NULL`；返回档案页。
- 成员档案删除时随行删除（`children` 行本身删除，无残留）。

### 消费（网关 Profile）

- `ChildProfileInfo` 新增字段 `memo`（结构化：话题 + 词，可为空）；`SessionContext.from_metadata` 解析 `child.memo`，畸形逐项丢弃。
- Prompt 注入只发生在 **warm-up** 阶段（开场问候后的前两轮）：追加一句软提示，措辞为不确定口吻（「你好像记得上次聊过 …，如果孩子愿意可以轻提一下；孩子换话题就跟随」）。开场问候模板不变，conversation 阶段的 prompt 不带摘要。
- 与 ADR-0001 一致：摘要只是软提示，**永不覆盖 Child Topic 决策**，孩子提出新话题后立即跟随；不因摘要改变 Level / mode / guard_mode。
- 摘要为空（本地模式、首次、已清空、解析失败）时，prompt 与现在完全一致。

## Testing Decisions

- **什么算好测试**：只断言可观察的外部行为——wire 字段、prompt 文本包含/不包含摘要句、云端库里的列值、页面显示与清空结果；不测私有函数细节。
- **网关侧**（现有 fake 体系：`FakeEngine` / `FixedClock` 等 `tests/support/fakes.py`，全离线）：
  - `SessionContext.from_metadata`：解析 `child.memo`；缺失、非对象、超长、非字符串条目逐项丢弃且不抛错。
  - `ChildEnglishProfile`：带 memo 时 warm-up 阶段 `TurnInstruction.system_prompt` 含软提示、开场问候/对话阶段 prompt 不含；无 memo 时 prompt 与现状逐字节一致；有 Child Topic 时新话题仍被跟随（不回归）。
  - 用量记录构造：会话结束 `UsageRecord` 含 `session_memo`（话题 + 词符合提取规则、上限生效）；无 Child Topic / 无词时不带或为 `null`。
  - 跨仓边界守护测试（`test_gateway_boundary.py` 同风格）：网关仍不 import 具体 Profile 以外的新依赖方向不被破坏。
- **云端侧**（现有 `CsrfTestClient` 路线层测试）：
  - 用量入库带 `session_memo` → `children.last_memo` / `last_memo_at` 被覆盖写入；不带/畸形 → 不写入也不 400；重复 `session_id` 不重复写。
  - 会话元数据生成 → `child.memo` 出现且与库一致；无摘要时不带。
  - 档案页显示摘要；清空 POST（CSRF、非本人 404、匿名 303 登录）后显示「暂无」，下一场会话元数据不再带 memo。
  - 老库迁移：无 `last_memo` 列的旧库启动后自动补列。
- **回归**：两仓现有测试全绿；`tests/test_h5_demo.py` 不受影响（H5 零改动）。

## Out of Scope

- 保存完整对话原文 / Transcript 全文 / 音频，或让监护人回看历史逐字稿。
- 用模型生成自然语言摘要（本 spec 只用规则提取）。
- 跨会话学习档案、词汇掌握度、进度曲线；跨会话 Level（难度仍由监护人手动调，ADR-0004）。
- 免费游戏站深链把孩子练过的词带回（`?words=`，另一条 TODO）。
- 多设备/多孩子同设备的声音识别或身份识别（记忆按 Child Profile 隔离，`device_id` 不参与）。
- 对现有 H5 静默屏、监督面板、转写显示的任何改动。

## Further Notes

- **隐私口径**：只存规则提取的话题与最多 5 个英文词，不含孩子原话句子、AI 回复或音频；与 `specs/0006` 的「系统不自动存储或上报孩子转写/音频」底线一致，不违背。
- **ASR 误识别风险**：摘要可能记错（如把 dog 听成 duck）。因此 prompt 必须用不确定口吻、只作软提示；监护人可随时清空。
- **跨仓发布**：本次改动 room metadata（`child.memo`）与用量上报（`session_memo`）两条跨仓契约，发布说明须写明账号端 `ccmama-cloud` 需同步到的 commit（与 `CLAUDE.md` 的跨仓契约说明一致）。
- **为什么现在做**：产品判断为「有必要做」——关系感与回访意愿（Engagement 是首要成功标准）是最直接收益；实现零模型成本、只加一个字段，与 MVP 只做必要项的取舍相容。

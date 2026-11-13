# 实现级待定项清单：家长报告字段 + CosyVoice 音色/语速表

> 状态：可执行清单 ｜ 模式：纯本地开发（无外部 tracker）
> 关联：`ARCHITECTURE.md` §7 ｜ `specs/0001-base-skeleton.md`

## 使用说明
- 每个 `- [ ]` 是一条可勾选的执行项。
- 标签：`[决策]` 需定一个值并回填；`[查证]` 需查 API 文档/实测后回填；`[实现]` 编码落地。
- 完成后把结果回填到对应表格/字段，再勾选。

---

## Part A · 家长报告结构化字段

目标：把家长在会话结束后看到的报告字段固化下来，后续家长后台 UI 直接映射这份结构。

### A1. 字段 schema（目标结构）

**A1.1 会话元数据 `session`**

| 字段 | 类型 | 说明 |
|---|---|---|
| session_id | string | 会话唯一标识 |
| child_id | string | 孩子标识（MVP 单孩子可写死） |
| started_at / ended_at | ISO8601 | 起止时间 |
| duration_seconds | int | 会话时长 |
| initial_level / final_level | int 1–5 | 起始 / 结束 Level |
| suggested_action | enum | `keep` / `suggest_downgrade` |
| suggested_level | int \| null | 建议降到的 Level（仅 downgrade 时非空） |

**A1.2 聚合指标 `metrics`**

| 字段 | 类型 | 说明 |
|---|---|---|
| total_turns | int | 孩子总轮次 |
| fluent_count | int | 英文对答如流次数 |
| chinese_fluent_count | int | 中文流利（部分成功）次数 |
| help_request_count | int | 中文求助词次数 |
| stuck_count | int | 判定卡壳次数（求助 + 连续静默） |
| scaffold_count | int | 支架触发次数 |
| avg_response_latency_ms | int | 平均首响延迟 |
| silence_total_ms | int | 累计静默时长 |
| vocab_unique | int | 孩子说出的唯一英文词数 |
| vocab_target_hit | int | 命中当前 Level 词汇池的目标词数 |
| level_change_events | list | 见 A1.3 |

**A1.3 Level 变化事件 `level_change_events[]`**

| 字段 | 类型 | 说明 |
|---|---|---|
| at | ISO8601 | 发生时间 |
| from / to | int 1–5 | 旧 → 新 Level |
| reason | enum | `auto_upgrade` / `parent_downgrade` |

**A1.4 轮次明细 `turns[]`（MVP 可截断）**

| 字段 | 类型 | 说明 |
|---|---|---|
| seq | int | 轮次序号 |
| child_text | string | 孩子转写 |
| child_signal | enum | `fluent` / `partial_success` / `help` / `stuck` / `silence` |
| ai_text | string | AI 转写 |
| ai_mode | enum | `immersion` / `scaffolding` |
| ai_level | int 1–5 | 该轮 Level |
| is_stuck_highlight | bool | 是否卡壳高亮 |

**A1.5 家长降级确认 `parent_action`**

| 字段 | 类型 | 说明 |
|---|---|---|
| suggested_action | enum | 承接 A1.1 |
| parent_decision | enum \| null | `downgrade` / `keep`（家长选择后回填） |
| applied_at | ISO8601 \| null | 家长操作时间 |

> 存储约束（重申）：只存上述文本 + 指标，**不存原始音频**。

### A2. 执行清单

- [ ] `[决策]` 定 `suggested_action` 触发规则。默认：`stuck_count / max(total_turns, 1) ≥ 0.4` 且 `total_turns ≥ 10` → 建议降 1 级（下限 L1）；否则 `keep`。（编码时校准阈值）
- [ ] `[决策]` 定轮次明细 `turns[]` 存储策略：MVP 全量存 / 只存卡壳高亮轮 / 只存聚合。默认：**全量存**（数据量小）。
- [ ] `[决策]` 定词汇统计口径：从孩子转写提取英文词（按空格/标点分词，过滤非字母），去重得 `vocab_unique`；与当前 Level 词汇池取交集得 `vocab_target_hit`。
- [ ] `[实现]` 把 A1 schema 落地为可序列化 JSON（Profile 状态 + 会话快照共用）。
- [ ] `[实现]` 会话收尾时聚合生成这份报告，作为"家长报告"的唯一数据源。

---

## Part B · CosyVoice 音色与语速参数表

目标：确定唯一音色 `voice_id` 与 Level→语速映射表，写入 Profile 配置。

### B1. 语速映射表（目标档位，ADR 已锁定）

| Level | 目标语速 | CosyVoice 实际参数（待换算） |
|---|---|---|
| L1 | 0.6–0.7x | `[查证]` |
| L2 | 0.7–0.8x | `[查证]` |
| L3 | 0.8x | `[查证]` |
| L4 | 0.9x | `[查证]` |
| L5 | 1.0x | `[查证]` |

> ADR 里的 0.6–1.0x 是"目标倍率"，需换算成 CosyVoice 实际的 speed 参数取值。

### B2. 音色选定标准

- 温和、亲切的**成年女性**音色（"CC 妈妈"）。
- **中英混读自然**（英文教学 + 中文底衬都要自然，不能夹生）。
- 对幼儿说话有亲和感、不机械。

### B3. 执行清单

- [ ] `[查证]` 查 CosyVoice API 确认：语速参数类型/范围（倍率 0.5–2.0 还是百分比 1–100）。
- [ ] `[决策]` 建立 Level→speed 映射：把 B1 的 0.6–1.0x 换算成实际参数值，回填 B1 表。
- [ ] `[查证]` 枚举 CosyVoice 预置音色，按 B2 标准试听，筛出 3 个候选。
- [ ] `[查证]` 用一段**中英混读测试句**（如 "Red apple! 红色的苹果。"）对比候选音色，选定 `voice_id`。
- [ ] `[实现]` 把 `voice_id` + 语速映射表写入 `ChildEnglishProfile` 配置。
- [ ] `[实现]` 用测试句逐级听测 L1–L5 语速，微调映射。

---

## 附 · 其他实现级待定项（另开，不在本清单）

1. 自纠重写那步的阈值 / 提示词细节。
2. Doubao `speech_text_buffer.replacement` 机制是否启用（可选优化）。

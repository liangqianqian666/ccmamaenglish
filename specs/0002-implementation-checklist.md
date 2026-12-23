# 实现级待定项清单：会话报告字段 + CosyVoice 音色/语速表

> 状态：可执行清单 ｜ 模式：纯本地开发（无外部 tracker）
> 关联：`ARCHITECTURE.md` §7 ｜ `specs/0001-base-skeleton.md`

## 使用说明
- 每个 `- [ ]` 是一条可勾选的执行项。
- 标签：`[决策]` 需定一个值并回填；`[查证]` 需查 API 文档/实测后回填；`[实现]` 编码落地。
- 完成后把结果回填到对应表格/字段，再勾选。

---

## Part A · 会话报告结构化字段

目标：把监护人在会话结束后看到的报告字段固化下来，后续账号后台 UI 直接映射这份结构。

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

**A1.5 监护人降级确认 `parent_action`**

| 字段 | 类型 | 说明 |
|---|---|---|
| suggested_action | enum | 承接 A1.1 |
| parent_decision | enum \| null | `downgrade` / `keep`（监护人选择后回填） |
| applied_at | ISO8601 \| null | 监护人操作时间 |

> 存储约束（重申）：只存上述文本 + 指标，**不存原始音频**。

### A2. 执行清单

- [x] `[决策]` 定 `suggested_action` 触发规则。默认：`stuck_count / max(total_turns, 1) ≥ 0.4` 且 `total_turns ≥ 10` → 建议降 1 级（下限 L1）；否则 `keep`。（编码时校准阈值）
  - 结论（票 11）：维持 `0.4` / `10` 两个默认值；`stuck_count` 含求助轮、低置信度轮与连续静默判卡壳；两者由 `profiles/child_english/report.py` 的 `ReportConfig(downgrade_stuck_ratio, downgrade_min_turns)` 配置。L1 仍然可以给出 `suggest_downgrade`，但 `suggested_level` 夹在 L1。
- [x] `[决策]` 定轮次明细 `turns[]` 存储策略：MVP 全量存 / 只存卡壳高亮轮 / 只存聚合。默认：**全量存**（数据量小）。
  - 结论（票 11）：**MVP 全量存**，每轮保存 `seq / child_text / child_signal / ai_text / ai_mode / ai_level / is_stuck_highlight`；分类器的 `pending` 在报告中映射为 `silence`，`help`/`stuck` 轮标记 `is_stuck_highlight=true`。AI 文本由网关 `conversation_item_added` 事件经 `on_assistant_utterance` 回填并与此前孩子轮配对。
- [x] `[决策]` 定词汇统计口径：从孩子转写提取英文词（按空格/标点分词，过滤非字母），去重得 `vocab_unique`；与当前 Level 词汇池取交集得 `vocab_target_hit`。
  - 结论（票 11）：对孩子全部轮次转写用正则 `[A-Za-z]+` 提取、小写、集合去重得 `vocab_unique`；与**最终 Level** 的约束卡词汇池（同样小写）取交集计数得 `vocab_target_hit`。中文与标点不计入。
- [x] `[实现]` 把 A1 schema 落地为可序列化 JSON（Profile 状态 + 会话快照共用）。
  - 落地在 `profiles/child_english/report.py`（`build_parent_report` + `ReportConfig`）与 `ChildEnglishProfile.dump_state()` / `load_state()`；`json.dumps` 可直接序列化并往返继续会话。
- [x] `[实现]` 会话收尾时聚合生成这份报告，作为"会话报告"的唯一数据源。
  - `ChildEnglishProfile.build_parent_report()` 在 `on_session_end`（幂等）之后生成唯一快照；网关 `GatewayAgent.end_profile_session()` 恰好触发一次，并在配置 `CC_REPORT_PATH` / `CC_REPORT_DIR` 时落盘，默认仅日志。

---

## Part B · CosyVoice 音色与语速参数表

目标：确定唯一音色 `voice_id` 与 Level→语速映射表，写入 Profile 配置。

### B1. 语速映射表（目标档位，ADR 已锁定）

| Level | 目标语速 | CosyVoice 实际参数（已换算） |
|---|---|---|
| L1 | 0.6–0.7x | `rate=0.65`（区间中点） |
| L2 | 0.7–0.8x | `rate=0.75`（区间中点） |
| L3 | 0.8x | `rate=0.8` |
| L4 | 0.9x | `rate=0.9` |
| L5 | 1.0x | `rate=1.0` |

> ADR 里的 0.6–1.0x 是"目标倍率"。CosyVoice 的 `rate` 本身就是倍率（float，默认 `1.0`，范围 `[0.5, 2.0]`），所以目标倍率可直接作为参数值，无需换算系数。API 下限 `0.5` 低于 L1 目标，设计可达。
>
> **音色定稿（2026-12-19，Sisi 试听选定，ADR-0007）：** 监护人可在 Child Profile 自选 6 个 `cosyvoice-v3-flash` 音色——成年女声 `longyingtao_v3`（龙应桃）/ `longxing_v3`（龙星，**默认**）/ `longwanjun_v3`（龙婉君），童声 `longjielidou_v3`（龙杰力豆）/ `longhuhu_v3`（龙呼呼）/ `longshanshan_v3`（龙闪闪）。同模型按字符计费，多音色不增加成本。试听 WAV 在 repo 外的 `ccmamaenglish-notes/voice_auditions/`。`DEFAULT_VOICE_ID` 是唯一默认来源，目录在 `voice_config.py`。

### B2. 音色选定标准

- 温和、亲切的**成年女性**音色（"CC 妈妈"）。
- **中英混读自然**（英文教学 + 中文底衬都要自然，不能夹生）。
- 对幼儿说话有亲和感、不机械。

### B3. 执行清单

- [x] `[查证]` 查 CosyVoice API 确认：语速参数类型/范围（倍率 0.5–2.0 还是百分比 1–100）。
  - 结论：WebSocket / HTTP / Python SDK 均为 `rate` float **倍率**，默认 `1.0`，范围 `[0.5, 2.0]`；插件 `speech_rate` 是死字段，不发送。
- [x] `[决策]` 建立 Level→speed 映射：把 B1 的 0.6–1.0x 换算成实际参数值，回填 B1 表。
  - 结论：`0.65 / 0.75 / 0.8 / 0.9 / 1.0`，直接作为 `rate`；与约束卡速度一致。
- [x] `[查证]` 枚举 CosyVoice 预置音色，按 B2 标准试听，筛出 3 个候选。
  - 完成（2026-12-19）：从 `cosyvoice-v3-flash` 官方列表筛出 11 个中文+英文音色试听，Sisi 选定 3 个成年女声 + 3 个童声（见 B1 定稿）。
- [x] `[查证]` 用一段**中英混读测试句**对比候选音色，选定 `voice_id`。
  - **[人工]** 已由 Sisi 亲耳选定：默认 `longxing_v3`（龙星）；童声默认 `longshanshan_v3`（龙闪闪）。试听 WAV 在 `ccmamaenglish-notes/voice_auditions/round2/` 与 `round3/`。
- [x] `[实现]` 把 `voice_id` + 语速映射表写入 `ChildEnglishProfile` 配置。
  - 落在 `profiles/child_english/voice_config.py`：`DEFAULT_VOICE_ID` + `CALIBRATED_SPEED_BY_LEVEL`。
- [ ] `[实现]` 用测试句逐级听测 L1–L5 语速，微调映射。
  - **[人工]** 选定音色的 L1（0.65x）与 L5（1.0x）测试句 WAV 已生成；逐级人工听测待 Sisi。

---

## 附 · 其他实现级待定项（另开，不在本清单）

1. 自纠重写那步的阈值 / 提示词细节。
2. Doubao `speech_text_buffer.replacement` 机制是否启用（可选优化）。

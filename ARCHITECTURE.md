# CCmamaEnglish 架构设计文档（ADR）

> 版本：MVP v1 ｜ 日期：2026-11-13 ｜ 状态：已对齐，待分票实现
> 定位：无屏儿童实时英语语音教练 MVP，同时是后续所有实时语音产品的共用底座（底座 B）。

---

## 1. 产品定位

- **CCmamaEnglish**：以独立开发者 Sisi 缩写 "CC" 命名，主打像温和、懂教育的 "CC 妈妈" 一样的 AI 英语教练。
- **目标用户**：3–6 岁幼儿（核心 5–6 岁大班）。
- **无屏护眼**：纯音频、低延迟实时交互。孩子端为**静默屏**——H5 页面只放开始/暂停按钮 + 静止画面，手机扣过来当音箱，不显示对话文字。
- **核心体验**：**孩子主导话题 + AI 跟随**；活动池仅作冷启动 / 破冰。

---

## 2. 教育学闭环

### 2.1 动态难度自适应（i+1）

- **Level 1–5**，**四维硬控**：词汇池、句型模板、语速、句长。
- 句长**不逐句数字硬限**（否则 AI 会说电报腔），而是靠"**句型模板 + 词汇池**"通过 system prompt 自然引导；网关只做**软校验观测**，不强行改写孩子的对话回复（避免把温暖回复替换成课文句）。
- **初始 Level 按年龄映射**（3→L1、4→L1/L2、5→L2、6→L2/L3），监护人在监督面板实时微调。

#### L1–L5 约束卡（默认）

| Level | 句型模板（槽位模式） | 词汇池 | 语速 | 期望应答 |
|---|---|---|---|---|
| L1 | `It's a [n].` / `Is it [颜色/大小]?` / `Do you like [n]?` | 基础名词/颜色/大小 | 0.6–0.7x | 单词/短语 |
| L2 | + `I see a [n].` / `[动物] says ...` | 动物/水果/身体 | 0.7–0.8x | 短语 |
| L3 | + `Where is the [n]?` / `Who is [n]?` | 动作/方位 | 0.8x | 短句完整回答 |
| L4 | + `... and ...` / `I like [n] because ...` | 时间/心情 | 0.9x | 完整句 + 扩展 |
| L5 | + 过去/将来时 / 连续问答 | 词汇放宽 | 1.0x | 连续 2–3 句小对话 |

> 模式库与词汇池均为 `Agent_Profile` 内的**数据/配置**，后续增删不改代码。

### 2.2 状态机信号

- **难度由手动控制**：Level 只通过监督面板的「难度+ / 难度-」调整，会话中实时生效；对答如流不再自动升级（ADR-0004）。
- **卡壳 → 不自动降级**：系统不因卡壳自动降级，也不在事后建议降级；由监护人自行判断、手动调级（ADR-0004）。
- 信号三路融合（**ASR 文本 + 置信度 + 时间**）：

| 信号 | 分类 |
|---|---|
| 英文应答（非空、非填充词、置信度可接受） | 对答如流 |
| 中文流利应答（听懂未产出英文） | 部分成功 → 下一轮一次性温柔引出英文 |
| 中文求助词（"我不知道/帮我"） | 卡壳 |
| 单次静默 | pending |
| 连续 N 次静默 / 长首响延迟 / 低置信度 | 卡壳 |
| 纯填充词（um/uh/hmm/ah/oh）或纯空白 | pending（不算对答如流） |

- **正确性口径（诚实说明）**：无音频分类器**无法判断语义正确性**。`FLUENT` 只是近似——
  英文转写非空、非填充词、且 ASR 置信度不低于阈值；它不等于"答案语义正确"。本切片不引入
  LLM judge，语义正确性留给后续评估/人工。
- **部分成功引导**：分类为 `PARTIAL_SUCCESS` 后，**下一轮** `TurnInstruction.system_prompt`
  追加一条与该 Level 匹配的提示（先肯定孩子听懂了，再温柔邀请用英文说出同样内容，L1 一个
  单词 … L5 两三句）。它一次性出现，不升级支架阶梯、不改变 Level、不计入卡壳。

### 2.3 双模态 + 三级阶梯

- **沉浸模式**：全英文启发（同义词 / 二选一 / 放慢语速）。
- **支架模式**：英文示范 + 极短中文底衬（避免生硬直译）。
- **阶梯**：① 沉浸启发 → ② 支架 → ③ 抛新话题/活动重置（或温柔收尾）。
- ⚠️ 阶梯③ **不能**"持续降低语言难度"——那等于变相降级，与"监护人决定降级"冲突。

### 2.4 会话生命周期

开场问候 → 循环对话 → **长静默自动温柔收尾** → 生成会话报告。

- **先寒暄，后对话**：开场与前 1–2 轮是 warm-up（`guard_mode=off`）——先温暖回应 Hello / 寒暄，不背句型、不逼问过去；之后进入 conversation（`guard_mode=off`），始终跟随孩子，Level Ceiling 只由 prompt 控制。寒暄轮随时临时回到 warm-up 语气。
- **Child Topic vs Seed Theme**：Child Topic 是孩子显式引入的粘性话题，颜色/大小/时间等细节不覆盖；Seed Theme 是活动池兜底主题，只在没有 Child Topic 或长时间沉默需要重抛时出现。有 Child Topic 时不得用 Seed Theme 覆盖。
- **跟着孩子走**：prompt 明确要求先回应孩子刚说的内容、孩子换话题就跟随、不重复已经问过的问题；孩子说 "I don't know" 时给选项或示范，而不是重复追问。Level 不要求每轮命中句型，只作为用词/句长/语速的上限。
- **防复读**：网关对同一回复按句去重，相同句子最多合成一次；所有 `guard_mode` 都生效。
- **阈值分层**：卡壳静默 2–3s 触发支架；走开静默 ≥90s 先询问一次，再等 30s 无回应才告别收尾（Silence Auto-End，均可用环境变量覆盖）。避免把"思考"误判成"离开"。
- **两条静默 seam**：
  - `observe_silence(时长)`：语音起始 gap / 框架 `away` 事件；只做分类、累计**真实**静默、
    记录 stuck/ladder 意图，**永不**主动说话、换话题、告别或结束会话。
  - `on_silence(时长)`：网关 2.5s/90s 定时器专用（away 检查点后有 30s grace 窗口）；返回 `TurnInstruction` 时网关**总是**执行
    （说 `proactive_text`，`end_session` 时结束）。定时检查点**不计入**静默总时长。

---

## 3. 底座 B 架构

### 3.1 语音管线（链式）

```
Silero VAD 断句 → ASR(Paraformer) → LLM(Qwen) → 校验/重写 → TTS(CosyVoice)
                                （全流式，目标 TTFT < 800ms）
```

- **选链式而非端到端 omni** 的原因：omni 实时 API（Qwen-Omni / Doubao）无法对生成文本做语法/词数硬约束，无法可靠实现 i+1。

### 3.2 框架与供应商

- **框架**：LiveKit Agents（WebRTC 建连、轮次判定、Barge-in、TTFT 指标开箱即用）。
- **供应商**：阿里云全家桶 —— Paraformer(ASR) + Qwen(LLM) + CosyVoice(TTS)，单一账单、一个插件。
- **Barge-in**：全双工 + 保守打断（VAD + 极短 ASR 确认，避免幼儿环境的误触发）。
- **音色**：`cosyvoice-v3-flash` 6 个系统音色（3 成年女声 + 3 童声），监护人按 Child Profile 选择，默认龙星 `longxing_v3`；音色目录与语速映射表进 Profile 配置（ADR-0007）。

### 3.3 Seam：底座 B ↔ Agent_Profile（核心卖点）

- **耦合形态**：进程内插件 + 显式接口（**依赖反转**）。
- **接口契约**：事件进 / 指令出。

```
网关 → Profile（事件）：
  on_utterance(转写, 置信度, 起止时间) / observe_silence(时长) / on_silence(时长) / on_barge_in()
  on_turn_end() / on_session_start() / on_session_end()
  on_assistant_utterance(回复文本) / record_response_latency(首响毫秒)

Profile → 网关（指令）：
  { system_prompt, voice:{音色ID, 语速, 音调}, level, mode(沉浸/支架), 话题hint,
    guard_mode(off/soft/strict) }
```

- **原则**：网关只依赖 `AgentProfile` 抽象接口，**永不 import 具体业务类**；换 Profile = 换一个实现该接口的模块 + 一份配置，网关零改动。
- **可选能力 Protocol**（`profiles/base.py`，**不并入 `AgentProfile`**，保持 Stub/Echo 的 `isinstance` 兼容）：
  - `SessionCapAware.on_session_cap()`：Session Cap 到时返回告别指令；未实现则网关静默结束（`end_reason=session_cap`）。
  - `SessionCapWarningAware.on_session_cap_warning()`：Session Cap 前 30 秒返回语音收尾预告（不结束会话，到点仍走告别）；未实现或上限本身 ≤30 秒时不预告，直接告别。
  - `SessionIdentity.session_id`：会话标识，写入 Usage Record / 报告。
  - `ParentReportAware.build_parent_report()`：会话结束生成会话报告。
  - `ParentCommandAware.on_parent_level_adjust(delta)` / `on_parent_exit()`：进度面板的实时指令（手动 ± 难度、温柔告别退出，`end_reason=parent_exit`）；未实现则命令被忽略（ADR-0004/0005）。
  - `InteractionQualityAware.on_false_interruption()` / `record_barge_in_response(latency_ms)`：记住被打断自然度信号（False Interruption 次数与真打断响应毫秒）；未实现则两类信号只进网关日志（ADR-0008）。
  - 构造期接收孩子上下文：工厂函数声明 `child_profile` 关键字参数即生效，`load_profile` 用 `inspect.signature` 探测（可调用对象的关键字参数无法在运行时安全探测，故保留签名检查并在此写明约定）。
- Profile 状态**可序列化**（JSON），供会话报告 / 后台同步。

---

## 4. 客户端

- **孩子端**：Mobile H5 默认静默屏，**扫码 → 系统浏览器**（绕开微信内置浏览器的 WebRTC/麦克风限制）。默认不显示对话文字；监护人可展开监督面板查看转写、手动调难度、退出聊天（ADR-0005）。
- **账号端**：孩子屏上的监督面板（实时转写 + 手动难度 + 退出）；Web 后台（结构化报告），预留注册/计费/监控/屏幕接口。

---

## 5. 数据与合规

- 只存**转写文本 + 信号指标**（卡壳次数 / 静默时长 / Level 变化 / 词汇统计），**不存原始音频**。
- **Agent 侧音频录制默认关闭**：`AgentSession.start(record=RecordingOptions(audio=False))`，保留 traces / logs / transcript。原因：macOS 上 RecorderIO 编码线程曾在 child 音频流接入时触发 `liblivekit_ffi` SIGSEGV；关闭它同时满足“不存原始音频”。

---

## 6. MVP 边界

- **验收**：一条 5 分钟 Demo（低延迟 + 手动难度调节 + 至少一次支架触发 + 底座/插件解耦清晰可见）。
- **活动池**（4 个，冷启动/破冰用）：水果/颜色、动物与叫声、数数、唱歌/韵律接龙。
- **Demo 录像加字幕**（帮面试官理解），产品本身孩子屏保持静默。

---

## 7. 实现级待定项（写代码时定）

1. **已定（票 11；ADR-0004 修订）——会话报告精确字段：**
   - 顶层固定四块：`session` / `metrics` / `level_change_events` / `turns`；全部 JSON 可序列化，只含文本与指标，**不含音频**。事后降级建议（`suggested_action` / `suggested_level` / `parent_action`）已由 ADR-0004 删除——难度由监护人在监督面板实时手动调整。
   - `session`：`session_id`、`child_id`（MVP 单孩子可配置）、`started_at`/`ended_at`（ISO8601 UTC）、`duration_seconds`、`initial_level`/`final_level`。
   - `metrics`：`total_turns`、`fluent_count`、`chinese_fluent_count`、`help_request_count`、`stuck_count`、`scaffold_count`、`avg_response_latency_ms`（无样本时为 0）、`silence_total_ms`（**只累计 `observe_silence` 的真实 gap**；网关 2.5s/90s 定时检查点不计入，避免 60s 缺席报成 62.5s）、`vocab_unique`、`vocab_target_hit`、`level_change_events`、`false_interruption_count`、`barge_in_count`、`avg_barge_in_response_ms`（无样本时为 0）。
   - `level_change_events[]`：`at`（ISO8601）、`from`/`to`（1–5）、`reason`（`parent_adjust`）。
   - `turns[]`（MVP 全量存）：`seq`、`child_text`、`child_signal`（`fluent` / `partial_success` / `help` / `stuck` / `silence`，分类器 `pending` 映射为 `silence`）、`ai_text`、`ai_mode`（`immersion` / `scaffolding`）、`ai_level`（1–5）、`is_stuck_highlight`。`ai_text` **只配对 `on_turn_end` 之后的第一条 assistant 回复**；问候/支架/重抛/告别等主动语音与额外 assistant 消息不追加到孩子轮次。
   - 词汇口径：孩子转写按正则 `[A-Za-z]+` 提取、小写去重得 `vocab_unique`；与最终 Level 词汇池交集得 `vocab_target_hit`。
   - 状态：`ChildEnglishProfile.dump_state()` / `load_state()` 可 JSON 往返并继续同一会话；报告在 `on_session_end` 后由 `build_parent_report()` 一次生成。网关仅在 `CC_REPORT_PATH` 或 `CC_REPORT_DIR` 配置时落盘，默认仅日志、不写入仓库。
2. CosyVoice 具体音色 ID + 语速映射表。**已定（ADR-0007，2026-12-19）**：默认音色龙星 `longxing_v3` 定义在 `src/ccmamaenglish/config.py:DEFAULT_TTS_VOICE_ID`（`TTS_VOICE` 可覆盖）；6 个可选音色目录与 L1–L5 速度映射在 `voice_config.py`，监护人在云端 Child Profile 选择，经 room metadata 的 `child.voice_id` 传入；未知/空值回退默认。Sisi 已完成试听定稿。
3. **已定（票 07）——自纠重写阈值 / 提示词：**
   - **四维校验**：① 句型——句子须完整匹配约束卡的某个槽位模式（`[n]` 等槽位匹配 1–3 个词，`...` 为开放尾）；② 词汇池——内容词须命中该级词汇池，允许简单复数 / 过去式 / `-ing` 变形；冠词、代词、be/do 等功能词及句型骨架词放行；③ 机械重复——相邻同词直接判越界（如 `I went to yesterday yesterday.`：槽位虽填了池内词，但听起来像口吃）；④ 句长——**软边界**：`max_sentence_length + 2` 词才判越界，不做逐句数字截断（避免电报腔）。
   - **线上不重写（off）**：`ChildEnglishProfile` 的 warm-up 与 conversation 都使用 `guard_mode=off`——回复原样进入 TTS，只做整句去重。真机验证表明强行重写会把 LLM 生成的温暖回复替换成固定句型，造成"背书 + 循环提问"；语言难度改由 prompt 的 Level Ceiling 引导。
   - **legacy soft/strict（仅离线实验）**：`soft` 记录四维校验结果但不改写；`strict` 保留"至多一次异步重写 + `fallback_utterances` 轮换"路径。线上 Profile 都不启用。
   - **指标**：每轮日志记录 `mode` / `sentences` / `noncompliant` / `rewrites` / `fallbacks` / `rewrite_latency_ms`；线上模式下 `rewrites` 与 `fallbacks` 恒为 0，`noncompliant` 只作诊断，不代表失败。
   - **按阶段授权**：warm-up / conversation 以及所有寒暄轮都用 `off`（只做整句去重）；`soft`/`strict` 仅供离线实验。
4. Doubao `speech_text_buffer.replacement` 机制是否启用（可选优化）。

---

## 8. 决策索引

| # | 决策 | 结论 |
|---|---|---|
| 1 | 目标年龄 | 3–6 岁（核心 5–6） |
| 2 | 语音管线 | 链式 ASR→LLM→TTS |
| 3 | 会话形态 | 音频-led 活动 + 孩子主导 |
| 4 | MVP 验收 | 5 分钟 Demo |
| 5 | 难度信号 | 手动调级（ADR-0004） |
| 6 | 卡壳阶梯 | 三级（①启发 ②支架 ③重置） |
| 7 | 硬控维度 | 四维（词汇/句型/语速/句长） |
| 8 | 句长控制 | 句型模板 + prompt 引导 + 软校验观测 |
| 9 | 中文应答 | 流利=部分成功，求助=卡壳 |
| 10 | 初始 Level | 按年龄映射 |
| 11 | 会话结束 | 长静默自动收尾 |
| 12 | Barge-in | 全双工 + 保守打断 |
| 13 | 数据存储 | 转写+指标，不存音频 |
| 14 | 音色 | 监护人自选 6 个音色（3 成年女声 + 3 童声），默认龙星 |
| 15 | 框架 | LiveKit Agents |
| 16 | 供应商 | 阿里云全家桶 |
| 17 | Seam | 进程内插件 + 依赖反转 |
| 18 | 客户端 | H5 扫码 + 进度面板 + 账号后台（ADR-0005） |
| 19 | 屏幕 | 孩子屏默认静默 + 进度面板（ADR-0005） |
| 20 | 活动池 | 4 个（冷启动兜底） |

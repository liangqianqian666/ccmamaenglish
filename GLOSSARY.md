# CCmamaEnglish

CCmamaEnglish 是一个面向 3–6 岁儿童的无屏英语语音教练。本词汇表固定其对话与难度模型中的核心概念。

## Language

**Level**：
某个阶段允许的语言难度上限——词汇可以多难、句子可以多长、语速可以多快。
_Avoid_: 教学目标, 句型清单, difficulty target

**Level Ceiling**：
由 Level 决定的复杂度上限；教练可以说得更简单，但不能超过。
_Avoid_: 必须命中的句型, 固定脚本

**Child Topic**：
孩子主动提出并拥有的话题；在孩子明确切换之前保持为当前话题。颜色、大小、时间等细节不替换它。
_Avoid_: topic hint, detected topic, 最后一个内容词

**Seed Theme**：
来自活动池的兜底主题，只在孩子没有 Child Topic、或长时间沉默需要重抛时提出。
_Avoid_: 孩子话题, lesson topic

**Engagement**：
孩子持续开口、愿意留在对话中的状态；是会话的首要成功标准。
_Avoid_: fluency score, pattern hit rate

**Opportunistic Teaching**：
在孩子当前话题里顺带示范一句目标语言的自愿行为；不要求跟读、不重复、不借此把孩子拉回预设主题。
_Avoid_: drill, 强制输出, target practice

**Rapport Turn**：
只包含问候或填充词的儿童轮次；得到温暖自然的回应，不触发 Level 操练。
_Avoid_: drill turn

**Transcript**：
孩子一句话被 ASR 最终定稿的原文；进度面板按「孩子原话 + AI 回复」成对显示，报告只含定稿内容。
_Avoid_: 识别文本, 识别到的语言, 识别结果, 原话

**Interim Transcript**：
孩子还在说、或 AI 正在回复时，随识别/生成逐字变化的临时文字；词滞后显示、定稿后被 Transcript 替换。
_Avoid_: partial, 临时文本, 打字机效果, 流式文本

**Conversation Stage**：
warm-up 或 conversation 两者之一；决定下一句回复的语气与教学姿态。进入 conversation 后一直跟随孩子，不再单独设立 lesson 阶段。
_Avoid_: phase, mode（mode 专指 immersion / scaffolding）, bridge, lesson

**Guard Mode**：
网关对待教练回复的方式：原样说出、记录其 Level 适配度，或仅在离线实验中改写。
_Avoid_: 线上约束执行

**Session Memo**（上次会话摘要）：
某个 Child Profile 最近一次会话的规则提取小摘要——最后一个 Child Topic（不含 Seed Theme）与最多 5 个孩子说过的英文词；不含孩子原话句子、AI 回复或音频。只作下次开场 warm-up 阶段的不确定口吻软提示，可被监护人清空。
_Avoid_: 记忆, 历史对话, 聊天记录, 对话存档

## Voice

**Voice**：
Child Profile 选定的 CosyVoice 系统音色（成年女声或童声），决定孩子听到的声音；监护人可在档案中更改，默认龙星。Voice 不影响 Level 与语速映射。
_Avoid_: 声线, 角色声音, 音频模型

## Interaction Quality

**Startup Chain**：
从孩子页面加载完成，经点击开始、token 获取、WebRTC 建连，到问候首音被听见的整条链路；按 session 分段计时，用于定位启动卡在哪一段。
_Avoid_: 冷启动（本项目「冷启动」专指活动池破冰）、启动耗时

**Barge-in Naturalness**：
打断在听感上是否自然；用 **False Interruption** 的次数、以及真打断时 AI 停得多快两个可测信号来观察。
_Avoid_: 打断体验, 打断流畅度

**False Interruption**：
一个打断候选最终被判定为环境噪声、被恢复、从未成为真实轮次的情况。
_Avoid_: 假打断

**Preemptive Generation**：
在判断孩子说完之前，用 ASR 的临时文字提前想回复、甚至先合成声音；最终文字变了就丢弃重来，把「确认说完」的沉默与「准备回复」重叠起来。
_Avoid_: 预生成, 抢先回答

**Wasted Generation**：
提前生成中被丢弃、没有真正播出的那次生成；其 LLM/TTS 调用已计费，计次数用于成本核算。
_Avoid_: 失败生成, 空转, 无效生成

## Parent Supervision

**Parent Panel**：
孩子屏一级界面上的监督区：顶部当前难度、难度±、退出聊天（从上一页跳入时才显示），下半屏转写滚动区（带隐藏开关）；与运营方「管理后台」是两回事。
_Avoid_: 监护人控制台, 账号后台, 监护人模式

**Feedback**：
监护人对产品或会话的主动文字反馈；绑定 Parent Account，可选关联 Child Profile 与最近一次会话，可附监护人**手动粘贴**的对话内容片段（`content_snippet`，不由系统自动采集转写或音频）。
_Avoid_: 工单, 投诉, 反馈报告

**Feedback Category**：
监护人提交 Feedback 时可选、默认「其他」的轻量归类，首版为声音/卡顿、听不懂/难度、内容/话题、其他；存文本、不做硬枚举约束。
_Avoid_: 反馈类型, 标签, 优先级

## Account & Entitlement

**Parent Account**：
用手机号注册的监护人账户；持有会员权益，其下的对话用量汇总到账号。
_Avoid_: 用户, admin, 幼儿园账号

**Child Profile**：
隶属于某个 Parent Account 的孩子信息（名字、年龄、兴趣、Voice）；对话、Level 和用量都以孩子档案为单位。
_Avoid_: 孩子账号, 学生

**Device**：
同一 Parent Account 可以同时登录的多台设备。客户端首次打开时在浏览器本地生成并持久化的随机 id（`device_id`）；`account_id` + `device_id` 唯一标识一台设备，用于在会话、用量上报和告警里区分设备端。旧客户端不带时为空。
_Avoid_: 终端, 机型, 指纹


**Entitlement**：
账号当前可对话的资格，以到期日表示。试用和会员都折算成天数累加到同一个到期日，不做区分。
_Avoid_: 余额, 套餐, 订阅

**Trial Code**：
兑换后给账号增加试用天数的码；一个账号可多次兑换。
_Avoid_: 免费体验券

**Membership Code**：
兑换后给账号增加会员天数的码；可叠加顺延。
_Avoid_: 充值余额

**Recharge Code**：
Trial Code 与 Membership Code 的统称：管理员按批次生成、线下流转的凭证，一码一次性、通用（不绑定手机号）。
_Avoid_: 优惠券, 邀请码

**Account Origin**：
账号当前来源的分析标签，由兑换历史读时推导：兑过 Membership Code 为会员码（membership）、否则兑过 Trial Code 为试用码（trial）、都没兑为未激活（none）。与 Entitlement 正交，只是分析标签，不参与准入判断。
_Avoid_: 用户等级, 会员身份, 套餐类型

**Usage Record**：
一次会话的用量明细：Parent Account、Device、Child Profile、起止时间、对话分钟、LLM token、估算成本、结束原因。
_Avoid_: 日志, 流水

**Session Cap**：
单次会话允许的最长时长上限。
_Avoid_: 超时时间

**Daily Cap**：
一个账号一天内允许的对话分钟总上限；触到即视为异常并告警管理员，当天不再开新会话。
_Avoid_: 每日额度, 限流

**Silence Auto-End**：
孩子在若干秒内没有说话时，先询问一次，仍无回应则自动结束会话。
_Avoid_: 超时断开, 挂机检测

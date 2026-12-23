# CCmamaEnglish

[![CI](https://github.com/liangqianqian666/ccmamaenglish/actions/workflows/ci.yml/badge.svg)](https://github.com/liangqianqian666/ccmamaenglish/actions/workflows/ci.yml)

[English](README.en.md) | 简体中文

无屏儿童实时英语语音教练 MVP，同时是后续实时语音产品的共用底座（底座 B）。
架构以 [`ARCHITECTURE.md`](ARCHITECTURE.md) 为唯一权威来源，实现细节见
[`specs/`](specs/) 与 [`docs/adr/`](docs/adr/)。

> **Status**：MVP code-complete，离线测试通过；真机、5 分钟 demo 与真实 TTFT 人工验收待完成。

## 当前进度

- **票 01 环境与凭证就绪**：五项真实调用全部通过（LiveKit / Paraformer / Qwen / CosyVoice / Silero VAD）。
- **票 02 管线 + AgentProfile seam**：链式语音管线已跑通（合成房间端到端验证），网关只依赖
  `AgentProfile` 抽象；`StubProfile` + 假事件源测试 harness 已就位。
- **票 03–11 核心业务链路**：保守打断 + 逐轮 TTFT、L1–L5 约束卡、音色与语速标定、信号分类、
  手动难度（ADR-0004）、网关侧约束校验 + 一次重写、孩子主导话题 + 4 活动池、三级支架、
  会话生命周期、会话报告与状态序列化。全部通过 `AgentProfile` seam 做音频/网络无关的离线测试
  （`424 passed`）；真机与试听项见票索引。
- **票 12 静默屏 H5 孩子端（Demo）**：单文件页面 + 同源 `/token` 签发已实现并由离线测试覆盖；
  真机扫码、麦克风授权与真实对话仍待人工验收。
- **票 13 5 分钟 Demo 验收（代码 / 文档部分）**：极简 `EchoProfile` seam 演示、
  [`docs/DEMO.md`](docs/DEMO.md) 操作手册、合成证据工具 `tools/demo_evidence.py`、
  字幕模板 `docs/demo-captions.srt` 与合成样例报告
  [`docs/examples/parent-report-synthetic.json`](docs/examples/parent-report-synthetic.json)
  已交付。真实录制、真机、字幕压制与真实 TTFT 仍待 Sisi。

  ```bash
  # 合成证据（不是 live run；不测延迟）：默认写到仓库外
  .venv/bin/python tools/demo_evidence.py
  # 指定输出路径
  .venv/bin/python tools/demo_evidence.py --out /tmp/parent-report-synthetic.json
  ```

  录制用的完整预检、终端命令、逐段 shot list、要展示的日志行与字幕流程见
  [`docs/DEMO.md`](docs/DEMO.md)。

## 技术栈

`livekit-agents` + `livekit-plugins-aliyun`（Paraformer / Qwen / CosyVoice）+ `livekit-plugins-silero`（VAD）。
供应商插件以 [livekit-plugins-aliyun](https://pypi.org/project/livekit-plugins-aliyun/) 为准。

## 本地准备

要求 Python 3.10–3.14（本机为 3.14）。macOS 额外用 `say` / `afconvert` 生成测试音频。

```bash
/usr/bin/env python3 -m venv .venv   # 必须是 3.10+ 的解释器
.venv/bin/pip install -e ".[dev]"
```

> ⚠️ 不要用 `/usr/bin/python3`（macOS 自带 3.9）建 venv，`livekit-agents` 要求 Python ≥ 3.10。
> 本机可直接用 `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3`。

## 人工步骤（Sisi）

1. **LiveKit Cloud**：在 <https://cloud.livekit.io> 建项目，Project Settings → Keys 取得
   `LIVEKIT_URL`（`wss://<project>.livekit.cloud`）、`LIVEKIT_API_KEY`、`LIVEKIT_API_SECRET`。
2. **阿里云百炼 / DashScope**：开通模型服务并充值，创建**北京地域**的 `DASHSCOPE_API_KEY`。
   一个 key 同时用于 Paraformer（ASR）、Qwen（LLM）、CosyVoice（TTS）。
   （插件默认端点是 `dashscope.aliyuncs.com`，音色与 key 的地域绑定。）
3. 写入本地凭证：

   ```bash
   cp .env.example .env
   $EDITOR .env
   ```

   `.env` 已在 `.gitignore` 中，真实密钥不进版本库。

## 验证

```bash
# 全部检查（缺密钥的项会显示 [SKIP]，不会伪造成功）
.venv/bin/python -m ccmamaenglish.verify

# 单项
.venv/bin/python -m ccmamaenglish.verify vad        # 无需密钥
.venv/bin/python -m ccmamaenglish.verify livekit
.venv/bin/python -m ccmamaenglish.verify asr
.venv/bin/python -m ccmamaenglish.verify llm
.venv/bin/python -m ccmamaenglish.verify tts

# ASR 默认用英文样例；中文样例可显式指定
.venv/bin/python -m ccmamaenglish.verify asr --audio samples/hello_zh.wav --asr-language zh
```

每项检查的意义：

| 检查 | 通过标准 |
|---|---|
| `livekit` | 用项目 key 签发 token，实际加入一个临时房间 |
| `asr` | 推送一段 16 kHz 录音，Paraformer 返回非空最终转写 |
| `llm` | Qwen 流式返回非空文本，并打印首 token 延迟 |
| `tts` | CosyVoice 返回音频帧，并保存到 `samples/tts_out.wav` 供试听（`afplay samples/tts_out.wav`） |
| `vad` | Silero 在两句话的停顿处切出 2 个语音区间（不断句即失败） |

测试音频由 `ccmamaenglish.verify.samples` 用 macOS `say` 首次自动生成到 `samples/`
（已 gitignore），也可通过 `--audio` 传入自己的 16 kHz 单声道 WAV。

## 运行语音 Agent

链式管线：Silero VAD 断句 → Paraformer ASR → Qwen LLM → CosyVoice TTS，由
LiveKit Agents worker 承载。先按上面的“人工步骤”填好 `.env`，再重新安装一次以生成
`cc-agent` 命令（新增 console script）：

```bash
.venv/bin/pip install -e ".[dev]"

# 开发模式（热重载）：用于 LiveKit Agents Playground 联调
.venv/bin/cc-agent dev

# 生产模式：Worker 常驻
.venv/bin/cc-agent start

# 等价写法
.venv/bin/python -m ccmamaenglish.gateway dev
```

`dev` / `start` 由 LiveKit Agents 自带 CLI 解析；LiveKit 连接信息读 `LIVEKIT_URL`
等环境变量，ASR / LLM / TTS 读 `DASHSCOPE_API_KEY`。Playground 里真正说话、听到流式英文
回复属于**人工验收步骤**，需用真实密钥完成。

### Profile seam（业务插件）

网关只依赖 `AgentProfile` 抽象接口，不 import 任何具体 Profile 类。会话启动时通过
`AGENT_PROFILE`（`module:attr`）加载实现；默认实现是真实的
`ccmamaenglish.profiles.child_english:ChildEnglishProfile`（不是 `StubProfile`）：

```bash
# 换业务插件 = 换一个导入字符串，网关零改动
AGENT_PROFILE=ccmamaenglish.profiles.echo:EchoProfile
```

`EchoProfile` 是票 13 的极简 seam 演示（固定问候 + 固定短回复）。`StubProfile` 仍保留，
返回固定指令并记录全部事件，只用于最小验证与 seam 演示。约束卡通过
`AgentProfile.get_constraint_card(level)` 暴露给网关侧校验器。

静默事件在 seam 上分成两条：网关定时器（2.5s/30s）调用 `on_silence`，**总是执行**其返回
的主动指令（支架 / 重抛 / 告别并结束）；语音起始 gap 与框架 `away` 事件只调用
`observe_silence` 做分类并累计真实静默，**永不**主动说话、换话题或结束会话。

### Barge-in 与 TTFT（票 03）

**保守打断配置**集中在 `src/ccmamaenglish/gateway/main.py` 顶部的
`BARGE_IN_*` 常量与 `build_turn_handling()`，调参只改这一处：

| 参数 | 值 | 作用 |
|---|---|---|
| `min_duration` | `0.20` s | VAD 连续发声多久才进入打断候选 |
| `min_words` | `1` | 至少一个 ASR 词才提交打断；保留 "cat" / "yes" 单词插话 |
| `false_interruption_timeout` | `2.0` s | 打断后多久无提交判定为误触发并恢复原回复 |
| `resume_false_interruption` | `True` | 电视/噪声未形成轮次时自动续播 |
| `aec_warmup_duration` | `0.0` | 关闭框架默认 3 s 预热（否则每轮开头都打断不了） |
| `interruption.mode` | `"vad"` | 本地确定性判定，不依赖云端自适应检测凭证 |

行为约定：VAD 刚听到声音时**不会**立刻调用 `profile.on_barge_in()`；只有该轮真正
提交（`on_user_turn_completed`）才上报。误触发被框架恢复（
`agent_false_interruption.resumed=True`）时不会上报，因此背景电视声不会误触发 Profile。
若孩子仍难以插话，优先放宽 `min_duration`（如 `0.15`）或缩短
`false_interruption_timeout`，而不是提高 `min_words`。

已知限制：当前 `interruption.mode="vad"` 无法区分说话人——旁边有其他人完整说一句话时，
仍可能截断 AI 并被当成一轮对话。MVP 阶段接受此限制：使用时尽量在安静环境、设备靠近
孩子。若真机频繁出现，再评估把 `interruption.mode` 改为 `"adaptive"` 做一次真机验证
（效果不佳可退回 `"vad"`，并同步更新 ADR-0010）。

**逐轮 TTFT 日志**由 `src/ccmamaenglish/gateway/metrics.py` 的
`TurnLatencyCollector` 输出，每轮一条 `turn latency`，字段（毫秒）：

- `ttft_ms`：assistant `e2e_latency`，即"孩子说完 → 首个 agent 音频包"，也就是票 03 的
  TTFT（首个音频包），< 800 ms 目标按它计算。
- `first_response_ms`：assistant `llm_node_ttft`，LLM 首 token 延迟（文本侧首响）。
- 归因字段：`transcription_delay_ms` / `end_of_turn_delay_ms` /
  `on_user_turn_completed_delay_ms` / `llm_ttfs_ms` / `tts_ttfb_ms` /
  `playback_latency_ms`。缺省字段为 `None`；若首包前就被打断，本轮无 `e2e_latency`，
  不会产生样本。

每满 20 轮（`DEFAULT_WINDOW_TURNS`）输出一条
`ttft distribution (last 20 turns)`，含 `turns` / `min_ms` / `p50_ms` / `p90_ms` /
`max_ms` / `target_ms` / `hit_rate`（严格 `< 800 ms` 的占比）/
`interrupted_turns`。窗口是滚动的：第 40、60… 轮会再输出最近 20 轮的分布。
读日志时先看 `p50`/`p90` 是否达标，再用归因字段定位是 ASR（`transcription_delay_ms`）、
端点判定（`end_of_turn_delay_ms`）、LLM（`llm_node_ttft`）还是 TTS
（`tts_ttfb_ms`）拖慢了首包。

### 启动链路与打断自然度埋点（ADR-0008）

轻量结构化日志，不引入 OpenTelemetry / Prometheus（之后接日志采集器即可出仪表盘）：

- **启动链路**：`web/h5/index.html` 用 `performance.now()` 打 `client.page_load` /
  `client.tap_to_token` / `client.token_to_connect` 三段 span，缓存在内存里，连上房间且
  网关进入房间后经 `cc-parent` 数据通道发 `{type:'cc.telemetry', spans:[...]}`。
  网关自己的 span（`gateway.ctx_connect` / `gateway.wait_room_metadata` /
  `gateway.load_profile` / `gateway.session_start` / `gateway.greeting_first_frame`）
  逐条输出 `startup span`；收到客户端 telemetry 且问候首帧完成后，按 `session_id` 合并输出一条
  `startup chain`（`extra={"startup_chain": {...}}`，每条 span 含 `name` / `duration_ms` /
  `source`）。启动预算先量后定，不设拍脑袋阈值。
- **打断自然度**：`agent_false_interruption.resumed=True` 计一次 False Interruption
  （日志 `false interruption`）；真打断在 `on_barge_in` 提交时记录从孩子开口到 AI 停止说话的
  响应时间（日志 `barge-in response`；仅在观测到 agent 停声事件时计入，未观测到则不进入均值）。
  两项都进入会话报告 `metrics`：
  `false_interruption_count`、`barge_in_count`、`avg_barge_in_response_ms`。

## H5 孩子端（静默屏 Demo）

最小客户端，无 npm / 无构建：

- `web/h5/index.html`：单页 H5，CCmama 品牌风格（奶油底 + 深蓝 `#133a73` 描边 + 橙色大圆按钮）：
  顶部 wordmark + 难度/退出药丸、圆形徽章人物头像与 `Hi` / `ABC` 装饰气泡、大号开始/暂停按钮、
  下方气泡记录（每一句直接进入转写区）。DOM 中没有任何对话、字幕或转写文字（对话由数据通道消息经
  `textContent` 写入）；启动时的状态只用按钮图标与 `aria-label` 表达，错误只写 console。页面
  保持静止（无动画 / `requestAnimationFrame`）。本地品牌图：`web/h5/assets/ccmama-emblem.png`
  与 `ccmama-wordmark.png`（从品牌资产图裁切、透明底、无水印）；唯一的第三方依赖是固定版本的
  `livekit-client@2.24.1` UMD（jsDelivr，带 SRI）。
- `tools/h5_demo.py`：Python 标准库 HTTP 服务，同源提供页面和 `/token`。它不属于安装包，也不在
  网关的依赖倒置扫描范围内。

### 运行

```bash
# 终端 1：Agent worker（自动派发到孩子加入的房间）
.venv/bin/cc-agent dev

# 终端 2：页面 + token 端点（默认 http://127.0.0.1:8000）
.venv/bin/python tools/h5_demo.py
```

手机上的 `getUserMedia` 要求安全上下文（HTTPS；`http://<局域网 IP>` 不行）。任选一种方式把
本机 `8000` 端口变成 HTTPS：

```bash
# A. Cloudflare Quick Tunnel（无需账号，进程退出 URL 失效）
brew install cloudflared
cloudflared tunnel --url http://localhost:8000

# B. Tailscale Serve（Mac 与手机在同一 tailnet，证书自动）
tailscale serve --bg localhost:8000

# C. mkcert + 局域网 IP（不依赖外网；手机需安装并信任根证书）
#    mkcert 192.168.x.y 生成证书后：
CC_H5_CERT=192.168.x.y.pem CC_H5_KEY=192.168.x.y-key.pem CC_H5_PORT=8443 \
  .venv/bin/python tools/h5_demo.py
```

排障：本机 `8000` 常被其它服务占用（例如本地跑着 `ccmama-cloud`），此时给 H5 换端口：
`CC_H5_PORT=8011 CC_H5_GATE=<口令> .venv/bin/python tools/h5_demo.py`，并把上面的隧道端口改成
`8011`。`cloudflared` 返回 429 / `localtunnel` 不可用时，可用 SSH 反向隧道：
`ssh -R 1:localhost:8011 srv.us`（输出 `https://<hash>.srv.us/` 直接用，无需密码；把端口换成
实际端口）。验收结束记得关闭隧道、H5 服务与 agent worker。

生成二维码（用系统相机扫码，**不要用微信扫**；若落进微信内置浏览器，用 `...` → 在 Safari/浏览器
打开）：

```bash
brew install qrencode
qrencode -t ANSIUTF8 "https://<tunnel-host>/?k=<CC_H5_GATE>"
```

Token 端点行为：每次请求签发一个 **15 分钟**、加入一个**新生成的房间**（每次 `/token` 都换房间名，
这样每次开始/刷新都会派发新的 agent 会话）、`can_publish_sources=["microphone"]`、
`can_publish_data=True`（监督区的数据通道）的 token。房间和 identity 全部由服务端
生成，客户端传 `room` / `identity` 参数会被忽略，也不返回 CORS 头。设置 `CC_H5_GATE` 后，
`/token` 必须带匹配的 `?k=`（共享口令，不是账号体系；Demo 结束请关闭隧道）。可选变量：
`CC_H5_HOST`（默认 `127.0.0.1`）、`CC_H5_PORT`（默认 `8000`）、`CC_H5_CERT` / `CC_H5_KEY`（同时
设置才启用 TLS）。

### 真机人工检查清单

- [ ] 用系统相机扫码，在 Safari / Chrome 打开（地址栏是 HTTPS，非微信 webview）。
- [ ] 点开始后出现系统麦克风授权；拒绝后需到浏览器设置里重置。
- [ ] 开始后橙色麦克风指示出现，能听到 AI 回复；若首声无声，再点一次开始（resume 会在手势内
      重新调用 `room.startAudio()`）。
- [ ] 暂停后麦克风指示熄灭、AI 本地静音；再开始可继续同一段会话。
- [ ] 顶部一排「当前难度 / 难度− / 难度＋」，下半屏转写滚动区实时出现「User（会话上下文有孩子名字时显示名字）/ CC」对照；
      难度± 生效并在网关日志留下 `level parent_adjust: X -> Y`。
- [ ] 转写区右上角「隐藏文本 / 显示文本」开关可收起/恢复滚动区。
- [ ] 从账号端页面跳入时（有 `document.referrer`）顶部出现「退出聊天」，点后 AI 告别、断开并回到上一页；
      扫码独立打开时该按钮不显示。
- [ ] 静止画面不闪烁。
- [ ] 演示时关闭 iPhone 自动锁屏（或 Guided Access）、静音拨片关闭、音量调高。

## 接入云端账号体系（可选）

账号、兑换码权益、用量统计与管理后台由独立私有服务 `ccmama-cloud` 提供，不随本仓库发布；本仓库保持零账号可本地运行。接入只涉及两处接缝：

- **会话上下文**：云端签发的 LiveKit 令牌把 JSON 写进房间元数据（`roomConfig.metadata`），网关启动时读取并按会话构造孩子档案（叫名字、按年龄定起始 Level）。没有元数据 = 本地模式（环境变量默认、无上限、不上报）。
- **用量上报**：会话结束时向 `CC_CLOUD_USAGE_URL` POST 一条 Usage Record（LLM 真实 token + ASR/TTS 估算 + 估算成本 + 结束原因），用 `CC_CLOUD_USAGE_SECRET` 做 HMAC-SHA256 签名（`X-CC-Timestamp` / `X-CC-Signature`）；未配置时为空实现。

会话元数据结构：

```json
{
  "session_id": "…",
  "account_id": "…",
  "child": {"profile_id": "…", "name": "Mia", "age": 5, "interests": ["恐龙"]},
  "limits": {"session_cap_seconds": 1800, "daily_remaining_seconds": 7200}
}
```

会话纪律：Silence Auto-End 默认 90 秒无孩子说话先问一次、再 30 秒无回应告别结束（`CC_AWAY_SILENCE_SECONDS` / `CC_AWAY_GRACE_SECONDS` 可配）；到达 Session Cap（`min(30 分钟, 当日剩余)`）前 30 秒先用语音预告收尾（剩余不足 30 秒时不预告），到点温柔告别再断开；结束原因记为 `completed | away_goodbye | session_cap | error`。元数据缺字段或格式错误会安全降级，不会中断会话。

## 容器部署（服务器）

生产环境 Docker 镜像 / Compose / 健康检查见 `deploy/README.md`。

## 测试

```bash
.venv/bin/pytest        # 无需音频 / 网络
.venv/bin/mypy src
```

`tests/support/event_source.py` 提供可复用的假网关事件源，任何 `AgentProfile`
实现都可以用它喂合成事件并断言指令输出。

## 目录结构

```
src/ccmamaenglish/
  config.py            # .env 加载与缺变量报错
  verify/              # 票 01 的五个依赖验证脚本
  profiles/            # AgentProfile seam：base / loader / child_english / stub / echo
  gateway/             # LiveKit Agents worker（cc-agent）
tests/
  support/             # 假事件源测试 harness
tools/
  h5_demo.py           # 票 12：静态页 + 同源 /token（stdlib server）
  demo_evidence.py     # 票 13：合成证据 + 会话报告（非 live，不测延迟）
docs/
  DEMO.md              # 票 13：5 分钟录制操作手册
  BRAND.md             # 品牌色板、logo 与人物素材规范
  demo-captions.srt    # 票 13：字幕模板
  examples/            # 票 13：明确标注 synthetic 的样例报告
web/h5/index.html      # 票 12：静默屏孩子端页面
web/h5/assets/         # 页面用品牌图（emblem / wordmark，透明底）
pyproject.toml
.env.example
samples/               # 本地生成，不进版本库
```

## 已知事项

- CosyVoice 的语速参数是 **0.5–2.0 倍率**（插件 `rate` 字段），音色与模型版本绑定，不能跨版本混用。
- 插件只暴露单值 `language_hints`；中英混说时如何提示语种（或依赖自动识别）留到信号分类票（06）定。
- `verify livekit` 以“签发 token 并加入房间”验证项目凭证；Agent worker 的真实接入属票 02 验收。
- 票 01 没有可单测的预约定 seam（spec 约定的唯一 seam 是票 02 的 `AgentProfile`），
  因此本票的验收即上述真实调用；从票 02 起按 `AgentProfile` seam 做 TDD。

## 许可证

- 代码、文档与测试：自本次许可证变更提交起采用 [PolyForm Noncommercial License 1.0.0](LICENSE) 授权——允许个人、学习、研究、公益等**非商业**用途；**任何商业用途**（含商业产品、付费/带广告服务、企业内部商业运营等）须先获得作者书面许可。该许可证属于源代码可用（source-available），不是 OSI 认可的开源许可证。
- 已发布的历史版本（tag `v0.1.0`–`v0.3.0`）仍沿用当时的 Apache License 2.0 授权，无法撤回。
- CCmama 品牌资产（CCmama 名称、wordmark / logo、角色形象，以及 `web/h5/assets/` 下的图片）：**保留所有权利**，不随上述许可证授权；未经作者书面许可，不得商用、二次分发、修改或用于其他产品 / 服务。详见 [NOTICE](NOTICE) 与 `docs/BRAND.md`。

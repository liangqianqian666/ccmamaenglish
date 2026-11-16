# CCmamaEnglish

无屏儿童实时英语语音教练 MVP，同时是后续实时语音产品的共用底座（底座 B）。
架构以 [`ARCHITECTURE.md`](ARCHITECTURE.md) 为唯一权威来源，实现按
[`specs/`](specs/) 分票推进。

## 当前进度

- **票 01 环境与凭证就绪**：五项真实调用全部通过（LiveKit / Paraformer / Qwen / CosyVoice / Silero VAD）。
- **票 02 管线 + AgentProfile seam**：链式语音管线已跑通（合成房间端到端验证），网关只依赖
  `AgentProfile` 抽象；`StubProfile` + 假事件源测试 harness 已就位。下一批前沿：03 / 04 / 12。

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
`AGENT_PROFILE`（`module:attr`）加载实现，默认 `ccmamaenglish.profiles.stub:StubProfile`：

```bash
# 换业务插件 = 换一个导入字符串，网关零改动
AGENT_PROFILE=ccmamaenglish.profiles.stub:StubProfile
```

`StubProfile` 返回固定指令并记录全部事件（`on_session_start` / `on_utterance` /
`on_silence` / `on_barge_in` / `on_turn_end` / `on_session_end`），供后续票替换为真实
状态机。约束卡通过 `AgentProfile.get_constraint_card(level)` 暴露给网关侧校验器。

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
  profiles/            # AgentProfile seam：base / loader / StubProfile
  gateway/             # LiveKit Agents worker（cc-agent）
tests/
  support/             # 假事件源测试 harness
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

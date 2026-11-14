# CCmamaEnglish

无屏儿童实时英语语音教练 MVP，同时是后续实时语音产品的共用底座（底座 B）。
架构以 [`ARCHITECTURE.md`](ARCHITECTURE.md) 为唯一权威来源，实现按
[`specs/`](specs/) 分票推进。

## 当前进度

- **票 01 环境与凭证就绪**：脚手架、`.env.example`、五个最小调用验证脚本已完成。
  Silero VAD 已在本机通过；LiveKit / Paraformer / Qwen / CosyVoice 四项等待真实密钥后跑通。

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

## 目录结构

```
src/ccmamaenglish/
  config.py            # .env 加载与缺变量报错
  verify/              # 票 01 的五个依赖验证脚本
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

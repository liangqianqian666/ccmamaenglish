# 5 分钟 Demo 操作手册（票 13）

目标：一条连续、可给面试官看的 5 分钟录像，展示低延迟实时对话、家长监督区手动调难度（ADR-0004/0005）、
三级支架、保守打断、父子屏分离、AgentProfile seam 现场换插件，以及家长报告。
**产品孩子屏一级界面显示当前难度、难度± 与下半屏转写滚动区（可一键隐藏）；退出聊天仅当从家长端页面跳入（有来路）时显示；字幕只在录像后期叠加。**

> 本页是执行手册。代码/文档部分已交付；录像、真机、字幕压制与真实 TTFT 数据
> 仍由 Sisi 人工完成。未达标就如实记录，不掩饰。

## 0. 一次性预检（录制前 10 分钟）

```bash
cd "$(git rev-parse --show-toplevel)"

# 真实凭证：LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET / DASHSCOPE_API_KEY
test -f .env || { cp .env.example .env; $EDITOR .env; }
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m ccmamaenglish.verify   # 五项真实调用全部 PASS，不能有 FAIL

mkdir -p "$HOME/sisiprojects/ccmamaenglish-demo-evidence"
```

录制前确认：

- [ ] `.env` 是北京地域 DashScope key（CosyVoice 音色与 key 地域绑定）。
- [ ] 手机/电脑静音拨片关闭，系统音量打开，自动锁屏关闭。
- [ ] 演示浏览器允许麦克风；H5 页面用系统相机扫码打开（不要微信 webview）。
- [ ] 录像前先跑一遍 `tools/demo_evidence.py`，确认报告工具可用（见 §4）。
- [ ] 录屏工具同时录麦克风；终端日志另存 `gateway.log` 便于后期对时。

## 1. 启动（终端 A / B / C）

**终端 A：网关 + 家长报告落盘。** 报告默认不写仓库，这里显式写到仓库外：

```bash
cd "$(git rev-parse --show-toplevel)"
CC_REPORT_PATH="$HOME/sisiprojects/ccmamaenglish-demo-evidence/parent-report-live.json" \
AGENT_PROFILE=ccmamaenglish.profiles.child_english:ChildEnglishProfile \
  .venv/bin/cc-agent dev 2>&1 | tee "$HOME/sisiprojects/ccmamaenglish-demo-evidence/gateway.log"
```

启动成功应看到：

```text
gateway session started: profile=ChildEnglishProfile level=2 voice=longxing_v3
```

**终端 B：H5 孩子屏 + 同源 token（票 12）：**

```bash
cd "$(git rev-parse --show-toplevel)"
export CC_H5_GATE=cc-demo
CC_H5_PORT=8000 .venv/bin/python tools/h5_demo.py
```

启动成功应看到 `serving .../web/h5/index.html at http://127.0.0.1:8000 (fresh room per /token request)`。
每次 `/token` 请求签发一个新房间，所以退出后再次点开始、或刷新页面，都会开一个干净的新会话。

**终端 C：HTTPS 隧道 + 二维码：**

```bash
# 二选一：Cloudflare Quick Tunnel 或 Tailscale Serve
cloudflared tunnel --url http://localhost:8000
# 或： tailscale serve --bg localhost:8000
```

遇到 `quick tunnel provisioning failed with status 429`（免费 quick tunnel 被限流）时换
`npx --yes localtunnel --port 8000`，它会打印 `your url is: https://<name>.loca.lt`。手机第一次
打开会出现「Tunnel Password」页面：密码是**本机公网 IP**（`curl -s https://loca.lt/mytunnelpassword`），
手机需与电脑在同一 Wi-Fi。

二维码：

```bash
brew install qrencode
qrencode -o /tmp/cc-qr.png "https://<tunnel-host>/?k=cc-demo" && open /tmp/cc-qr.png
```

`brew install` 卡在自动更新时可改用已装好的 Python：

```bash
.venv/bin/pip install qrcode pillow
.venv/bin/python -c "import qrcode; qrcode.make('https://<tunnel-host>/?k=cc-demo').save('/tmp/cc-qr.png')" && open /tmp/cc-qr.png
```

备选客户端：不扫码时可用 LiveKit Agents Playground 连同一个 worker；效果等价，
但录像里请明确说明用的是 Playground 还是 H5。Demo 结束关闭隧道与 H5 服务。

## 2. 5 分钟时间线（按顺序演）

| 时间 | 演示动作 | 画面 / 要展示的证据 |
|---|---|---|
| 0:00–0:30 | 孩子点开始，听开场问候 | H5 页面只有按钮与静止画面；终端 `session start: level=2 topic=...` |
| 0:30–1:15 | 孩子主动说池外话题（如 *I like dinosaurs*） | 终端 `child topic: ... -> 'dinosaurs'`；下一轮 `topic_hint` 跟随 |
| 1:15–2:05 | 家长点主屏顶部「难度＋」 | 下半屏转写区显示孩子原话 + AI 回复对照，顶部显示当前难度；终端 `level parent_adjust: 2 -> 3`，随后 `constraint guard turn: level=3 ...` |
| 2:05–3:05 | 连续三次卡壳/求助 | 终端依次 `scaffold step 1` / `2` / `3`；第 2 级 `mode=scaffolding`，第 3 级话题重置但 Level 不变 |
| 3:05–3:30 | 在 AI 说话中途插话 | 终端 `barge-in observed`；AI 停声后回应新句子 |
| 3:30–4:05 | 安静 2.5s，再安静到 30s，再 30s | 终端 `silence 2.5s -> proactive='Take your time...' end_session=False`；`silence 30.0s` 重抛；第二次 30s 为 `end_session=True` 的告别 |
| 4:05–4:35 | 现场换 `EchoProfile` | 见 §3；同一 H5 页面与未改动的网关，终端 `gateway session started: profile=EchoProfile` |
| 4:35–5:00 | 打开家长报告 + TTFT | 见 §4；`parent report written: ...` 与 `ttft distribution (last 20 turns): ...` |

### 每个时刻要指给镜头看的日志

- **开场问候**：`session start: level=2 topic='...' age=5`。
- **孩子主导话题**：`child topic: '...' -> 'dinosaurs'`（或孩子实际说的词）。
- **家长手动调难度**：`level parent_adjust: 2 -> 3`；下一轮
  `constraint guard turn: level=3 sentences=... rewrites=... fallbacks=... rewrite_latency_ms=...`。
  （对答如流不再自动升级；主屏顶部「难度＋ / 难度−」是唯一的改级入口。）
- **三级支架**：
  - `scaffold step 1: signal=help mode=immersion topic='...'`
  - `scaffold step 2: signal=help mode=scaffolding topic='...'`
  - `scaffold step 3: signal=help mode=immersion topic='...'`
- **打断**：`barge-in observed`。
- **长静默**：`silence 2.5s -> proactive=... end_session=False`，
  然后 `silence 30.0s -> proactive=... end_session=False`（重抛），
  再 `silence 30.0s -> proactive='Bye bye! ...' end_session=True`。
- **TTFT**：每轮 `turn latency: {'ttft_ms': ..., 'first_response_ms': ...}`；
  满 20 轮自动输出
  `ttft distribution (last 20 turns): {'turns': ..., 'p50_ms': ..., 'p90_ms': ..., 'hit_rate': ..., 'target_ms': 800.0, ...}`。
  目标 `< 800 ms` 按 `ttft_ms`（首个音频包）计算。
- **报告**：`parent report written: /Users/<you>/sisiprojects/ccmamaenglish-demo-evidence/parent-report-live.json`。

**TTFT 诚实说明：** 分布只在满 20 轮后自动输出。5 分钟若不足 20 轮，镜头里逐条展示
`turn latency` 的实际值，并在视频说明中写明“样本不足 20，未生成分布”；不要用合成数字补位。
若 p50/p90 未达 800 ms，照实记录实际值并说明归因（ASR / 端点 / LLM / TTS）。

## 3. 现场 seam 换插件（网关零改动）

先证明网关源码没有改动、也没有写死任何具体 Profile：

```bash
git status --short src/ccmamaenglish/gateway   # 必须为空
grep -R "ChildEnglishProfile\|EchoProfile" src/ccmamaenglish/gateway || echo "gateway names no profile"
```

停掉终端 A 的 worker，用同一个 H5 页面（刷新后重新拿 token 即可），只改环境变量：

```bash
CC_REPORT_PATH="$HOME/sisiprojects/ccmamaenglish-demo-evidence/unused-echo.json" \
AGENT_PROFILE=ccmamaenglish.profiles.echo:EchoProfile \
  .venv/bin/cc-agent dev 2>&1 | tee "$HOME/sisiprojects/ccmamaenglish-demo-evidence/gateway-echo.log"
```

成功应看到：

```text
gateway session started: profile=EchoProfile level=1 voice=longxing_v3
```

`EchoProfile` 是一个极简业务插件：固定问候、固定短回复 `Echo! I heard you.`、
完整实现当前 `AgentProfile` 协议。客户端、token 端点、LiveKit 管线、约束守卫、
TTFT 指标与报告 seam 全部不变；它不产生家长报告（不是真实业务）。

## 4. 家长报告与合成证据工具

**真实会话报告**（录制用，由网关在会话结束时写出）：

```bash
cat "$HOME/sisiprojects/ccmamaenglish-demo-evidence/parent-report-live.json" | .venv/bin/python -m json.tool
```

镜头里展示 `session` / `metrics` / `level_change_events` / `turns`
四块，以及 `avg_response_latency_ms`（来自真实 TTFT 样本）与
`false_interruption_count` / `barge_in_count` / `avg_barge_in_response_ms`
（打断自然度，ADR-0008）。
`level_change_events` 的 `reason` 为 `parent_adjust`（家长手动调级）。

**合成证据工具**（不录音、不联网、不是 live run）：

```bash
# 默认写到仓库外：~/sisiprojects/ccmamaenglish-demo-evidence/parent-report-synthetic.json
.venv/bin/python tools/demo_evidence.py

# 指定路径（仓库内样例就是下面这条命令生成的）
.venv/bin/python tools/demo_evidence.py --out docs/examples/parent-report-synthetic.json
```

它会用假事件源驱动 `ChildEnglishProfile`，确定性地产生一次家长手动调级（L2→L3，`parent_adjust`）、
三级支架、思考停顿支架、30s 重抛与温柔告别，并打印：
`session_id`、`initial_level -> final_level`、`level_change`、`scaffold_count`、
`scaffold_steps`、`proactive_events`、`avg_response_latency_ms` 与报告路径。
**它不测 TTFT**：报告里的 `avg_response_latency_ms` 为 `0`，表示没有网关样本，
与真实网关“未收到样本”时的行为一致。样例见
[`docs/examples/parent-report-synthetic.json`](examples/parent-report-synthetic.json)，
并已在同目录 README 标注为合成。

## 5. 字幕流程

规则：录像后期叠加的是给面试官看的**字幕**（不能变成产品功能）；H5 页面上的转写
滚动区是产品自己的家长监督控件，两者不是一回事。

1. 一条连续录屏（含麦克风），同时保留 `gateway.log`。
2. 复制模板并按实际录音时间对齐每条 cue：

   ```bash
   cp docs/demo-captions.srt "$HOME/sisiprojects/ccmamaenglish-demo-evidence/demo-captions.srt"
   $EDITOR "$HOME/sisiprojects/ccmamaenglish-demo-evidence/demo-captions.srt"
   ```

   SRT 时间格式是 `HH:MM:SS,mmm --> HH:MM:SS,mmm`。对齐方法：以开场问候的第一声为
   0:00 基准；用 `gateway.log` 中 `session start` / `turn latency` 的相对时间校正每条
   cue；长静默与告别以 `silence ... end_session=True` 那一行为准。
3. 压制并快速检查：

   ```bash
   ffmpeg -i demo.mp4 \
     -vf "subtitles=$HOME/sisiprojects/ccmamaenglish-demo-evidence/demo-captions.srt:force_style='Fontsize=22,Outline=1,Shadow=1'" \
     -c:a copy demo-captioned.mp4
   ffprobe -v error -show_entries format=duration -of csv=p=0 demo-captioned.mp4
   ```

4. 回看确认：字幕不遮挡孩子屏关键区域、不与产品文字混淆、没有把合成数字当真实值。

## 6. 人工验收清单（Sisi）

- [ ] 一条 5 分钟连续录像，全程无崩溃。
- [ ] 录像中至少一次家长手动调难度（`level parent_adjust`）、至少一次三级支架（能看到逐级介入）。
- [ ] TTFT / 首响延迟在录像中可展示，达到 <800 ms 或如实写明实际值。
- [ ] 现场换成 `EchoProfile`，网关零改动仍跑通。
- [ ] 录像已加字幕；孩子屏一级界面的监督控件（当前难度 / 难度± / 转写滚动区 + 隐藏开关）正常；
      从家长端页面跳入时（有来路）顶部出现「退出聊天」，扫码独立打开时隐藏。
- [ ] 留存本次真实演示的家长报告 JSON
      （`~/sisiprojects/ccmamaenglish-demo-evidence/parent-report-live.json`）。
- [ ] 真机（H5 / Playground）麦克风、出声、打断与长静默体验已确认。

# CCmamaEnglish

[简体中文](README.md) | English

**CCmamaEnglish** is a screen-free, real-time English voice coach for young children (ages 3–6). It is also the reusable real-time voice base ("Base B") for future voice products.

Architecture is documented in [`ARCHITECTURE.md`](ARCHITECTURE.md) (Chinese). Implementation details live in [`specs/`](specs/) and [`docs/adr/`](docs/adr/).

> **Status**: MVP code-complete. Offline tests pass; real-device and 5-minute demo human verification are still pending.

## Highlights

- Real-time voice pipeline on LiveKit Agents: Silero VAD → Paraformer ASR → Qwen LLM → CosyVoice TTS
- Dependency-inverted `AgentProfile` seam: swap business logic with one import path, no gateway changes
- Child-led conversation with L1–L5 constraint cards and a level ceiling
- Signal classification and automatic level upgrade
- Gateway-side constraint validation with at-most-one rewrite
- Three-step scaffolding ladder, topic/activity pool, and long-silence handling
- Parent report and session-state serialization
- Silent-screen H5 client (no dialogue text on the child's screen)
- Optional cloud seam: session metadata carries the child profile and caps; each session's usage record (real LLM tokens + estimated ASR/TTS cost) is reported to a private cloud backend when configured (no-op by default)
- Offline, audio/network-free test harness

## Tech stack

`livekit-agents` + `livekit-plugins-aliyun` (Paraformer / Qwen / CosyVoice) + `livekit-plugins-silero` (VAD).

## Quick start

Requires Python 3.10–3.14.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env  # fill in LIVEKIT_* and DASHSCOPE_API_KEY
```

Run the agent and checks:

```bash
.venv/bin/cc-agent dev
.venv/bin/pytest -q
.venv/bin/mypy src
```

See the Chinese [README](README.md) for the full setup, demo runbook, and H5 client instructions.

## License

Code, documentation and tests are licensed under the
[PolyForm Noncommercial License 1.0.0](LICENSE) from the license-change
commit onward: noncommercial use is permitted, commercial use requires a
separate written license from the author. This is a source-available
license, not an OSI-approved open source license.

Versions released before the change (tags `v0.1.0`–`v0.3.0`) remain
available under the Apache License 2.0.

CCmama brand assets (name, wordmark/logo, character illustrations, and
the images under `web/h5/assets/`) are all rights reserved and are not
covered by either license. See [NOTICE](NOTICE) and `docs/BRAND.md`.

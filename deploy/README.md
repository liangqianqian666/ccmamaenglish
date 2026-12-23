# 网关 Worker 容器部署（阿里云北京 ECS）

目标机器：`39.107.226.201`（Ubuntu 24.04，Docker）。部署目录：`/opt/ccmama/english`。
本容器只运行 `cc-agent start`（LiveKit Agents worker），出站连接 LiveKit Cloud 与 DashScope，
不监听任何公网端口；`network_mode: host` 让 WebRTC 媒体不受 Docker NAT 影响，
并能直连同机 `127.0.0.1:8000` 的 ccmama-cloud。

## 容器约定

- 非 root（uid/gid `10001`，`ccmama` 用户）、只读根文件系统、`cap_drop: ALL`、`no-new-privileges`。
- 密钥来自 `.env`（`chmod 600`，gitignored，不进镜像）。
- 日志：`json-file` 10 MB × 5 轮转。
- 健康检查：请求 worker 本地 `http://127.0.0.1:8081/`（仅回环监听；`CC_AGENT_HOST` 可覆盖），
  返回 200 表示已注册并连上 LiveKit，连接中/断线返回 503。
- 本地 HTTP 端口默认只绑 `127.0.0.1:8081`（`CC_AGENT_HOST` 可覆盖），不对外暴露。
- 构建时可传镜像源（阿里云 ECS 内网镜像更快）：
  `PIP_INDEX_URL=http://mirrors.cloud.aliyuncs.com/pypi/simple/ PIP_TRUSTED_HOST=mirrors.cloud.aliyuncs.com APT_MIRROR=mirrors.cloud.aliyuncs.com docker compose build`
  或公网镜像 `https://mirrors.aliyun.com/pypi/simple/` + `APT_MIRROR=mirrors.aliyun.com`。
  默认不写时走 PyPI 与 `deb.debian.org`。

## 服务端 `.env` 清单（不含明文）

| 变量 | 说明 |
|---|---|
| `LIVEKIT_URL` / `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` | 与云端同一 LiveKit 项目 |
| `DASHSCOPE_API_KEY` | 北京区 Key（Paraformer ASR / Qwen LLM / CosyVoice TTS） |
| `ASR_MODEL` / `ASR_LANGUAGE` / `LLM_MODEL` / `TTS_MODEL` / `TTS_VOICE` / `TTS_RATE` | 默认见 `.env.example` |
| `AGENT_PROFILE` | 默认 `ccmamaenglish.profiles.child_english:ChildEnglishProfile`，建议显式写上 |
| `CC_CLOUD_USAGE_URL` | 预备案：`http://127.0.0.1:8000/internal/usage`（同机回环）；启用 HTTPS 后可保持回环 |
| `CC_CLOUD_USAGE_SECRET` | 与 ccmama-cloud 的 `CC_CLOUD_USAGE_SECRET` 一致 |
| `CC_PRICE_*` | 可选，仅影响成本估算（按 DashScope 实际单价核对） |
| `CC_AWAY_SILENCE_SECONDS` / `CC_AWAY_GRACE_SECONDS` 等 | 可选，默认值即可 |

## 启动 / 冒烟 / 回滚

```bash
cd /opt/ccmama/english
sudo docker compose config -q
sudo docker compose build
sudo docker compose up -d
sudo docker compose ps
sudo docker compose logs --tail=100 gateway   # 应看到 worker 注册到 LiveKit，无致命报错
sudo docker inspect --format '{{.State.Health.Status}}' ccmama-gateway
```

## 更新部署（发版）

在本机（仓库根）把 `integration/child-english-base` 上已提交的代码传到服务器（只传跟踪文件，不动服务器 `.env`）：

```bash
git archive --format=tar HEAD src pyproject.toml Dockerfile docker-compose.yml .dockerignore deploy \
  | ssh ccmama-ecs 'tar -xf - -C /opt/ccmama/english'
```

在服务器重建并重启（走 ECS 内网镜像源；依赖没变时命中缓存）：

```bash
cd /opt/ccmama/english
sudo env PIP_INDEX_URL=http://mirrors.cloud.aliyuncs.com/pypi/simple/ \
  PIP_TRUSTED_HOST=mirrors.cloud.aliyuncs.com \
  APT_MIRROR=mirrors.cloud.aliyuncs.com docker compose build
sudo docker compose up -d
```

验证：

```bash
sudo docker inspect --format '{{.State.Health.Status}}' ccmama-gateway   # healthy
sudo docker logs --tail=20 ccmama-gateway     # 应看到 registered worker
sudo docker exec ccmama-gateway python -c "import ccmamaenglish; print(ccmamaenglish.__version__)"
```

- 发版时把 `docker-compose.yml` 的 `image` 标签同步成 `pyproject.toml` 的版本号（如 `0.7.0`）。
- 若改动用量上报 wire 字段（`gateway/usage.py` ↔ ccmama-cloud `usage_ingest.py`），先发 ccmama-cloud，再发网关。

回滚：`sudo docker compose down`，恢复上一版代码后重新 `build && up -d`。

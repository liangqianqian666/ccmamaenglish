# CCmamaEnglish

无屏儿童英语语音教练：网关（底座 B）+ `AgentProfile` 业务插件。改代码前先读对应文档。

- 架构、seam 规则、决策索引 → `ARCHITECTURE.md`
- 领域词表（代码与测试命名用它） → `GLOSSARY.md`
- 产品与工程原则 → `DESIGN_PRINCIPLES.md`
- 已定决策 → `docs/adr/` ｜ 规格 → `specs/` ｜ Demo 手册 → `docs/DEMO.md`
- LiveKit Agents 生命周期/事件/低延迟选项注意点 → `docs/livekit-notes.md`（改网关事件桥、启动链路或 turn handling 前读）
- 品牌色板、logo 与人物素材 → `docs/BRAND.md`（源图在本地 `brand/`，已 gitignore，不入库）
- 免费游戏站（balloon / market / phonics / sentence，含品牌 SVG 图标与词图） → `../freegame`（并行 worktree 在 `../freegame-wt/`，规则看该仓 `.claude/CLAUDE.md`；游戏功能不要在本仓开 worktree）
- 服务器部署、容器与回滚 → `deploy/README.md`
- 上线统一 TODO（唯一真相源，私有仓；开头「进行中」段 = 当前待办，接手先读它再动代码） → `../ccmama-cloud/docs/TODO.md`

## 检查

```bash
.venv/bin/pytest -q   # 全离线：无网络、无音频
.venv/bin/mypy src    # 只查 src
```

与 CI 相同。首次克隆启用 pre-commit hook：`git config core.hooksPath .githooks`。

## 分支与发布

三条线：`main` = 稳定/发布镜像（GitHub 默认分支，所有 tag 可达）；`integration/child-english-base` = 唯一开发/集成分支（版本号与 tag 的真相源）；`feat/<name>` = 短命功能分支（一功能一 worktree，合入即删）。`ticket/<NN>-<slug>` 是按 ticket 命名的功能分支；`prototype/<name>` 是一次性探索，永不合并。

回合只有一条方向：**integration → main**，永不反向。

- 功能回合：`feat/x` 开发完合入 `integration/child-english-base`，再删 worktree 与分支。
- 发布回合（每次发版都做，别让 main 掉队）：
  1. 在 integration 上：功能提交 → `chore(release): vX.Y.Z`（只改 `pyproject.toml` 与 `src/ccmamaenglish/__init__.py` 两处版本号）→ `git tag -a vX.Y.Z` 打在发布提交上，写一句发布说明。
  2. `git checkout main && git merge --ff-only integration/child-english-base`
  3. `git push origin main integration/child-english-base --tags`
- 版本号用 SemVer（`vX.Y.Z`）；0.x 时新功能进次版本号（0.5 → 0.6），bugfix 进修订号（0.5.1）。CI `release-tag` 校验 tag 是 annotated 且等于 `v`+`pyproject` 版本；`tests/test_version.py` 守护两处版本号一致。

前后端配合：网关后端与 H5 静默客户端（`web/h5/`）同仓同版本一起发；账号端/账号在私有仓 `ccmama-cloud` 独立发布。跨仓契约三处——room metadata（`child` 对象与 `device_id`，向后兼容）、6 音色清单（ADR-0007，两仓各一份同步）、用量上报 wire 字段（`gateway/usage.py` ↔ ccmama-cloud `usage_ingest.py`）。发版若动了这些，发布说明要写明账号端需同步到的 commit。

## 并行开发（worktree）

一个功能一个 worktree，各用独立分支和 `.venv`，互不干扰：

- 创建：`scripts/new-worktree.sh <name> [base-ref]`（默认从 `integration/child-english-base` 切，分支不存在则 HEAD；脚本会打印路径与收尾命令）。Claude Code 里用 `/sisi-newworktree <name>`。
- 清理：Claude Code 里用 `/sisi-rmworktree <name>`；手动则按脚本打印的 `git worktree remove` + `git branch -d`。
- 已有的 worktree 想在当前 Claude Code 会话里直接干活：用 `EnterWorktree`（`path` 指到 `.worktrees/<name>`），不用另开终端。
- 在 worktree 里干活时，所有 git 命令都显式 `cd .worktrees/<name>` 或 `git -C .worktrees/<name>`，别依赖当前目录（并行命令容易跑错到主检出）。

## 约定

- 主检出可能被另一会话同时修改：提交只 `git add` 自己的明确路径（不 `git add -A`），提交前用 `git diff --cached --stat` 核对暂存内容；push 前用 `git log --oneline origin/<branch>..HEAD` 确认不会把另一个会话未推的提交一起推上去。

- 改 `web/h5/index.html` 前先读 `tests/test_h5_demo.py`：静默屏契约（无 `@keyframes` / `requestAnimationFrame` / `innerHTML`、静态文字白名单、`height:50vh`、id 与退出按钮写法）由它守护。
- 网关只依赖 `profiles/base.py` 的 `AgentProfile` 契约，不 import 具体 Profile（`test_gateway_boundary.py` 守护）。
- 测试只用假事件源 / 注入的时钟、sleep、speaker、publisher 驱动 seam，不碰真实 LiveKit、网络或等待。共享假实现（`FakeEngine` / `RecordingLogger` / `FixedClock` / `Speaker` / `EndRequester` / `RecordingPublisher` / `ManualSleep`）放 `tests/support/fakes.py`，不要在各测试文件重复定义。
- 新 Profile 能力走 `profiles/base.py` 的可选 Protocol（`*Aware` / `SessionIdentity`），不并入 `AgentProfile`，保持 Stub/Echo 的 `isinstance` 兼容；清单以 `profiles/base.py` 为准。
- 加/改音色：网关 `profiles/child_english/voice_config.py` 与私有账号端仓 `ccmama-cloud` 的 `config.py` 各有一份 6 音色清单，两边同步（ADR-0007）。
- 账号端页面与账号在私有仓 `ccmama-cloud`；会话上下文经 room metadata（`child`、`device_id`）传入网关。

## Agent skills

### Issue tracker

本地 markdown：issue 在 `.scratch/<feature>/`，规格在 `specs/000N-*.md`。见 `docs/agents/issue-tracker.md`。

### Triage labels

五个 triage 角色标签：`needs-triage` / `needs-info` / `ready-for-agent` / `ready-for-human` / `wontfix`。见 `docs/agents/triage-labels.md`。

### Domain docs

single-context：根 `GLOSSARY.md` + `docs/adr/`。见 `docs/agents/domain.md`。

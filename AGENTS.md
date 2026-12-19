# CCmamaEnglish

无屏儿童英语语音教练：网关（底座 B）+ `AgentProfile` 业务插件。改代码前先读对应文档。

- 架构、seam 规则、决策索引 → `ARCHITECTURE.md`
- 领域词表（代码与测试命名用它） → `GLOSSARY.md`
- 产品与工程原则 → `DESIGN_PRINCIPLES.md`
- 已定决策 → `docs/adr/` ｜ 规格 → `specs/` ｜ Demo 手册 → `docs/DEMO.md`
- 品牌色板、logo 与人物素材 → `docs/BRAND.md`（源图在本地 `brand/`，已 gitignore，不入库）

## 检查

```bash
.venv/bin/pytest -q   # 全离线：无网络、无音频
.venv/bin/mypy src    # 只查 src
```

与 CI 相同。首次克隆启用 pre-commit hook：`git config core.hooksPath .githooks`。

## 发布

- 版本号用 SemVer（`vX.Y.Z`；0.x 时新功能进次版本号）。tag 与 `pyproject.toml`、`src/ccmamaenglish/__init__.py` 的版本保持一致，CI 在推 tag 时校验。
- 顺序：功能提交 → `chore(release): vX.Y.Z`（只改这两处版本号）→ `git tag -a vX.Y.Z` 打在发布提交上，写一句发布说明 → 代码和 tag 一起 push。

## 并行开发（worktree）

一个功能一个 worktree，各用独立分支和 `.venv`，互不干扰：

- 创建：`scripts/new-worktree.sh <name> [base-ref]`（默认从 `integration/child-english-base` 切，分支不存在则 HEAD；脚本会打印路径与收尾命令）。Claude Code 里用 `/sisi-newworktree <name>`。
- 清理：Claude Code 里用 `/sisi-rmworktree <name>`；手动则按脚本打印的 `git worktree remove` + `git branch -d`。

## 约定

- 主检出可能被另一会话同时修改：提交只 `git add` 自己的明确路径（不 `git add -A`），提交前用 `git diff --cached --stat` 核对暂存内容。

- 改 `web/h5/index.html` 前先读 `tests/test_h5_demo.py`：静默屏契约（无 `@keyframes` / `requestAnimationFrame` / `innerHTML`、静态文字白名单、`height:50vh`、id 与退出按钮写法）由它守护。
- 网关只依赖 `profiles/base.py` 的 `AgentProfile` 契约，不 import 具体 Profile（`test_gateway_boundary.py` 守护）。
- 测试只用假事件源 / 注入的时钟、sleep、speaker、publisher 驱动 seam，不碰真实 LiveKit、网络或等待。
- 新 Profile 能力走可选 Protocol（`SessionCapAware` / `SessionIdentity` / `ParentReportAware` / `ParentCommandAware`），不并入 `AgentProfile`，保持 Stub/Echo 的 `isinstance` 兼容。
- 加/改音色：网关 `profiles/child_english/voice_config.py` 与私有家长端仓 `ccmama-cloud` 的 `config.py` 各有一份 6 音色清单，两边同步（ADR-0007）。
- 家长端页面与账号在私有仓 `ccmama-cloud`；会话上下文经 room metadata 的 `child` 对象传入网关。

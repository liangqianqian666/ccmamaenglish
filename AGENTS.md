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

## 并行开发（worktree）

一个功能一个 worktree，各用独立分支和 `.venv`，互不干扰（Claude Code / Codex / 手动通用）：

```bash
scripts/new-worktree.sh <name> [base-ref]   # 默认从 HEAD 切；功能分支传 integration/child-english-base
```

脚本建 `.worktrees/<name>` + 分支 `feat/<name>`，软链 `.env` 与 `brand/`，建独立 `.venv` 并装 `.[dev]`。
Claude Code 里直接 `/sisi-newworktree <name>` 创建、`/sisi-rmworktree <name>` 清理（等价于跑脚本，默认从 `integration/child-english-base` 切）。
在该目录里起各自的 agent 会话；收尾 `git worktree remove .worktrees/<name>` + `git branch -d feat/<name>`。
`.worktrees/` 与 `.claude/worktrees/` 都是本地忽略目录，不入库。

## 约定

- 改 `web/h5/index.html` 前先读 `tests/test_h5_demo.py`：静默屏契约（无 `@keyframes` / `requestAnimationFrame` / `innerHTML`、静态文字白名单、`height:50vh`、id 与退出按钮写法）由它守护。
- 网关只依赖 `profiles/base.py` 的 `AgentProfile` 契约，不 import 具体 Profile（`test_gateway_boundary.py` 守护）。
- 测试只用假事件源 / 注入的时钟、sleep、speaker、publisher 驱动 seam，不碰真实 LiveKit、网络或等待。
- 新 Profile 能力走可选 Protocol（`SessionCapAware` / `SessionIdentity` / `ParentReportAware` / `ParentCommandAware`），不并入 `AgentProfile`，保持 Stub/Echo 的 `isinstance` 兼容。

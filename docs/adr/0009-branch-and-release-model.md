# 分支与发布模型：main 为发布镜像，integration 为唯一开发线

## Status

Accepted（2026-12-19）

## Context

仓库有 `main` 与 `integration/child-english-base` 两条长期分支，但没有明文约定谁是主、怎么回合，导致 `main` 掉队：截至 2026-12-19，`main` 停在 `v0.1.0` 时代（最后一个提交是 CI 升级），落后 integration 42 个提交；tag `v0.2.0`~`v0.5.0` 都只挂在 integration 上。GitHub 默认分支是 `main`，于是线上看起来还停在 0.1.0，出现「两套真相」。

现状事实：

- CI（`.github/workflows/ci.yml`）已经 `branches: [main, "integration/**"]` + `tags: ["v*"]`，`release-tag` 校验 tag 是 annotated 且等于 `v`+`pyproject.toml` 版本。
- 版本号有两处：`pyproject.toml` `[project] version` 与 `src/ccmamaenglish/__init__.py` `__version__`，由 `tests/test_version.py` 守护一致。
- 并行开发用 worktree（`scripts/new-worktree.sh`）默认从 `integration/child-english-base` 切 `feat/<name>` 分支。
- 所有 `ticket/03~13`、`integration/ticket-02` 已合入 integration；`feat/启动监控`（含 ADR-0008）是当前未合入的活动分支。

## Decision

- **main = 稳定/发布镜像**，GitHub 默认分支，所有 tag 都可达。只接受来自 integration 的 `--ff-only` 快进；**永不直接提交、永不反向合并**。
- **integration/child-english-base = 唯一开发/集成分支**，版本号与 tag 的真相源。所有功能从它切、合回它，发布操作也在这里做。分支名暂时保留（CI glob、worktree 脚本、历史 tag 都指着它），等新增第二个 profile 时再改成中性名 `develop`。
- **feat/\<name\>（worktree 分支）** = 短命功能分支，合入 integration 后删除。`ticket/<NN>-<slug>` 是按 ticket 命名的功能分支；`prototype/<name>` 是一次性探索，**永不合并**，验证完删掉或把结论写进 ADR。
- **回合只有一条方向：integration → main**。因为 integration 永远是 main 的超集（严格 fast-forward），不存在 main → integration 的反向合并；「回合」不是单独的仪式，而是发布流程的最后一步。

发布流程（每次发版都做，别让 main 掉队）：

1. 在 integration 上：功能提交 → `chore(release): vX.Y.Z`（只改两处版本号）→ `git tag -a vX.Y.Z` 打在发布提交上，写一句发布说明。
2. `git checkout main && git merge --ff-only integration/child-english-base`
3. `git push origin main integration/child-english-base --tags`

版本号：SemVer `vX.Y.Z`；0.x 阶段新功能进次版本号（0.5 → 0.6），bugfix 进修订号（0.5.1）。release 提交里除版本号两处外不夹带其他改动。

## Considered Options

- **git-flow（develop + release/\* + hotfix/\*）**：release/hotfix 额外分支对独立开发者太重，放弃。
- **GitHub Flow（main + 短命分支，tag 打 main）**：最接近，但并行 worktree + 多会话并发需要一条长期集成分支做缓冲；integration 已经存在，顺势用它。
- **Trunk-based（全在 main）**：与并行 worktree 冲突，且 main 要当「发布镜像」不该被开发提交直接污染，放弃。
- **现在改 integration 分支名**：纯外观，迁移成本（CI glob、脚本、历史 tag）高于收益，推迟。

## Consequences

- 新增纪律：发布后立刻把 main 快进，作为发布流程的固定一步；main 从此不再落后。
- main 不再是第二套真相：tag 始终能从 main 到达。
- CI 不变（已覆盖 main + `integration/**` + `v*`）。
- `AGENTS.md` 的「发布」「并行开发」两节按本 ADR 更新。
- 前后端配合：网关后端 + H5 静默客户端（`web/h5/`）同仓同版本一起发；账号端/账号在私有仓 `ccmama-cloud` 独立发布。跨仓契约两处——room metadata 的 `child` 对象（向后兼容）、6 音色清单（ADR-0007，两仓各一份同步）。发版若动了这两处，发布说明要写明账号端需同步到的 commit。

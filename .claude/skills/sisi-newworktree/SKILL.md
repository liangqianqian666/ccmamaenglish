---
name: sisi-newworktree
description: 为一个或多个新功能创建并行开发用的 git worktree（.worktrees/<name> + 分支 feat/<name> + 独立 .venv），并在 Warp 里开好对应标签页。用户说开 worktree、并行开发某个功能，或输入 /sisi-newworktree 时使用。
---

参数：`$ARGUMENTS`

参数是空格分隔的一到多个功能短名（如 `h5-progress`，或 `newgame1 newgame2 newgame3 icon`），可选的 `--base <ref>` 指定基点。短名不带 `feat/` 前缀，会同时用作目录 `.worktrees/<name>` 和分支 `feat/<name>`。

- 没有给出短名时先问用户要建哪些功能，一个词一个。多个名字时逐个创建，每个都是独立 worktree。
- `--base` 可省略，脚本默认 `integration/child-english-base`（分支不存在则 HEAD）；有 `--base` 时透传为脚本的第二个参数。
- 在仓库根目录逐个执行：

```bash
scripts/new-worktree.sh <name> [base-ref]
```

- 某个名字失败（如分支 `feat/<name>` 已存在）时如实转告，不要私自换名；继续处理其余名字。
- 全部创建成功后，用 Warp 为每个 worktree 开一个标签页（仅当 `/Applications/Warp.app` 存在，否则跳过并只打印路径）：

```bash
open "warp://action/new_tab?path=<worktree 的绝对路径>"
```

  Warp 的 URL scheme 不能自动执行命令，所以标签页只会落在 worktree 目录里。
- 汇报：每个 worktree 的路径与分支，以及 Warp 标签页里需要输入 `claude`（或 `codex`）回车启动会话。不要替用户切进去，也不要关闭用户已有的标签页。

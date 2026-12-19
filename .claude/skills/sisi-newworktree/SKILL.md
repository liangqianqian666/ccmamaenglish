---
name: sisi-newworktree
description: 为一个新功能创建并行开发用的 git worktree（.worktrees/<name> + 分支 feat/<name> + 独立 .venv）。用户说开 worktree、并行开发某个功能，或输入 /sisi-newworktree 时使用。
---

参数：`$ARGUMENTS`

第一个词是功能短名（如 `h5-progress`），可选的第二个词是 base-ref。短名不带 `feat/` 前缀，会同时用作目录 `.worktrees/<name>` 和分支 `feat/<name>`。在仓库根目录执行：

```bash
scripts/new-worktree.sh <name> [base-ref]
```

- `<name>` 为空时先问用户功能短名，一个词即可。
- `base-ref` 可选，直接透传给脚本；不传时脚本默认 `integration/child-english-base`（分支不存在则 HEAD）。
- 分支 `feat/<name>` 已存在导致失败时如实转告，不要私自换名。
- 成功后只汇报 worktree 路径和下一步：在两个终端分别 `cd .worktrees/<name> && claude`（或 `codex`）。不要替用户切进去。

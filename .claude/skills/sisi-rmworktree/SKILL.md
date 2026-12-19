---
name: sisi-rmworktree
description: 清理 Parallel feature worktree（.worktrees/<name> 与分支 feat/<name>）的 git worktree。用户说删掉/收尾/清理 worktree，或输入 /sisi-rmworktree 时使用。
---

参数：`$ARGUMENTS`

第一个词是功能短名（如 `h5-progress`），不带 `feat/` 前缀。为空时先列出 `.worktrees/` 下的 worktree 让用户选。

删除前先检查，两项都干净才执行：

```bash
git -C .worktrees/<name> status --short                     # 必须为空
git merge-base --is-ancestor feat/<name> integration/child-english-base
```

两项通过后，在仓库根目录执行：

```bash
git worktree remove .worktrees/<name>
git branch -d feat/<name>
```

未合并或工作区不干净时停下来如实汇报，问用户如何处理，不要用 `--force` 或 `-D`。

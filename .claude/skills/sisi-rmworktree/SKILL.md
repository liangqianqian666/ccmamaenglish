---
name: sisi-rmworktree
description: 清理 Parallel feature worktree（.worktrees/<name> 与分支 feat/<name>）的 git worktree。用户说删掉/收尾/清理 worktree，或输入 /sisi-rmworktree 时使用。
---

参数：`$ARGUMENTS`

参数是空格分隔的一到多个功能短名（如 `h5-progress`，或 `newgame1 newgame2 newgame3 icon`），不带 `feat/` 前缀。为空时先列出 `.worktrees/` 下的 worktree 让用户选。

对每个名字分别检查，两项都干净才删除：

```bash
git -C .worktrees/<name> status --short                     # 必须为空
git merge-base --is-ancestor feat/<name> integration/child-english-base
```

两项通过后，在仓库根目录执行：

```bash
git worktree remove .worktrees/<name>
git branch -d feat/<name>
```

- 某个名字未合并或工作区不干净时，跳过它并如实汇报，问用户如何处理，继续处理其余名字；不要用 `--force` 或 `-D`。
- Warp 里为该 worktree 开的标签页无法由脚本关闭，汇报时提醒用户在 Warp 里手动关掉对应的标签页。

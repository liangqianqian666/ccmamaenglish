# Issue tracker：本地 Markdown

本仓 issue 以 markdown 文件存于 `.scratch/`；正式规格存于 `specs/`。

## 约定

- **规格（spec）**：`specs/000N-<slug>.md`（入库、从 `0001` 编号；`CLAUDE.md` 引用它）。`/to-spec` 写这里。
- **ticket**：每票一个文件 `.scratch/<feature-slug>/issues/<NN>-<slug>.md`，从 `01` 编号，绝不合并成单一 tickets 文件。`.scratch/` 已 gitignore。
- 三态状态用文件顶部的 `Status:` 行记录（角色字符串见 `triage-labels.md`）。
- 评论与对话历史追加在文件底部 `## Comments` 标题下。

## 现有 ticket 形态

在途 ticket 长这样（参照 `.scratch/low-latency-and-live-transcript/issues/`）：

```
# NN: 标题

**What to build:** …

**Blocked by:** NN, NN — 或 `None (can start immediately)`

**Status:** ready-for-agent

- [ ] checklist 项
```

## 当 skill 说「发布到 issue tracker」

写新规格到 `specs/000N-<slug>.md`；写 ticket 到 `.scratch/<feature-slug>/issues/`（目录不存在则创建）。

## 当 skill 说「取相关 ticket」

读指定路径的文件；用户通常直接给路径或票号。

## Wayfinding 操作

供 `/wayfinder` 使用。**map** 是一个文件，每个 ticket 一个 **child** 文件。

- **Map**：`.scratch/<effort>/map.md`（Notes / Decisions-so-far / Fog 主体）。
- **Child ticket**：`.scratch/<effort>/issues/NN-<slug>.md`，从 `01` 编号，问题在正文；`Type:` 行记类型（`research`/`prototype`/`grilling`/`task`）；`Status:` 行记 `claimed`/`resolved`。
- **Blocking**：顶部 `Blocked by: NN, NN` 行；列出的文件全部 `resolved` 才解除阻塞。
- **Frontier**：扫 `.scratch/<effort>/issues/` 里 open、未阻塞、未认领的文件，按编号取第一个。
- **Claim**：动手前先写 `Status: claimed` 并保存。
- **Resolve**：在 `## Answer` 标题下追加答案，设 `Status: resolved`，再到 `map.md` 的 `## Decisions so far` 下加一条上下文指针（gist + 链接）。

# 手动难度控制：去掉自动升级与事后降级建议

## Status

Accepted

## Context

原难度模型（ARCHITECTURE 决策 #5）是「自动升级 + 监护人事后降级」：`signal_classifier` 在连续两轮流利时自动 +1，监护人在会话结束后看报告确认降级。现在监护人在会话中就能实时展开孩子屏上的监督面板并手动 ± 难度，两套驱动会互相顶撞——点「难度-」后下一轮流利回复又被自动升级顶回去；「事后降级建议」也因为监护人已实时控制而变得冗余。

## Decision

- 去掉自动升级：`signal_classifier` 不再在流利连击时提升 Level，只负责分类（FLUENT / PARTIAL_SUCCESS / HELP / STUCK / PENDING，供报告 metrics 使用）。
- Level 只由手动 ±：难度+ 到 L5 封顶、难度- 到 L1 封底，步长 1；起始 Level 仍按年龄映射。
- 手动调级记为 `level_change_event`，`reason=parent_adjust`（已废除的 `auto_upgrade` 与 `parent_downgrade` 不再出现）。
- 删除报告里的 `session.suggested_action` / `session.suggested_level` 与顶层 `parent_action` 块，及相应的降级建议逻辑（`ReportConfig` / `suggested_action()` / `apply_parent_decision` / `ParentDecision`）；保留 `metrics` 汇总与 `level_change_events`。

## Considered Options

- **保留自动升级 + 手动覆盖**：否——两套驱动互相顶，语义混乱，监护人按钮形同虚设。
- **自动升级降级为「建议 + 监护人确认」**：否——UI 多一步确认，MVP 直接手动更简单、更可控。
- **完全手动**：采纳。

## Consequences

- 决策 #5 的「自动升级」一半作废；「监护人降级」从「事后确认」改为「会话中实时」。
- `level_change_events` 不再出现 `auto_upgrade`；`tools/demo_evidence.py` 与断言自动升级的测试需同步更新。
- 监护人若不盯着，孩子可能停在起始 Level，失去 i+1 的自动挑战——这是明确接受的取舍（手动可控 > 自动挑战）。
- 报告顶层从五块（session / metrics / level_change_events / turns / parent_action）减为四块。

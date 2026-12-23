# 许可证与品牌资产策略：PolyForm Noncommercial + 品牌保留所有权利

## Status

Accepted（2026-12-19，tag `v0.4.0` 起生效；此前 `v0.1.0`–`v0.3.0` 已以 Apache-2.0 发布）

## Context

项目已在公开仓库（`liangqianqian666/ccmamaenglish`）发布了 `v0.1.0`–`v0.3.0` 三个 Apache-2.0 版本；商业规划把壁垒放在托管服务（私有仓 `ccmama-cloud`）、课程内容、监护人功能与品牌上。作者不希望他人把代码直接商用，也不希望 CCmama 品牌形象（名称、logo、角色形象）被商用。

## Decision

- 代码、文档与测试：自许可证变更提交起改为 **PolyForm Noncommercial License 1.0.0**（source-available；允许个人、学习、研究、公益等非商业用途，商业用途须作者书面许可）。
- 已发布的 `v0.1.0`–`v0.3.0` 保持 Apache-2.0 不撤回（既有副本的授权不可撤销）。
- CCmama 品牌资产（名称、wordmark / logo、角色形象、`web/h5/assets/` 下图片）独立于两套许可证，**保留所有权利**；仅允许在未修改的本仓库副本中作个人非商业学习与评估。
- 品牌源图只放本地 `brand/`（gitignore，不入库），公开仓库只保留 `web/h5/assets/` 两张页面派生图；`.githooks/pre-commit` 与 CI 守卫禁止 `brand/`、`.env` 入库。
- 声明写在 `LICENSE`、`NOTICE`、`README.md` 与 `docs/BRAND.md`。

## Considered Options

- **保持 Apache-2.0**：否——明确允许他人商用。
- **AGPL-3.0**：否——仍是 OSI 开源且允许商用（只对网络服务强制开源衍生）。
- **仓库转私有 / 闭源**：否——仍希望公开源码与设计文档，保留可信度与作品展示价值。
- **PolyForm Noncommercial 1.0.0**：采纳。未来若想「N 年后自动开源」，可再评估 BSL 1.1。

## Consequences

- 仓库不再是 OSI 意义上的「开源」，文档统一称 source-available / 源码公开。
- 历史 tag 的授权不变，新版本按新许可证授权。
- 品牌声明是法律约束而非技术防复制（公开图片仍可下载）；正式维权仍需申请商标与法律确认。

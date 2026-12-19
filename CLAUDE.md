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

## 约定

- 改 `web/h5/index.html` 前先读 `tests/test_h5_demo.py`：静默屏契约（无 `@keyframes` / `requestAnimationFrame` / `innerHTML`、静态文字白名单、`height:50vh`、id 与退出按钮写法）由它守护。
- 网关只依赖 `profiles/base.py` 的 `AgentProfile` 契约，不 import 具体 Profile（`test_gateway_boundary.py` 守护）。
- 测试只用假事件源 / 注入的时钟、sleep、speaker、publisher 驱动 seam，不碰真实 LiveKit、网络或等待。
- 新 Profile 能力走可选 Protocol（`SessionCapAware` / `SessionIdentity` / `ParentReportAware` / `ParentCommandAware`），不并入 `AgentProfile`，保持 Stub/Echo 的 `isinstance` 兼容。

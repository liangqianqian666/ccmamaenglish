# 领域文档

工程类 skill 在探索代码库时如何消费本仓领域文档。

## 探索前先读这些

- 根目录 `GLOSSARY.md`；或
- 若根目录有 `GLOSSARY-MAP.md`，它指向每个 context 各自的 `GLOSSARY.md`，读与主题相关的每一份。
- `docs/adr/`：读涉及你要改的领域的 ADR。

以上文件不存在时**静默跳过**，不要提示缺失、不要主动建议创建；`/domain-modeling`（经 `/grill-with-docs` 到达）会在词条/决策真正落定时惰性创建。

## 文件结构

单 context（本仓即此）：

```
/
├── GLOSSARY.md
├── docs/adr/
│   └── 0001-….md
└── src/
```

多 context（根目录存在 `GLOSSARY-MAP.md` 时）：

```
/
├── GLOSSARY-MAP.md
├── docs/adr/                          ← 系统级决策
└── src/
    ├── ordering/
    │   ├── GLOSSARY.md
    │   └── docs/adr/                  ← context 级决策
    └── billing/
```

## 用词表里的词

输出里提到领域概念（issue 标题、重构建议、假设、测试名）时，用 `GLOSSARY.md` 定义的词，不要漂移成词表明确 Avoid 的同义词。

需要用的概念不在词表里时，那是信号：要么你在造项目不用的语言（重新考虑），要么真有缺口（记下来交给 `/domain-modeling`）。

## 标注 ADR 冲突

若输出与某 ADR 矛盾，显式指出，不要默默覆盖：

> _与 ADR-0007 矛盾，但值得重新讨论，因为……_

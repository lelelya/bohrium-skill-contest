# 来源与版本 · PROVENANCE

## 1. 随包 PDF 引擎 `scripts/pdfkit/`

- **来源**：本项目（玻尔·北信科分站赛第一期）同一作者在 **pa08 文献文档解析** 题中编写的
  纯标准库 PDF 阅读/结构引擎，位于 `planning/work/github-repo/pa08-research-pdf-parsing/scripts/pdfkit/`。
- **为什么随包**：评测镜像里第三方 PDF 库不可知；`pdfkit` 自带纯 Python 解析器 `minipdf.py`，
  在没有 PyMuPDF/pdfplumber/pypdf 的环境中仍能抽取文字。它同时提供与本题一致的
  `p<页>:b<块>` 定位口径，跨题可读。
- **本地复制日期**：2026-12-10；复制方式：整目录复制（未修改源码）。
- **入口**：`backends.open_document()` → `layout.analyze()` → `tables.detect()` → `structure.build()`。
- **已知取舍**：本 Skill 只使用它的版面/结构数据（块、章节、表格、页眉页脚、加密与无文本层判定），
  不使用其 `contract.py`（属于 pa08 的评测契约逻辑，已在复制时删除，避免死代码与误用）。
- **许可**：本项目自研代码，随本作品一同提交；无第三方再分发限制。

## 2. 本 Skill 自研部分

| 文件 | 作用 |
|---|---|
| `scripts/tl.py` | 入口与编排（probe/prepare/status/checkpoint/final/validate/selftest） |
| `scripts/tlcaser.py` | 案例容错解析、材料发现、范围识别、语言判定 |
| `scripts/tldoc.py` | 材料 → 段落块（角色、章节号、跨页合并、纯文本切分） |
| `scripts/tlguard.py` | 占位保护、回填、数字/引用/表格审计 |
| `scripts/tlterm.py` | 术语候选、术语表校验、块级一致率回扫 |
| `scripts/tlcontract.py` | `output_contract` 归一化与字段映射 |
| `scripts/tlbuild.py` | 装配 `result.json` 与可读副本、状态判定 |
| `scripts/contract_map.json` | 契约同义词扩展表（数据，不改代码即可加字段名） |

## 3. 运行时依赖

- Python **3.8+**（实测 3.12.14），仅标准库；
- 可选：PyMuPDF / pdfplumber / pypdf —— 有则用，无则回退自带的纯 Python 解析器；
- 无网络、无外部 Key、无 GPU。

## 4. 示例数据

- `examples/synthetic_source.txt` 与 `examples/synthetic_case.json` 是**虚构材料**（字段
  `synthetic: true` 明示），只用于演示接口，不可引用其任何"结论"；
- `examples/example_result.json` 是这份虚构材料跑出的真实产物（因此不带 `synthetic` 字段——
  它不是材料，是结果），文件首行另有 `synthetic_example: true` 标注，**不是任何正式案例的答案**。

## 5. 版本

- Skill `1.0.0`（2026-12-10）；`pdfkit` 引擎 `1.0.0`；
- 变更记录见 `SUBMISSION.md` 末尾。

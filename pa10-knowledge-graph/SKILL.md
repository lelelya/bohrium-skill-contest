---
name: cross-paper-knowledge-graph
description: Build one evidence-bound, queryable knowledge graph from the two research papers a case supplies (material.json / primary-material.json / secondary-material.json / corpus-manifest.json). Extracts entities and relations that must occur verbatim in the text, binds every node and edge to a source_id + organizer JATS paragraph_id + character span + quote, decides cross-paper merges with a written basis, keeps same-name and same-metric conflicts unmerged, executes at least three real queries with results and evidence, and emits result.json for any output_contract. Use when a case asks for a literature knowledge graph, entity-relation extraction, alias/canonical alignment, evidence binding, or graph queries over supplied papers.
---

# 文献知识图谱：抽得准、连得对、对得齐、回得去

一个案例给两篇论文的正文段落，产出一张**同一张图**：实体 + 关系 + **逐字证据** + **JATS 段落定位**，
并**当场执行 ≥3 个查询**给出结果与证据。图里每个节点、每条边都能回到具体段落和原文片段。

```bash
python3 /skills/weekly-skill/scripts/kg.py run --case /input/case.json --work /app/work --out /app/output
```

**默认路径 1 次工具调用**。不需要模型逐条写三元组，不需要先人工看材料；`complete` 由纯脚本达成。
路径不确定时先 `probe`（只读，不写文件）：

```bash
python3 /skills/weekly-skill/scripts/kg.py probe --case /input/case.json
python3 <skill>/scripts/kg.py run --case <case.json> --out <out>     # 显式给路径
```

`--case` 省略时依次尝试 `/input/case.json`、`/app/input/case.json`、`./case.json`、`./input/case.json`、`$PA10_CASE`。

## 输入（读实际文件，不按标签猜）

| 文件 | 用途 |
|---|---|
| `case.json` | `case_id`、`output_contract`（形状未知）、可能自带 `questions` |
| `material.json` | 两篇正文段落的汇总索引（与下面两文件常有重复副本） |
| `primary-material.json` / `secondary-material.json` | 第一篇 / 新增第二篇 |
| `corpus-manifest.json` | 各 DOI、作者、来源哈希、许可证 |
| `secondary-publisher.xml` | 供核对被线性化的行内公式；**不计为第三篇** |
| `secondary-publisher.xml` 之外若直接给 JATS/PDF/纯文本，也能读 | JATS→段落、PDF→探测后端、TXT→空行切段 |

段落 ID 一律以**材料里给的 `paragraph_id`** 为准；材料没有就**生成顺序 ID 并如实标注**。
**本 Skill 不输出 PDF 页码字段**，也不把自建序号称作原 PDF 页。

## `run` 做了什么

1. **发现输入**：定位 `case.json`，扫描材料目录，按名/形分类；同段落在多个文件重复 → 按 `(source, 文本哈希)` 合并并计数。
2. **抽实体**（按证据强度分层）：文中 `全称 (缩写)` 定义（校验首字母对应）＞ 受控词表命中 ＞ 复现≥2 次的上下文类型短语 ＞ 被引研究者 `X et al.`。
   同篇内缩写与全称**先并成一个对象**，避免同篇重复节点。
3. **只建显式关系**：同句两实体 + 中间出现 `uses / compares_with / outperforms / improves / evaluates_on / supports / contradicts` 动词模式；
   被动语态做方向校正；间隔 >14 词或中间夹着别的实体 → 不建边。**同句共现但无动词 → 只记 `candidate_relations`**（共现不是证据）。
   结论句成为 `conclusion` 节点，用 `concludes_about` 连到它谈到的对象。
4. **绑定证据**：`<source_id>#<paragraph_id>:c<start>-<end>` + 逐字 `quote` + 章节 + 证据强度 + 自述/转述立场（`author_claim` / `reported` / `unattributed`）+ 条件（`on …`/`at …`）。
5. **跨篇对齐**（有依据才合并）：同名同类型、全称-缩写、文中别名；**同名不同义 → 不合并**并写 `conflicts`；
   材料/数据集类合并附加 `shared_term_warning`（通用术语≠同一样品/同一数据集/同一条件）。
6. **指标数值**：每个数值绑定 `(指标, 被测量对象, 段落)`；同一论文近似句子里数值不一致 → `numeric_disagreement`；两篇论文同指标不同值 → `cross_paper_value_difference`，**逐源保留、不取平均**。
7. **查询**：内置 4 条（跨篇共享对象及依据 / 各篇指标取值是否一致 / 方法到数据集或指标的最短证据路径 / 图谱清点）+ 案例自带问题；查不到 → `no_result` + 原因 + 已检索范围。
8. **契约化输出** + 自校验 + 落盘（见下）。

## 输出（`/app/output/`）

| 文件 | 内容 |
|---|---|
| `result.json` | **必需**：`output_contract` 全部字段 + `case_id` + `status`；`submission_meta` 里放 sources / degradations / material_gaps / contract_mapping / stats |
| `knowledge_graph.json` | 节点、边、观测、合并记录、冲突、候选关系、统计 |
| `queries.json` | 每条查询的问题、方法、答案、行、证据、`status`、`limitations` |
| `sources.json` | 每篇论文的 DOI/作者/年份/许可/哈希/后端/段落数/未报告项 |
| `validation_report.json` | 证据命中率、合并依据、冲突保留、契约覆盖、违规与警告 |
| `README.md` | 本次运行记录：状态、限制、复现命令 |

## `status` 的真实含义

- **`complete`**：至少两篇材料可读、图非空、每条节点/边证据**逐字命中**（命中率 1.0）、合并都有依据、≥3 条查询已执行、契约字段全部填出。
- **`partial`**：交付缺口 —— 只有一篇可读、契约字段填不出（`null`）、证据定位不可解析、查询不足 3 条。原因写在 `degradations`。
- **`failed`**：材料读不出正文（扫描件/加密/空目录）或图中没有节点；**不产出任何编造内容**。
- **`material_gaps`**：材料本身没写的字段（作者/年份/DOI/某指标值）→ `not reported` + 说明，**不降级**。
  校验器强制：`complete` 与 `degradations` 不能并存。

## 诚实边界

| 情况 | 行为 |
|---|---|
| 只有一篇论文 | 仍出图，`partial`，理由「无法做跨篇对齐」 |
| 扫描件 / 无文本层 PDF | 不 OCR、不猜；该源无段落 → `failed` 或 `partial`，写明各后端尝试结果 |
| 同名不同义（缩写展开不同/类型不同） | 不合并，`conflicts` + 两处定义原文 |
| 同指标不同值 | 逐源保留，`conflicts`，不平均、不择优 |
| 查询无结果 | `status: no_result` + 原因 + 已检索节点数 |
| 材料没有 JATS 段落 ID | 生成顺序 ID 并标 `locator_kind`，**绝不写成 PDF 页码** |

## 自查

```bash
python3 /skills/weekly-skill/scripts/kg.py selfcheck --out /app/output   # 退出码 0 = 证据与契约都过
```

更多：`references/SCHEMA.md`（字段字典）、`references/RULES.md`（判据）、`references/QUERIES.md`（查询语义）、
`references/LIMITS.md`（限制与已知风险）、`examples/`（一小一大两组示例，**示例不是正式案例答案**）。

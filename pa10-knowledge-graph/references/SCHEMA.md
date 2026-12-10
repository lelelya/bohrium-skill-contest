# Schema — 图谱与结果的字段字典

> 版本 `kg-skill/1.0`。`result.json` 的顶层是案例 `output_contract` 的字段（字段名随案例变），
> 下面是 `knowledge_graph.json` 与 `submission_meta` 里的稳定结构。

## 定位器（最重要的约定）

```
<source_id>#<paragraph_id>:c<char_start>-<char_end>
例：PMC1234567#pone.0012345.p003:c120-268
```

- `paragraph_id` 是**材料给出的组织方 JATS 段落 ID**；材料没给时生成为顺序 ID，并在 `locator_kind` 标注。
- `char_start/char_end` 是**该段原文的字符区间**（0 基、左闭右开），`quote` 必须等于 `text[start:end]`。
- **没有 `page` 字段**：定位器 schema 里不存在页码，避免把自建页码说成原 PDF 页。
- `locator_kind ∈ {jats_paragraph_id, generated_paragraph_index, text_block}`。

## 节点

| 字段 | 说明 |
|---|---|
| `id` | `N001…`，按（主篇优先、段落序、字符位、名称）全序分配，跨运行稳定 |
| `type` | `researcher / material / method / task / metric / dataset / conclusion / concept` |
| `name` | 规范名（优先取文中全称） |
| `aliases` | 同篇/跨篇见过的其它写法（缩写、大小写变体、定义全称） |
| `sources` | 出现该对象的 `source_id` 列表 |
| `confidence` | 0–1；`confidence_reason` 说明由哪些抽取依据构成 |
| `basis` | `acronym_definition / lexicon / context_typed / citation / conclusion_statement` |
| `occurrences` | 提及次数（不是段落数） |
| `evidence` | 逐字证据数组，字段见下（每节点最多 10 条，覆盖不同段落） |
| `merged_from` | 合并前各篇内的候选（`source_id` + 归一化名） |
| `merge_basis` | 每条跨篇合并的 `basis`、`note`、两侧名称与证据（`identical_surface_form` / `acronym_definition` / `in_text_alias`） |
| `shared_term_warning` | 材料/数据集/任务类跨篇合并时提示：通用术语≠同一样品/实例/条件 |

## 边

| 字段 | 说明 |
|---|---|
| `id` | `E001…` |
| `type` | `uses / compares_with / outperforms / improves / evaluates_on / supports / contradicts / concludes_about` |
| `subject` / `object` | 节点 id（方向由 `direction_rule` 说明） |
| `direction_rule` | 主动语序 / 被动校正 / 结论句包含关系 |
| `polarity` | `positive / negative`（空隙里有 not/no/fail 时记 negative） |
| `stance` | `author_claim`（作者自述）/ `reported`（转述他人）/ `unattributed` |
| `evidence_strength` | `direct`（间隔 ≤8 词）/ `weak` |
| `conditions` | 条件短语（`on WMT14`、`at 25 °C`…），带定位器 |
| `evidence` | 逐字证据（最多 4 条，可跨篇） |
| `confidence` | 0–1 |

## 证据记录

```json
{"source_id":"S1","paragraph_id":"p003","section":"results",
 "quote":"…verbatim…","char_start":120,"char_end":268,
 "locator":"S1#p003:c120-268","locator_kind":"jats_paragraph_id",
 "strength":"direct","evidence_kind":"body"}
```

## 观测（指标-数值）

```json
{"node":"N012","metric":"accuracy","observed_on":"the CNN","value_raw":"91.4%","value_num":91.4,
 "unit":"%","source_id":"S1","paragraph_id":"p001","section":"abstract",
 "quote":"…","locator":"S1#p001:c80-200"}
```

`observed_on` 是「这个数值测的是谁」；跨篇比较按 (指标, 被测量对象) 对齐，条件不同的数值不会被合成一个结论。

## 查询

```json
{"id":"Q2","question":"…","question_zh":"…","source":"builtin|case","executed":true,
 "method":"…","status":"answered|no_result","answer":"…","rows":[…],
 "subgraph":{"nodes":["N001"],"edges":["E002"]},"evidence":[…],
 "limitations":[…],"undetermined":[…],"matched_nodes":["N004"]}
```

## `submission_meta`

| 字段 | 说明 |
|---|---|
| `case_id` / `status` | 案例标识 / `complete｜partial｜failed` |
| `sources` | 每篇论文的 DOI/作者/年份/许可/哈希/后端/段落数/`not_reported` 列表 |
| `degradations` | **交付缺口**（会让 status 变成 `partial`） |
| `material_gaps` | **材料缺口**（原文没写，不降级） |
| `uncertainties` | 自动检出的不确定性（数值不一致、元数据缺口、同名冲突、低置信抽取、共现非证据、查询空结果） |
| `contract_shape` / `contract_mapping` | 契约形状，以及每个契约字段由哪个规范值填充、怎么匹配的 |
| `stats` | 节点/边/类型计数、覆盖率（段落数、按源） |
| `run` | 输入目录、扫到的文件、解析说明 |
| `delta` | 增量更新时：保留的旧 id 数、新增数、冲突 |

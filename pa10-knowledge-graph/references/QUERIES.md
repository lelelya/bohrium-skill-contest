# Queries — 查询语义与「查不到」的处理

题面要求**至少 3 个真实执行的查询**，给出**结果子图 + 支撑证据 + 无法确定的关系**。
本 Skill 每次 `run` 都执行下面 4 条内置查询，并在案例自带 `questions` 时追加回答（`source=case`）。
所有查询都是**在已建图上真的跑**，不是模板填空：`rows` 来自节点/边/观测，`evidence` 来自产出的证据记录。

## Q1 跨篇共享对象及合并依据

- **方法**：筛 `sources` 含两篇的节点（即合并后的节点），按来源数、出现次数排序。
- **rows**：`node`、`name`、`type`、`merge_basis`（`identical_surface_form｜acronym_definition｜in_text_alias`）、每篇各 1 条证据。
- **无结果**：`no_result` + 「没有任何对象在两篇中都出现」，并说明合并需要文中依据。

## Q2 各篇指标取值是否一致

- **方法**：指标节点 × 数值观测；观测在抽取时就绑定了 `(指标, 被测量对象, 段落)`。
- **rows**：`metric`、`values_by_source`（每篇的值 + 被测量对象 + 证据定位）、`agreement`（`same_value_and_subject｜kept_separate`）。
- **判定口径**：值或对象不同 → `kept_separate`，附「逐源保留，不合成单一结论」。
- **无结果**：`no_result` + 「没有能在同句内绑定到段落的指标-数值对」，并说明绑定条件（指标名与数字同句、90 字符内）。

## Q3 最常出现的方法 ↔ 最常出现的数据集/指标：最短证据路径

- **方法**：在显式边上做 BFS，最多 3 跳；对 top-3 方法 × top-3 锚点依次尝试，取第一条有结果的路径。
- **rows**：`subject/object`、`path_nodes`、`edges`（类型、立场、证据强度、条件、证据）、`hops`。
- **无结果**：`no_result` + `undetermined`（列出被问的两点、已尝试的配对、共现候选数），并明确「共现不是证据」。

## Q4 图谱清点

- **方法**：计数。
- **rows**：节点/边数、按类型计数、两篇共有节点数、证据记录数、冲突数、候选合并数、共现候选数。
- 这条永远 `answered`，用于让人快速判断图的规模是否合理。

## 案例自带问题（`case.json.questions`）

1. 问题先与**节点名/别名**做词边界匹配（命中记 `matched_nodes`），再做意图判定：
   `conflict/disagree` → 冲突清单；`shared/both papers` → 跨篇节点；`how many/count` → 计数；
   `value/score/performance/metric` → 指标观测；`relation/link/connect/path/between` → 最短路径；否则 → 实体卡片（节点 + 邻接边）。
2. 命中不了任何节点 → `no_result`，`limitations` 说明「问题里没有在原文逐字出现的对象」。
3. 每次回答都带 `executed: true`、`method`、`rows`、`evidence` 与 `limitations`，便于复核。

## 设计取舍

- **不猜测**：问题里若出现原文没有的对象（同义改写、上位概念），本 Skill 明确回答查不到，而不是用领域知识补一个答案。
- **子图而非长文**：`subgraph.nodes/edges` 给出可复现的子图 id，评审核对时不必读整张图。
- **无结果也计数**：`validation_report.json` 记录 `queries_total / queries_executed / queries_answered / queries_no_result`，让「诚实空结果」可见。

# Rules — 判据（每条都能被脚本复核）

题面的四个关注点在这里变成可执行判据。任何一条不满足，`validation_report.json` 会写违规项。

## 抽得准（实体必须真实出现）

1. 实体只能来自四种依据：
   - `acronym_definition`：文中出现 `全称 (缩写)`，且**缩写字母按顺序对应全称各词首字母**（`We evaluate the convolutional neural network (CNN)` → 全称是名词短语，不是整句）；
   - `lexicon`：受控词表命中（`scripts/kglib/lexicon.json`，可改）；
   - `context_typed`：模式 `we propose/use … X`、`on X dataset`、`X reagent/sample` 捕获，且**该短语在整案复现 ≥2 次**；
   - `citation`：`X et al.` / `X and Y` 形式，仅在带 `et al.` 或连接词时接受（单个大写词不算）。
2. 每个节点至少 1 条证据，且 `quote` 逐字等于原文 `text[start:end]`；校验器算 `entity_occurrence_rate`，要求 1.0。
3. 同一个实体在同一篇论文里只能有一个节点（缩写与全称在篇内合并，basis 写 `in_text_acronym_definition`）。

## 连得对（关系必须有显式依据）

1. 关系只在**同一句**、且两个端点都已是节点、且中间出现动词模式时建立；间隔 >14 词不建边。
2. 方向由语序决定；`Y is used by X` 这类被动句做方向校正，校正规则写进 `direction_rule`。
3. **同句共现但无动词模式 → 不建边**，写进 `candidate_relations`（`reason=co_mention_only`）。
4. 类型不合理的组合（如「指标 improves 方法」）不建边，记 `implausible_type_combination`。
5. 条件短语随边保存（`on…/at…/for…`），不随聚合丢失。
6. 立场三值：`author_claim`（we/our/本文语境）、`reported`（`et al.`/`according to`）、`unattributed`。
   均值的 `stance` 只是默认，不改变证据原文。

## 对得齐（合并必须有依据，冲突必须保留）

1. 合并依据只有三类：`identical_surface_form`（同名 + 同类型）、`acronym_definition`（一篇定义、另一篇使用）、`in_text_alias`（文中别名）。
2. **拒绝合并**并记 `conflicts` 的三类：
   - `same_acronym_different_expansion`：同一缩写在两篇展开不同（`CNN` = convolutional / cortical neural network）；
   - `same_surface_different_type`：同一串在一篇是方法、另一篇是数据集；
   - `ambiguous_alias`：一个别名指向多个规范对象。
3. 每次合并都写 `note` 与两侧证据；`merge_without_basis` 必须为 0。
4. 合并**不重估数值**：材料/数据集类合并附带 `shared_term_warning`。
5. 只有「表面形似」而无法判定的，进 `candidate_merges`（`resolution=not_merged`），不强行合并。

## 回得去（证据可回查）

1. 证据定位器一律 `source#paragraph_id:cstart-cend`；解析失败即违规。
2. `quote` 必须逐字命中段落原文；命中率不是 1.0 → `partial`。
3. **不存在 `page` 字段**；`result.json` 里出现 `page/page_number/pdf_page` 等键 → 直接违规。
4. 节点证据优先跨段落抽样（同一段落不重复计），便于交叉核对。

## 完成态

| 情形 | status | 说明 |
|---|---|---|
| 两篇可读、图非空、证据全命中、合并有依据、≥3 查询、契约字段齐 | `complete` | 纯脚本可达 |
| 只有一篇可读 / 契约字段 `null` / 定位器不可解析 / 查询 <3 | `partial` | 原因进 `degradations` |
| 读不出正文（扫描件、加密、空目录） | `failed` | 0 编造内容 |
| 材料没写某字段（作者、年份、某指标值） | 仍是 `complete` | 只写入 `material_gaps` 与 `not_reported` |

校验器硬规则：`status=complete` 时 `degradations` 必须为空、必需契约字段不得为 `null`。

## 数值与冲突

1. 数值只在「同句 + 指标名 90 字符内 + 有 `%` 或小数」时绑定；`percentage points / points / times / fold` 不算指标值。
2. 同一篇论文内，**近似句子**（去数字后词集合 Jaccard ≥0.6）给出不同值 → `numeric_disagreement`。
3. 两篇论文同一指标不同值 → `cross_paper_value_difference`，按「被测量对象」分组；对象不同或未报 → 明确写「不可比」，**绝不平均**。

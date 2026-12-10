# 字段说明 · FIELDS

本文件定义 `result.json`、`bilingual` 记录、术语表与核验记录的字段语义。字段名是**本 Skill 的规范载荷**；
写入 `result.json` 时由 `output_contract` 决定外壳字段名（见 `references/RULES.md` §5）。

## 1. `bilingual`（段落级双语记录）

| 字段 | 类型 | 含义 |
|---|---|---|
| `bid` | string | 本次运行内的唯一块号；单文档时等于 `locator`，多文档时形如 `d2:p3:b4` |
| `locator` | string | `p<页>:b<块>`，指回**该文档**的页码与块序（PDF 用版面块，纯文本用段落序号） |
| `doc` | integer | 材料序号（1 起） |
| `page` / `page_end` | integer | 起始页 / 结束页（跨页合并时两者不同） |
| `order` | integer | 原文阅读顺序 |
| `kind` | string | `title` `heading` `paragraph` `caption` `table` `equation` `footnote` |
| `section` | string | 章节路径，如 `Model Architecture / Attention` |
| `source` | string | 原文块文本（逐字，来自文本层） |
| `target` | string | 译文；未译时为空串 |
| `glossary_terms` | array | 本块命中的术语（source 形式） |
| `merged_from` | array | 跨页/跨栏接续时，被合并进来的原始 locator |
| `note` | string | 译者说明（可选，用于"为什么这样译/哪里不确定"） |
| `review` | array | 本块的待确认原因（与 `needs_review` 一致） |
| `translated` / `needs_review` | boolean | 是否已译 / 是否需要人工确认 |

## 2. `glossary`（术语表条目）

| 字段 | 类型 | 含义 |
|---|---|---|
| `source` | string | 原文术语（必须能在材料中找到，否则被丢弃） |
| `target` | string | 唯一译名；`keep_english=true` 时可为空 |
| `keep_english` | boolean | 保留英文原形 |
| `basis` | string | 译法依据（人工复核用） |
| `occurrences` | integer | 在本次翻译范围内的出现次数 |

## 3. `verification`（核验）

| 字段 | 含义 |
|---|---|
| `paragraph_coverage` | `in_scope` / `translated` / `missing` / `rate`：段号 1:1 覆盖 |
| `alignment` | 记录数、唯一 bid 数、重复 bid、缺 locator 的块、跨页合并数 |
| `glossary_consistency` | 术语适用次数 / 命中次数 / 一致率 / 违例明细（bid + 术语 + 应有译名） |
| `marker_preservation` | 数字缺失/新增、引用标记缺失、表格结构是否保持、逐块明细 |
| `placeholder_restore` | 占位符总数、未回填、被模型直接写出原文、非法占位符 |
| `checks` | 上面五项布尔化的结果（`id` / `ok` / `detail`） |
| `needs_review` | 待人工确认清单（严重度 high/medium + 原因 + 原文摘要） |

## 4. `submission_meta`

| 字段 | 含义 |
|---|---|
| `case_id` / `case_id_source` | 案例编号；平台没给时用材料哈希派生并注明来源 |
| `status` | `complete` / `partial` / `failed`（判定规则见 `RULES.md` §6） |
| `status_reason` | 一句话说明为什么不是 `complete` |
| `sources` | 每个材料的路径、sha256、字节数、页数、解析后端、告警 |
| `degradations` | 每条降级：`field` + `reason`（契约字段填不出、材料问题、未译块、硬约束违例） |
| `run` | 脚本版本、阶段（checkpoint/final）、UTC 时间、批次统计、目标语言 |
| `contract_mapping` | 每个契约字段：声明类型、映射到哪个规范载荷、怎么映射的、是否填上 |
| `contract_coverage` | `declared` / `filled` / `missing` / `rate` |
| `contract_shape` / `contract_warnings` | 契约形状（list / dict-with-fields / json-schema / dict-name-spec / absent）与告警 |
| `assumptions` / `warnings` | 设计口径与运行告警（如"参考列表按设计不译"） |

## 5. 其它副本文件

- `blocks.json`：`bilingual` 同一份记录（便于单独取用）；
- `bilingual.md`：人读的双语对照，按章节分组，每块 `**EN**` / `**ZH**`；
- `glossary.json`：`{target_language, terms[]}`；
- `verification.json`：`verification` 同一份内容；
- `needs_review.md`：待确认清单表（无则明确写"无"）；
- `README.md`：本次运行记录（状态、原因、检查表、降级、文件清单）。

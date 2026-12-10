# 字段字典（v1.0）

本文件定义 `assertions.jsonl` 中每条断言记录、`sources.json` 中每条来源记录、以及 `result.json` 中 `submission_meta` 的字段语义。
`scripts/schema.json` 是机器可读版本；两者冲突时以 `schema.json` 为准并提 issue。

## 1. 断言记录

| 字段 | 类型 | 必填 | 含义与取值 | 缺失时怎么写 |
|---|---|---|---|---|
| `assertion_id` | string | ✅ | `A001`…，本次运行的稳定编号（按页面/段落顺序） | 不会缺失 |
| `text` | string | ✅ | **断言本身**：一个可独立判真假的命题。优先是原文从句的逐字片段；改写则 `claim_verbatim=false` | 不会缺失 |
| `claim_verbatim` | boolean | ✅ | `text` 是否为 `lineage.block_locator` 对应段落原文的**逐字子串**（脚本计算） | 不会缺失 |
| `verification_status` | string | ✅ | `verified` / `partially_verified` / `unverified`：由"逐字 + 数字一致 + SRO 完整 + 证据命中"共同决定 | 不会缺失 |
| `subject.text` | string\|null | ✅ | 断言的主体（做了什么/被比较的对象），来自原文片段 | `null` + `sro_incomplete` 标签 |
| `subject.type` | string | ✅ | 受控实体类型：`method/model/baseline/dataset/metric/task/population/material/software/hyperparameter/component/finding/hypothesis/variable/study/condition/outcome/unknown` | `unknown` |
| `subject.type_source` | string | | 类型是怎么定的：`vocab:relation_role` / `lexicon:*` / `reviewer_or_model` | |
| `relation.type` | string | ✅ | 受控关系类型（见 `vocab.json`）：`outperforms/improves/reduces/achieves/uses/measures/causes/correlates_with/requires/generalizes_to/supports/contradicts/shows/asserts` | `asserts` |
| `relation.surface` | string\|null | | 原文里触发该关系的字面片段（如 `outperforming`） | `null` |
| `relation.direction_basis` | string | ✅ | 方向凭什么成立：表层语序 / 被动语态换位 / 无触发词 | 不会缺失 |
| `object.text` | string\|null | ✅ | 断言的客体（指标、基线、条件…） | `null` + `sro_incomplete` |
| `object.type` | string | ✅ | 同上受控实体类型 | `unknown` |
| `qualifiers` | object | ✅ | 成立条件/限定：`dataset`、`task`、`metric`、`value`、`unit`、`condition`、`scope`、`population`、`model_size`、`hedge`、`magnitude`、`train_setting` 中的若干项；没有就是 `{}` | `{}` |
| `modality` | string | ✅ | `fact` / `hedged` / `proposal` / `hypothesis` | `fact` |
| `polarity` | string | ✅ | `positive` / `negative` / `neutral` | `positive` |
| `evidence[]` | array | ✅ | 1–4 条证据，见 §2 | 为空则该断言不应存在 |
| `source` | object | ✅ | 来源元数据，见 §3（断言级别是精简副本） | 不会缺失 |
| `confidence.score` | number | ✅ | 0–1，由信号累加（逐字 +0.15、SRO 完整 +0.1、数字一致 +0.05、限定语 +0.05、high 标签 −0.12…），**不是概率** | 不会缺失 |
| `confidence.basis` | string | ✅ | 一句话说明"凭什么信这条"（可复核的描述，不是自我评价） | 不会缺失 |
| `confidence.signals` | array | | 参与打分的信号名，便于复核分数怎么来的 | `[]` |
| `checks[]` | array | ✅ | 质量检查标签：`{code, severity(low/medium/high), detail}`，码表见 `vocab.json.check_codes` | `[]` |
| `lineage` | object | | 溯源：草稿候选 id、所在段落 locator、章节、是否被人工/模型修过、证据最小性等级 | 不会缺失 |
| `nanopub` | object | | 三段式视图：`assertion`（主体/关系/客体/文本/限定）、`provenance`（文件哈希/证据 locator/引用）、`pubinfo`（case_id/编号/定位约定） | |

## 2. 证据记录 `evidence[]`

| 字段 | 类型 | 含义 |
|---|---|---|
| `quote` | string | 证据原文。**最小充分**：断言本身自足时等于断言片段（`minimality=clause`），否则是整句（`minimality=sentence`） |
| `locator` | string | `p{页}:b{段}:c{块内字符起}-{块内字符止}`；页/段均从 1 开始，字符偏移是**归一化文本**上的偏移 |
| `quote_sha256` | string | `quote` 的 sha256，用于跨文件比对与去重 |
| `verbatim_verified` | boolean | `quote` 是否在所属段落文本中逐字存在（脚本计算） |
| `quote_type` | string | `direct`（正文直述）/ `caption`（图注）/ `table`（表格块）；`indirect` 为保留值（当前实现只在与推断相关时由复核者手工标注） |
| `minimality` | string | `clause` / `sentence` / `adjacent_sentence`：证据最小性等级 |
| `source_sentence_id` | string | 语料句号 `p{页}:b{段}:s{句}`，用于回到 `work/corpus.json` |
| `sentence_quote` | string | 当证据取的是句内片段时，附上整句以便复核上下文 |

**定位约定**：页 = PDF 物理页（1 起）；段 = 该页按阅读顺序（双栏按列）的第几个文本块（1 起）；字符区间 = 该块**归一化后**文本上的 `[start, end)`。
归一化 = 行拼接 + 行末连字符还原 + 空白折叠 + 跨 span 的小数/连字符/百分号修复（脚本常量 `NORMALISATION`）。所以要复核引文，请用 `work/corpus.json` 里同一段落的文本，而不是 PDF 阅读器里的复制结果（阅读器会保留换行与连字）。

## 3. 来源记录 `source` / `sources.json`

| 字段 | 类型 | 含义 | 缺失时 |
|---|---|---|---|
| `file` | string | 材料文件名（不含路径） | — |
| `sha256` | string | 材料字节哈希（同材料可去重） | — |
| `bytes` / `pages` | integer | 体积与页数 | `null` |
| `material_kind` | string | `pdf` / `text` / `xml` / `json` | — |
| `title` | string\|null | 论文标题（首页最大字号块） | `null` + `unresolved_fields` |
| `authors` | string[] | 作者（取到机构标记之前）；可能不全，**不会编造** | `[]` |
| `year` | integer\|null | 年份，按 版权标记 > 会议年份 > 首页日期行 > 日期语境（published/received/…/vN）> PDF 创建日期 的优先级选取；**没有日期语境就不取** | `null` + `unresolved_fields` |
| `year_candidates` | array | 观察到但未被选中的年份及来源（**冲突时保留，不取平均**） | `[]` |
| `venue` | string\|null | 会议/期刊行 | `null` |
| `identifier` | object\|null | `{scheme: arxiv\|doi, value, version?}` | `null` |
| `extraction_method` | object | 每个字段的抽取方法（可复核：方法不同，可信度不同） | — |
| `verified_from_text` | object | 该字段是否真的出现在文本里（`authors_in_page1` 等） | `{}` |
| `unresolved_fields` | string[] | 未能从材料中得到的字段（诚实清单） | `[]` |
| `locator_convention` | string | 定位约定的自然语言说明 | — |

## 4. `result.json` 的 `submission_meta`

| 字段 | 含义 |
|---|---|
| `case_id` / `case_id_source` | 案例标识；无 `case_id` 时说明是 `derived_from_material_sha256` |
| `status` | `complete` / `partial` / `failed`，与 `degradations` 互斥（有降级就不是 complete） |
| `sources` | 来源记录列表 |
| `degradations[]` | `{field, reason}`：哪个契约字段/步骤没产出、为什么 |
| `run` | 运行记录：skill 名、schema 版本、抽取/装配耗时、是否用了人工判断、丢弃/未解析数量 |
| `contract_shape` / `contract_fields` / `contract_mapping` / `contract_missing` | 契约是怎么被读到的、每个字段的来源、填不出的字段 |
| `assertion_ids` | 本次产出的断言编号 |
| `locator_convention` / `text_layer` / `backend` | 定位约定与抽取后端（可复现性） |

## 5. 不变量（脚本强制）

1. 每条 `assertion` 至少 1 条 `evidence`，且 `evidence[0].quote` 非空；
2. `verbatim_verified=true` ⇔ `quote` 是段落文本的逐字子串；
3. 断言里的每个数字都必须出现在证据或段落文本中（否则 `numeric_not_in_evidence`，且该断言在装配时被降级或丢弃）；
4. `status=complete` ⇒ `degradations` 为空；
5. `locator` 必须匹配 `^p\d+:b\d+(:c\d+-\d+)?$`。

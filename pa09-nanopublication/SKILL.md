---
name: nanopublication-assertion-forge
description: Turn a research paper into atomic, individually checkable assertions, each bound to a verbatim evidence span with a page/block/character locator plus real source metadata, and export a contract-valid JSON result. Use when a case asks for nanopublications, claim decomposition, assertion–evidence binding, evidence-grounded reading, or machine-readable knowledge units from supplied research material.
---

# Nanopublication：把论文拆成可核验的断言

输入一篇科研材料，输出一条条**可独立判真假**的断言：每条绑定**逐字证据片段** + `p页:b段:c字符区间` + 真实来源元数据，并写成 `output_contract` 要求的 JSON。

题面四个关注点 → 本 Skill 的四个性质：**拆得细**（从句级，非整段）、**对得上**（证据逐字命中，locator 可反查）、**追得回**（断言→证据→论文哈希/标题/作者/年份/标识符）、**读得懂**（合法 JSON + 契约字段齐全 + 自带 Schema 校验）。

## 快速路径（默认就够用）

```bash
python3 /skills/weekly-skill/scripts/nano.py all --case /input/case.json --work /app/work --out /app/output
```

一条命令产出全部交付物。**不需要**逐条人工复核，**不需要**先读其它文件；`checks` 里的标签是提示，不是待办。

路径不确定时（沙箱可能没有 `/input`、`/app`）：

```bash
python3 /skills/weekly-skill/scripts/nano.py probe                      # 打印能用的后端、可写目录、找到的 case
python3 <skill>/scripts/nano.py all --case <case.json> --work <work> --out <out>   # 显式给路径
```

`python3` 不存在时用 `python`；`--case` 省略会依次尝试 `/input/case.json`、`/app/input/case.json`、`./case.json`、`./input/case.json`、`$PA09_CASE`。

## 可选：让模型做语义修正（只在需要时）

```bash
# 1) 看候选摘要（含 claim、草稿 SRO、限定语、已有标签）
less /app/work/REVIEW.md
# 2) 每行一个 JSON，写进 decisions.jsonl（保持原样的候选可完全不写）
{"id":"C001","keep":true,"subject":"…","relation":"outperforms","object":"…","basis":"…"}
{"id":"C005","keep":false,"reason":"图注里没有数值"}
{"evidence":"p3:b4:s2","text":"…","relation":"improves","subject":"…","object":"…","basis":"…"}
# 3) 合并并重写
python3 /skills/weekly-skill/scripts/nano.py finalize --case /input/case.json --work /app/work --out /app/output
python3 /skills/weekly-skill/scripts/nano.py selfcheck --case /input/case.json --work /app/work --out /app/output
```

`relation` 取 `scripts/vocab.json` 的受控值。**不要手打证据原文**：证据按 `evidence` 句号解析；`text` 必须在段落里逐字出现，否则重新定位或退化为整句证据并降级核验状态。坏行被跳过并计数，不影响其它行。

## `all` 做了什么

1. **发现材料**：`case.json` 的路径 / 内联文本 / 目录扫描（PDF、纯文本、JATS-XML、JSON）；`case.json` 无契约时从 `/input/task.md` 的 JSON 代码块读取。
2. **抽文本**：依次探测 `pymupdf → pdfplumber → pypdf → pdftotext → minipdf`；**minipdf** 是随包分发的纯标准库解析器，镜像没有任何三方 PDF 库时仍能跑。整段重排：双栏按列、页眉页脚/页码/脚注剔除、行末连字与小数修复；`backend` 字段如实记录用了哪个后端。
3. **切分**：页 → 段 → 句 → **从句**，全部保留字符偏移。
4. **选焦点段**：按章节权重分配段落预算（results/analysis 优先，abstract/conclusion 保底），不再每类硬性截断——否则论文后半的消融/对比段永远读不到。
5. **起草断言**：从句级召回 + 受控关系词表 + 主体/客体草稿 + 条件/限定语 + 被动语态方向校正。
6. **机械检查**：`claim_too_wide`、`multi_claim`、`sro_incomplete`、`subject_ambiguous`、`direction_unverified`、`numeric_not_in_evidence`、`modality_shift`、`evidence_from_caption/table`、`claim_paraphrased`、`sro_ungrounded`。
7. **来源元数据**：标题（首页最大字号块）、作者（截到机构标记前）、年份（版权 > 会议年 > 日期行 > 日期语境）、arXiv id / DOI；每项带 `extraction_method`，抽不到就是 `null` + `unresolved_fields`。
8. **自动检出冲突**：同一指标不同数值（如摘要 41.8 vs 正文 41.0）、作者数量不符、年份多候选 → 写进 `uncertainties`；也可用 `--augment u.json` 或 `work/uncertainties.json` 追加人工发现。
9. **契约化输出** + 自校验 + 审计文件。

## 输出（`/app/output/`）

| 文件 | 内容 |
|---|---|
| `result.json` | **必需**：契约字段 + `case_id` + `submission_meta`（status/sources/degradations/run/contract_mapping） |
| `assertions.jsonl` | 每条断言的完整记录（含 `nanopub` 三段式） |
| `sources.json` | 来源元数据 + 每字段抽取方法 + 未记录但可见的作者名 |
| `validation_report.json` | 契约覆盖、Schema 校验、证据命中率、标签统计 |
| `dropped_assertions.json` | 被丢弃的候选与原因（审计链） |
| `nanopublications.jsonld` | JSON-LD 视图（assertion / provenance / pubinfo） |
| `README.md` | 本次运行记录：状态、限制、复现命令 |

## 契约适配

`output_contract` 形状未知（`fields[]`、字典形 `fields`、JSON Schema、字符串数组、缺失）。处理顺序：归一化 → **精确名 → 同义词表 → 嵌套路径/嵌套叶子（`paper.title` → `source.title`）→ 归一化名 → token 重叠** → 填不出就 `null` + `degradations`。**没有"按类型硬塞"**：声明 `string` 的字段绝不会拿到 `status` 值。每个字段怎么填的记在 `submission_meta.contract_mapping`；契约声明 `additionalProperties:false` 时，规范记录退到 `submission_meta.canonical`。

## `status` 与标签的真实含义

- `complete`：材料可读、契约字段齐全、证据逐字命中（命中率 1.0）、无证据级失败（数字不符/改写/无依据的 SRO 会被直接丢弃并记入 `dropped_assertions.json`）。
- `partial`：有降级（缺字段、缺核心元数据、无布局几何、无文本层等），原因写在 `degradations`。
- `failed`：材料读不出文本或没有任何断言通过检查。
- `checks[]` 的**语义标签**（sro_incomplete/claim_too_wide/multi_claim…）是**提示**：不阻塞 `complete`，不要求逐条复核；数量汇总也写进 `uncertainties`。

## 诚实边界（显式降级，不补造）

| 情况 | 行为 |
|---|---|
| 无文本层（扫描件） | **不尝试 OCR**；`status=failed` + `no text layer` + `assertions=[]` |
| 所有后端都读不了（加密/损坏） | `status=failed`，`degradations` 列出各后端失败原因（不是"内容为空"） |
| 证据跨图/表内部 | 只引题注/正文转述，打 `evidence_from_caption` / `evidence_in_table` |
| 断言找不到逐字证据 | 丢弃并记入 `dropped_assertions.json`，不写进结果凑数 |
| 来源字段抽不到 | `null` + `unresolved_fields`；缺 title/authors 时降级为 `partial` |

## 自查

`selfcheck` 返回 0 表示：契约字段齐全、记录过 Schema、证据 locator 全部能反查。`result.json` 必须是合法 JSON（无注释、无 NaN）。更多：`references/FIELDS.md`（字段字典）、`RULES.md`（判据）、`EXAMPLES.md`（20 条样例）、`LIMITS.md`（限制）。

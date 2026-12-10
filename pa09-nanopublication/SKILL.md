---
name: nanopublication-assertion-forge
description: Turn a research paper into atomic, individually checkable assertions, each bound to a verbatim evidence span with a page/block/character locator plus real source metadata, and export a contract-valid JSON result. Use when a case asks for nanopublications, claim decomposition, assertion–evidence binding, evidence-grounded reading, or machine-readable knowledge units from supplied research material.
---

# Nanopublication：把论文拆成可核验的断言

本 Skill 处理一道题：**读一篇真论文，把它拆成一条条可独立判真假的研究断言，每条断言绑定逐字证据片段与原文位置，附真实来源元数据，导出可被程序直接解析的 JSON。**

它解决的问题不是"写摘要"，而是三个可被复核的性质：

1. **拆得细**：一个断言只含一个可判定命题（从句级），不是把整段塞进 `text`。
2. **对得上**：断言的证据必须是原文中**逐字存在**的片段，并能指到 `p页:b段:c字符区间`。
3. **追得回**：断言 → 证据 → 论文（文件哈希、标题、作者、年份、arXiv id / DOI）链路齐全。

---

## 何时用

- `/input/case.json` 要求断言、claim、nanopublication、证据绑定、结构化导出；
- 材料是科研论文（PDF / 纯文本 / JATS-XML / JSON 文本均可），
- 输出必须是 JSON，且字段由案例的 `output_contract` 决定（**不能硬编码字段名**）。

不适用：需要理解图表内部数值（图中数字不在文本层里，本 Skill 会如实标注而不是猜测）、全文翻译、摘要写作。

---

## 运行环境与命令

脚本是**纯标准库 Python**；PDF 解析按 `pymupdf → pdfplumber → pypdf → pdftotext` 顺序探测，全部缺失时诚实降级。所有命令都在 `/app/work` 下工作：

```bash
# 0) 可选：先看环境（Python、可用的 PDF 后端、目录权限）
python3 /skills/weekly-skill/scripts/nano.py probe --work /app/work

# 1) 一次跑通：抽取 + 候选断言 + 组装（无模型输入也能产出合法结果，status=partial）
python3 /skills/weekly-skill/scripts/nano.py all --case /input/case.json --work /app/work --out /app/output

# 2) 读 /app/work/REVIEW.md，把判断写进 /app/work/decisions.jsonl（见下）

# 3) 合并你的判断并重写结果（status 可升为 complete）
python3 /skills/weekly-skill/scripts/nano.py finalize --case /input/case.json --work /app/work --out /app/output

# 4) 自检（契约覆盖 / JSON Schema / 证据逐字命中），失败会返回非 0
python3 /skills/weekly-skill/scripts/nano.py selfcheck --case /input/case.json --work /app/work --out /app/output
```

`python3` 不存在时用 `python`；`--case` 省略时脚本会自动找 `/input/case.json`。

**为什么先跑 `all`**：900 秒/64 步的预算里，最贵的失败是"最后没有可交的结果"。`all` 在几秒内产出一份契约完整、证据可核验的 `result.json`（`status=partial`），之后每次 `finalize` 都是在它之上改进，任何一步失败都不会让你交白卷。

---

## 流程（你只需要做第 2 步的语义判断）

### 第 1 步：机器做（`all`）
- 发现材料：`case.json` 里的路径、内联文本、或 `/input` 目录扫描；
- 抽文本：多后端探测，整段重排（双栏按列、页眉页脚/页码/脚注剔除），记录用了哪个后端；
- 切分：页 → 段（block）→ 句 → **从句**，全部保留字符偏移；
- 召回候选断言：按章节层级（结果/分析/结论优先）与主张标记密度选焦点段，从句级召回，起草 `subject / relation（受控词表）/ object / qualifiers`；
- 机械检查：`claim_too_wide`、`multi_claim`、`sro_incomplete`、`direction_unverified`、`numeric_not_in_evidence`、`modality_shift`、`evidence_from_caption` 等（规则见 `references/RULES.md`）；
- 抽取来源元数据：标题（首页最大字号块）、作者（截到机构标记之前）、年份（多来源候选：版权 > 会议年份 > arXiv 时间戳 > PDF 创建日期）、arXiv id / DOI（正则），每项带 `extraction_method`，抽不到就是 `null` 并进入 `uncertainties`。

### 第 2 步：你做（写 `decisions.jsonl`）
打开 `/app/work/REVIEW.md`（候选摘要，含 claim、草稿 SRO、限定语、已有标签），只做**需要语义判断**的事：

1. **丢弃**不该算断言的（方法描述、文献综述、图注里没有数据支撑的句子）；
2. **修正方向**：主体/关系/客体写反、被动句、`we` 指代；
3. **收紧**过宽断言：补上数据集/条件/指标，或改写为限定范围内的说法；
4. **补做**引擎漏掉的重要断言（用 `evidence` 指向语料句号，`text` 必须是该句的逐字子串）。

格式（一行一个 JSON，注释和坏行会被跳过，不会毁掉整份文件）：

```json
{"id": "C001", "keep": true, "text": "（逐字子串，可省略）", "subject": "…", "relation": "outperforms", "object": "…", "basis": "为什么这条断言成立"}
{"id": "C004", "keep": false, "reason": "证据只是图注，数值在图表内部，文本层没有"}
{"evidence": "p3:b4:s2", "text": "…", "relation": "improves", "subject": "…", "object": "…", "basis": "…"}
```

`relation` 只能取 `scripts/vocab.json` 里的受控值。**不要手打证据原文**：证据由 `evidence` 句号解析，`text` 若不是逐字子串会被拒绝并记入 `dropped_assertions.json`。

### 第 3 步：机器再做（`finalize` + `selfcheck`）
合并、去重、装配契约字段、写 `result.json` 与四个副本文件、跑自检。

---

## 输入与输出

**输入**：`/input/case.json`（含 `case_id`、`output_contract`、可能的 `scope`/`sections`/`task`）、材料文件、`/input/task.md`。
**输出**（`/app/output/`）：

| 文件 | 内容 |
|---|---|
| `result.json` | **必需**。契约声明的全部字段 + `case_id` + `submission_meta`（status / sources / degradations / run / contract_mapping）|
| `assertions.jsonl` | 每条断言的完整记录（含 `nanopub` 三段式） |
| `sources.json` | 来源元数据 + 每个字段的抽取方法 |
| `validation_report.json` | 契约覆盖、Schema 校验、证据命中率、标签统计 |
| `dropped_assertions.json` | 被丢弃的候选与原因（审计链） |
| `nanopublications.jsonld` | 可选的 JSON-LD 视图（`assertion / provenance / pubinfo`） |
| `README.md` | 本次运行记录：状态、限制、复现命令 |

断言记录的最小字段集见 `references/FIELDS.md`；样例见 `references/EXAMPLES.md`（**synthetic**，非正式案例结果）。

---

## 契约适配（为什么不会"字段对不上"）

`output_contract` 的形状未知（`fields[]` / `{name: spec}` / JSON Schema / 字符串数组 / 完全缺失五种），`all`/`finalize` 的处理顺序：

1. 归一化成字段路径列表（`ckit.normalize_contract`）；若 `case.json` 没有 `output_contract`，先尝试从 `/input/task.md` 的 JSON 代码块里读；
2. 逐字段按 **精确名 → 同义词表（`scripts/contract_map.json`）→ 嵌套路径/嵌套叶子（`paper.title` → source.title）→ 归一化名 → token 重叠** 映射到本 Skill 的规范字段；**没有“按类型硬塞”**；
3. 声明类型不兼容就**不硬塞**（例如声明 `object` 不会填 `array`）；
4. 填不出的字段写 `null` 并进 `degradations`，同时 `submission_meta.contract_mapping` 记录每个字段是怎么填的（可复核）；
5. 规范记录（`assertions` / `sources` / `evidence` / `coverage` / `method` …）**始终**写进 `result.json`，即使契约里没有这些名字。

---

## 诚实边界（这些情况会显式降级，不会补造）

| 情况 | 行为 |
|---|---|
| PDF 无文本层（扫描件） | **不尝试 OCR**（本版本不含渲染+OCR 流程）；`status=failed` + `degradations[*].reason=no text layer`，`assertions=[]` |
| 材料缺失/损坏/加密 | 同上，`uncertainties` 写明原因；不生成任何断言 |
| 证据跨图/表内部 | 只用题注可引部分，打 `evidence_from_caption` / `evidence_in_table` 标签 |
| 断言找不到逐字证据 | **丢弃**并记入 `dropped_assertions.json`，不写进结果凑数 |
| 来源元数据抽不到 | 字段 `null` + `unresolved_fields`，绝不用"貌似合理"的作者/年份补全 |
| `output_contract` 缺失 | 不猜字段；写出规范记录 + `contract_warnings` |
| 案例无 `case_id` | 用材料 sha256 派生 `derived-<12位>`，并在 `submission_meta.case_id_source` 说明 |

判定规则细节见 `references/RULES.md`，已知限制见 `references/LIMITS.md`。

---

## 自查清单（交之前）

1. `selfcheck` 返回 0：契约字段齐全、schema 通过、证据命中率 1.0；
2. `result.json` 能被 `json.load` 解析（不许注释、不许尾逗号）；
3. 每条断言都有 `evidence[0].locator`，且 `verbatim_verified=true`；
4. `status` 与内容一致：有降级就不是 `complete`；
5. 不确定项出现在 `uncertainties` 里，而不是被写成事实。

---

## 资源与维护

- `scripts/nano.py` 唯一入口；`nlib.py`（抽取/切分/元数据）、`ngrammar.py`（候选/检查）、`nschema.py`（Schema 校验）、`ckit.py`（契约/定位/诚实降级，来自赛题公共模块的副本）。
- 受控词表 `scripts/vocab.json`、记录 Schema `scripts/schema.json`、契约同义词 `scripts/contract_map.json`——改这三份不需要改代码。
- 版本 `1.0`，纯文本、无第三方依赖、无网络、无外部 Key。

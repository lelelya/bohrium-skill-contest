---
name: research-paper-translation
description: "Translate a real research paper (PDF or text) into a locator-addressed bilingual result: one source paragraph maps to one translation, a committed glossary fixes every domain term, and protected spans (citations, math, measurements, table rows) survive translation and are audited afterwards. Use this skill whenever a case asks to translate a paper/section into Chinese or English, produce a bilingual/parallel text with paragraph alignment, keep terminology consistent, verify that numbers, units, formulas, citation markers and negations were not lost, or output a translation result.json with a dynamic output_contract. Works offline, standard library only."
---

# 文献翻译：带定位、术语锁定与核验的双语对照

把一篇真论文译成**可核对**的双语对照，而不是一段通顺的改写。四条硬约束：

1. **段号可回指**：每个原文段落有一个 `p<页>:b<块>` 编号，译文与原文一一对应；
2. **术语锁死**：译前一次性定表（source → 唯一 target），全篇按表回填，译后再全篇回扫；
3. **标记不丢**：引用、公式、数字单位、表格行在翻译前被换成占位符，译后回填并独立审计；
4. **不说谎**：译不准的段落标 `needs_review` 并写明原因，绝不补造内容。

---

## 何时用

- 案例要求翻译/双语对照/平行语料/术语表/译文核验；
- 材料是真 PDF（无预抽取文本层）或纯文本论文/章节；
- 输出要写 `result.json`，字段由案例的 `output_contract` 动态给出（**不能硬编码字段名**）。

不适用：只要求摘要或综述；要求改写/润色原文；材料是纯图片且没有 OCR（本 Skill 会诚实降级）。

---

## 运行环境

脚本是**纯标准库 Python**；PDF 解析用随包携带的 `pdfkit` 引擎（优先 PyMuPDF/pdfplumber/pypdf，都没有时用自带的纯 Python 解析器），无需联网、无需外部 Key。

下文的 `$SKILL` 指 Skill 安装目录（评测环境为 `/skills/weekly-skill`），`$PY` 用 `python3`，没有就用 `python`。

```bash
# 0) 可选：看运行时（Python 版本、可用的 PDF 后端、路径）
$PY $SKILL/scripts/tl.py probe
```

---

## 流程（你只做第 2、3 步的语义工作）

### 第 1 步：机器准备（一条命令）

```bash
$PY $SKILL/scripts/tl.py prepare --case /input/case.json --work /app/work/tl --out /app/output
```

它会：读材料 → 还原阅读顺序 → 切段并编号 → 把引用/公式/数字单位换成 `[[T#]]` 占位 →
抽术语候选 → 分批 → **立刻写出一份字段齐全的 `result.json`（status=partial）**。

打印里关注 `blocks`、`batches`、`languages`、`warnings`。材料是扫描件/加密/缺失时它会直接
写出 `status=failed` 的诚实结果并退出码 2，此时**不要**自己编译文。

### 第 2 步：定术语表（只做一次）

读 `$WORK/GLOSSARY.md`（候选术语，标题与小标题加权 + 频次），把选定条目填进
`$WORK/glossary.json`（结构照 `glossary.template.json`）：

```json
{"target_language": "Simplified Chinese (zh-CN)",
 "terms": [{"source": "attention", "target": "注意力", "keep_english": false, "basis": "领域通用译名"},
           {"source": "Transformer", "target": "Transformer", "keep_english": true, "basis": "模型专名保留英文"}]}
```

**选 15–40 条真正的领域术语**；跳过 model/input/output 这类泛词（除非它们是本文的术语）。
`source` 必须能在原文找到（找不到的条目会被脚本丢掉），`keep_english: true` 表示保留英文原形。
写完运行一次：

```bash
$PY $SKILL/scripts/tl.py checkpoint --work /app/work/tl --out /app/output
```

它会把术语切片注入每个批次文件、刷新 `result.json`。**这一步不能跳**：批次文件里的
"Glossary slice" 就是模型必须执行的术语约束。

### 第 3 步：逐批翻译（主体工作）

批次文件在 `$WORK/batches/B001.md`…，每份含：目标语言、写出路径、硬规则、本批术语切片、
本批占位符对照表、以及若干带段号的原文块。

对每个批次，把译文写成 `$WORK/out/B001.json`（**路径和文件名照抄批次头部的 `Write the JSON to:`**）：

```json
{"batch": "B001", "items": [{"bid": "p2:b2", "target": "……译文……", "note": ""}]}
```

翻译时只做四件事：
1. **逐块全译**，不合段、不拆段、不省略、不总结；
2. `[[T#]]` 占位符**原样保留**（顺序、编号都不改）；它就是引用/公式/数字，不要翻译它；
3. 严格执行本批 "Glossary slice"；表格块保持 `|` 行列结构；标题保留节号（如 `3.2`）；
4. 实在译不准的短语：照译能译的部分，把原因写进该条的 `note`（脚本会把它变成 review 项）。

**节奏建议**（900 秒 / 64 次请求内）：
- 一次读 2–3 个批次文件（一次工具调用里并行读），下一轮一次写 2–3 个 `out/*.json`；
- 每写完一轮，同一次回复里顺手跑 `checkpoint`（不额外消耗一次模型请求）；
- 批次多的长文先按顺序推进；**做不完也要跑 `final`**——已译部分完整保留，未译部分如实列出。

批次状态随时可查：

```bash
$PY $SKILL/scripts/tl.py status --work /app/work/tl
```

### 第 4 步：收尾与自检

```bash
$PY $SKILL/scripts/tl.py final --case /input/case.json --work /app/work/tl --out /app/output
$PY $SKILL/scripts/tl.py validate --work /app/work/tl --out /app/output
```

`final` 打印每个检查项（段落覆盖 / 术语一致 / 占位回填 / 数字保留 / 引用保留）。
若某个块被标成 `needs_review` 且原因在**你的**译文里（术语没用表里的写法、漏了数字、
丢了占位符），改对应 `out/B###.json` 里的那一条再跑一次 `final`；若是原材料本身
（扫描页、公式图片化），保持诚实标注即可，不要为消除告警而编造。
`validate` 退出码 0 才算交付合格。

---

## 输出（`/app/output/`）

| 文件 | 内容 |
|---|---|
| `result.json` | **必需**。契约声明的全部字段 + `case_id` + `submission_meta`（status / sources / degradations / run / contract_mapping / contract_coverage） |
| `bilingual.md` | 人可读的双语对照（按章节分组，每块 EN/ZH 与段号） |
| `glossary.json` | 本次执行的术语表（术语、译名、依据、出现次数） |
| `verification.json` | 五项检查的实测值 + 待确认清单 |
| `blocks.json` | 段落级记录（bid / locator / section / source / target / 术语 / review） |
| `needs_review.md` | 待人工确认清单（没有就明确写"无"） |
| `README.md` | 本次运行记录：状态、原因、限制、检查结果 |

---

## 契约适配（为什么不会"字段对不上"）

`output_contract` 形状未知（`fields[]` / `{name: spec}` / JSON Schema / 字符串数组 / 缺失五种），处理顺序：

1. 归一化字段路径；嵌套对象按声明层级还原；
2. 每个字段按 **精确名 → 归一化名 → 同义词表（`scripts/contract_map.json`）→ 词元重叠** 映射到本 Skill 的规范载荷（双语记录 / 术语表 / 核验 / 范围 / 来源 / 方法 / 待确认 …）；
3. 声明类型不兼容就**不硬塞**；字符串字段给纯译文，数组字段给段落记录；
4. 填不出的字段写 `null` 并进 `degradations`，同时在 `submission_meta.contract_mapping` 记下"每个字段是怎么填的"；
5. 规范记录**始终**附带写入（即使契约没点名），便于人工复核。

---

## 诚实边界（会显式降级，不补造）

| 情况 | 行为 |
|---|---|
| PDF 无文本层（扫描件） | `status=failed` + `degradations` 写明"no text layer"；**不翻译、不臆造**；可用平台 OCR 工具导出文本后 `prepare --text <文件>` 重跑 |
| PDF 加密 / 损坏 / 缺失 | 同上，原因写进 `degradations`；`result.json` 仍然写出 |
| 参考列表、页眉页脚、旋转图内文字、作者署名 | **按设计不译**，在 `scope.excluded` 逐类列出数量与理由 |
| 跨页/跨栏续段 | 合并为一段，`merged_from` 保留原始两个段号 |
| 占位符/数字/引用缺失 | **不选位置硬补**：该段标 `needs_review` 并写明缺什么 |
| 公式图片化、表格为图片 | 文字层没有的内容不推断，计入 excluded/needs_review |
| 中英混排 | 原样保留，不做二次改写 |
| `output_contract` 缺失 | 不猜字段；写规范记录 + `contract_warnings` |
| 未译完 | `status=partial`，未译块逐条列在 `needs_review` 与 `coverage.missing` |

---

## 交之前自查

1. `final` 的五项检查全 `ok`，或每个不 ok 的块都能在 `needs_review.md` 找到原因；
2. `result.json` 能被 `json.load` 解析，含 `case_id` 与契约全部字段（`validate` 退出码 0）；
3. 译文里没有残留 `[[T#]]`、没有把 `[12]` 译成 `（12）`；
4. `status` 与内容一致：有降级、有未译、有硬约束违例时**不是** `complete`；
5. 术语表至少 15 条（材料术语足够时），且每条都有 `basis`。

---

## 文件与维护

- `scripts/tl.py` 唯一入口：`probe / prepare / status / checkpoint / final / validate / selftest`；
- `scripts/tlcaser.py` 案例解析与材料发现；`tldoc.py` 版面→段落块；`tlguard.py` 占位与审计；
  `tlterm.py` 术语候选/校验/回扫；`tlcontract.py` 契约归一与映射；`tlbuild.py` 装配与状态判定；
  `pdfkit/**` 随包 PDF 引擎（纯标准库后备）；
- `scripts/contract_map.json` 契约同义词表，`references/` 字段与规则说明，`examples/` 合成最小示例；
- 版本 1.0.0，纯文本、无第三方依赖、无网络、无外部 Key；离线自测：`$PY $SKILL/scripts/tl.py selftest`。

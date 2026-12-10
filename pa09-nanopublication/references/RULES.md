# 抽取与判定规则（v1.0）

本文件写清"脚本凭什么这样判"，配合 `scripts/vocab.json`（词表）与 `scripts/ngrammar.py`（实现）阅读。
规则分两类：**断言语义**（可由脚本决定）/ **语义判断**（留给模型或人）。所有阈值都写在这里，改代码前先改这里。

## 1. 焦点段落选择

论文不是每段都有可提取的结论。`select_focus_blocks` 的规则：

1. 只考虑 `kind ∈ {body, caption, table}`、`section_category ∉ {references, front_matter}`、段落 ≥ 60 字符的块；
2. 章节分层（先高后低）：`results(0) → analysis(1) → conclusion(2) → abstract(3) → discussion(4) → experiment(5) → limitations(6) → introduction(7) → method(8) → background(9)`；
3. 同层按**主张标记密度**排序（每句命中的标记种类数 / 句数）；
4. 每类最多 6 段，总计默认 16 段（`--max-paragraphs`，可用 `--max-candidates` 控制候选上限）；
5. 若案例给了 `scope` / `sections` / `focus` / `question` 等字段：先按这些词在段落文本/章节名里做子串匹配；匹配不到任何段落时**回退**到第 2–4 条，并把回退写进 `notes`（不假装遵守了范围）。

章节识别：标题块（已知章节名 / 字号 ≥ 中位数×1.12 / 加粗短行 / 全大写短行）→ 归一化到 `section_category`；编号层级（`3.2` 是二级）只允许**一级标题**或**强类别**（abstract/references/conclusion/introduction/appendix）改变类别，避免 `6.2 Model Variations` 把 Results 误标成 Method。
页眉页脚：跨 ≥3 页重复的短串、纯页码 → `header_footer`（不参与抽取）。脚注/作者行：含邮箱、`∗Equal contribution`、机构行 → `footnote`。

## 2. 从句切分（断言粒度的判据）

**一句一断言不够**：真实论文句子常带并列、因果、插入语。本 Skill 的粒度单位是**从句级逐字片段**：

1. 在句内按边界切分：`;`、`:`、`, and|but|while|whereas|which|who|thus|therefore|hence|because|although...`、`, <v-ing>`（分词从句）、`—`；
   - 分词从句的动词**必须留在后面的片段里**（`,\s+(?=[a-z]+ing\b)` 用前瞻），否则会出现"没有谓语的断言"；
2. 每个片段 ≥ 5 词、≤ 32 词，且含限定动词或动词-宾语模式；否则丢弃（记入 `dropped`）；
3. 片段分类（`classify_clause`）：
   - `finite`：自带主语+谓语 → 独立断言；
   - `participle`：以 `-ing`/`compared`/`based` 开头 → 主语**继承**前一个有限从句的主语，证据升级为整句（`minimality=sentence`），`lineage.subject_derivation=inherited`；
   - `fragment`：既无主语也无谓语 → 丢弃（不写进结果）。
4. 逐字性：`claim_verbatim = (text ∈ 段落原文)`。默认所有断言都是逐字片段；模型改写则打 `claim_paraphrased` 并降级 `verification_status`。

**为什么不是"一整段一条"**：那样一条断言里有多个可判定命题，真假无法独立判断，也无法绑定最小证据。

## 3. 主体 / 关系 / 客体（SRO）草稿规则

1. **关系**用受控词表（`vocab.json.relations`）的正则触发；同一从句多个触发时取**最长表面匹配**；带守卫（`our results in Table 4` 不算 `results in` 这个动词；`Figure 2 shows` 不算 `shows` 关系）。
2. **主语** = 触发词之前的文本，依次剥离：句首连接副词（However/Moreover/…）、无逗号副词（even/only/…）、**前置范围状语**（`On the WMT 2014 task, …` → 移入 `qualifiers.scope`）。`we` 单独作主语时归一化为 `this study`（记录规则名），不猜具体模型名。
3. **客体** = 触发词之后，截到第一个并列/分号边界。
4. **方向**：默认"主语在触发词前"；若触发词是过去分词且前面有系动词，且后面有 `by` 短语 → **被动换位**（agent 当主语，patient 当客体），`direction_basis` 写明依据。无法确认方向时打 `direction_unverified`。
5. **实体类型**只用词表/词典线索（数据集名、指标名、关系角色）判断，来源写在 `subject.type_source`；不确定就是 `unknown`，不硬猜。

## 4. 证据最小性与绑定

- **最小性等级**（`evidence.minimality`）：
  - `clause`：断言片段自身自足（逐字、非继承主语、限定语都在片段内、有片段 span）；
  - `sentence`：断言依赖同句其他部分（范围状语、被继承的主语、改写）；
  - `adjacent_sentence`：仅当跨句才成立时使用（当前实现不使用；保留给扩展）。
- **绑定**：证据**不靠手打**。模型只写 `evidence: "p3:b4:s2"`（语料句号），脚本把 id 解析成逐字原文 + 偏移 + locator；模型若直接写文本，必须是该段落的逐字子串，否则该断言被拒绝并记入 `dropped_assertions.json`。
- **改写**：模型给出的 `text` 与草稿不同时，脚本先在该段落里**重新定位**这段文本（重算字符区间与 locator）；定位不到就退化为整句证据、`claim_verbatim=false`、`verification_status` 不再给 `verified`，并记入 `unresolved`。**不会**沿用草稿的旧区间。
- **主体/客体**：复核者给的主体或客体必须能在证据原文里找到，否则打 `sro_ungrounded`（high），且该断言不会以 `verified` 出现。
- **命中校验**：`selfcheck` / `validation_report.evidence_checks` 用 locator 反向切原始段落文本，与 `quote` 逐字比对；任何不一致都会把 `locator_hit_rate` 打下来、让 `finalize` 返回非 0、并把 `status` 降为 `partial`。

## 5. 质量检查码（`checks[]`）

| 码 | 触发条件（可复算） | 处置 |
|---|---|---|
| `claim_too_wide` | 含全称量词（all/every/always/never/any/none）且无限定语；或 ≥13 词、无数字、无限定语的一般性陈述 | 打标签；high 严重度参与置信度扣分 |
| `multi_claim` | ≥2 个并列/从属连接词且 >24 词；或以 while/although/because… 开头且含 ≥2 个限定动词 | 打标签，提示需要再拆 |
| `subject_ambiguous` | 主语为空、或主语是裸代词（it/this/they…） | 打标签 |
| `sro_incomplete` | 主语或客体缺失；关系被降级为 `asserts` | 打标签 |
| `direction_unverified` | 被动形式但句中无 `by` 短语 | 打标签 |
| `numeric_not_in_evidence` | 断言中的数字不在证据/段落文本中（数字归一化后比对） | **high**；装配时该候选默认被丢弃 |
| `claim_paraphrased` | `text ∉ 段落原文` | 打标签 + `verification_status` 降级 |
| `modality_shift` | 原句有模糊限制语（may/suggest/appears…）而断言没有 | high |
| `negative_claim` | 断言含否定（not/no/fails to…） | low，提醒保留否定 |
| `sro_ungrounded` | 复核者/模型给的主体或客体在证据原文中找不到 | high，且 `status` 不会因此变成 complete |
| `evidence_indirect` | 证据句含 suggest/indicate/may 等转述语言，而断言按事实陈述 | low |
| `evidence_from_caption` | 证据来自图注/表注 | medium；跨图表的数值不可得时明确标注 |
| `evidence_in_table` | 证据来自表格块（列序可能被打乱） | medium |
| `source_metadata_incomplete` | 标题/作者/年份/标识符有缺项 | low + 写入 `uncertainties`；缺 title/authors 时同时降级为 `partial` |

阈值/词表全部集中在 `vocab.json` 与 `ngrammar.py` 顶部常量；`check_codes` 的名字是稳定接口，不要在扩展时改名。

## 6. 去重与合并

- 归一化键：`text` 小写、非字母数字折叠为空格；
- 完全同键：保留最长表面形式，把被并入的 locator 记入 `merged_from`；
- 装配阶段再按最终 `text` 去重一次（模型可能把两条改成同一句），被并掉的记入 `dropped_assertions.json`（原因 `duplicate of …`）。

## 7. 序列化与校验

- 输出一律 `json.dump(ensure_ascii=False)`，UTF-8、LF、无 BOM；
- 每条记录过 `scripts/schema.json`（自带 `nschema.py` 校验器，支持 type/required/properties/items/enum/pattern/minItems/$ref 等子集）；
- 契约字段过 `ckit.validate_result`（字段缺失、类型不符、`complete` 与降级互斥、locator 合法）；
- 任何一项失败：`validation_report.ok=false`，`selfcheck` 返回非 0，且**不会**把状态写成 `complete`。

## 8. 何时不该用本 Skill

材料是扫描件且镜像无 OCR（本版本**不尝试 OCR**）、材料是图表本身、任务是翻译/摘要/润色——这些不在本 Skill 的能力范围。此时应如实说明，而不是生成看起来像断言的内容。

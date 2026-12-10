# 适用范围、限制与维护（v1.0）

## 1. 适用

- 输入是**有文本层**的科研论文（PDF）或论文摘录（纯文本 / JATS-XML / JSON），语言以英文为主；
- 论文有相对常规的章节结构（Abstract/Introduction/Method/Results/Discussion/Conclusion），
  双栏或单栏均可（脚本按列重排阅读顺序）；
- 需要的是**可核验的断言**：能被逐字引文与定位复核的结论，而不是文风润色或全文摘要。

## 2. 已知限制（都已在实现里显式处理，不是隐藏缺陷）

| # | 限制 | 现在的行为 | 影响 |
|---|---|---|---|
| L1 | 图/表**内部**数值不可得（PDF 文本层没有图表内容） | 只引题注/正文转述句，打 `evidence_from_caption` / `evidence_in_table` | 需要图内数据的断言会缺，或被标为间接 |
| L2 | 扫描件无文本层 | **不尝试 OCR**（`probe` 只报告镜像里有没有 OCR 后端；本版本没有渲染+OCR 流程）；`status=failed` + `no text layer` 降级 | 该案例不产出断言（诚实拒答，不编造） |
| L3 | 加密/损坏 PDF | 所有后端探测失败 → 空材料 + 降级记录 | 同上 |
| L4 | 作者列表可能不全 | 只取到机构标记之前、且在首页连续块中出现的姓名；不确定就是空数组 | 若评审要求完整作者表，需要人工补 |
| L5 | 年份可能冲突（arXiv 版本年 vs 会议年 vs 版权年） | `year_candidates` 保留全部候选，`extraction_method` 说明选了哪个 | 需要严格年份时人工裁决 |
| L6 | 参考文献/脚注/页眉页脚可能误判 | 用重复短串、编号行、邮箱、`∗` 标记、章节状态机识别；已剔除，但极端版式仍会漏 | 少量噪声块可能进入候选 |
| L7 | 公式/符号 | 抽取保留字符（如 `P drop = 0.1`、`i/d model`），但不解释公式 | 公式类断言的证据可读性差 |
| L8 | 关系/实体类型是**规则草稿** | 受控词表 + 最长匹配 + 语态/方向校验；仍需要模型或人复核 | 语义复杂的句子（嵌套否定、双重比较）可能标错 |
| L9 | 语言 | 以英文句法线索（动词形态、限定词）为主；其他语言回退到弱线索 | 非英文论文召回会下降 |
| L10 | 非 PDF 材料的页码 | 纯文本材料视为单页 `p1`，段落序号是脚本块号而非原文编号 | `locator_convention` 有说明；不要当成原 PDF 页码 |
| L11 | 归一化文本 vs 视觉文本 | 引文基于归一化文本（行拼接、连字符还原、小数修复） | 从 PDF 阅读器直接复制可能与 `quote` 有空白/连字差异 |

## 3. 失败时的最小可交付

| 触发 | `result.json` 里仍然有的东西 |
|---|---|
| 材料不可读 | `case_id`、`status=failed`、`degradations`、`uncertainties`（原因）、契约全部字段（值可为 `null`） |
| 材料可读但无可抽断言 | `status=failed`、`assertions=[]`、`dropped_assertions.json` 说明为什么 |
| 部分断言不可信 | 断言保留但 `verification_status=partially_verified/unverified` + `checks[]` + `dropped_assertions.json` |
| 契约字段填不出 | 该字段 `null` + `degradations[]` + `submission_meta.contract_mapping`（记录尝试过什么） |
| 无 PDF 布局几何 | `layout_structure_unavailable` 降级 + `status=partial`（阅读顺序与章节识别都只是近似） |
| 标题/作者抽不到 | `sources` 降级 + `status=partial`（核心来源元数据缺失不能被当成 complete） |

**任何情况下都不写"看起来像答案"的内容**：不补作者、不补年份、不改数字、不把图注当数据。

## 4. 维护信息

- 版本：`1.0`（`SCHEMA_VERSION` 常量在 `scripts/nano.py`）；
- 扩展方式：
  - 新领域动词/关系 → 改 `scripts/vocab.json` 的 `relations[].triggers`（不需要动代码）；
  - 新契约字段名 → 改 `scripts/contract_map.json` 的 `synonyms`；
  - 新记录字段 → 先改 `scripts/schema.json`，再改 `nano._build_assertion`；
  - 新检查码 → 先加 `vocab.json.check_codes`，再加规则并在 `references/RULES.md` §5 补一行；
- 回归门槛：`tests/test_units.py`、`tests/test_curation.py`、`tests/test_regressions.py`、`tests/run_suite.py` 四套全绿才算可用（测试在开发仓库，不进提交包）；
- 兼容性：Python ≥3.9（用到 `X | None` 注解与 `dataclasses`），不依赖第三方库即可运行；
  `pymupdf/pdfplumber/pypdf/pdftotext` 任一存在即可解析 PDF，全部缺失时只支持纯文本材料；
  只有无语义的兜底后端时（如 pypdf），段落靠行形恢复，且会主动报告 `layout_structure_unavailable`。

## 5. 数据与许可证

- `submission/` 内**不含**任何论文 PDF、完整正文或第三方数据集；
- `references/EXAMPLES.md` 中的真实论文引文均为**短引文**（每条 ≤ 220 字符），仅用于说明格式与可核验性；
- `examples/synthetic_case.json` 是**虚构材料**（字段 `synthetic: true` 明示）；`examples/example_result.json` 是这份虚构材料跑出来的真实产物（因此不含 `synthetic` 字段——它不是材料，是结果），**不可引用其"结论"**。

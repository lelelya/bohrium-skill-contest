# SUBMISSION · 文献文档解析（Reading 01 · Research PDF Parsing）

## 好任务

科研 PDF 是科研 Agent 最常读、也最容易读错的材料：双栏会串栏，书版三线表没有竖线，跨页表会错列，页眉页脚会混进正文，读不出的扫描页又最容易被"合理补全"。这些错误的共同后果是**后续所有翻译、问答、抽取都建立在错误的原文上，而且无法回查**。

本题值得做的不是再写一个"把 PDF 变文本"的脚本，而是把解析结果变成**可复核的证据**：每段文字、每张表都能回到页码与区块；读不出的部分明确降级而不是猜测。这正是科研阅读从"看起来像"走向"可以引用"的门槛。

## 好作品

**pdflit**：一个可被 Agent 调用、离线运行的 PDF 解析 Skill。核心流程是"脚本干确定性活，模型只做语义判断"：

```
/input/case.json ──► parse_pdf.py ──► parse/{parse_pack.json, fulltext.md, outline.md,
                                         tables.md, evidence.json, run.log}
                                  └─► make_result.py ──► /app/output/result.json
                                                         （output_contract 全部字段 + case_id）
案例问题（自动匹配表格/正文）──► answers{answer,locator,excerpt}
案例残余字段 ──► 模型可选 patch.json（带 locator+excerpt）──► make_result.py --patch
                                  └─► validate_result.py（契约/定位/逐字回查/诚实性）
```

**关键能力**

- **多后端 + 零依赖兜底**：PyMuPDF → pdfplumber → pypdf → 自带纯标准库 `minipdf`；评测镜像没有任何 PDF 库时仍能出正文。
- **阅读顺序**：按行左边缘峰值识别栏位，用跨栏元素分带，左栏读完再右栏；侧向 arXiv 水印不打断分带。
- **页眉页脚/脚注**：边距带 + 跨页重复字符串双重判定，移出正文但单独记录。
- **表格**：线条网格（有框线）+ 书版横线/对齐推断（无竖线）+ 双后端候选交叉验证；行数/列数/覆盖/数字密度/散文检测不通过就标注 `reliable=false`，宁缺勿造。
- **公式**：保留 Unicode 原文，并用 run 的字号/基线把上下标还原成 `^`/`_` 标记，给出编号对照；不做 LaTeX 猜测。
- **可核验**：统一 `p<page>:b<block>` 定位；`evidence.json` 保存定位→原文，`validate_result.py` 逐条回查。
- **诚降级**：加密/无文本层/零字节/截断/改名文件 → `partial|failed` + `degradations`，不产出猜的正文。
- **契约驱动 + 问题自动作答**：归一化 list / JSON-schema / dict / fields / 缺失五种 `output_contract` 形状；`case.json` 里的问题会从表格/正文确定性匹配，输出 `answer + locator + 逐字 excerpt`，匹配不到则 null + degradation + partial；未填字段留下 `contract_report.json`，patch 只是可选覆盖。
- **单一状态真值**：顶层 `status` 与 `submission_meta.status` 永远同源；required 字段为 null 时最高只能 partial；`validate_result.py` 对缺失 required 字段 exit 非 0。

**输入/输出**：输入是案例给的真实 PDF 与 `/input/case.json`；输出是 `/app/output/result.json`（契约字段 + `case_id` + `submission_meta`）以及 `/app/output/parse/` 下的可复核证据。适用条件是"有 PDF、要结构化阅读结果"；无 PDF 的场景不触发。

**最小示例**：`examples/run_demo.py` 现场生成一份**合成**双栏小论文（含 5×3 书版表、编号公式、矢量图、页眉页脚、参考文献），跑完整流程并自检；`examples/result.example.json` 是它的示意输出（已标注合成，不是正式案例答案）。

## 好效果

本地可复现的代理指标（详见 `references/evaluation.md`，**不是官方得分**）：

- **10 条人工金标句**：全部命中（10/10）；双栏测试页 32 个段落 **0 个阅读顺序逆序**；页眉脚污染 **0**。
- **表格**：合成 5×3 书版表 **15/15 单元格**正确、无表页 **0 误报**；真实论文 1706 4/4 可靠、BERT 6/8 可靠（另 2 张如实标 `caption-only`）。
- **定位**：**911/911** 带 locator 的文本都能回到原文逐字匹配，0 格式错误。
- **异常输入**：5 类（无文本层/加密/零字节/截断/改名）全部诚实降级，**0 编造字符**、0 校验违规。
- **稳定性/预算**：同输入 3 次结构哈希一致；四份夹具端到端脚本合计约 **13–20 秒**（官方预算 900 秒/64 请求，留出充足余量）。
- **对照裸 Agent（本地代理）**：文本召回持平（5/5 vs 5/5），但 locator 的"页码真的含有被引段落"比例从 **22.6%（14/62）提升到 100%（189/189）**；BERT 章节覆盖 19 → 31；公式 3→5（1706）、0→2（BERT）。这是本题"核得回"最直接的增益，也是我们最愿意展示的证据。

**不夸大**：裸 Agent 的正文抽取本身已经不错，本作品的增益主要在**可核验性、结构完整性与异常诚实性**；表格、公式与扫描件仍有明确的失败边界，已在 README 与 evaluation 中写清。

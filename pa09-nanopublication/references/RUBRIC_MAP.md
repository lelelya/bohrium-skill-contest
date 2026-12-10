# 评分项 → 机制 → 可复算证据

> 评分骨架（十题一致）：实际效果 40｜使用增益 25｜创新增益 15｜可靠体验 10｜生态贡献 10｜GitHub +5。
> 本表只写**本题**能落到机制与本地证据的部分；"人工评审给分"本身不在任何脚本的判定范围内，不冒充。

| 评分项 | 子项 | 本 Skill 的做法 | 本地可复算证据（在哪个文件/命令里看） |
|---|---|---|---|
| 实际效果·任务完成度 15 | 句子级断言 + 证据 + 来源 + 可机读结构 | 从句级断言（`claim_verbatim`）、每条带 `evidence[].locator`、`source` 元数据、`result.json` 契约化 | `validation_report.json.counts`、`coverage.assertions`、`coverage.assertions_per_focus_paragraph`（实测 1.6–2.1） |
| 实际效果·结果正确性 15 | 忠实原文、证据真的支撑、主体与关系方向准确、来源真实 | 断言默认逐字切片；证据由 locator 反查校验；被动语态换位；`numeric_not_in_evidence`；来源只从材料抽取 | `evidence_checks.locator_hit_rate = 1.0`；`schema_validation.ok`；`checks_summary`；`sources.json` 的 `extraction_method` / `verified_from_text` |
| 实际效果·结果完整性 5 | 断言/主体关系/证据/位置/来源/置信度依据/标识符齐全 | 记录字段 15 项；`source` 8 项；`confidence.basis` + `signals`；`identifier`（arXiv/DOI） | `schema.json` 的 `required`；`assertions.jsonl` 每条记录 |
| 实际效果·结果可核验性 5 | 他人能回到原文逐条确认 | `p{页}:b{段}:c{起}-{止}` + `quote_sha256` + `source_sentence_id` + `work/corpus.json` 落盘 | `selfcheck` 的 `evidence_hit_rate`；`FIELDS.md` §2 的定位约定 |
| 使用增益·质量增益 15 | 加载 Skill 后断言/证据质量改善 | 引擎做可判定部分（召回、定位、检查、序列化），模型只做语义修正；证据不可手打 → 编造在结构上不可能 | 开发仓库 `tests/baseline/` 与 `work/suite_results/` 的同指标对照（见 `TEST_REPORT.md` §4） |
| 使用增益·效率增益 5 | 减少人工拆分/定位/补字段 | 2–3 次工具调用出结果；`all` 阶段 ~0.5s；模型只需写少量 JSONL | `run_suite.py` 的 `total_seconds`（每案例 <1s，脚本内 0 次模型调用） |
| 使用增益·增益可验证性 5 | 公平对照、可复算 | 同一批案例、同一模型、同一输入下与裸 Agent 对照；指标由脚本计算，不靠自述 | 开发仓库 `TEST_REPORT.md` §4 的对照表 + `tests/run_metrics.py` |
| 创新增益·新增能力 5 | 基础 Agent 难以稳定实现的能力 | ①证据按语料句号解析（不手打）②被动语态方向校验 ③数值一致性校验 ④契约同义词映射 ⑤诚实降级与审计链 | `ngrammar.draft_sro` / `quality_checks` / `nano.map_contract_fields` 的单元测试（开发仓库 `tests/test_units.py`） |
| 创新增益·方法改进 5 | 粒度判据、证据最小性判据、受控词表、去重合并 | 从句级判据（有限/分词/片段三分类）+ 主语继承；`minimality ∈ {clause,sentence}` 记录；14 类关系受控词表；两级去重 | `references/RULES.md` §2/§4/§6；`vocab.json` |
| 创新增益·创新证据 5 | 证明边界与价值 | 逐字率、命中率、过宽率、数值一致率都是可复算数字；被丢弃断言有审计文件 | `TEST_REPORT.md` §3 指标表；`dropped_assertions.json` |
| 可靠体验·调用与易用性 3 | 能否被正确触发、按说明完成一次抽取 | SKILL.md 给 4 条命令 + `probe` + `python3/python` 兜底；`REVIEW.md` 直接给出候选与作答格式 | `SKILL.md` §运行环境与命令；`work/REVIEW.md` 样例 |
| 可靠体验·运行稳定性 4 | 不同期刊/篇幅/含图表/重复运行 | 4 篇真实论文（CS 双栏、单栏、医学单栏）+ 4 种契约形状（另测“契约缺失”）；3 次重复（去时间戳）逐字节一致 | 开发仓库 `run_suite.py --repeat 3` 的 `deterministic`；`TEST_REPORT.md` §3 |
| 可靠体验·异常处理 3 | 扫描件、材料缺失、跨图表、无支撑断言、字段缺失 | 7 个异常案例（无文本层/无材料/损坏/加密/无契约/无 case_id/纯文本材料）都有明确降级路径与期望行为 | 开发仓库 `tests/cases_exc/*` + `tests/expectations.json`（不进提交包） |
| 生态贡献·文档完整性 3 | SKILL/字段字典/规则/配置/示例/范围/限制/维护 | `SKILL.md` + `FIELDS.md` + `RULES.md` + `EXAMPLES.md`（20 条）+ `LIMITS.md` + `SUBMISSION.md` | `submission/` 文件清单 |
| 生态贡献·资源可复用性 4 | 字段定义、词表、脚本、定位方法、样例可被直接复用 | 词表/契约映射据文件与代码分离；脚本纯标准库；`nano.py` 单入口；`examples/` 可直接跑 | `examples/synthetic_case.json` → `example_result.json` 的自洽样例 |
| 生态贡献·分享推广价值 3 | 案例、Benchmark、拆解经验 | 11 个案例（4 真实 + 7 异常）+ 期望值 manifest 就是一个可复跑的 mini-benchmark | 开发仓库 `tests/run_suite.py` + `tests/expectations.json`（不进提交包） |

**不追的**：不做跨题通用框架；不堆功能；GitHub 链接由总控在发布后补（本会话无建仓权限）。

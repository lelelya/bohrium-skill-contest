# 评分点 → 机制 → 可复算指标

> 分值口径见题面：实际效果 40（完成度 15 / 正确性 15 / 完整性 5 / 可核验 5）、使用增益 25（15/5/5）、
> 创新增益 15（5/5/5）、可靠体验 10（3/4/3）、生态贡献 10（3/4/3）。本表只写**本 Skill 实际做了什么**与
> **怎么复算**，不写预期得分。

## 1. 实际效果（40）

| 评分点 | 本 Skill 的机制 | 复算方式 |
|---|---|---|
| 任务完成度 15 | 契约驱动：`prepare` 先解析 `/input/case.json` 的 `output_contract` 并立刻写出字段齐全的 `result.json`；模型只补语义值 | `submission_meta.contract_coverage`（declared / filled / missing） |
| 结果正确性 15 | 引用/公式/数字单位占位保护 + 译后回填 + 数字多重集、引用标记多重集、表格 `|` 结构独立审计；术语表锁定 | `verification.marker_preservation`、`verification.glossary_consistency` |
| 结果完整性 5 | 标题、小标题、正文、图注、表格、公式、脚注分类覆盖；参考文献/页眉页脚按设计排除并计数 | `verification.paragraph_coverage`、`scope.excluded` |
| 结果可核验性 5 | 每块 `p<页>:b<块>` + 章节 + 原文逐字文本 + 术语依据 + `needs_review` 原因；另有 `bilingual.md` 人读对照 | `verification.alignment`（缺 locator 数、重复 bid 数）、`needs_review.md` |

## 2. 使用增益（25）

| 评分点 | 机制 | 复算方式 |
|---|---|---|
| 质量增益 15 | 术语一致率、段号覆盖、标记保留率相对裸跑提升（本地对照见 `tests/baseline/`） | `tests/eval_metrics.py` 对同一原文分别评 skill / bare，输出同一组指标 |
| 效率增益 5 | 一条命令完成切段/编号/保护/分批/装配/自检；模型只做翻译 | `prepare` 0.1s（纯文本）–20s（16 页双栏 PDF）；`final` 0.5s（282 块） |
| 增益可验证性 5 | 指标全部脚本计算并写入 `verification.json`；基线记录与被测文本都在 `tests/` 内可复跑 | `python tests/run_tests.py` + `python tests/eval_metrics.py` |

## 3. 创新增益（15）

| 评分点 | 机制 | 证据 |
|---|---|---|
| 新增能力 5 | ① 批次级术语切片注入（术语表不是写在提示里，而是**按批切片后强制**）；② 占位保护 + 回填 + 三类独立审计；③ 跨页/跨栏续段合并并保留双段号；④ 契约五形状归一化 | `tests/run_tests.py` T05/T06/T07（缺失会被抓到）、T11（双栏不串栏）、T12（四种契约形状）；`references/RULES.md` §1–3 |
| 方法改进 5 | 先出可交结果再迭代（`prepare` 即产出 partial 结果）、`checkpoint` 每轮升级、术语一次定表后全篇回填 | 900 秒预算下"最后没东西可交"的失败被消除；`T15` 证明部分完成仍是合法产物 |
| 创新证据 5 | 能力边界写清：术语强制只覆盖已提交术语；无法自动修正缺失标记，只能标注 | `references/LIMITS.md`；`T05`–`T07` 是"能力存在"的负向测试 |

## 4. 可靠体验（10）

| 评分点 | 机制 | 证据 |
|---|---|---|
| 调用与易用性 3 | 单入口 7 个命令、`probe` 自检环境、批次文件自带全部指令 | `SKILL.md` 的四步命令块 |
| 运行稳定性 4 | 同一输入两次 `prepare` 字节一致；解析后端三级回退；批次输出容错解析（尾逗号、裸换行、代码围栏、坏 JSON 抢救） | `T13`（确定性）、`T01`（后端可用性）、`tlbuild.parse_batch_file` |
| 异常处理 3 | 无文本层/加密/缺材料 → `status=failed` + 原因；部分材料降级 → `partial`；从不编造译文 | `T08`/`T09`/`T10` |

## 5. 生态贡献（10）

| 评分点 | 机制 | 证据 |
|---|---|---|
| 文档完整性 3 | `SKILL.md`（用法）+ `references/FIELDS.md`（字段）+ `RULES.md`（规则）+ `LIMITS.md`（限制）+ `examples/`（合成示例） | 本目录 |
| 资源可复用性 4 | 术语候选规则、占位模式、契约同义词表都是**数据/规则**（`contract_map.json`、`tlguard._PROTECT_PATTERNS`）而非散落在提示里；换学科只需换术语表 | `examples/synthetic_*` 可离线跑通（`tl.py selftest`） |
| 分享推广价值 3 | 指标脚本 `tests/eval_metrics.py` 可独立评任何译文；`bilingual.md` 可直接做阅读稿 | `tests/` |

## 6. 本地实测（2026-12-10，非官方评分）

| 指标 | Skill | 裸 Agent（同模型、同原文、无 Skill） |
|---|---|---|
| 每条记录带 locator | 10/10 | 0/10（无段落结构） |
| 术语按表执行（块级） | 43/43 | 不可核对（无块对齐） |
| 引用标记保留 | 18/18 | 0/18 |
| 数字缺失 / 新增 | 0 / 0 | 20 / 2（如把 "eight GPUs" 写成 "8 块 GPU"） |
| 输出段落 / 原文块 | 10/10 | 5/10（合段，标题混入正文） |

数字来自 `tasks/pa01/tests/baseline/metrics_*.json`，可用 `tests/eval_metrics.py` 复跑；**不代表官方得分**。

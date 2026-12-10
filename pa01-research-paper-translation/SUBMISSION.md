# 文献翻译 · pa01 提交说明

- 作品：`research-paper-translation`（Skill 1.0.0）
- 题号：pa01（Reading 03 · Research Paper Translation），Challenge ID `product-arena-01-5a9928c1`
- 交付形态：`SKILL.md` + `scripts/`（纯标准库 Python + 随包 PDF 引擎）+ `references/` + `examples/`
- 运行条件：离线、无外部 Key、无第三方依赖（有 PyMuPDF/pdfplumber/pypdf 时自动优先使用）

## 一、好任务：为什么这件事值得做

文献翻译的失败很少是"读不懂"，而是**读得懂但守不住**：

- 同一个术语在标题、摘要、图注、正文里被译成四个词，读者无法判断它们是不是同一个概念；
- 双栏论文跨页、跨栏时漏一段或重复一段，段号对不上，评审无法逐段核对；
- 引用标记 `[13]`、公式 `d_k`、数字 `12.5%` 被"顺手翻译"成 `（13）`、`dk`、`百分之十二点五"，
  数字与位置全都漂移；
- 只给一段通顺的改写，**指不回原文**，专家无法在十秒内判断哪里译错。

这道题的四个关注点（术语稳、段落全、关系准、可核验）恰好都是**可以被脚本强制、被指标复算**的。
所以本题值得做的不是"更强的翻译模型"，而是**把翻译这件事变成可核对的结构**。

## 二、好作品：怎么用

### 1. 四步流程（模型只做第 2、3 步）

```bash
# 1) 机器准备：读材料 → 还原阅读顺序 → 切段编号 → 占位保护 → 术语候选 → 分批 → 先写 partial result.json
python3 /skills/weekly-skill/scripts/tl.py prepare --case /input/case.json --work /app/work/tl --out /app/output

# 2) 定术语表：读 /app/work/tl/GLOSSARY.md，写 /app/work/tl/glossary.json（15–40 条，带依据）
python3 /skills/weekly-skill/scripts/tl.py checkpoint --work /app/work/tl --out /app/output   # 注入术语切片

# 3) 逐批翻译：读 batches/B001.md …，写 out/B001.json …（每轮 2–3 批，顺手 checkpoint）
python3 /skills/weekly-skill/scripts/tl.py status --work /app/work/tl

# 4) 收尾自检
python3 /skills/weekly-skill/scripts/tl.py final    --case /input/case.json --work /app/work/tl --out /app/output
python3 /skills/weekly-skill/scripts/tl.py validate --work /app/work/tl --out /app/output
```

### 2. 关键机制

| 机制 | 做法 | 为什么不是"写在提示里" |
|---|---|---|
| 术语锁定 | 译前一次性定表；每个批次文件**只注入本批出现的术语切片**；译后逐块回扫 | 术语表是文件 + 脚本强制，违反必被计数并进 `needs_review` |
| 段落对齐 | 版面重排后按块编号 `p<页>:b<块>`；跨页/跨栏续段合并并保留双段号 | 覆盖率为 1:1 才可能 `complete`；缺块逐条列出 |
| 占位保护 | 引用/公式/数字单位 → `[[T#]]`，译后回填 | 回填率、数字/引用/表格结构三类**独立审计** |
| 契约驱动 | `output_contract` 五种形状归一化，字段按精确名/同义词/词元重叠映射 | 不硬编码字段名；填不出的字段写 `null` + 降级原因 |
| 诚实状态 | `complete` / `partial` / `failed` 由硬约束决定 | 无文本层、加密、未译完都有明确降级记录，不补造内容 |
| 随时可交 | `prepare` 就产出一份契约合法的 `result.json`，之后每轮 `checkpoint` 升级 | 900 秒预算里最贵的失败是"最后没有可交的东西" |

### 3. 产物

`/app/output/` 下：`result.json`（契约字段 + `case_id` + `submission_meta`）、`bilingual.md`（人读双语对照）、
`glossary.json`、`verification.json`、`blocks.json`、`needs_review.md`、`README.md`。

最小调用示例见 `examples/`（**虚构材料**，带 `synthetic: true` 标注）：`synthetic_case.json` +
`synthetic_source.txt` → `example_result.json` + `example_bilingual.md`，并可用
`python3 scripts/tl.py selftest` 离线复跑。

## 三、好效果：与裸跑的对照（本地代理指标，非官方评分）

条件：同一模型、同一原文（Attention Is All You Need, 第 1–2 页）、同一目标语言；裸跑为"不加载 Skill、
一次成文"，Skill 为上面的四步流程。指标由 `tests/eval_metrics.py` 独立计算，原始记录在
`tests/baseline/metrics_bare.json` 与 `metrics_skill.json`。

| 指标 | 裸跑（无 Skill） | 本 Skill |
|---|---|---|
| 每条记录带原文定位 | 0 / 10 | **10 / 10**（`p<页>:b<块>`） |
| 术语按表执行（块级） | 不可核对（无段落对齐） | **43 / 43**（一致率 1.0） |
| 引用标记保留 | 0 / 18 | **18 / 18** |
| 数字缺失 / 新增 | 20 / 2 | **0 / 0** |
| 输出段落 / 原文块 | 5 / 10（合段、标题混入正文） | **10 / 10** |
| 待人工确认清单 | 无 | 有（无问题时明确写"无"） |

同样的机制在更大材料上可跑：BERT 论文全文（16 页双栏、282 个可译块）`prepare` 约 20 秒、`final` 约 0.5 秒，
结果为 24 个批次；扫描件/加密 PDF/缺失材料三种异常均产出 `status=failed` 的诚实结果。

## 四、边界与维护

- 参考列表、页眉页脚、旋转图内文字、作者署名**按设计不译**并在 `scope.excluded` 计数；
- 无文本层/加密材料**不翻译、不猜测**，诚实降级；可用平台 OCR 工具导出文本后 `prepare --text` 重跑；
- 术语强制只覆盖已提交术语；缺失的占位符/数字**不会自动补写**，只标注；
- 字段定义、规则、限制、评分点映射见 `references/FIELDS.md`、`RULES.md`、`LIMITS.md`、`RUBRIC_MAP.md`；
  随包 PDF 引擎来源见 `references/PROVENANCE.md`。

## 五、版本

- 1.0.0（2026-12-10）：四步流程、术语锁定与回扫、占位保护与三类审计、契约五形状归一化、
  跨页续段合并、五份可读产物、离线自测与 19 项验收测试。

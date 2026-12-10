# SUBMISSION · pa09 Nanopublication

> 作品：`nanopublication-assertion-forge`（Skill 版本 1.0）
> Challenge ID：`product-arena-09-0e8befd4`｜题名：Reading 14 · Nanopublications
> 交付目录：`submission/`（纯文本，无二进制、无预制答案、无凭据）

## 好任务：为什么值得做

论文里的结论是**一句话里藏多个可判定命题**：`"Our model achieves 41.0 BLEU, outperforming all previously published single models, at less than 1/4 the training cost"` —— 这里有三个可以分别判真假的断言（达到 41.0、优于所有已发表单模型、训练成本不到 1/4），而它们各自的证据是同一句里的不同片段。把它当"一个结论"处理，下游就没法逐条核验、逐条引用、逐条反驳。

真实痛点是三件事同时发生：**拆不细**（整段塞进一个字段）、**对不上**（证据是概括出来的，回不到原文）、**追不回**（不知道是哪一版论文的哪一页）。这三件事恰好是**可以由程序判定对错**的，因此值得做成 Skill 而不是靠每次提示词碰运气：
- 断言是不是原文的逐字片段？—— 字符串比对；
- 证据能不能定位？—— 用 locator 反查原文；
- 断言里的数字在不在证据里？—— 数字归一化比对；
- 主体和关系方向对不对？—— 表层语序 + 被动语态检查；
- 来源元数据是不是编的？—— 回查首页文本。

## 好作品：怎么用

一个入口 `scripts/nano.py`，四步（细节见 `SKILL.md`）：

```bash
python3 scripts/nano.py all      --case /input/case.json --work /app/work --out /app/output  # 兜底产出
# 读 /app/work/REVIEW.md，把判断写进 /app/work/decisions.jsonl
python3 scripts/nano.py finalize --case /input/case.json --work /app/work --out /app/output  # 升级
python3 scripts/nano.py selfcheck --case /input/case.json --work /app/work --out /app/output # 自检
```

**关键设计（为什么不是"叫模型写一份 JSON"）**：

1. **证据按引用绑定**：模型只写 `evidence: "p3:b4:s2"`（语料句号），脚本解析成逐字原文 + 偏移 + locator。证据编造在结构上不可能发生。
2. **断言 = 从句级逐字片段**：由句内边界切分，有限从句独立、分词从句继承前句主语；每条的 `claim_verbatim` 可机器判定。
3. **契约驱动**：`output_contract` 五种形状容错归一化 → 精确名/同义词/词元重叠/类型兜底 → 类型不兼容不硬塞 → 填不出就 `null` + `degradations`，并记录每个字段是怎么填的。
4. **诚实降级**：无文本层/材料缺失/损坏/加密 → `status=failed` + 原因，绝不补造；图内数值只标不可得。
5. **确定性优先**：`all` 不需要任何模型输入就能产出合法、可核验的 `result.json`（`status=partial`），模型判断只在 `finalize` 阶段叠加。

**输入**：`/input/case.json` + 材料（PDF/纯文本/JATS-XML/JSON）+ `/input/task.md`。
**输出**：`result.json`（契约字段 + `case_id` + `submission_meta`）、`assertions.jsonl`、`sources.json`、`validation_report.json`、`dropped_assertions.json`、`nanopublications.jsonld`、`README.md`。

**适用条件**：有文本层的科研论文；需要可核验断言而不是摘要/翻译。
**不适用**：扫描件且镜像无 OCR、要求理解图表内部数值、全文翻译。

## 好效果：怎么证明

- **11 个案例的本地验收**（测试集在开发仓库 `tasks/pa09/tests/`，按赛题约定不进提交包——评测端不需要，隐藏案例由平台提供）：4 篇真实公开论文（arXiv 双栏 CS ×3、PLOS ONE 单栏医学 ×1）+ 7 个异常案例（无文本层、无材料、损坏、加密、无契约、无 `case_id`、纯文本材料），全部按预期通过（`tests/run_suite.py`，期望值在 `tests/expectations.json`）。
- **实测指标**（详见开发仓库的 `TEST_REPORT.md`）：契约字段覆盖率 100%（含 4 种不同形状的契约）、证据定位命中率 1.0、逐字断言比例 1.0、断言数/焦点段 1.25–2.50、3 次重复（去除时间戳后）逐字节一致、单案例端到端 <1 秒。
- **与裸 Agent 的同条件对照**（同一模型、同一输入、不加载 Skill，产物在开发仓库的 `tests/baseline/`，见 `TEST_REPORT.md` §4）：裸 Agent 的典型失败是"整段一个断言 + 位置不可核验 + 契约字段漏填"；本 Skill 把这三项变成结构性保证，而不是靠提示词提醒。
- **可复算**：`validation_report.json` 里每个数字都能用 `selfcheck` 重跑；`dropped_assertions.json` 保留被丢弃的候选与原因，评审可以抽查"它是不是在凑数"。

> 本文件不声称官方得分；本地验收是代理指标，隐藏案例由平台运行。

## 附加说明

- 文件：见 `submission/` 清单（纯 UTF-8 文本，单文件 < 500 KB，总量 < 2 MB）；
- 依赖：**无第三方依赖**即可运行（PDF 解析可选 `pymupdf/pdfplumber/pypdf/pdftotext`，按顺序探测）；
- 无网络、无外部 Key、无绝对路径；
- 包内自证：`examples/synthetic_case.json` 可直接跑出 `examples/example_result.json`（虚构材料，标注 `synthetic`），不需要任何测试集；
- GitHub 公开作品链接：**本包暂未包含 `GITHUB_URL.txt`**（作品尚未公开发布）；发布后需在包根放入该文件，第一行为仓库/目录链接，第二行可写本次提交内的相对路径。

## 关于示例文件后缀

`examples/*.txt` 中存放的是**逐行 JSON（JSONL）**内容。提交包只接受平台允许的资源类型，`.jsonl` 会被预检拒绝，因此示意文件改用 `.txt` 后缀，内容格式不变（一行一个 JSON 对象）。

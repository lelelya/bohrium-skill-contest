# 最小调用示例（synthetic）

> **这份材料是虚构的**：`synthetic_source.txt` 描述的是一个不存在的传感器阵列，`synthetic_case.json`
> 带 `"synthetic": true`。示例输出的每一句都来自这份虚构文本，**不是任何正式案例的答案**，也不可用于引用。

## 1. 输入

| 文件 | 说明 |
|---|---|
| `synthetic_case.json` | 案例壳：`case_id`、`task`（译成中文）、`material`、`output_contract`（数组/对象两种字段） |
| `synthetic_source.txt` | 虚构材料：标题、摘要、两节正文、图注、表格、参考文献各一处，含 `[7]`、`12.5%`、`400 Hz`、`d_i`、`c_{j+1}` 等需要保护的片段 |

## 2. 调用

从 Skill 根目录执行（`$PY` 用 `python3`，没有就用 `python`；以下命令不依赖网络）：

```bash
# 准备：切段 / 编号 / 占位保护 / 术语候选 / 分批 / 先写一份 result.json
$PY scripts/tl.py prepare \
    --case examples/synthetic_case.json \
    --work /tmp/demo/work --out /tmp/demo/out

# 定术语（这一步在真实运行里由模型完成）
cp examples/example_glossary.json /tmp/demo/work/glossary.json

# 翻译（这一步在真实运行里由模型按批次写 out/B###.json）
mkdir -p /tmp/demo/work/out
cp examples/example_batches/*.json /tmp/demo/work/out/
# 收尾 + 自检
$PY scripts/tl.py checkpoint --work /tmp/demo/work --out /tmp/demo/out
$PY scripts/tl.py final      --case examples/synthetic_case.json --work /tmp/demo/work --out /tmp/demo/out
$PY scripts/tl.py validate   --work /tmp/demo/work --out /tmp/demo/out
```

也可以直接用内置自测（它会在临时目录里完整跑一遍上面流程，不写当前目录）：

```bash
$PY scripts/tl.py selftest
```

## 3. 示例输出

| 文件 | 内容 |
|---|---|
| `example_result.json` | 完整 `result.json`（首行 `synthetic_example: true` 标注）。契约字段 `bilingual_paragraphs` / `terminology_table` / `quality_checks` / `review_items` 全部填上，含 14 条段落记录、5 条术语、5 项检查 |
| `example_bilingual.md` | 人读的双语对照（14 块，带段号与章节） |
| `example_glossary.json` | 本次示例的术语表（5 条） |
| `example_batches/B001.json` | 模型在真实运行里要写出的批次产物形状（本示例材料较短，只有一个批次；长文会分成 `B001…B0NN`，每个批次一个同名文件） |

`example_result.json` 的关键字段（实测值）：

```json
{"case_id": "synthetic-example-001",
 "submission_meta": {"status": "complete",
                     "contract_coverage": {"declared": 4, "filled": 4, "missing": []},
                     "degradations": []},
 "verification": {"paragraph_coverage": {"in_scope": 14, "translated": 14, "rate": 1.0},
                  "glossary_consistency": {"rate": 1.0},
                  "marker_preservation": {"numbers_missing": 0, "citations_missing": 0},
                  "placeholder_restore": {"missing": 0, "unknown": 0}}}
```

## 4. 这个示例演示了什么

1. **接口**：一份 case 进，一份契约完整的 `result.json` 加五个可读副本出；
2. **对齐**：纯文本材料按空行切段、表格按 `|` 行成块、标题/图注/参考文献分别识别，
   每块都有 `p1:b<n>` 段号；
3. **保护**：`12.5%`、`400 Hz`、`d_i`、`c_{j+1}`、`[7]` 在翻译前变成 `[[T#]]`，译后回填且零缺失；
4. **术语**：5 条术语在全部出现块里被执行（块级一致率 1.0），不一致会进 `needs_review`；
5. **诚实**：参考文献条目标记为不译并给出理由；状态只有在全部硬约束通过时才是 `complete`。

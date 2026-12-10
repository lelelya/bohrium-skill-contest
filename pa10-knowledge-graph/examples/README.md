# Examples — 最小可跑样例（**示例，不是正式案例答案**）

这里的两个论文文件是**为文档写的合成文本**，不是真实论文；`output/example_result.json` 是把它们跑一遍后的真实输出，
用来说明输出形状。它**不是**任何正式案例的答案，也不代表评分结果。

## 怎么跑

```bash
python3 scripts/kg.py run --case examples/example_case.json --out examples/output --work work
```

（评测时把 `--case` 换成 `/input/case.json`、`--out` 换成 `/app/output`；`examples/output/` 在材料扫描时会被跳过。）

## 这个例子演示了什么

| 现象 | 在 `example_result.json` 里看哪里 |
|---|---|
| 实体与证据 | `knowledge_graph.nodes[*].evidence`：每条含 `source_id` + `paragraph_id` + `locator` + 逐字 `quote` |
| 关系方向与条件 | `knowledge_graph.edges[*]`：`type`、`direction_rule`、`conditions`、`stance` |
| 同篇缩写合并 | `knowledge_graph.merges` 里 `basis=in_text_acronym_definition` |
| **同名不同义不合并** | `conflicts` 里 `kind=same_acronym_different_expansion`：两篇论文的 `CNN` 展开不同 |
| 数值不混合 | `conflicts` 里 `kind=cross_paper_value_difference`，`values_by_source[*].by_subject` 按被测量对象分组 |
| 查询与证据 | `queries`：`Q1`–`Q4` 是内置查询，`QC1`/`QC2` 来自 `case.json.questions` |
| 诚实空结果 | 例子里的某个查询可能返回 `status=no_result`，`limitations` 说明检索范围 |

## 形状速查

```json
{"id": "N004", "type": "method", "name": "convolutional neural network",
 "aliases": ["CNN"], "sources": ["example-paper-1"],
 "evidence": [{"source_id": "example-paper-1", "paragraph_id": "example1-p001",
               "locator": "example-paper-1#example1-p001:c32-104",
               "quote": "We evaluate the convolutional neural network (CNN) on a clinical image dataset.",
               "locator_kind": "jats_paragraph_id", "strength": "acronym_definition"}]}
```

注意：**定位器里没有页码**。`paragraph_id` 是材料给的段落 ID，`c<start>-<end>` 是该段原文的字符区间。

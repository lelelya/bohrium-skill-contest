# 断言样例（20 条）

本文件由 `work/make_examples_md.py` 从真实运行产物生成，不是手写的示意文本。
每条样例都保留：断言、证据引文、locator、最小性等级、关系类型、质量标签。

- **来源 1**：`submission/examples/synthetic_case.json`（**synthetic**，虚构材料，仅演示接口，不可引用其结论）；
- **来源 2/3**：两篇真实公开论文，仅摘录**短引文**用于核验，正文与 PDF 不随包分发。

locator 约定：`p{页}:b{段}:c{块内字符起}-{止}`，偏移基于归一化文本（见 `references/FIELDS.md` §2）。

## submission-example (synthetic)

| # | 断言（verbatim 从句） | 关系 | 主体 → 客体 | 证据 locator / 最小性 | 标签 |
|---|---|---|---|---|---|
| 1 | The routed model reaches 71.2% accuracy | `achieves` | The routed model → 71.2% accuracy | `p1:b8:c53-92` / clause | source_metadata_incomplete |
| 2 | the dense baseline reaches 67.8% | `achieves` | the dense baseline → 67.8% | `p1:b8:c53-133` / sentence | source_metadata_incomplete |
| 3 | The gain drops to 1.1 points when the corpus is reduced to 10% of its examples | `reduces` | The gain drops to 1.1 points when the c… → to 10% of its examples | `p1:b8:c134-212` / clause | source_metadata_incomplete |
| 4 | Training throughput is 12% lower for the routed model | `reduces` | Training throughput is 12% → for the routed model | `p1:b8:c268-321` / clause | source_metadata_incomplete |
| 5 | On the synthetic MiniBench-3 corpus, our routed model improves validation accuracy by 3.4 points over a dense baseline of equal parameter count | `improves` | the routed model → validation accuracy | `p1:b4:c80-223` / clause | source_metadata_incomplete, sro_ungrounded |
| 6 | the routed model requires 18% more training memory | `requires` | the routed model → 18% more training memory | `p1:b4:c287-337` / clause | source_metadata_incomplete |
| 7 | Our results indicate that sparse routing can improve accuracy at equal parameter count | `shows` | Our results → that sparse routing can improve accurac… | `p1:b10:c0-86` / clause | source_metadata_incomplete |
| 8 | the memory and throughput costs are not negligible | `asserts` | the memory and throughput costs are not… → — | `p1:b10:c92-142` / clause | modality_shift, negative_claim, source_metadata_incomplete, sro_incomplete |
| 9 | we cannot rule out that the gain comes from the extra router parameters | `asserts` | this study → the gain from the extra router paramete… | `p1:b10:c189-260` / clause | claim_too_wide, negative_claim, source_metadata_incomplete, sro_ungrounded |
| 10 | Table 1 reports validation accuracy for both models | `measures` | Table 1 → validation accuracy | `p1:b8:c0-52` / sentence | source_metadata_incomplete |

证据引文（逐字，用于复核；与上表同序）：

- `A001` “The routed model reaches 71.2% accuracy”
- `A002` “The routed model reaches 71.2% accuracy, while the dense baseline reaches 67.8%.”
- `A003` “The gain drops to 1.1 points when the corpus is reduced to 10% of its examples”
- `A004` “Training throughput is 12% lower for the routed model”
- `A005` “On the synthetic MiniBench-3 corpus, our routed model improves validation accuracy by 3.4 points over a dense baseline of equal parameter count”
- `A006` “the routed model requires 18% more training memory”
- `A007` “Our results indicate that sparse routing can improve accuracy at equal parameter count”
- `A008` “the memory and throughput costs are not negligible”
- `A009` “we cannot rule out that the gain comes from the extra router parameters”
- `A010` “Table 1 reports validation accuracy for both models.”

## arXiv:1706.03762 (real paper)

| # | 断言（verbatim 从句） | 关系 | 主体 → 客体 | 证据 locator / 最小性 | 标签 |
|---|---|---|---|---|---|
| 11 | On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big) in Table 2) outperforms the best previously reported… | `outperforms` | the big transformer model (Transformer … → the best previously reported models (in… | `p8:b17:c0-200` / clause | — |
| 12 | Even our base model surpasses all previously published models and ensembles, at a fraction of the training cost of any of the competitive models | `outperforms` | our base model → all previously published models and ens… | `p8:b17:c371-515` / clause | claim_too_wide |
| 13 | On the WMT 2014 English-to-French translation task, our big model achieves a BLEU score of 41.0 | `achieves` | our big model → a BLEU score of 41.0 | `p8:b18:c0-95` / clause | — |
| 14 | outperforming all of the previously published single models, at less than 1 / 4 the training cost of the previous state-of-the-art model | `outperforms` | our big model → all of the previously published single … | `p8:b18:c0-235` / sentence | — |
| 15 | keeping the amount of computation constant, as described in Section 3.2.2 | `asserts` | keeping the amount of computation const… → — | `p9:b23:c0-177` / sentence | sro_incomplete |
| 16 | While single-head attention is 0.9 BLEU worse than the best setting, quality also drops off with too many heads | `reduces` | quality also → off with too many heads | `p9:b23:c178-289` / clause | — |

证据引文（逐字，用于复核；与上表同序）：

- `A001` “On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big) in Table 2) outperforms the best previously reported models (including ensembles) by more than 2.0 BLEU”
- `A002` “Even our base model surpasses all previously published models and ensembles, at a fraction of the training cost of any of the competitive models”
- `A003` “On the WMT 2014 English-to-French translation task, our big model achieves a BLEU score of 41.0”
- `A004` “On the WMT 2014 English-to-French translation task, our big model achieves a BLEU score of 41.0 , outperforming all of the previously published single models, at less than 1 / 4 the training cost of the previous state-o…”
- `A005` “In Table 3 rows (A), we vary the number of attention heads and the attention key and value dimensions, keeping the amount of computation constant, as described in Section 3.2.2.”
- `A006` “While single-head attention is 0.9 BLEU worse than the best setting, quality also drops off with too many heads”

## PLOS ONE 10.1371/journal.pone.0170225 (real paper)

| # | 断言（verbatim 从句） | 关系 | 主体 → 客体 | 证据 locator / 最小性 | 标签 |
|---|---|---|---|---|---|
| 17 | Vitality was associated with both higher positive affect (N = 140, r = .74, p < .001) and lower anxiety (r = -.52, p < .001) | `correlates_with` | Vitality → both higher positive affect (N = 140, r… | `p5:b6:c37-161` / clause | — |
| 18 | Hence, even natural environments low in biodiversity are beneficial for people’s mental well-being compared to urban environments | `asserts` | natural environments low in biodiversit… → — | `p12:b2:c210-339` / clause | sro_incomplete |
| 19 | Additionally, they reported higher vitality, a sense of energy and aliveness, than participants who were exposed to urban built environments | `achieves` | they → higher vitality, a sense of energy and … | `p12:b2:c686-826` / clause | claim_too_wide, subject_ambiguous |
| 20 | Interestingly however, the average ratings generally decreased between pre-and post-measures in all three treatments, potentially as a result of taki… | `reduces` | Interestingly however, the average rati… → between pre-and post-measures in all th… | `p12:b2:c828-998` / clause | — |

证据引文（逐字，用于复核；与上表同序）：

- `A001` “Vitality was associated with both higher positive affect (N = 140, r = .74, p < .001) and lower anxiety (r = -.52, p < .001)”
- `A002` “Hence, even natural environments low in biodiversity are beneficial for people’s mental well-being compared to urban environments”
- `A003` “Additionally, they reported higher vitality, a sense of energy and aliveness, than participants who were exposed to urban built environments”
- `A004` “Interestingly however, the average ratings generally decreased between pre-and post-measures in all three treatments, potentially as a result of taking part in the survey”

## 怎么把这 20 条当回归集用

1. 跑 `tests/run_suite.py`，它会在真实案例上重算这些指标：断言数、契约覆盖率、证据命中率、逐字断言比例、标签分布；
2. 若某条断言的 `verbatim_verified` 变 false 或 locator 命中率 < 1.0，说明抽取或定位逻辑被改坏了；
3. 这些样例**不是**答案集：它们来自两个公开论文与一个虚构材料，仅用于检验结构、定位与标签逻辑。


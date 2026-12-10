# 双语对照 · bilingual alignment

- case_id: `synthetic-example-001`
- status: **complete**
- target language: Simplified Chinese (zh-CN)
- blocks: 14/14 translated
- glossary terms: 5 · review items: 0

段落编号 `p<页>:b<块>` 指回原PDF的页与块；同一段的跨页接续在 `merged_from` 里保留原始段号。

## (no section)

### `p1:b1` · paragraph · p1

**EN** Synthetic material for the pa01 skill demo. This text is invented for testing; it describes a fictional sensor array and must not be cited or treated as real data.

**ZH** 本材料为 pa01 Skill 演示而虚构。文本为测试而编造，描述的是一个虚构的传感器阵列，不得被引用或当作真实数据。

_terms_: sensor array

### `p1:b2` · title · p1

**EN** Counting Events on a Low-Power Sensor Array

**ZH** 低功耗传感器阵列上的事件计数

_terms_: sensor array

### `p1:b3` · heading · p1

**EN** Abstract

**ZH** 摘要

### `p1:b4` · paragraph · p1

**EN** We present a low-power sensor array that counts pulses on twelve independent channels. The array keeps a per-channel counter d_i and reports a duty cycle of 12.5% at a sampling rate of 400 Hz. Compared with the previous analogue design [7], the array reduces idle power by 38% while preserving the same event ordering. All measurements in this note come from a synthetic bench, not from a physical device.

**ZH** 我们提出一种低功耗传感器阵列，可在十二条独立通道上对脉冲计数。该阵列维护每通道计数器 d_i，在 400 Hz 的采样率下报告 12.5% 的占空比。与此前的模拟设计 [7] 相比，该阵列在保持相同事件顺序的同时将空闲功耗降低 38%。本说明中的所有测量均来自合成测试台，而非物理器件。

_terms_: sensor array, duty cycle, idle power, synthetic bench

### `p1:b5` · heading · p1

**EN** 1 Device Design

**ZH** 1 器件设计

### `p1:b6` · paragraph · p1

**EN** Each channel feeds a comparator whose threshold is set by a weighted sum of the two neighbouring channels. We write the threshold as t_j = 2 c_j + c_{j+1} and reset the counter whenever the comparator toggles twice within one sampling window. The design keeps the number of active comparators at eight, which is the smallest value for which the ordering experiment [7] stayed stable.

**ZH** 每个通道驱动一个比较器，其阈值由相邻两个通道的加权和设定。我们把阈值写作 t_j = 2 c_j + c_{j+1}，只要比较器在一个采样窗口内翻转两次就复位计数器。该设计把活动比较器数量保持为八个，这是使排序实验 [7] 保持稳定所需的最小取值。

_terms_: comparator

### `p1:b7` · caption · p1

**EN** Figure 1: Block diagram of the four-stage sensor array. The shaded stage is the only one that keeps state between samples.

**ZH** 图 1：四级传感器阵列的框图。阴影级是唯一在采样之间保持状态的级。

_terms_: sensor array

### `p1:b8` · heading · p1

**EN** 2 Evaluation

**ZH** 2 评估

### `p1:b9` · paragraph · p1

**EN** We ran the array for six hours on a synthetic bench and logged 1,024 events per channel. The measured idle power was 4.2 mW, below the 6.0 mW budget. Table 1 lists the per-stage power split; the fourth stage dominates because it holds the only persistent counter.

**ZH** 我们在合成测试台上让阵列运行六小时，并记录每条通道 1,024 个事件。实测空闲功耗为 4.2 mW，低于 6.0 mW 的预算。表 1 列出了各级的功耗分配；第四级占比最大，因为它持有唯一的持久计数器。

_terms_: idle power, synthetic bench

### `p1:b10` · caption · p1

**EN** Table 1: Idle power per stage, in milliwatts.

**ZH** 表 1：各级空闲功耗（单位：毫瓦）。

_terms_: idle power

### `p1:b11` · table · p1

**EN** | Stage | Idle power | Share | / | --- | --- | --- | / | 1 | 0.9 | 21% | / | 2 | 1.1 | 26% | / | 3 | 0.8 | 19% | / | 4 | 1.4 | 33% |

**ZH** | 级 | 空闲功耗 | 占比 | / | --- | --- | --- | / | 1 | 0.9 | 21% | / | 2 | 1.1 | 26% | / | 3 | 0.8 | 19% | / | 4 | 1.4 | 33% |

_terms_: idle power

### `p1:b12` · heading · p1

**EN** 3 Limitations

**ZH** 3 局限

### `p1:b13` · paragraph · p1

**EN** The ordering claim holds only for the synthetic bench; we did not test the array on a physical device, and we did not measure temperature drift. The 38% power reduction is therefore a bench figure, not a field result.

**ZH** 该顺序结论仅对合成测试台成立；我们没有在物理器件上测试该阵列，也没有测量温度漂移。因此 38% 的功耗降幅只是测试台数值，而非现场结果。

_terms_: synthetic bench

### `p1:b14` · heading · p1

**EN** References

**ZH** 参考文献

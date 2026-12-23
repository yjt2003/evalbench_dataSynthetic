# nDCG · 1.0.0 · 2002

Järvelin 与 Kekäläinen 的 [Cumulated Gain-based Evaluation of IR Techniques](https://doi.org/10.1145/582415.582418) 讨论用累积增益评价排序。本项目固定使用指数增益、按 log₂(rank + 1) 折扣并以理想排序归一化。比较前必须核对 K 和标注等级，二值化会改变该指标的解释。

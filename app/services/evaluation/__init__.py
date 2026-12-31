# -*- coding: utf-8 -*-
"""
评估与显著性检验子包。

设计目标：把「回测命中率」从自我学习循环的噪声极值，变成可核验的统计证据。
- metrics: 统一命中口径、精确超几何/二项分布、基线、置信区间
- significance: 配对 bootstrap、BH-FDR、置换检验零分布
- walk_forward: 带隔离带的滚动样本外切分
- benchmark: L0/L1/L2 同测试集对照评测
"""

# 算法与数学原理

本文说明 Open-Lottery-AI 中实际实现的特征工程、模型结构、训练策略、样本外评估、显著性门控、推荐优化与辅助算法。所有公式与代码位置均对应当前仓库实现。

> **前提**：开奖为独立随机事件。以下算法用于评估「是否存在可验证信号」以及在给定预算下做精确概率匹配，**不构成对未来开奖的预测承诺**。

## 目录

1. [统一命中口径与精确分布](#1-统一命中口径与精确分布)
2. [特征工程与因果性](#2-特征工程与因果性)
3. [Transformer 模型结构](#3-transformer-模型结构)
4. [训练策略与显存规划](#4-训练策略与显存规划)
5. [严格样本外回测](#5-严格样本外回测)
6. [显著性检验与多重比较门控](#6-显著性检验与多重比较门控)
7. [分层算法池 L0 / L1 / L2 / L3](#7-分层算法池-l0--l1--l2--l3)
8. [预算内覆盖推荐引擎](#8-预算内覆盖推荐引擎)
9. [集成预测与选模](#9-集成预测与选模)
10. [GA 号码池优化器](#10-ga-号码池优化器)
11. [相似度分析与动态阈值](#11-相似度分析与动态阈值)
12. [复式方案与奖级评估](#12-复式方案与奖级评估)
13. [自我进化闭环](#13-自我进化闭环)
14. [关键参数速查](#14-关键参数速查)

---

## 1. 统一命中口径与精确分布

实现：`app/services/evaluation/metrics.py`

历史上项目并存三套命中率口径（`trainer` 用 `(r+b)/2`、`backtest` 用按选号数加权、`get_random_baseline` 又用 `(r+b)/2`），导致显著性结论失真。现统一为唯一口径：

```text
hit_total = (hit_red × red_pick + hit_blue × blue_pick) / (red_pick + blue_pick)
```

其中 `hit_red = 命中前段个数 / 单注前段开奖个数`，`hit_blue` 同理；数字型 `blue_pick = 0`，直接返回 `hit_red`。

### 精确分布

选号型单区命中个数服从超几何分布：

```text
P(选 n 个号恰好命中 K 个开奖号中的 k 个) = C(K, k) · C(N - K, n - k) / C(N, n)
```

数字型每位命中服从 `Bernoulli(1/10)`，总命中位数服从 `Binomial(pos, 1/10)`。红蓝区独立，联合分布为边缘分布之积。

### 随机基线

| 彩种 | 红/前区命中率 | 蓝/后区命中率 | 综合基线 `total` | 期望命中个数 |
|---|---|---|---|---|
| 双色球 6+1 | 6/33 | 1/16 | 16.4773% | 6·6/33 + 1/16 ≈ 1.2386 |
| 大乐透 5+2 | 5/35 | 2/12 | 14.9660% | 5·5/35 + 2·2/12 ≈ 1.0476 |
| 3D / 排列三 / 排列五 | 1/10（每位） | — | 10.0000% | 位数 × 0.1 |

旧 `(r+b)/2` 口径仅作 `legacy_total` 提示字段保留，不参与任何判定。

### 置信区间

- `normal_interval(p, n, σ=1.96)`：大样本正态近似，`p ± σ·√(p(1-p)/n)`
- `wilson_interval(successes, periods, z=1.96)`：Wilson 分数区间，小样本与极端概率下更稳健
- 随机基线同时返回期望命中标准差 `std_hits`，用于评估观测波动是否可由随机性解释

---

## 2. 特征工程与因果性

实现：`app/services/data_loader.py`

### 因果性保证

所有历史频次特征只读取**严格早于当前期**的窗口。选号型频次用出现矩阵 `occ` 与前缀和差分向量化实现：

```python
csum = np.vstack([zeros, np.cumsum(occ, axis=0)])
freq[i] = csum[i + 1] - csum[max(0, i + 1 - window)]
```

即 `freq[i] = sum(occ[i - window : i])`，不包含第 `i` 期本身，`StandardScaler` 仅在训练段拟合，避免把当前开奖结果泄漏进输入。

### 特征类别

| 类别 | 说明 | 覆盖彩种 |
|---|---|---|
| 基础统计 | 和值、跨度、AC 值、奇偶个数等 | 全部 |
| 滚动统计 | 5 / 10 期和值均值与标准差、跨度均值、AC 均值、奇偶均值 | 全部 |
| 一阶差分 | `sum_diff1 = sum_t - sum_{t-1}` | 全部 |
| 号码频次 | 过去 10 期每个号码出现次数：SSQ 33+16=49 维、DLT 35+12=47 维 | `ssq` / `dlt` |
| 分位数字频次 | 过去 10 期每位 0–9 出现次数：3D/排列三 3×10=30 维、排列五 5×10=50 维 | 数字型 |
| 历史 multi-hot | 前 `seq_len` 期 targets 拼接进输入，维度 `input_dim = feature_dim + target_dim` | 全部 |

目标编码：选号型为 1-based multi-hot（`mh_r1..mh_rN`、`mh_b1..mh_bM`）；数字型为每位 0–9 one-hot（`mh_p{p}_d{k}`）。`evaluation/benchmark.py:extract_draws` 按 `>0.5` 掩码还原选号型 target（不可用 `argmax`，否则丢失其余中奖号）。

### 缓存策略

`_cached_features` 按 `lottery_type` 缓存 `(max_issue_num, DataFrame)`，仅当数据库最大期号变化时重算；`get_issue_nums_sync` 提供期号列表，供严格样本外回测按真实期号二分定位。

---

## 3. Transformer 模型结构

实现：`app/services/transformer_model.py`

### 公共组件

- **输入投影与归一化**：`Linear(input_dim → d_model)` + `LayerNorm`
- **位置编码**：正弦/余弦 `PositionalEncoding(d_model, max_len=5000)`
- **编码器**：`nn.TransformerEncoderLayer(d_model, nhead, dim_feedforward=4·d_model, batch_first=True, activation='gelu', dropout)` 堆叠 `num_layers` 层
- **序列聚合**：`last_step` 与 `mean_step` 拼接后经 `Linear(2·d_model → d_model)`，兼顾最新期与全局趋势
- **高效注意力**：启动时启用 `enable_flash_sdp(True)`、`enable_mem_efficient_sdp(True)` 与 TF32；注意力显存从 `O(seq_len²)` 降至 `O(seq_len)`
- **梯度检查点**：`grad_checkpoint=True` 时逐层使用 `torch.utils.checkpoint.checkpoint(layer, use_reentrant=False)`，反向重算激活以换取显存

### 两个分类头架构

| 模型 | 适用 | 输出 | 分类头 |
|---|---|---|---|
| `LotteryClassifier` | 双色球、大乐透 | `num_red + num_blue` 个 raw logits | 红球头 + 蓝球头，各自为 `LayerNorm → Linear(d_model→d_model) → GELU → Dropout → Linear(d_model→d_model/2) → GELU → Dropout → Linear(d_model/2→输出维)` |
| `DigitClassifier` | 福彩 3D、排列三、排列五 | `num_positions × 10` 个 raw logits | 共享 Encoder，每位独立一个上述 MLP 头，避免位置间干扰 |

输出为 raw logits，配合 `BCEWithLogitsLoss` 作多标签分类；推断时对每个号码取 sigmoid 概率并做确定性 Top-K 选择（`_stable_seed` + `_select_topk_deterministic`）。

---

## 4. 训练策略与显存规划

实现：`app/services/trainer.py`

### 目标与损失

- `direction='forward'`：学习 `y_t → y_{t+1}`（可用于实盘预测）
- `direction='backward'`：学习 `y_{t+1} → y_t`（反向公式，仅用于回测展示；`predictor.py` 与 `ensemble_service.py` 明确拒绝其进入实盘）
- 损失函数：`BCEWithLogitsLoss(pos_weight=pos_weight, reduction='none')`
- 正样本权重按类别不平衡比例设定：`pos_weight = (num_class - pick) / pick`（双色球红 4.5、蓝 15；大乐透前 6、后 5；数字型每位 9）

### 优化与正则

| 项 | 配置 |
|---|---|
| 优化器 | AdamW，`weight_decay=1e-3` |
| 学习率调度 | `CosineAnnealingLR(optimizer, T_max=epochs)` |
| 混合精度 | `torch.amp.GradScaler('cuda', enabled=use_cuda)`，fp16 前向/反向 |
| 梯度累积与裁剪 | 按 `accum_steps` 累积，`clip_grad_norm_(..., 1.0)` |
| 模型容量默认值 | `d_model=64`、`nhead=4`、`num_layers=2`、`dropout=0.3`（有意抑制弱信号过拟合） |
| 数据切分 | 时间顺序 train/val = 80/20 |
| 早停 | 验证命中率连续 `patience` 轮无提升，且 `patience ≥ max(20, epochs//10)`；恢复最佳权重 |
| 序列长度约束 | `MIN_SAMPLES=50`，`MAX_SEQ_LEN=4096`（位置编码容量 5000） |

### 显存感知批处理

`_plan_batch_strategy(batch_size, seq_len, d_model, nhead, num_layers, input_dim)` 按可用显存的 **45%** 作为预算，同时计入激活张量与输入张量成本，返回 `(micro_bs, accum_steps, grad_checkpoint)`：

- 激活估算区分 Flash SDPA 生效（`O(seq_len·d_model)`）与回退（`O(seq_len²·nhead)`）两种情形
- `seq_len > 512` 一律开梯度检查点
- 验证评估 batch 与训练 `micro_bs` 对齐，避免评估阶段硬编码大 batch 导致 OOM

实测 `fc3d / seq_len=4096 / batch_size=256` 在 RTX 3060 Ti 8GB 上完整训练 1 epoch 无 OOM。

### 训练产物

每个 run 落盘四件套到 `models/{lottery_type}/`：

```text
{lottery_type}_dir{direction}_epochs{E}_bs{B}_seq{S}_lr{LR}_{timestamp}.pt
..._scaler.joblib      # StandardScaler
..._meta.json          # 超参、feature_dim、train_end_issue、direction、最优验证指标
..._history.json       # 逐 epoch 损失与命中率
```

`direction='forward'` 另存 `{lottery_type}_final.pt` / `_scaler.joblib` / `_final_meta.json` 作为最新可用模型。清理策略 `cleanup_old_models` 保留最近 `MODEL_KEEP_LATEST` 个与榜单前 `MODEL_KEEP_TOP_SCORED` 个，并同步删除对应 `model_score` 记录。

---

## 5. 严格样本外回测

实现：`app/services/backtest_service.py`、`app/services/evaluation/walk_forward.py`

### 逐期回测

- 记录训练数据截止期号 `train_end_issue`，按真实期号二分定位评估起点，避免跨年份期号不连续导致的错位
- 仅评估训练截止后的新开奖期次；长 `seq_len` 下要求窗口不跨越训练/评估边界
- `_vectorized_hits` / `_vectorized_digit_hits` 向量化计算 Top-K 命中，`_bulk_upsert_scores` 以 500 行/批写回 `model_score`
- `purge_missing_model_scores()`（TTL 600s 懒清理）删除 `.pt` 或 `_meta.json` 已不存在的孤儿评分
- 失败记录写入失败表，避免单模型异常中断整轮回测

### Walk-forward 切分

`generate_splits(n, seq_len, min_train, test_size, n_folds, embargo)` 生成扩展窗口切分：

```text
[ train [0, train_end) ) [ embargo [train_end, embargo_end) ] [ test [test_start, test_end) )
                         [ val [val_start, train_end) ]
```

- `embargo = max(seq_len + 1, embargo)`，消除 `seq_len` 滑动窗口重叠造成的数据泄漏
- `val` 占 `train` 末尾 15%，同样与 `test` 隔离
- 所有候选策略必须在**完全相同的 test 期次集合**上评分，才能做配对检验
- 严格因果：任意期 `t` 的策略只允许读取 `draws[:t]`

---

## 6. 显著性检验与多重比较门控

实现：`app/services/evaluation/significance.py`

当候选模型数 `M = 5000` 时，单次 `α=0.05` 检验至少出现一个假阳性的概率为 `1 - 0.95^5000 ≈ 1`；因此「回测最高分」不能等同于预测能力。门控由三道组成：

1. **配对 bootstrap**：`paired_bootstrap_ci(diffs, n_boot=2000, seed=42)`，对每个样本计算「策略得分 − 基线得分」，重采样给出 95% 置信区间与双侧 p 值；配对设计显著降低方差。
2. **多重比较校正**：`benjamini_hochberg(p_values, alpha=0.05)` 输出 q 值（控制假发现率），另提供 `bonferroni` 作保守上界。
3. **置换检验零分布**：`permutation_max_null(score_fn, sequence, n_perm=40)` 将开奖序列随机打乱后重跑整套候选评估，构造「全池最优分数」的零分布；实测最优须超过其 `(1-α)` 分位，`permutation_p_value` 给出经验 p 值。

`verdict()` 综合判定：

```text
significant = (p ≤ α) AND (q ≤ α) AND (perm_p ≤ α)
approved    = significant AND (observed > baseline) AND (periods ≥ 100)
```

未通过时返回 `not_significant` 或 `insufficient`，并明确提示「与随机基线无显著差异，按噪声处理并回退基准」。

---

## 7. 分层算法池 L0 / L1 / L2 / L3

| 层级 | 算法 | 实现要点 |
|---|---|---|
| **L0** `L0_random` | 均匀随机 | 选号型按号池均匀无放回抽样；数字型每位独立均匀抽样。护栏基准 |
| **L1** `L1_frequency` | 历史频率 + Dirichlet 平滑 | `(counts + α) / (sum(counts) + α·pool)`，`α=1`；统计窗口 `[t-window, t)`；并列时确定性打乱以防偏向小号 |
| **L1** `L1_gap` | 遗漏值 | 每个号码距上次出现的期数 `t - last_seen[k]`，取 Top-K；数字型按位独立计算 |
| **L1** `L1_markov` | 一阶马尔可夫转移 | 基于上一期号码的转移计数，稀疏时与 30% 边缘频率混合后取 Top-K |
| **L2** `L2_calibrated` | 校准模型 + 等权集成 | 通过 `predict_fn` 接入外部 Transformer 集成；未接入时明确跳过，不伪造结果 |
| **L3** | 预算内覆盖优化 | 见下一节，默认推荐引擎 |

`run_benchmark()` 串起完整链路：`generate_splits → score_strategies → paired_bootstrap_ci → benjamini_hochberg → permutation_max_null → verdict`，返回逐策略命中率、相对基线提升、95% CI、p/q/置换 p 值与最终结论 `recommended_strategy`。

---

## 8. 预算内覆盖推荐引擎

实现：`app/services/recommendation/coverage.py`

**目标**：不预测下期号码，而是在给定注数预算 `B` 下，选择最优复式档位，最大化 `P(至少中 t 个)` 或期望命中数。

### 数学形式

选号型复式注数：

```text
tickets = C(red_pick, red_draw) × C(blue_pick, blue_draw)
```

目标概率由精确分布给出：

```text
P(前段 ≥ mr 且 后段 ≥ mb) = Hypergeom_ge(N_r, K_r, red_pick, mr) × Hypergeom_ge(N_b, K_b, blue_pick, mb)
```

求解方式：先由 `coverage_table()` 枚举全部可行档位 `(red_pick, blue_pick)`（约束 `tickets ≤ B`），再按 `(-target_probability, -tickets, red_pick, blue_pick)` 排序取最优，公平且可复现。

### 号码生成与信号门控

- `signal_approved=False`：按固定日期种子均匀分散生成号码，明确标注「与随机选号期望命中相同」
- `signal_approved=True`：使用通过置换检验与 BH-FDR 的校准概率 `red_scores` / `blue_scores` 排序号池

数字型生成 `B` 注不重复号码，给出单注精确二项概率与多注「至少一注达标」的独立近似 `1 - (1 - p_single)^B`（明确标注为近似，因多注共享位存在相关性）。

### 输出字段

`plan`（号码、注数、单价、成本、目标规则）、`exact_metrics`（期望命中、基线率、目标概率、旧口径提示）、`alternatives`（前 6 个可行档位）、`honesty_note`。

---

## 9. 集成预测与选模

实现：`app/services/ensemble_service.py`

集成候选筛选条件：

1. 仅纳入 `direction == 'forward'` 的模型（拒绝 backward 方向错配）
2. 仅纳入 `.pt` / `_meta.json` / `_scaler.joblib` 三件套齐全的模型
3. 按 OOS 置信下界 `ci_low` 排序，而非历史 `hit_total` 极值（规避 winner's curse）
4. 接入统计门控，输出 `signal_approved`、`baseline` 与 `note`

融合方式为**等权平均**（`w = 1.0`）：历史命中率最高的模型本质是噪声最大的，加大其权重会放大向均值回归的风险。成员列表包含 `hit_total`、`ci_low`、`q_value` 与 `weight`，前端同步展示显著性提示。

`/evaluation/model-quality/{lottery_type}` 返回按置信下界排序的模型质量门控表，指标与 `/predict/leaderboard` 的 `ci_low` 与显著性列保持一致。

---

## 10. GA 号码池优化器

实现：`app/services/ga_optimizer.py`（用于复式方案生成 `fushi_service.py`）

染色体编码为「红/蓝唯一号码集合」，标准遗传算法流程：初始化种群 → 适应度评估 → 锦标赛选择 → 交叉 → 变异 → 精英保留 → 迭代。

| 参数 | 值 |
|---|---|
| 种群 / 代数 | `GA_POP_SIZE=50`、`GA_GENERATIONS=80` |
| 选择 / 交叉 / 变异 | 锦标赛规模 3；交叉率 0.8；变异率 0.1；精英保留 3 |
| 初始种群 | 70% 热号池（频率 Top 50%）+ 30% 冷门池 |
| 变异策略 | 80% 常规变异 + 20% 反向冷门变异 |
| 适应度权重 | `W_FREQ=0.35`（频率）、`W_COVERAGE=0.25`（区间覆盖与奇偶均衡）、`W_HIST=0.25`（近 30 期回测）、`W_OVERLAP=0.10`（档位间重合惩罚）、`W_COST=0.05`（注数软惩罚） |

> **已知局限（尚未重构）**：`_cost_penalty` 在档位独立进化时近似常数；`_crossover` 实为并集按频率取 Top-N；`_history_score` 直接在近 30 期开奖上优化，属于数据窥探；反向变异分支可能产出重复号码。默认推荐路径已改用第 8 节的精确概率覆盖优化，GA 仅作复式辅助搜索器。

---

## 11. 相似度分析与动态阈值

实现：`app/services/analysis_service.py`

用于识别「预测号码与历史开奖是否高度相似」并做动态过滤：

- 将号码集合编码为位掩码（33/35 位红区 + 16/12 位蓝区），用 `1 << 16` 的 popcount 查找表 `_PC_LUT` 把交集计数向量化为 `popcount(pred_mask & hist_mask)`，相似度 = 交集 / 并集（Jaccard 系数）
- `self_similarity_sync` 计算预测间相似度，`filter_by_history_similarity` 过滤与历史过度重复的预测
- `_threshold_from_masks(lottery_type, ..., sample_size=300)` 从随机/历史样本分布自适应计算阈值，避免硬编码 0.40 在彩种间失真
- 数字型采用按位矩阵相似度，阈值 `DIGIT_SIM_THRESHOLD=0.80`

---

## 12. 复式方案与奖级评估

实现：`app/services/fushi_service.py`

- 依据 `SSQ_PATTERNS` / `DLT_PATTERNS` 档位配置与频率分数生成候选号码池，调用 `GAOptimizer` 做档位优化，组合展开为注列表
- `_judge_prize(lottery_type, red_hits, blue_hits)` 按 `PRIZE_RANK` 判定奖级，`_prize_money` 按 `PRIZE_AMOUNT` 估算奖金
- `evaluate_fushi_history` 对照历史开奖计算命中与金额汇总

> 已知局限：`fushi_service.py` 中 `hash()` 作随机种子受 `PYTHONHASHSEED` 影响不可复现；`evaluate_fushi_history` 的二次查询未沿用 `allowed_patterns` 过滤，停用档位可能被计入汇总。

---

## 13. 自我进化闭环

实现：`app/tasks/evolution_jobs.py`、`app/services/backtest_service.py`

Beat 每日错峰触发 `run_self_evolution`，任务内含「无新开奖数据则跳过」闸门，完整流程：

1. **存量评分刷新**：对训练时间最新的至多 `BACKTEST_MAX_MODELS` 个模型做逐期回测，更新 `model_score`
2. **困难期次采样（P1）**：识别高命中模型集体失手的期次
3. **超参采样（P2）**：从高评分模型超参分布中采样生成新训练配置
4. **弱点号码（P3）**：统计高命中模型漏球率，对「弱点号码」加权（当前阈值 0.7 高于多数随机漏球率，选择性有限，待改动态阈值）
5. **淘汰与集成（P4）**：按统计质量筛选并触发集成预测

> 该闭环的选模环节历史上基于「曾 5 中」与 `hit_total`，属于多次比较后的噪声极值；现已在集成与榜单侧接入置信下界与 FDR 门控，训练侧尤其是 P1–P3 仍待按第 6 节门控重构。

---

## 14. 关键参数速查

| 模块 | 参数 | 默认值 |
|---|---|---|
| 特征 | 号码频次窗口 | 10 期 |
| 特征 | 滚动统计窗口 | 5、10 期 |
| 模型 | `d_model` / `nhead` / `num_layers` / `dropout` | 64 / 4 / 2 / 0.3（训练默认） |
| 模型 | 位置编码容量 | 5000 |
| 训练 | `val_ratio` / `patience` / `grad_clip` / `weight_decay` | 0.2 / 15（实际 ≥20）/ 1.0 / 1e-3 |
| 训练 | `MAX_SEQ_LEN` / 显存预算 | 4096 / 可用显存 45% |
| 回测 | 批量 upsert / 孤儿清理 TTL | 500 行 / 600s |
| 显著性 | bootstrap 次数 / `α` / 最短评估期数 | 2000 / 0.05 / 100 |
| Walk-forward | `embargo` / `val` 占比 | `seq_len + 1` / 15% |
| 评估对照 | `seq_len` / `min_train` / `test_size` / `n_folds` / `n_perm` | 30 / 200 / 100 / 3 / 40 |
| 推荐 | 单注参考价 `UNIT_PRICE` | ¥2 |
| 队列闸门 | `TRAIN_QUEUE_MAX` / `BACKTEST_QUEUE_MAX` | 100 / 20 |

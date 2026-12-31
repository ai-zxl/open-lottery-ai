# -*- coding: utf-8 -*-
"""
显著性检验与多重比较校正。

【为什么必须做】
系统里有数千个候选模型，在纯随机序列上按最高命中率选模，单次 α=0.05 检验下
至少出现一个假阳性的概率会迅速趋近 1。因此「回测最高分」不能等同于预测能力。
本模块提供三道门：
1. 配对 bootstrap：比较策略与基线在同一批期次上的差值，给出置信区间；
2. BH-FDR / Bonferroni：对多候选做多重比较校正；
3. 置换检验零分布：把开奖序列打乱后重跑整套「训练→选优」流程，
   得到「全池最优分数」的零分布，只有超过其 95 分位才算真信号。
"""
import math
import random

import numpy as np


def benjamini_hochberg(p_values: list, alpha: float = 0.05) -> dict:
    """Benjamini-Hochberg 假发现率校正，返回 q 值与拒绝决策"""
    arr = np.asarray(p_values, dtype=float)
    m = len(arr)
    if m == 0:
        return {"q_values": [], "reject": [], "alpha": alpha}
    order = np.argsort(arr)
    ranked = arr[order]
    q = np.empty(m, dtype=float)
    prev = 1.0
    for i in range(m - 1, -1, -1):
        val = min(prev, ranked[i] * m / (i + 1))
        q[i] = val
        prev = val
    q_sorted = np.empty(m, dtype=float)
    q_sorted[order] = np.clip(q, 0.0, 1.0)
    return {
        "q_values": [round(float(x), 6) for x in q_sorted],
        "reject": [bool(x <= alpha) for x in q_sorted],
        "alpha": alpha,
    }


def bonferroni(p_values: list, alpha: float = 0.05) -> dict:
    threshold = alpha / max(len(p_values), 1)
    return {
        "threshold": threshold,
        "reject": [bool(float(p) <= threshold) for p in p_values],
        "alpha": alpha,
    }


def paired_bootstrap_ci(diffs: list, n_boot: int = 2000,
                        seed: int = 42, alpha: float = 0.05) -> dict:
    """
    配对差值的 bootstrap 置信区间与双侧 p 值。

    diffs: 每个样本上 (策略得分 - 基线得分) 的数组，配对可大幅降低方差。
    """
    arr = np.asarray(diffs, dtype=float)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n == 0:
        return {"mean": 0.0, "low": 0.0, "high": 0.0,
                "p_value": 1.0, "periods": 0}
    mean = float(arr.mean())
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(n_boot, n))
    boot_means = arr[idx].mean(axis=1)
    lo_pct = 100.0 * alpha / 2.0
    hi_pct = 100.0 * (1.0 - alpha / 2.0)
    low = float(np.percentile(boot_means, lo_pct))
    high = float(np.percentile(boot_means, hi_pct))
    # 以「差值是否跨 0」的双侧比例作为 bootstrap p 值
    centered = boot_means - mean
    p_two_sided = float((np.abs(centered) >= abs(mean)).mean())
    p_two_sided = min(1.0, max(1.0 / (n_boot + 1), p_two_sided))
    return {
        "mean": round(mean, 6),
        "low": round(low, 6),
        "high": round(high, 6),
        "p_value": round(p_two_sided, 6),
        "periods": n,
    }


def permutation_max_null(score_fn, sequence: list, n_perm: int = 100,
                         seed: int = 42, alpha: float = 0.05) -> dict:
    """
    置换检验：打乱开奖序列，重跑整套候选评估，构造「全池最优分数」的零分布。

    score_fn(sequence) -> dict[str, float]，返回各候选在同一序列上的分数。
    只有实测最优分数超过零分布的 (1-alpha) 分位，才认为不是选优造成的假阳性。
    """
    rng = random.Random(seed)
    base = list(sequence)
    null_max = []
    for _ in range(n_perm):
        shuffled = base[:]
        rng.shuffle(shuffled)
        scores = score_fn(shuffled)
        if scores:
            null_max.append(max(float(v) for v in scores.values()))
    if not null_max:
        return {"threshold": None, "p_value": 1.0, "n_perm": 0}
    arr = np.asarray(null_max, dtype=float)
    return {
        "threshold": round(float(np.percentile(arr, 100.0 * (1.0 - alpha))), 6),
        "null_max_mean": round(float(arr.mean()), 6),
        "null_max_std": round(float(arr.std()), 6),
        "n_perm": n_perm,
        "alpha": alpha,
        "p_value": None,  # 由 evaluate_best 结合实际观测值计算
        "null_max_values": [round(float(x), 6) for x in arr],
    }


def permutation_p_value(observed: float, null_max: list) -> float:
    """实测最优分数在「全池最优零分布」中的经验 p 值"""
    arr = np.asarray(null_max, dtype=float)
    if len(arr) == 0:
        return 1.0
    return round(float((arr >= observed).mean()), 6)


def verdict(observed: float, baseline: float, periods: int,
            p_value: float, q_value: float,
            perm_p_value: float | None = None, alpha: float = 0.05) -> dict:
    """把多门检验综合成一个可展示的结论"""
    significant = (p_value <= alpha and q_value <= alpha
                   and (perm_p_value is None or perm_p_value <= alpha))
    passed = bool(significant and observed > baseline and periods >= 100)
    if passed:
        level = "significant"
        text = "通过显著性门控，可进入推荐融合"
    elif observed > baseline and periods < 100:
        level = "insufficient"
        text = "样本期数不足 100 期，暂不判定为有效信号"
    else:
        level = "not_significant"
        text = "与随机基线无显著差异，按噪声处理并回退基准"
    return {
        "level": level,
        "significant": significant,
        "approved": passed,
        "text": text,
        "observed": round(float(observed), 6),
        "baseline": round(float(baseline), 6),
        "lift": round(float(observed) - float(baseline), 6),
        "periods": int(periods),
        "p_value": round(float(p_value), 6),
        "q_value": round(float(q_value), 6),
        "perm_p_value": None if perm_p_value is None else round(float(perm_p_value), 6),
        "alpha": alpha,
    }


def approx_normal_p_value(z: float) -> float:
    """用 erf 计算标准正态双侧 p 值，无 scipy 依赖"""
    return math.erfc(abs(z) / math.sqrt(2.0))

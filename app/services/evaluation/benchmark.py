# -*- coding: utf-8 -*-
"""
L0/L1/L2 同测试集对照评测。

所有候选策略共用同一批 walk-forward 样本外期次，逐期计算统一口径命中率，
再做配对 bootstrap、BH-FDR 与置换检验。L2 通过 predict_fn 接口接入外部
校准模型（如 Transformer 集成），未接入时明确标注跳过，不伪造结果。

严格因果：任意期 t 的策略只允许读取 draws[:t]，窗口再截取 [t-window:t]。
"""
import random
from dataclasses import dataclass

import numpy as np

from app.services.evaluation.metrics import (
    GameSpec,
    game_spec,
    random_baseline,
    weighted_hit_rate,
)
from app.services.evaluation.significance import (
    benjamini_hochberg,
    paired_bootstrap_ci,
    permutation_max_null,
    permutation_p_value,
    verdict,
)
from app.services.evaluation.walk_forward import generate_splits


@dataclass(frozen=True)
class Draw:
    red: tuple
    blue: tuple = ()


def extract_draws(df, lottery_type: str) -> list:
    """
    从 data_loader 输出的特征 DataFrame 还原开奖号码序列。
    target 列顺序为 1..N 的 multi-hot（数字型为每位 0..9 的 one-hot）。
    """
    spec = game_spec(lottery_type)
    if spec.family == "digit":
        cols = [f"mh_p{p}_d{k}" for p in range(spec.positions) for k in range(10)]
        if df.empty or not all(c in df.columns for c in cols):
            return []
        arr = df[cols].to_numpy(dtype=np.float32).reshape(len(df), spec.positions, 10)
        digits = arr.argmax(axis=2)  # 0..9
        return [Draw(red=tuple(int(x) for x in row), blue=()) for row in digits]

    cols = ([f"mh_r{k}" for k in range(1, spec.red_pool + 1)]
            + [f"mh_b{k}" for k in range(1, spec.blue_pool + 1)])
    if df.empty or not all(c in df.columns for c in cols):
        return []
    arr = df[cols].to_numpy(dtype=np.float32)
    # 选号型目标是 multi-hot，必须取所有 >0.5 的位，不能用 argmax（会丢掉其余中奖号）
    red_mask = arr[:, :spec.red_pool] > 0.5
    blue_mask = arr[:, spec.red_pool:spec.red_pool + spec.blue_pool] > 0.5
    return [Draw(red=tuple(int(x) + 1 for x in np.flatnonzero(red_mask[i])),
                 blue=tuple(int(x) + 1 for x in np.flatnonzero(blue_mask[i])))
            for i in range(len(df))]


def _top_numbers(counter: np.ndarray, k: int, rng: random.Random | None = None) -> tuple:
    """按分数取 Top-k，返回 1-based 号码；并列时确定性打乱，避免偏向小号"""
    order = list(range(len(counter)))
    if rng is not None:
        rng.shuffle(order)
    order.sort(key=lambda i: -counter[i])
    return tuple(sorted(i + 1 for i in order[:k]))


def _l0_random(spec: GameSpec, rng: random.Random):
    def fn(draws, t, window):
        if spec.family == "digit":
            return tuple(rng.randrange(10) for _ in range(spec.positions)), ()
        red = tuple(sorted(rng.sample(range(1, spec.red_pool + 1), spec.red_pick)))
        blue = tuple(sorted(rng.sample(range(1, spec.blue_pool + 1), spec.blue_pick)))
        return red, blue
    return fn


def _freq_scores(spec: GameSpec, draws: list, t: int, window: int,
                 part: str, alpha: float = 1.0, markov: bool = False,
                 last_draw: Draw = None) -> np.ndarray:
    """带 Dirichlet 平滑的历史频率或一阶转移分数"""
    is_digit = spec.family == "digit" and part == "red"
    pool = 10 if is_digit else (spec.red_pool if part == "red" else spec.blue_pool)
    # 数字型号码为 0..9（直接作下标），选号型为 1..N（需减 1 转下标）
    offset = 0 if is_digit else 1

    def _cur(d):
        return d.red if part == "red" else d.blue

    hist = draws[max(0, t - window):t]
    counts = np.zeros(pool, dtype=float)
    if markov and last_draw is not None:
        prev = last_draw.red if part == "red" else last_draw.blue
        for d in hist:
            for _, nxt in zip(prev, _cur(d)):
                counts[int(nxt) - offset] += 1.0
        # 转移样本稀疏时混合 30% 边缘频率，避免全零
        if counts.sum() > 0:
            base = np.zeros(pool, dtype=float)
            for d in hist:
                for x in _cur(d):
                    base[int(x) - offset] += 1.0
            counts = 0.7 * counts / counts.sum() + 0.3 * base / max(base.sum(), 1.0)
            return counts
    else:
        for d in hist:
            for x in _cur(d):
                counts[int(x) - offset] += 1.0
    return (counts + alpha) / (counts.sum() + alpha * pool)


def _l1_frequency(spec: GameSpec, rng: random.Random):
    def fn(draws, t, window):
        if spec.family == "digit":
            digits = tuple(int(np.argmax(_freq_scores(spec, draws, t, window, "red")))
                           for _ in range(spec.positions))
            return digits, ()
        r = _top_numbers(_freq_scores(spec, draws, t, window, "red"), spec.red_pick, rng)
        b = _top_numbers(_freq_scores(spec, draws, t, window, "blue"), spec.blue_pick, rng)
        return r, b
    return fn


def _l1_gap(spec: GameSpec, rng: random.Random):
    def gap_score(draws, t, window, part):
        pool = spec.red_pool if part == "red" else spec.blue_pool
        last_seen = {k: -1 for k in range(1, pool + 1)}
        for i in range(max(0, t - window), t):
            cur = draws[i].red if part == "red" else draws[i].blue
            for x in cur:
                last_seen[int(x)] = i
        return np.array([float(t - last_seen.get(k, -1)) for k in range(1, pool + 1)])

    def fn(draws, t, window):
        if spec.family == "digit":
            # 按位计算遗漏
            pool = 10
            digits = []
            for p in range(spec.positions):
                last_seen = {k: -1 for k in range(pool)}
                for i in range(max(0, t - window), t):
                    last_seen[int(draws[i].red[p])] = i
                scores = np.array([float(t - last_seen[k]) for k in range(pool)])
                digits.append(int(scores.argmax()))
            return tuple(digits), ()
        r = _top_numbers(gap_score(draws, t, window, "red"), spec.red_pick, rng)
        b = _top_numbers(gap_score(draws, t, window, "blue"), spec.blue_pick, rng)
        return r, b
    return fn


def _l1_markov(spec: GameSpec, rng: random.Random):
    def fn(draws, t, window):
        prev = draws[t - 1] if t > 0 else None
        if spec.family == "digit":
            s = _freq_scores(spec, draws, t, window, "red", markov=True, last_draw=prev)
            return tuple(int(np.argmax(s)) for _ in range(spec.positions)), ()
        r = _top_numbers(_freq_scores(spec, draws, t, window, "red", markov=True, last_draw=prev),
                         spec.red_pick, rng)
        b = _top_numbers(_freq_scores(spec, draws, t, window, "blue", markov=True, last_draw=prev),
                         spec.blue_pick, rng)
        return r, b
    return fn


def _hit_rate(spec: GameSpec, pred, draw: Draw) -> float:
    pr, pb = pred
    if spec.family == "digit":
        hit_pos = sum(1 for a, b in zip(pr, draw.red) if a == b)
        return hit_pos / spec.positions
    red_hit = len(set(pr) & set(draw.red)) / spec.red_draw
    blue_hit = len(set(pb) & set(draw.blue)) / spec.blue_draw if spec.blue_draw else 0.0
    return weighted_hit_rate(red_hit, blue_hit, spec.red_pick, spec.blue_pick)


def build_strategies(spec: GameSpec, seed: int, predict_fn=None) -> dict:
    """构造候选策略字典；predict_fn 为可选 L2 校准模型打分函数"""
    rng = random.Random(seed)
    strategies = {
        "L0_random": _l0_random(spec, rng),
        "L1_frequency": _l1_frequency(spec, rng),
        "L1_gap": _l1_gap(spec, rng),
        "L1_markov": _l1_markov(spec, rng),
    }
    if predict_fn is not None:
        def _l2(draws, t, window):
            return predict_fn(draws, t, window, spec)
        strategies["L2_calibrated"] = _l2
    return strategies


def score_strategies(draws: list, split_indices: list, strategies: dict,
                     spec: GameSpec, window: int) -> dict:
    """在给定样本外索引集合上评分，返回 {策略名: 逐期命中率数组}"""
    out = {name: [] for name in strategies}
    for t in split_indices:
        for name, fn in strategies.items():
            pred = fn(draws, t, window)
            out[name].append(_hit_rate(spec, pred, draws[t]))
    return {k: np.asarray(v, dtype=float) for k, v in out.items()}


def run_benchmark(draws: list, lottery_type: str, seq_len: int = 30,
                  min_train: int = 200, test_size: int = 100,
                  n_folds: int = 3, n_perm: int = 40,
                  seed: int = 42, predict_fn=None) -> dict:
    """
    完整对照评测：walk-forward 切分 → 同测试集逐期打分 → 配对 bootstrap
    → BH-FDR → 置换检验零分布 → 门控结论。
    """
    spec = game_spec(lottery_type)
    base = random_baseline(lottery_type)
    splits = generate_splits(len(draws), seq_len=seq_len, min_train=min_train,
                             test_size=test_size, n_folds=n_folds)
    if not splits:
        raise ValueError(f"历史数据不足，无法生成样本外切分（当前 {len(draws)} 期）")

    window = max(seq_len, 30)
    test_indices = sorted({t for s in splits for t in range(s.test_start, s.test_end)})
    strategies = build_strategies(spec, seed, predict_fn)
    scores = score_strategies(draws, test_indices, strategies, spec, window)
    l0 = scores["L0_random"]

    rows = []
    for name, arr in scores.items():
        if len(arr) == 0:
            continue
        diffs = (arr - l0).tolist()
        boot = paired_bootstrap_ci(diffs, seed=seed)
        ci = {"low": base["total"] + boot["low"],
              "high": base["total"] + boot["high"],
              "std_err": boot["high"] - boot["low"]}
        rows.append({
            "name": name,
            "mean": round(float(arr.mean()), 6),
            "baseline": round(base["total"], 6),
            "lift_vs_baseline": round(float(arr.mean() - base["total"]), 6),
            "lift_vs_random_sample": boot["mean"],
            "ci_low": round(ci["low"], 6),
            "ci_high": round(ci["high"], 6),
            "periods": len(arr),
            "p_value": boot["p_value"],
        })

    # BH-FDR 校正
    bh = benjamini_hochberg([r["p_value"] for r in rows])
    for r, q, rej in zip(rows, bh["q_values"], bh["reject"]):
        r["q_value"] = q
        r["fdr_reject"] = rej

    # 置换检验：打乱序列，重跑所有策略（不含 L2，避免外部模型调用不可重入）
    perm_strategies = build_strategies(spec, seed)

    def null_score_fn(seq):
        sc = score_strategies(seq, test_indices, perm_strategies, spec, window)
        return {k: float(v.mean()) for k, v in sc.items()}

    null = permutation_max_null(null_score_fn, draws, n_perm=n_perm, seed=seed)
    best = max(rows, key=lambda r: r["mean"]) if rows else None
    perm_p = (permutation_p_value(best["mean"] - base["total"],
                                  [v - base["total"] for v in null["null_max_values"]])
              if best and null.get("null_max_values") else 1.0)
    null["p_value"] = perm_p

    for r in rows:
        # 单策略置换 p 值用「全池最优零分布」作保守上界
        r["perm_p_value"] = perm_p if r is best else min(1.0, perm_p * len(rows))
        r["verdict"] = verdict(
            r["mean"], base["total"], r["periods"],
            r["p_value"], r["q_value"], r["perm_p_value"],
        )

    best_approved = next((r for r in rows if r["verdict"]["approved"]), None)
    return {
        "lottery_type": lottery_type,
        "game_name": spec.name,
        "total_draws": len(draws),
        "test_periods": len(test_indices),
        "window": window,
        "folds": [{"fold": s.fold, "train_end": s.train_end,
                   "val_range": [s.val_start, s.val_end],
                   "embargo": s.embargo_end - s.train_end,
                   "test_range": [s.test_start, s.test_end]} for s in splits],
        "baseline": base,
        "strategies": rows,
        "permutation_null": {k: v for k, v in null.items() if k != "null_max_values"},
        "recommended_strategy": best_approved["name"] if best_approved else "L0_random",
        "conclusion": ("存在通过显著性门控的策略" if best_approved
                       else "所有候选策略均未显著超越随机基线，推荐回退随机基准 + 预算内覆盖优化"),
    }

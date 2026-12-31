# -*- coding: utf-8 -*-
"""
预算内复式覆盖优化与精确概率推荐报告。

定位：
- 不承诺"预测下期号码"，而是在给定注数预算下，用精确超几何/二项分布
  选择最优复式档位，最大化 P(至少中 t 个) 或期望命中数。
- 只有当评估层的显著性门控通过（signal_approved=True）时，才使用校准概率
  排序号池；否则明确标注"与随机无显著差异"，按均匀分散覆盖生成号码。
- 概率全部为精确分布值，不依赖历史拟合，不产生虚假的"高命中率"承诺。
"""
import random
from datetime import date

from app.services.evaluation.metrics import (
    combination_probability,
    coverage_table,
    game_spec,
    random_baseline,
)

UNIT_PRICE = 2.0  # 参考单注金额（元）


def _top_by_scores(pool: int, k: int, scores: list | None = None,
                   rng: random.Random | None = None) -> list:
    """按校准概率取 Top-k；无信号时均匀随机分散取 k 个"""
    nums = list(range(1, pool + 1))
    if scores and len(scores) == pool:
        idx = sorted(range(pool), key=lambda i: -float(scores[i]))[:k]
        return sorted(nums[i] for i in idx)
    if rng is not None:
        rng.shuffle(nums)
    return sorted(nums[:k])


def recommend_plan(lottery_type: str, budget: int = 28,
                   min_red_hits: int | None = None, min_blue_hits: int | None = None,
                   objective: str = "target_probability",
                   signal_approved: bool = False,
                   red_scores: list | None = None, blue_scores: list | None = None,
                   seed: int | None = None) -> dict:
    """
    生成预算内最优复式方案。

    budget: 注数上限（数字型为可购注数）
    objective: 'target_probability'（默认，最大化至少中 t 个概率）或 'expected_hits'
    signal_approved: 是否通过置换检验 + BH-FDR 门控
    red_scores / blue_scores: 通过门控时由校准模型给出的各号概率（1-based 顺序）
    """
    spec = game_spec(lottery_type)
    budget = max(1, min(int(budget), 100000))
    if seed is None:
        seed = int(date.today().strftime("%Y%m%d"))
    rng = random.Random(seed)

    if spec.family == "digit":
        return _recommend_digit(spec, budget, min_red_hits, signal_approved, rng)

    mr = (spec.red_draw - 2) if min_red_hits is None else int(min_red_hits)
    mb = 1 if min_blue_hits is None else int(min_blue_hits)
    mr = max(0, min(mr, spec.red_draw))
    mb = max(0, min(mb, spec.blue_draw))

    table = coverage_table(lottery_type, min_red_hits=mr, min_blue_hits=mb)
    feasible = [r for r in table if r["tickets"] <= budget]
    if not feasible:
        feasible = [r for r in table if r["tickets"] == min(x["tickets"] for x in table)]
    key = "target_probability" if objective == "target_probability" else "expected_hits"
    feasible.sort(key=lambda r: (-r[key], -r["tickets"], r["red_pick"], r["blue_pick"]))
    best = feasible[0]

    reds = _top_by_scores(spec.red_pool, best["red_pick"], red_scores, rng)
    blues = _top_by_scores(spec.blue_pool, best["blue_pick"], blue_scores, rng)
    base = random_baseline(lottery_type, best["red_pick"], best["blue_pick"])
    target_p = combination_probability(lottery_type, best["red_pick"], best["blue_pick"], mr, mb)
    single_base = random_baseline(lottery_type)

    return {
        "lottery_type": lottery_type,
        "game_name": spec.name,
        "family": spec.family,
        "objective": objective,
        "signal_status": "approved" if signal_approved else "not_significant",
        "budget_tickets": budget,
        "plan": {
            "red_pick": best["red_pick"],
            "blue_pick": best["blue_pick"],
            "tickets": best["tickets"],
            "total_cost": round(best["tickets"] * UNIT_PRICE, 2),
            "unit_price": UNIT_PRICE,
            "reds": reds,
            "blues": blues,
            "target_rule": f"前段至少中 {mr} 个" + (f"，后段至少中 {mb} 个" if spec.blue_draw else ""),
        },
        "exact_metrics": {
            "expected_hits": base["expected_hits"],
            "expected_hits_per_ticket": round(single_base["expected_hits"], 4),
            "baseline_rate": round(base["total"], 6),
            "single_ticket_baseline_rate": round(single_base["total"], 6),
            "target_probability": round(target_p, 8),
            "target_probability_percent": round(target_p * 100, 4),
            "legacy_baseline_rate": round(base["legacy_total"], 6),
        },
        "alternatives": feasible[:6],
        "honesty_note": (
            "本方案基于精确超几何分布做预算与档位匹配；当前无显著预测信号，"
            "号码按均匀分散生成，与随机选号期望命中相同。"
            if not signal_approved else
            "本方案使用了通过置换检验与 BH-FDR 门控的校准概率排序号池，"
            "精确概率仍按公平开奖给出，请结合置信区间审慎参考。"
        ),
    }


def _recommend_digit(spec, budget: int, min_hits: int,
                     signal_approved: bool, rng: random.Random) -> dict:
    """数字型：生成 budget 注不重复号码，给出单注精确二项概率与独立近似覆盖概率"""
    t = (spec.positions - 1) if min_hits is None else max(0, min(int(min_hits), spec.positions))
    p_single = combination_probability(spec.code, spec.positions, 0, t, 0)
    base = random_baseline(spec.code)
    seen = set()
    picks = []
    attempts = 0
    max_possible = 10 ** spec.positions
    target = min(budget, max_possible)
    while len(picks) < target and attempts < target * 20:
        attempts += 1
        digits = tuple(rng.randrange(10) for _ in range(spec.positions))
        if digits not in seen:
            seen.add(digits)
            picks.append(list(digits))

    # 独立近似下界：实际多注共享位存在相关性，标注为近似值
    p_any = 1.0 - (1.0 - p_single) ** len(picks)
    return {
        "lottery_type": spec.code,
        "game_name": spec.name,
        "family": spec.family,
        "objective": "target_probability",
        "signal_status": "approved" if signal_approved else "not_significant",
        "budget_tickets": budget,
        "plan": {
            "red_pick": spec.positions,
            "blue_pick": 0,
            "tickets": len(picks),
            "total_cost": round(len(picks) * UNIT_PRICE, 2),
            "unit_price": UNIT_PRICE,
            "digit_tickets": picks[:50],
            "digit_tickets_truncated": len(picks) > 50,
            "target_rule": f"单注至少命中 {t} 位",
        },
        "exact_metrics": {
            "expected_hits": base["expected_hits"],
            "expected_hits_per_ticket": base["expected_hits"],
            "baseline_rate": round(base["total"], 6),
            "single_ticket_baseline_rate": round(base["total"], 6),
            "target_probability": round(p_single, 8),
            "target_probability_percent": round(p_single * 100, 4),
            "any_ticket_target_probability_approx": round(p_any, 8),
            "legacy_baseline_rate": round(base["legacy_total"], 6),
        },
        "alternatives": [],
        "honesty_note": (
            f"{len(picks)} 注均匀分散号码（与随机选号期望相同）；单注至少中 {t} 位概率为精确二项分布值，"
            "多注至少一命中的概率为独立近似。无显著预测信号时任何选号策略期望相同。"
            if not signal_approved else
            "已接入通过门控的校准概率；数字型每位独立均匀，精确概率仍按公平开奖给出。"
        ),
    }

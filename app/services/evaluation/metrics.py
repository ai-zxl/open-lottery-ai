# -*- coding: utf-8 -*-
"""
统一评估口径与精确概率计算。

【为什么需要这一层】
项目里曾并存三套命中率口径：trainer 用 (r+b)/2、backtest 用 (r*k_r+b*k_b)/(k_r+k_b)、
get_random_baseline 又用 (r+b)/2。口径不一致会让显著性检验和榜单排序系统性失真。
本模块是全系统唯一的口径来源：

  weighted_hit_rate = (hit_red * red_pick + hit_blue * blue_pick) / (red_pick + blue_pick)

【独立公平开奖下的精确分布】
选号型：单区命中数服从超几何分布 Hypergeometric(N=号池, K=开奖个数, n=选号个数)；
数字型：每位命中服从 Bernoulli(1/10)，总命中位数服从 Binomial(pos, 1/10)。
红蓝区独立，联合分布为边缘分布之积。所有概率均为精确值，不依赖蒙特卡洛或历史拟合。
"""
from dataclasses import dataclass
from math import comb, sqrt

from app.services.game_registry import DIGIT_RANGE, GAMES, is_digit, is_supported


@dataclass(frozen=True)
class GameSpec:
    """彩种抽样参数（全部从 game_registry 派生，不重复定义规则）"""
    code: str
    name: str
    family: str
    red_pool: int
    red_draw: int
    blue_pool: int
    blue_draw: int
    positions: int

    @property
    def red_pick(self) -> int:
        """单式每注前段选号数"""
        return self.positions if self.family == "digit" else self.red_draw

    @property
    def blue_pick(self) -> int:
        return self.blue_draw


_SPEC_CACHE = {}


def game_spec(lottery_type: str) -> GameSpec:
    if not is_supported(lottery_type):
        raise ValueError(f"不支持的彩种: {lottery_type}")
    if lottery_type in _SPEC_CACHE:
        return _SPEC_CACHE[lottery_type]
    g = GAMES[lottery_type]
    positions = int(g.get("positions", 0))
    spec = GameSpec(
        code=lottery_type,
        name=str(g.get("name", lottery_type)),
        family=str(g["family"]),
        red_pool=DIGIT_RANGE if is_digit(lottery_type) else int(g["red_max"]),
        red_draw=int(g["red_count"]),
        blue_pool=int(g["blue_max"]),
        blue_draw=int(g["blue_count"]),
        positions=positions,
    )
    _SPEC_CACHE[lottery_type] = spec
    return spec


def weighted_hit_rate(hit_red: float, hit_blue: float,
                      red_pick: int, blue_pick: int) -> float:
    """
    全系统唯一的综合命中率口径：按选号个数加权。
    数字型 blue_pick=0，直接返回 hit_red。
    """
    rp = max(0, int(red_pick))
    bp = max(0, int(blue_pick))
    if rp + bp == 0:
        return 0.0
    return (float(hit_red) * rp + float(hit_blue) * bp) / (rp + bp)


def hypergeom_pmf(pool: int, draw: int, pick: int, hits: int) -> float:
    """P(选 pick 个号恰好命中 draw 个开奖号中的 hits 个)"""
    if not (0 <= hits <= draw and 0 <= pick - hits <= pool - draw):
        return 0.0
    return comb(draw, hits) * comb(pool - draw, pick - hits) / comb(pool, pick)


def hypergeom_ge(pool: int, draw: int, pick: int, min_hits: int) -> float:
    """P(命中数 >= min_hits)"""
    lo = max(0, min_hits)
    hi = min(pick, draw)
    if lo > hi:
        return 0.0
    return sum(hypergeom_pmf(pool, draw, pick, k) for k in range(lo, hi + 1))


def binomial_pmf(trials: int, p: float, hits: int) -> float:
    if not (0 <= hits <= trials):
        return 0.0
    return comb(trials, hits) * (p ** hits) * ((1.0 - p) ** (trials - hits))


def binomial_ge(trials: int, p: float, min_hits: int) -> float:
    lo = max(0, min_hits)
    if lo > trials:
        return 0.0
    return sum(binomial_pmf(trials, p, k) for k in range(lo, trials + 1))


def segment_distribution(spec: GameSpec, part: str, pick: int) -> dict:
    """单个区的命中个数分布 {命中数: 概率}"""
    pick = max(0, int(pick))
    if spec.family == "digit":
        if part != "red":
            return {0: 1.0}
        return {k: binomial_pmf(spec.positions, 1.0 / DIGIT_RANGE, k)
                for k in range(spec.positions + 1)}
    if part == "red":
        pool, draw = spec.red_pool, spec.red_draw
    else:
        pool, draw = spec.blue_pool, spec.blue_draw
    if draw == 0 or pool == 0:
        return {0: 1.0}
    hi = min(pick, draw)
    return {k: hypergeom_pmf(pool, draw, pick, k) for k in range(hi + 1)}


def joint_hit_distribution(lottery_type: str, red_pick: int | None = None,
                           blue_pick: int | None = None) -> list:
    """
    联合命中分布：[{red_hits, blue_hits, probability, weighted_hit_rate}, ...]
    红蓝区独立，概率为边缘分布之积。用于精确计算期望命中、方差、奖级概率。
    """
    spec = game_spec(lottery_type)
    rp = spec.red_pick if red_pick is None else int(red_pick)
    bp = spec.blue_pick if blue_pick is None else int(blue_pick)
    red_dist = segment_distribution(spec, "red", rp)
    blue_dist = segment_distribution(spec, "blue", bp)
    out = []
    for rh, pr in red_dist.items():
        for bh, pb in blue_dist.items():
            p = pr * pb
            if p <= 0:
                continue
            out.append({
                "red_hits": rh,
                "blue_hits": bh,
                "probability": p,
                "weighted_hit_rate": weighted_hit_rate(
                    rh / spec.red_draw if spec.red_draw else 0.0,
                    bh / spec.blue_draw if spec.blue_draw else 0.0,
                    rp, bp),
            })
    return out


def combination_probability(lottery_type: str, red_pick: int | None = None,
                            blue_pick: int | None = None,
                            min_red_hits: int = 0,
                            min_blue_hits: int = 0) -> float:
    """P(前段命中 >= min_red_hits 且 后段命中 >= min_blue_hits)"""
    spec = game_spec(lottery_type)
    rp = spec.red_pick if red_pick is None else int(red_pick)
    bp = spec.blue_pick if blue_pick is None else int(blue_pick)
    if spec.family == "digit":
        return binomial_ge(spec.positions, 1.0 / DIGIT_RANGE, min_red_hits)
    p_red = hypergeom_ge(spec.red_pool, spec.red_draw, rp, min_red_hits)
    p_blue = hypergeom_ge(spec.blue_pool, spec.blue_draw, bp, min_blue_hits)
    return p_red * p_blue


def random_baseline(lottery_type: str, red_pick: int | None = None,
                    blue_pick: int | None = None) -> dict:
    """
    公平独立开奖下的精确随机基线（统一口径）。

    red / blue 为各区命中率（0~1），total 为按选号个数加权的综合命中率，
    expected_hits 为每注平均命中总个数，legacy_total 为旧 (r+b)/2 口径（仅作提示）。
    """
    spec = game_spec(lottery_type)
    rp = spec.red_pick if red_pick is None else int(red_pick)
    bp = spec.blue_pick if blue_pick is None else int(blue_pick)
    if spec.family == "digit":
        red = 1.0 / DIGIT_RANGE
        blue = 0.0
        expected_hits = spec.positions * red
        variance = spec.positions * red * (1.0 - red)
        note = f"{spec.positions} 位每位 10 类，随机命中 {red:.1%}"
    else:
        # hit_red / hit_blue 是「命中率（0~1）」，其期望为选号数 / 号池大小；
        # 期望命中「个数」才需要再乘开奖个数。
        red = rp / spec.red_pool if spec.red_pool else 0.0
        blue = bp / spec.blue_pool if spec.blue_pool else 0.0
        expected_hits = red * spec.red_draw + blue * spec.blue_draw
        var_red = (spec.red_draw * (rp / spec.red_pool) * (1 - rp / spec.red_pool)
                   * (spec.red_pool - spec.red_draw) / max(spec.red_pool - 1, 1))
        var_blue = (spec.blue_draw * (bp / spec.blue_pool) * (1 - bp / spec.blue_pool)
                    * (spec.blue_pool - spec.blue_draw) / max(spec.blue_pool - 1, 1)) if spec.blue_pool else 0.0
        variance = var_red + var_blue
        note = (f"{rp}/{spec.red_pool}"
                + (f" + {bp}/{spec.blue_pool}" if spec.blue_pool else ""))

    total = weighted_hit_rate(red, blue, rp, bp)
    legacy_total = (red + blue) / 2 if bp > 0 else red
    return {
        "lottery_type": lottery_type,
        "family": spec.family,
        "red_pick": rp,
        "blue_pick": bp,
        "red": red,
        "blue": blue,
        "total": total,
        "expected_hits": expected_hits,
        "std_hits": sqrt(max(variance, 0.0)),
        "legacy_total": legacy_total,
        "note": note,
        "formula": "(hit_red * red_pick + hit_blue * blue_pick) / (red_pick + blue_pick)",
    }


def normal_interval(p: float, n: int, sigma: float = 1.96) -> dict:
    """命中率的正态近似置信区间（大样本）"""
    n = max(1, int(n or 1))
    p = min(max(float(p or 0.0), 0.0), 1.0)
    se = sqrt(max(p * (1.0 - p), 0.0) / n)
    return {"low": max(0.0, p - sigma * se), "high": min(1.0, p + sigma * se),
            "std_err": se, "periods": n}


def wilson_interval(successes: float, periods: int, z: float = 1.96) -> dict:
    """Wilson 分数区间（小样本与极端概率下比正态近似更稳健）"""
    n = max(1, int(periods or 1))
    p = min(max(float(successes or 0.0) / n, 0.0), 1.0)
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return {"low": max(0.0, center - half), "high": min(1.0, center + half),
            "std_err": sqrt(max(p * (1.0 - p), 0.0) / n), "periods": n}


def coverage_table(lottery_type: str, red_picks: list | None = None,
                   blue_picks: list | None = None,
                   min_red_hits: int = 4, min_blue_hits: int = 1) -> list:
    """
    不同复式档位的精确概率与注数表，供前端绘制曲线和预算选择。
    """
    spec = game_spec(lottery_type)
    if red_picks is None:
        red_picks = list(range(spec.red_draw, min(spec.red_pool, 21) + 1))
    if blue_picks is None:
        blue_picks = ([spec.red_pick] if spec.family == "digit" else [spec.blue_draw])
    rows = []
    for rp in red_picks:
        for bp in blue_picks:
            if spec.family == "digit" and rp > spec.positions:
                continue
            if spec.family == "numeric" and (rp > spec.red_pool or bp > spec.blue_pool):
                continue
            # 复式注数 = 从前段所选 rp 个号中取 red_draw 个 × 后段所选 bp 个号中取 blue_draw 个
            tickets = 1 if spec.family == "digit" else (
                comb(rp, spec.red_draw) * comb(bp, spec.blue_draw))
            base = random_baseline(lottery_type, rp, bp)
            rows.append({
                "red_pick": rp,
                "blue_pick": bp,
                "tickets": tickets,
                "expected_hits": round(base["expected_hits"], 4),
                "baseline_rate": round(base["total"], 6),
                "target_probability": round(
                    combination_probability(lottery_type, rp, bp,
                                            min_red_hits, min_blue_hits), 8),
            })
    return rows

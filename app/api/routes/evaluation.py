# -*- coding: utf-8 -*-
"""
评估与推荐接口：统一口径基线、严格回测对照、显著性门控、预算内覆盖推荐。
覆盖全部五个彩种：ssq / dlt / fc3d / pl3 / pl5。
"""
import asyncio

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.database import SyncSessionLocal
from app.models.model_score import ModelScore
from app.services.backtest_service import purge_missing_model_scores
from app.services.data_loader import load_data_sync
from app.services.evaluation.benchmark import extract_draws, run_benchmark
from app.services.evaluation.metrics import (
    coverage_table,
    game_spec,
    normal_interval,
    random_baseline,
)
from app.services.evaluation.significance import (
    approx_normal_p_value,
    benjamini_hochberg,
)
from app.services.game_registry import is_supported
from app.services.recommendation.coverage import recommend_plan

router = APIRouter(prefix="/evaluation", tags=["Evaluation"])


class BenchmarkRequest(BaseModel):
    seq_len: int = Field(30, ge=5, le=1024)
    min_train: int = Field(200, ge=50, le=5000)
    test_size: int = Field(100, ge=20, le=1000)
    n_folds: int = Field(3, ge=1, le=6)
    n_perm: int = Field(40, ge=0, le=100)
    seed: int = Field(42, ge=0, le=1000000)


class RecommendRequest(BaseModel):
    budget: int = Field(28, ge=1, le=100000)
    min_red_hits: int = Field(None, ge=0, le=20)
    min_blue_hits: int = Field(None, ge=0, le=10)
    objective: str = Field("target_probability", pattern="^(target_probability|expected_hits)$")
    signal_approved: bool = False
    red_scores: list = Field(None, description="通过门控时校准模型给出的前段各号概率")
    blue_scores: list = Field(None, description="通过门控时校准模型给出的后段各号概率")
    seed: int = Field(None, ge=0, le=1000000)


def _check(lottery_type: str):
    if not is_supported(lottery_type):
        raise HTTPException(400, "lottery_type 必须是 ssq/dlt/fc3d/pl3/pl5 之一")


@router.get("/baseline/{lottery_type}")
def baseline(lottery_type: str,
             min_red_hits: int = Query(None, ge=0, le=20),
             min_blue_hits: int = Query(None, ge=0, le=10)):
    """精确随机基线（统一加权口径）与目标概率"""
    _check(lottery_type)
    spec = game_spec(lottery_type)
    mr = (spec.red_draw - 2) if min_red_hits is None else min_red_hits
    mb = 1 if min_blue_hits is None else min_blue_hits
    base = random_baseline(lottery_type)
    from app.services.evaluation.metrics import combination_probability
    digit_targets = (
        [{"min_hits": t, "probability": round(
            combination_probability(lottery_type, spec.positions, 0, t, 0), 8)}
         for t in range(spec.positions + 1)]
        if spec.family == "digit" else []
    )
    return {
        "lottery_type": lottery_type,
        "game_name": spec.name,
        "family": spec.family,
        "baseline": base,
        "target_rule": {"min_red_hits": mr, "min_blue_hits": mb if spec.blue_draw else 0},
        "coverage_table": coverage_table(lottery_type, min_red_hits=mr, min_blue_hits=mb),
        "digit_target_probabilities": digit_targets,
    }


@router.post("/benchmark/{lottery_type}")
async def benchmark(lottery_type: str, req: BenchmarkRequest):
    """
    同测试集对照评测：L0 随机、L1 频率/遗漏/马尔可夫、可选 L2 校准模型。
    输出逐策略配对 bootstrap 置信区间、BH-FDR q 值、置换检验零分布与门控结论。
    """
    _check(lottery_type)

    def _run():
        df = load_data_sync(lottery_type)
        draws = extract_draws(df, lottery_type)
        return run_benchmark(
            draws, lottery_type, seq_len=req.seq_len, min_train=req.min_train,
            test_size=req.test_size, n_folds=req.n_folds, n_perm=req.n_perm,
            seed=req.seed,
        )

    try:
        return await asyncio.to_thread(_run)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"回测评估失败: {e}")


@router.get("/model-quality/{lottery_type}")
def model_quality(lottery_type: str, limit: int = Query(10, ge=1, le=50)):
    """
    基于 model_score 表做置信下界与 BH-FDR 门控分析。

    注意：历史评分若产生于口径统一之前，需重新执行回测后再以此结论为准。
    """
    _check(lottery_type)
    purge_missing_model_scores(lottery_type)
    spec = game_spec(lottery_type)
    base = random_baseline(lottery_type)
    is_digit = spec.family == "digit"
    baseline_value = base["expected_hits"] if is_digit else base["total"]

    with SyncSessionLocal() as session:
        rows = session.execute(
            select(ModelScore).where(ModelScore.lottery_type == lottery_type)
        ).scalars().all()

    items = []
    for r in rows:
        n = max(1, int(r.evaluated_periods or 1))
        ratio = (r.hit_total / spec.positions) if is_digit else r.hit_total
        iv = normal_interval(ratio, n)
        scale = spec.positions if is_digit else 1.0
        se = max(iv["std_err"] * scale, 1e-9)
        mean = r.hit_total
        z = (mean - baseline_value) / se
        p = approx_normal_p_value(z)
        items.append({
            "model_name": r.model_name,
            "hit_total": round(mean, 5),
            "ci_low": round(mean - 1.96 * se, 5),
            "ci_high": round(mean + 1.96 * se, 5),
            "evaluated_periods": n,
            "z_score": round(z, 4),
            "p_value": round(p, 6),
        })

    bh = benjamini_hochberg([x["p_value"] for x in items])
    for x, q, rej in zip(items, bh["q_values"], bh["reject"]):
        x["q_value"] = q
        x["approved"] = bool(rej and x["ci_low"] > baseline_value and x["evaluated_periods"] >= 30)

    items.sort(key=lambda x: (-x["ci_low"], -x["hit_total"]))
    approved = sum(1 for x in items if x["approved"])
    return {
        "lottery_type": lottery_type,
        "game_name": spec.name,
        "baseline": base,
        "baseline_value": round(baseline_value, 6),
        "total_models": len(items),
        "approved_count": approved,
        "top_models": items[:limit],
        "note": ("按 OOS 置信下界排序而非最高命中率；通过 BH-FDR 且下界高于基线"
                 "才可进入推荐融合。历史评分若来自旧口径，请先重新回测。"),
    }


@router.post("/recommend/{lottery_type}")
async def recommend(lottery_type: str, req: RecommendRequest):
    """预算内复式覆盖优化推荐，输出号码与精确概率报告"""
    _check(lottery_type)
    try:
        return await asyncio.to_thread(
            recommend_plan, lottery_type,
            budget=req.budget,
            min_red_hits=req.min_red_hits,
            min_blue_hits=req.min_blue_hits,
            objective=req.objective,
            signal_approved=req.signal_approved,
            red_scores=req.red_scores,
            blue_scores=req.blue_scores,
            seed=req.seed,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))

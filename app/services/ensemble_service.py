# -*- coding: utf-8 -*-
"""
集成预测服务：等权融合通过筛选的 Top-K forward 模型概率分布，生成共识号码。

采用等权而非「按历史命中率加权」，以规避 winner's curse（历史最高分本质是噪声极值）。
候选模型必须来自 direction=forward，backward 模型仅用于历史回测展示。
"""
import asyncio
import os
from datetime import date

import numpy as np
import torch
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SyncSessionLocal
from app.models.model_score import ModelScore
from app.services.analysis_service import get_next_draw_date, is_draw_day
from app.services.evaluation.metrics import normal_interval, random_baseline
from app.services.evaluation.significance import approx_normal_p_value, benjamini_hochberg
from .data_loader import load_data
from .game_registry import DIGIT_RANGE
from .backtest_service import _load_lottery_config, purge_missing_model_scores
# 复用 predictor 的模型/标准化器/meta 缓存与批量入库，避免重复实现
from .predictor import (
    _load_meta, _load_model_cached, _load_digit_model_cached, _load_scaler_cached,
    _bulk_upsert_forecasts,
)


def _topk_deterministic(probs: np.ndarray, k: int) -> list:
    """
    概率 Top-K 确定性选号（1-based）。
    """
    idx = np.argsort(-probs)[:k]
    return sorted(int(i) + 1 for i in idx)


def _member_probs_sync(model_file, save_dir, lottery_type, df, cfg):
    """
    加载单个成员模型并推理，返回 sigmoid 概率数组；文件缺失/旧模型返回 None。
    同步 CPU 密集逻辑，供 asyncio.to_thread 在线程池并行调用。
    """
    run_id = os.path.splitext(model_file)[0]
    model_path = os.path.join(save_dir, model_file)
    meta_path = os.path.join(save_dir, f"{run_id}_meta.json")
    scaler_path = os.path.join(save_dir, f"{run_id}_scaler.joblib")
    if not (os.path.exists(model_path) and os.path.exists(meta_path) and os.path.exists(scaler_path)):
        return None

    meta = _load_meta(save_dir, lottery_type, model_file)
    if meta.get("model_type") != "classifier":
        return None
    # backward 模型用未来窗口训练，只能做历史回测展示，禁止进入实盘预测与集成
    if meta.get("direction", "forward") != "forward":
        return None

    seq_len = int(meta.get("pred_seq_len", 30))
    if seq_len >= len(df):
        return None

    feature_dim = len(cfg["feature_cols"])
    last_seq = df.values[-seq_len:]
    scaler = _load_scaler_cached(scaler_path)
    feats = scaler.transform(last_seq[:, :feature_dim].astype(np.float32))
    seq = np.concatenate([feats, last_seq[:, feature_dim:].astype(np.float32)], axis=1)
    x = torch.tensor(seq, dtype=torch.float32).unsqueeze(0)

    input_dim = feature_dim + len(cfg["target_cols"])
    if cfg["family"] == "digit":
        model = _load_digit_model_cached(model_path, meta, cfg["positions"], input_dim)
    else:
        model = _load_model_cached(
            model_path, meta, cfg["num_red"], cfg["num_blue"], input_dim)
    with torch.no_grad():
        logits = model(x).float().squeeze().numpy()
    return 1.0 / (1.0 + np.exp(-logits))


def _select_candidates(lottery_type: str, save_dir: str, cfg: dict,
                       top_k: int, pool: int = 150):
    """
    按 OOS 置信下界筛选候选模型：
    - 仅保留 direction=forward 且 .pt / _meta.json / _scaler.joblib 齐全的模型
    - 按置信下界（而非最高命中率）排序，规避 winner's curse
    - 对入选成员做 BH-FDR 多重校正并标记是否显著优于随机基线
    """
    purge_missing_model_scores(lottery_type)
    is_digit = cfg["family"] == "digit"
    scale = cfg["positions"] if is_digit else 1.0
    base = random_baseline(lottery_type)
    base_value = base["expected_hits"] if is_digit else base["total"]

    with SyncSessionLocal() as session:
        rows = session.execute(
            select(ModelScore)
            .where(ModelScore.lottery_type == lottery_type)
            .order_by(ModelScore.hit_total.desc())
            .limit(pool)
        ).scalars().all()

    candidates = []
    for r in rows:
        name = r.model_name
        run_id = name[:-3] if name.endswith(".pt") else name
        if not all(os.path.isfile(os.path.join(save_dir, run_id + s))
                   for s in (".pt", "_meta.json", "_scaler.joblib")):
            continue
        meta = _load_meta(save_dir, lottery_type, name)
        if meta.get("model_type") != "classifier" or meta.get("direction", "forward") != "forward":
            continue
        n = max(1, int(r.evaluated_periods or 1))
        iv = normal_interval((r.hit_total / scale) if is_digit else r.hit_total, n)
        se = max(iv["std_err"] * scale, 1e-9)
        ci_low = float(r.hit_total - 1.96 * se)
        z = (float(r.hit_total) - base_value) / se
        candidates.append({
            "score": r,
            "ci_low": ci_low,
            "p_value": approx_normal_p_value(z),
        })

    candidates.sort(key=lambda x: (-x["ci_low"], -x["score"].hit_total))
    chosen = candidates[:top_k]
    bh = benjamini_hochberg([c["p_value"] for c in chosen])
    for c, q, rej in zip(chosen, bh["q_values"], bh["reject"]):
        c["q_value"] = q
        c["approved"] = bool(
            rej and c["ci_low"] > base_value and c["score"].evaluated_periods >= 30
        )
    return chosen, base_value, len(rows)


async def ensemble_predict(lottery_type: str, top_k: int = None):
    """
    等权融合 OOS 置信下界最高的 Top-K forward 模型，生成集成预测并存入 forecast 表。
    选模不再依赖「历史曾 N 中」的噪声极值闸门；若成员均未显著优于基线，
    返回结果中 signal_approved=False 并给出明确提示。
    top_k 不传时取配置 ENSEMBLE_TOP_K。
    """
    top_k = top_k or settings.ENSEMBLE_TOP_K
    cfg = _load_lottery_config(lottery_type)
    num_red, num_blue = cfg["num_red"], cfg["num_blue"]
    red_pick, blue_pick = cfg["red_pick"], cfg["blue_pick"]
    is_digit_game = cfg["family"] == "digit"
    positions = cfg["positions"]

    save_dir = os.path.join(settings.MODEL_SAVE_DIR, lottery_type)

    # ---- 1. 从 model_score 表取 OOS 置信下界最高的可用 forward 模型 ----
    candidates, base_value, pool_size = await asyncio.to_thread(
        _select_candidates, lottery_type, save_dir, cfg, top_k)
    if not candidates:
        raise ValueError("暂无可用 forward 模型及回测评分，请先训练并执行回测")
    scores = [c["score"] for c in candidates]

    # ---- 2. 加载数据与输入窗口 ----
    df = await load_data(lottery_type)
    members = []
    fused_red = np.zeros(num_red, dtype=np.float64)
    fused_blue = np.zeros(num_blue, dtype=np.float64)
    weight_sum = 0.0

    # ---- 2. 成员模型并行推理（线程池，复用 predictor 的模型缓存）----
    tasks = [
        asyncio.to_thread(
            _member_probs_sync, score.model_name, save_dir, lottery_type, df, cfg)
        for score in scores
    ]
    probs_list = await asyncio.gather(*tasks)

    for cand, probs in zip(candidates, probs_list):
        if probs is None:
            continue
        score = cand["score"]

        # 等权集成：避免 winner's curse（历史 hit_total 最高的模型本质是噪音最大的，
        # 越押权重在它身上，越容易向均值回归）
        w = 1.0
        fused_red[:num_red] += w * probs[:num_red]
        if num_blue > 0:
            fused_blue[:num_blue] += w * probs[num_red:]
        weight_sum += w

        members.append({
            "model_name": score.model_name,
            "hit_total": round(float(score.hit_total), 4),
            "ci_low": round(cand["ci_low"], 5),
            "q_value": round(cand["q_value"], 6),
            "approved": cand["approved"],
            "weight": round(w, 4),
        })

    if not members or weight_sum == 0:
        raise ValueError("Top-K 模型均无法加载，请重新回测或训练")

    fused_red /= weight_sum

    # ---- 3. 确定性选号 ----
    if is_digit_game:
        # 数字型：融合概率 → 每位 argmax 取一个数字
        grid = fused_red.reshape(positions, DIGIT_RANGE)
        reds = [int(np.argmax(row)) for row in grid]
        blues = []
        avg_prob = float(np.mean([grid[p][reds[p]] for p in range(positions)]))
    else:
        fused_blue /= weight_sum
        reds = _topk_deterministic(fused_red, red_pick)
        blues = _topk_deterministic(fused_blue, blue_pick)
        # 质量评分：融合概率 Top-K 均值
        top_red = np.sort(fused_red)[::-1][:red_pick]
        top_blue = np.sort(fused_blue)[::-1][:blue_pick]
        avg_prob = float(np.mean(top_red) * 0.7 + np.mean(top_blue) * 0.3)
    quality_score = round(float(np.clip(avg_prob, 0, 1) * 0.9 + 0.1), 3)

    # ---- 4. 计算目标开奖日期并入库 ----
    today = date.today()
    if is_draw_day(lottery_type, today):
        target_date = today
    else:
        target_date = get_next_draw_date(lottery_type, today)
        if target_date is None:
            raise ValueError(f"无法找到 {lottery_type} 的下一个开奖日")

    ensemble_name = f"ensemble_top{len(members)}"
    # 复用 predictor 的批量入库（单条），保证入库逻辑单一来源
    await _bulk_upsert_forecasts(
        lottery_type, target_date,
        [{"model_name": ensemble_name, "red": reds, "blue": blues,
          "quality_score": quality_score}])

    signal_approved = any(m["approved"] for m in members)
    return {
        "lottery_type": lottery_type,
        "forecast_date": target_date.strftime("%Y-%m-%d"),
        "red": reds,
        "blue": blues,
        "quality_score": quality_score,
        "model_version": ensemble_name,
        "signal_approved": signal_approved,
        "baseline": round(base_value, 6),
        "candidate_pool": pool_size,
        "note": ("成员通过 BH-FDR 且置信下界高于随机基线" if signal_approved
                 else "与随机基线无显著差异，集成结果仅供展示，建议优先使用预算内覆盖推荐"),
        "members": members,
    }

# -*- coding: utf-8 -*-
"""
回测服务：用历史数据逐期回测每个模型的真实命中率，写入 model_score 表。

自我学习闭环的评估基础：
- 对每个模型取最近 n_periods 期，逐期"只用该期之前的数据"预测，与真实开奖对比
- 所有期打包成一个 batch 一次前向（GPU 批处理），单个模型回测 <1 秒
- 命中率写入 model_score 表，供智能推荐与集成预测使用
"""
import bisect
import json
import logging
import math
import os
import time

import joblib
import numpy as np
import torch
from sqlalchemy import select, func, delete

from app.core.config import settings
from app.core.database import SyncSessionLocal, sync_engine
from app.models.model_score import ModelScore, BacktestFailure
from .data_loader import (
    load_data_sync, get_max_issue_sync, get_issue_nums_sync,
    SSQ_FEATURE_COLS, SSQ_TARGET_COLS,
    DLT_FEATURE_COLS, DLT_TARGET_COLS,
    SSQ_RED_RANGE, SSQ_BLUE_RANGE,
    DLT_FRONT_RANGE, DLT_BACK_RANGE,
    digit_feature_cols, digit_target_cols,
)
from .game_registry import (
    DIGIT_RANGE, digit_columns, forecast_model, high_hit_min, history_model, is_digit,
)
from .number_utils import extract_history_numbers, extract_forecast_numbers
from .model_registry import train_ts_of
from .transformer_model import DigitClassifier, LotteryClassifier

logger = logging.getLogger(__name__)

_FAILURE_TABLE_READY = False


def _ensure_failure_table():
    """Celery Worker 进程不执行 create_all，首次使用失败表前按需建表（幂等）。"""
    global _FAILURE_TABLE_READY
    if _FAILURE_TABLE_READY:
        return
    BacktestFailure.__table__.create(bind=sync_engine, checkfirst=True)
    _FAILURE_TABLE_READY = True


def _load_lottery_config(lottery_type: str) -> dict:
    """
    返回彩种对应的数据/维度配置。

    选号型：num_red/num_blue 为号码区间，red_pick/blue_pick 为每注选号数；
    数字型：num_red = 位数×10（每位 10 类），num_blue = 0，red_pick = 位数。
    """
    if is_digit(lottery_type):
        positions = len(digit_columns(lottery_type))
        return {
            "load_fn": lambda: load_data_sync(lottery_type),
            "feature_cols": digit_feature_cols(lottery_type),
            "target_cols": digit_target_cols(lottery_type),
            "num_red": positions * DIGIT_RANGE, "num_blue": 0,
            "red_upper": DIGIT_RANGE, "blue_upper": 0,
            "red_pick": positions, "blue_pick": 0,
            "family": "digit", "positions": positions,
        }
    if lottery_type == 'ssq':
        return {
            "load_fn": lambda: load_data_sync('ssq'),
            "feature_cols": SSQ_FEATURE_COLS, "target_cols": SSQ_TARGET_COLS,
            "num_red": SSQ_RED_RANGE, "num_blue": SSQ_BLUE_RANGE,
            "red_upper": 33, "blue_upper": 16,
            "red_pick": 6, "blue_pick": 1,
            "family": "numeric", "positions": 0,
        }
    return {
        "load_fn": lambda: load_data_sync('dlt'),
        "feature_cols": DLT_FEATURE_COLS, "target_cols": DLT_TARGET_COLS,
        "num_red": DLT_FRONT_RANGE, "num_blue": DLT_BACK_RANGE,
        "red_upper": 35, "blue_upper": 12,
        "red_pick": 5, "blue_pick": 2,
        "family": "numeric", "positions": 0,
    }


def _build_model(meta: dict, cfg: dict, feature_dim: int):
    """按彩种大类构造模型实例（数字型走每位分类头）"""
    input_dim = meta.get("input_dim", feature_dim + len(cfg["target_cols"]))
    if cfg["family"] == "digit":
        return DigitClassifier(
            input_dim=input_dim,
            d_model=meta.get("d_model", 64),
            nhead=meta.get("nhead", 4),
            num_layers=meta.get("num_layers", 2),
            num_positions=cfg["positions"],
            dropout=meta.get("dropout", 0.3),
            digit_range=DIGIT_RANGE,
        )
    return LotteryClassifier(
        input_dim=input_dim,
        d_model=meta.get("d_model", 64),
        nhead=meta.get("nhead", 4),
        num_layers=meta.get("num_layers", 2),
        num_red=cfg["num_red"],
        num_blue=cfg["num_blue"],
        dropout=meta.get("dropout", 0.3),
    )


def _vectorized_hits(probs: np.ndarray, targets: np.ndarray,
                     num_red: int, red_pick: int, blue_pick: int):
    """
    向量化计算逐样本红/蓝命中率。
    """
    red_probs = probs[:, :num_red]
    blue_probs = probs[:, num_red:]
    true_red = targets[:, :num_red]
    true_blue = targets[:, num_red:]

    pred_red_idx = np.argsort(-red_probs, axis=1)[:, :red_pick]
    pred_blue_idx = np.argsort(-blue_probs, axis=1)[:, :blue_pick]
    pred_red_oh = np.zeros_like(red_probs, dtype=np.float32)
    pred_blue_oh = np.zeros_like(blue_probs, dtype=np.float32)
    np.put_along_axis(pred_red_oh, pred_red_idx, 1.0, axis=1)
    np.put_along_axis(pred_blue_oh, pred_blue_idx, 1.0, axis=1)

    red_hit = (pred_red_oh * true_red).sum(axis=1) / np.clip(true_red.sum(axis=1), 1, None)
    blue_hit = (pred_blue_oh * true_blue).sum(axis=1) / np.clip(true_blue.sum(axis=1), 1, None)
    return red_hit, blue_hit


def _vectorized_digit_hits(probs: np.ndarray, targets: np.ndarray, positions: int):
    """
    数字型彩种向量化命中：每位取 argmax，命中位数/位数 为命中率。
    返回 (hit_frac, 0.0)，签名与 _vectorized_hits 对齐。
    """
    n = probs.shape[0]
    pred_idx = probs.reshape(n, positions, DIGIT_RANGE).argmax(axis=2)
    true_idx = targets.reshape(n, positions, DIGIT_RANGE).argmax(axis=2)
    hit_frac = (pred_idx == true_idx).sum(axis=1) / float(max(positions, 1))
    return hit_frac, np.zeros(n, dtype=np.float32)


def backtest_all_models(lottery_type: str, n_periods: int = None,
                        progress_cb=None, force: bool = False) -> dict:
    """
    回测指定彩种下所有模型，更新 model_score 表。
    n_periods 不传时取配置 BACKTEST_PERIODS。
    force=True 时强制重跑所有模型（默认跳过 model_score 已存在的，回测是确定性的）。

    严格样本外：每个模型只对 issue > meta.train_end_issue 的期打分，
    避免模型"见过"的数据泄漏。
    """
    cfg = _load_lottery_config(lottery_type)
    load_fn = cfg["load_fn"]
    feature_cols, target_cols = cfg["feature_cols"], cfg["target_cols"]
    num_red, num_blue = cfg["num_red"], cfg["num_blue"]
    red_pick, blue_pick = cfg["red_pick"], cfg["blue_pick"]
    is_digit_game = cfg["family"] == "digit"
    positions = cfg["positions"]

    df = load_fn()
    if df is None or len(df) < 60:
        raise ValueError(f"数据不足无法回测，当前 {len(df) if df is not None else 0} 条")

    n_periods = n_periods or settings.BACKTEST_PERIODS
    n_periods = max(1, min(n_periods, len(df) - 30))
    feature_dim = len(feature_cols)
    total = len(df)

    # ---- 严格样本外：按真实期号定位训练截止行 ----
    # 数字型彩种期号跨年后不连续（25365 → 26001），不能用「最大期号 - 行数 + 1」推算，
    # 否则 train_cut 会错位，导致把训练期当成样本外回测。
    issues = get_issue_nums_sync(lottery_type)
    latest_issue = issues[-1] if issues else 0
    first_issue = issues[0] if issues else 0
    logger.info(f"📊 回测：df 首行期号 {first_issue}、末行期号 {latest_issue}，共 {total} 行")

    # 每期 t 的输入窗口 = rows[t-seq_len:t]（严格早于该期），目标 = rows[t] 的 multi-hot
    model_dir = os.path.join(settings.MODEL_SAVE_DIR, lottery_type)
    all_model_files = [
        f for f in os.listdir(model_dir)
        if f.endswith('.pt') and not f.endswith('_final.pt')
    ]
    if not all_model_files:
        raise ValueError(f"{lottery_type} 无可回测模型")

    # ---- 模型总量收口：只回测训练时间最新的 BACKTEST_MAX_MODELS 个 ----
    # 模型目录随自我进化持续累积（可达十几万个），全量回测是小时级；
    # 老模型早已有 model_score 记录，不需要重复评估。训练时间取文件名末尾的时间戳，
    # 解析不出的历史文件回退用文件 mtime。
    total_models = len(all_model_files)
    model_files = all_model_files
    max_models = settings.BACKTEST_MAX_MODELS
    if max_models and total_models > max_models:
        def _train_ts(name: str) -> int:
            ts = train_ts_of(name)
            return ts if ts is not None else int(os.path.getmtime(os.path.join(model_dir, name)))

        model_files = sorted(all_model_files, key=_train_ts, reverse=True)[:max_models]
        logger.info(
            f"✂️  回测收口：模型共 {total_models} 个，仅回测最新 {len(model_files)} 个"
            f"（BACKTEST_MAX_MODELS={max_models}）"
        )

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')

    # ---- 预查 model_score / backtest_failure：已打分或已失败的模型直接跳过 ----
    # 回测是确定性的，历史数据不变则结果不变；失败模型不入库会导致每轮重跑，
    # 模型量大时（十几万个）会把整个回测拖成小时级死循环。
    _ensure_failure_table()
    with SyncSessionLocal() as _pre:
        _scored = _pre.execute(
            select(ModelScore.model_name).where(ModelScore.lottery_type == lottery_type)
        ).scalars().all()
        _failed = _pre.execute(
            select(BacktestFailure.model_name).where(BacktestFailure.lottery_type == lottery_type)
        ).scalars().all()
    existing_scores = set(_scored) | set(_failed)
    if _failed:
        logger.info(f"⏭️  回测跳过 {len(_failed)} 个历史失败模型（force=True 可强制重跑）")

    done = 0
    results = []
    failed_rows = []  # 收集 (model_name, error_msg)，循环后批量写 backtest_failure
    score_rows = []   # 收集 (model_name, hit_red, hit_blue, hit_total, periods)，循环后批量写
    no_period = 0     # 严格样本外期数为 0 的模型数（训练后可用数据不足）
    for model_file in model_files:
        run_id = os.path.splitext(model_file)[0]

        # 已有评分记录或历史失败记录 → 跳过（force=True 可强制重跑）
        if model_file in existing_scores and not force:
            done += 1
            continue

        meta_path = os.path.join(model_dir, f"{run_id}_meta.json")
        scaler_path = os.path.join(model_dir, f"{run_id}_scaler.joblib")
        if not (os.path.exists(meta_path) and os.path.exists(scaler_path)):
            done += 1
            continue

        model = None
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
            if meta.get("model_type") != "classifier":
                done += 1
                continue

            seq_len = int(meta.get("pred_seq_len", 30))

            # ---- 严格样本外：只对 train_end_issue 之后的期打分 ----
            train_end_issue = int(meta.get("train_end_issue", 0))
            direction = meta.get("direction", "forward")

            # train_cut = 训练数据最后一行在 df 中的索引（按真实期号二分定位）
            train_cut = max(0, bisect.bisect_right(issues, train_end_issue) - 1)

            # 回测期 t 必须满足：输入窗口 AND 目标行都严格在 train_cut 之后
            if direction == 'forward':
                # 输入 rows[t-seq_len:t] + 目标 row[t] 全部要 > train_cut
                # t-seq_len > train_cut ⇒ t >= train_cut + 1 + seq_len
                min_t = seq_len + train_cut + 1
            else:  # backward
                # 输入 rows[t+1 : t+1+seq_len] + 目标 row[t] 全部要 > train_cut
                # t+1 > train_cut 且 t > train_cut ⇒ t >= train_cut + 1
                min_t = train_cut + 1

            # 最多回测 n_periods 期，但不超过剩余可用期数。
            # backward 的输入窗口是 rows[t+1 : t+1+seq_len]，必须完整落在 df 内，
            # 否则切片被截断（最后一期直接是空数组），np.array 打包时会因各期窗口
            # 长度不一致抛 inhomogeneous shape，导致整个模型回测失败。
            if direction == 'forward':
                t_end = min(total, min_t + n_periods)
            else:
                t_end = min(total - seq_len, min_t + n_periods)

            t_start = min_t
            periods = t_end - t_start

            if periods <= 0:
                # 无可用的严格样本外期：模型训练后没有新数据，
                # 或 backward 模型训练后新增数据不足 seq_len 期（凑不齐未来窗口）
                no_period += 1
                continue

            # 打包所有回测期窗口为一个 batch
            windows, targets = [], []
            for t in range(t_start, t_end):
                if direction == 'forward':
                    windows.append(df.values[t - seq_len:t])
                    targets.append(df[target_cols].values[t])
                else:
                    # backward: 模型训练时 input=rows[t+1:t+1+seq_len], target=row[t]
                    windows.append(df.values[t + 1:t + 1 + seq_len])
                    targets.append(df[target_cols].values[t])
            batch = np.array(windows, dtype=np.float32)
            targets = np.array(targets, dtype=np.float32)

            scaler = joblib.load(scaler_path)
            scaled_feats = scaler.transform(batch[:, :, :feature_dim].reshape(-1, feature_dim))
            scaled_feats = scaled_feats.reshape(batch.shape[0], batch.shape[1], feature_dim)
            batch = np.concatenate([scaled_feats, batch[:, :, feature_dim:]], axis=2)

            model = _build_model(meta, cfg, feature_dim)
            state = torch.load(os.path.join(model_dir, model_file),
                               map_location='cpu', weights_only=False)
            model.load_state_dict(state)
            model.to(device).eval()

            x = torch.tensor(batch, dtype=torch.float32, device=device)
            with torch.no_grad(), torch.autocast(
                    device_type='cuda', dtype=torch.float16, enabled=device.type == 'cuda'):
                logits = model(x).float().cpu().numpy()
            probs = 1.0 / (1.0 + np.exp(-logits))

            if is_digit_game:
                # 数字型：hit_red 记命中率(0~1)，hit_total 记每期平均命中位数(0~位数)
                red_hit, _ = _vectorized_digit_hits(probs, targets, positions)
                hit_red = float(red_hit.mean())
                hit_blue = 0.0
                hit_total = hit_red * positions
            else:
                red_hit, blue_hit = _vectorized_hits(probs, targets, num_red, red_pick, blue_pick)
                hit_red = float(red_hit.mean())
                hit_blue = float(blue_hit.mean())
                # 按各彩种号码个数加权（ssq 红6蓝1 / dlt 前5后2），避免蓝球仅1个号却占50%权重
                hit_total = (hit_red * red_pick + hit_blue * blue_pick) / (red_pick + blue_pick)

            score_rows.append((model_file, hit_red, hit_blue, hit_total, periods))
            results.append({
                "model_name": model_file, "hit_red": round(hit_red, 4),
                "hit_blue": round(hit_blue, 4), "hit_total": round(hit_total, 4),
                "periods": periods,
            })
        except Exception as e:
            results.append({"model_name": model_file, "error": str(e)})
            failed_rows.append((model_file, str(e)))
        finally:
            # 显式释放该模型 GPU 资源，避免数千模型累积显存碎片
            del model
            if device.type == 'cuda' and done % 50 == 0:
                torch.cuda.empty_cache()
            done += 1
            if progress_cb:
                progress_cb(done, len(model_files))

    # 所有模型评分完成后：批量入库（成功写 model_score，失败写 backtest_failure）
    _bulk_upsert_scores(lottery_type, score_rows)
    _bulk_record_failures(lottery_type, failed_rows)
    if device.type == 'cuda':
        torch.cuda.empty_cache()

    return {
        "total": total_models,
        "selected": len(model_files),
        "scored": len(score_rows),
        "failed": len(failed_rows),
        "no_period": no_period,
        "results": results,
    }


# 批量写库分片大小：模型量可达十几万，单条 SQL 塞满 model_name 会超出
# MySQL max_allowed_packet，必须分片提交。
_DB_CHUNK = 500


def _bulk_upsert_scores(lottery_type: str, score_rows: list):
    """
    批量写入/更新 model_score：分片 IN 查询已存在记录，内存匹配后提交。
    score_rows: [(model_name, hit_red, hit_blue, hit_total, periods), ...]
    """
    if not score_rows:
        return
    with SyncSessionLocal() as session:
        for start in range(0, len(score_rows), _DB_CHUNK):
            chunk = score_rows[start:start + _DB_CHUNK]
            names = [r[0] for r in chunk]
            existing = {
                s.model_name: s for s in session.execute(
                    select(ModelScore).where(
                        ModelScore.lottery_type == lottery_type,
                        ModelScore.model_name.in_(names))
                ).scalars().all()
            }
            for model_name, hit_red, hit_blue, hit_total, periods in chunk:
                score = existing.get(model_name)
                if score is None:
                    score = ModelScore(lottery_type=lottery_type, model_name=model_name)
                    session.add(score)
                score.hit_red = hit_red
                score.hit_blue = hit_blue
                score.hit_total = hit_total
                score.evaluated_periods = periods
            # 本次打分成功 → 清掉同名历史失败记录，避免修好后仍被跳过
            session.execute(
                delete(BacktestFailure).where(
                    BacktestFailure.lottery_type == lottery_type,
                    BacktestFailure.model_name.in_(names))
            )
            session.commit()


def _bulk_record_failures(lottery_type: str, failed_rows: list):
    """
    批量记录回测失败模型（分片提交），下一轮按 model_name 跳过。
    failed_rows: [(model_name, error_msg), ...]
    """
    if not failed_rows:
        return
    with SyncSessionLocal() as session:
        for start in range(0, len(failed_rows), _DB_CHUNK):
            chunk = failed_rows[start:start + _DB_CHUNK]
            names = [r[0] for r in chunk]
            existing = {
                f.model_name: f for f in session.execute(
                    select(BacktestFailure).where(
                        BacktestFailure.lottery_type == lottery_type,
                        BacktestFailure.model_name.in_(names))
                ).scalars().all()
            }
            for model_name, error_msg in chunk:
                record = existing.get(model_name)
                if record is None:
                    record = BacktestFailure(lottery_type=lottery_type, model_name=model_name)
                    session.add(record)
                record.error_msg = (error_msg or "")[:500]
            session.commit()


def get_random_baseline(lottery_type: str) -> dict:
    """
    理论随机基线命中率（公平独立开奖下的精确期望值）。

    统一委托给 evaluation.metrics.random_baseline，口径与 trainer / backtest 一致：
    (hit_red * red_pick + hit_blue * blue_pick) / (red_pick + blue_pick)。
    任何策略的长期命中率都会向该值回归，高出部分需先做显著性检验再判断。
    """
    from app.services.evaluation.metrics import random_baseline
    return random_baseline(lottery_type)


def hit_rate_interval(hit_rate: float, periods: int, sigma: float = 1.96) -> dict:
    """
    命中率的置信区间（正态近似）。

    Args:
        hit_rate: 观测命中率（0~1）
        periods: 评估期数
        sigma: 置信系数，1.96 对应 95%
    Returns:
        dict: low/high 区间、标准误、期数；区间与基线重叠即视为无显著差异
    """
    n = max(1, int(periods or 1))
    p = min(max(float(hit_rate or 0.0), 0.0), 1.0)
    se = math.sqrt(max(p * (1.0 - p), 0.0) / n)
    return {
        "low": max(0.0, p - sigma * se),
        "high": min(1.0, p + sigma * se),
        "std_err": se,
        "periods": n,
    }


_ORPHAN_PURGE_CACHE = {}


def purge_missing_model_scores(lottery_type: str, ttl: int = 600) -> int:
    """
    清理 model_score 中对应模型文件已被删除的孤儿记录（懒清理，按彩种缓存 ttl 秒）。

    模型清理与评分表此前互不同步，导致榜单第一名指向已删除文件、预测接口 404。
    这里仅删除 .pt 或 _meta.json 不存在的评分行，不触碰任何模型文件。
    返回本次删除条数。
    """
    now = time.time()
    last_ts, last_n = _ORPHAN_PURGE_CACHE.get(lottery_type, (0.0, 0))
    if now - last_ts < ttl:
        return last_n

    model_dir = os.path.join(settings.MODEL_SAVE_DIR, lottery_type)
    removed = 0
    with SyncSessionLocal() as session:
        rows = session.execute(
            select(ModelScore.id, ModelScore.model_name)
            .where(ModelScore.lottery_type == lottery_type)
        ).all()
        orphan_ids = []
        for rid, name in rows:
            if not name:
                orphan_ids.append(rid)
                continue
            run_id = name[:-3] if name.endswith(".pt") else name
            pt = os.path.join(model_dir, run_id + ".pt")
            meta = os.path.join(model_dir, run_id + "_meta.json")
            if not (os.path.isfile(pt) and os.path.isfile(meta)):
                orphan_ids.append(rid)
        if orphan_ids:
            session.execute(delete(ModelScore).where(ModelScore.id.in_(orphan_ids)))
            session.commit()
            removed = len(orphan_ids)
            logger.info("🧹 %s 清理 %d 条模型文件缺失的孤儿评分记录", lottery_type, removed)
    _ORPHAN_PURGE_CACHE[lottery_type] = (now, removed)
    return removed


def get_leaderboard(lottery_type: str, page: int = 1, page_size: int = 10) -> dict:
    """
    返回按综合命中率降序的模型榜单（服务端分页）。
    查询前懒清理模型文件已不存在的孤儿评分，保证榜单项均可实际加载。
    返回 {"leaderboard": 当前页行, "total": 总行数, "page": 页码, "page_size": 每页条数}。
    """
    purge_missing_model_scores(lottery_type)
    page = max(1, page)
    page_size = min(max(page_size, 1), 100)

    with SyncSessionLocal() as session:
        total = session.execute(
            select(func.count()).select_from(ModelScore)
            .where(ModelScore.lottery_type == lottery_type)
        ).scalar_one()
        rows = session.execute(
            select(ModelScore)
            .where(ModelScore.lottery_type == lottery_type)
            .order_by(ModelScore.hit_total.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars().all()
        # 数字型的 hit_total 是「每期平均命中位数」，先折算成比例再算区间，最后换回位数
        digit_positions = len(digit_columns(lottery_type)) if is_digit(lottery_type) else 0

        def _ci(hit_total: float, periods: int) -> dict:
            ratio = (hit_total / digit_positions) if digit_positions else hit_total
            iv = hit_rate_interval(ratio, periods)
            if digit_positions:
                return {
                    "low": round(iv["low"] * digit_positions, 4),
                    "high": round(iv["high"] * digit_positions, 4),
                    "std_err": round(iv["std_err"] * digit_positions, 4),
                    "periods": iv["periods"],
                    "unit": "position",
                }
            return {**{k: round(v, 4) for k, v in iv.items()}, "unit": "ratio"}

        baseline = get_random_baseline(lottery_type)
        # 数字型 hit_total 单位为「命中位数」，基线需换算成位数再比较
        baseline_value = (baseline["expected_hits"] if digit_positions
                          else baseline["total"])

        items = []
        for r in rows:
            ci = _ci(r.hit_total, r.evaluated_periods)
            items.append({
                "model_name": r.model_name,
                "hit_red": round(r.hit_red, 4),
                "hit_blue": round(r.hit_blue, 4),
                "hit_total": round(r.hit_total, 4),
                "hit_total_ci": ci,
                "ci_low": ci["low"],
                "significant": bool(
                    r.evaluated_periods >= 30 and ci["low"] > baseline_value),
                "evaluated_periods": r.evaluated_periods,
                "updated_at": r.updated_at.strftime("%Y-%m-%d %H:%M") if r.updated_at else None,
            })

    return {
        "leaderboard": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "baseline": baseline,
        "significance_note": ("按选号数加权口径与精确随机基线比较；置信下界高于基线且经 "
                              "BH-FDR 校正后才算有效信号，榜单最高分不等于预测能力"),
    }


# 高命中模型缓存：{lottery_type: (timestamp, set_of_model_names)}，1 小时失效
_HIGH_HIT_MODELS_CACHE = {}


def get_high_hit_model_names(lottery_type: str, min_hits: int = 5) -> set:
    """
    返回历史开奖核对中曾达到 min_hits 中及以上的模型名集合（带 .pt 后缀）。

    数据来源：forecast 表与 history 表按 forecast_date = draw_date 匹配，
    逐条计算总命中数（红命中 + 蓝命中），>= min_hits 的模型进入学习池。
    自我学习闭环（P1/P2/P3 与集成预测）只从该集合中筛选学习对象。
    结果缓存 1 小时。
    """
    import time as _time
    cached = _HIGH_HIT_MODELS_CACHE.get(lottery_type)
    if cached and (_time.time() - cached[0] < 3600):
        return cached[1]

    hist_model = history_model(lottery_type)
    fc_model = forecast_model(lottery_type)

    high_hit = set()
    with SyncSessionLocal() as session:
        # 历史开奖：draw_date -> (前段号码, 后段号码)；数字型后段为空
        hist_rows = session.execute(select(hist_model)).scalars().all()
        draw_map = {}
        for h in hist_rows:
            reds, blues = extract_history_numbers(lottery_type, h)
            draw_map[h.draw_date] = (list(reds), list(blues))

        if draw_map:
            # 预测记录：逐条与真实开奖核对
            fc_rows = session.execute(select(fc_model)).scalars().all()
            for f in fc_rows:
                draw = draw_map.get(f.forecast_date)
                if not draw:
                    continue
                draw_reds, draw_blues = draw
                f_reds, f_blues = extract_forecast_numbers(lottery_type, f)
                if is_digit(lottery_type):
                    # 数字型按位比对（位序敏感），命中位数即总命中
                    total_hits = sum(1 for a, b in zip(f_reds, draw_reds) if a == b)
                else:
                    total_hits = len(set(f_reds) & set(draw_reds)) + \
                        len(set(f_blues) & set(draw_blues))
                if total_hits >= min_hits:
                    name = f.model_version
                    if name and not name.endswith('.pt'):
                        name = name + '.pt'
                    if name:
                        high_hit.add(name)

    _HIGH_HIT_MODELS_CACHE[lottery_type] = (_time.time(), high_hit)
    logger.info(f"🎯 {lottery_type} 历史 {min_hits} 中及以上模型数: {len(high_hit)}")
    return high_hit


def get_top_models(lottery_type: str, top_k: int = 5) -> list:
    """
    返回回测命中率最高的 K 个模型名（自我学习反馈入口）。
    仅从历史开奖核对中曾达到高命中闸门（选号型 5 中、数字型 2/3 中）的模型中选取，
    保证自我学习闭环（P1/P2/P3）只学习高命中模型。
    无达标模型时返回空列表，上层机制自动跳过加权/回退随机。
    """
    high_hit = get_high_hit_model_names(lottery_type, min_hits=high_hit_min(lottery_type))
    if not high_hit:
        return []
    with SyncSessionLocal() as session:
        stmt = select(ModelScore).where(
            ModelScore.lottery_type == lottery_type,
            ModelScore.model_name.in_(list(high_hit)),
        ).order_by(ModelScore.hit_total.desc()).limit(top_k)
        rows = session.execute(stmt).scalars().all()
        return [r.model_name for r in rows]


# 困难期次缓存：{lottery_type: (timestamp, set_of_df_rows)}，1 小时失效
_HARD_PERIODS_CACHE = {}


def get_hard_periods(lottery_type: str, top_k: int = 5, n_periods: int = None,
                     threshold: float = 0.3) -> set:
    """
    返回困难期次在 df 中的行号集合（供 trainer 训练时对错误样本加权）。

    困难定义：Top-K 模型在可用期次上的平均综合命中率 < threshold 的期次。
    n_periods 不传时回测所有可用期次（计算量大，但结果缓存 1 小时）。
    每个模型按各自 seq_len 构建窗口，period_hits 按期次 df 行号聚合。
    """
    import time as _time
    cached = _HARD_PERIODS_CACHE.get(lottery_type)
    if cached and (_time.time() - cached[0] < 3600):
        return cached[1]

    cfg = _load_lottery_config(lottery_type)
    load_fn = cfg["load_fn"]
    feature_cols, target_cols = cfg["feature_cols"], cfg["target_cols"]
    num_red, num_blue = cfg["num_red"], cfg["num_blue"]
    red_pick, blue_pick = cfg["red_pick"], cfg["blue_pick"]
    is_digit_game = cfg["family"] == "digit"
    positions = cfg["positions"]

    df = load_fn()
    if df is None or len(df) < 60:
        return set()

    total = len(df)
    feature_dim = len(feature_cols)

    # 从 model_score 表取 Top-K 模型
    top_model_names = get_top_models(lottery_type, top_k=top_k)
    if not top_model_names:
        return set()

    model_dir = os.path.join(settings.MODEL_SAVE_DIR, lottery_type)
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')

    # 收集每个期次的 Top-K 综合命中率
    period_hits = {}  # {df_row: [hit_model_0, ...]}

    for model_name in top_model_names:
        # model_name 形如 "ssq_..._1234567890.pt"，确保带 .pt 后缀
        if not model_name.endswith('.pt'):
            model_name = model_name + '.pt'
        run_id = os.path.splitext(model_name)[0]
        model_path = os.path.join(model_dir, model_name)
        meta_path = os.path.join(model_dir, f"{run_id}_meta.json")
        scaler_path = os.path.join(model_dir, f"{run_id}_scaler.joblib")
        if not (os.path.exists(model_path) and os.path.exists(meta_path)
                and os.path.exists(scaler_path)):
            continue

        model = None
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
            if meta.get("model_type") != "classifier":
                continue
            seq_len = int(meta.get("pred_seq_len", 30))

            # 回测范围：最近 n_periods 期，不传则回测所有可用期次
            if n_periods is None:
                periods = max(1, total - seq_len - 1)
            else:
                periods = max(1, min(n_periods, total - seq_len - 1))

            period_rows = list(range(total - periods, total))
            windows, targets = [], []
            for t in period_rows:
                windows.append(df.values[t - seq_len:t])
                targets.append(df[target_cols].values[t])
            batch = np.array(windows, dtype=np.float32)
            targets = np.array(targets, dtype=np.float32)

            scaler = joblib.load(scaler_path)
            scaled_feats = scaler.transform(
                batch[:, :, :feature_dim].reshape(-1, feature_dim))
            scaled_feats = scaled_feats.reshape(
                batch.shape[0], batch.shape[1], feature_dim)
            batch = np.concatenate([scaled_feats, batch[:, :, feature_dim:]], axis=2)

            model = _build_model(meta, cfg, feature_dim)
            state = torch.load(model_path, map_location='cpu', weights_only=False)
            model.load_state_dict(state)
            model.to(device).eval()

            x = torch.tensor(batch, dtype=torch.float32, device=device)
            with torch.no_grad(), torch.autocast(
                    device_type='cuda', dtype=torch.float16,
                    enabled=device.type == 'cuda'):
                logits = model(x).float().cpu().numpy()
            probs = 1.0 / (1.0 + np.exp(-logits))

            if is_digit_game:
                # 数字型：hit_total 为每期命中位数（0~位数）
                red_hit, _ = _vectorized_digit_hits(probs, targets, positions)
                hit_total = red_hit * positions
            else:
                red_hit, blue_hit = _vectorized_hits(
                    probs, targets, num_red, red_pick, blue_pick)
                hit_total = (red_hit * red_pick + blue_hit * blue_pick) / (red_pick + blue_pick)

            for i, t in enumerate(period_rows):
                period_hits.setdefault(t, []).append(float(hit_total[i]))
        except Exception:
            continue
        finally:
            del model
            if device.type == 'cuda':
                torch.cuda.empty_cache()

    # 每期 Top-K 平均命中率 < threshold 标记为困难（数字型按位数折算阈值）
    hard_threshold = threshold * positions if is_digit_game else threshold
    hard_periods = set()
    for t, hits in period_hits.items():
        if hits and (sum(hits) / len(hits)) < hard_threshold:
            hard_periods.add(t)

    _HARD_PERIODS_CACHE[lottery_type] = (_time.time(), hard_periods)
    if device.type == 'cuda':
        torch.cuda.empty_cache()
    return hard_periods


# 高命中率超参区间缓存：{lottery_type: (timestamp, params_dict)}
_TOP_HYPERPARAMS_CACHE = {}


def get_top_hyperparams(lottery_type: str, top_k: int = 20) -> dict:
    """
    统计高命中率模型的超参分布，供新训练偏向采样（P2 超参元学习）。

    返回：
        {
            "epochs_range": (low, high),   # 中位数 ± 20%（整数边界）
            "batch_sizes": [bs1, bs2],     # 频次最高的前 2 个
            "lr_log_range": (low, high),   # 10^(对数均值±0.5)
        }
    无 Top-K 模型或 meta 缺失时返回空 dict，调用方应回退到全随机。
    结果缓存 1 小时。
    """
    import math as _math
    import statistics
    import time as _time
    from collections import Counter

    cached = _TOP_HYPERPARAMS_CACHE.get(lottery_type)
    if cached and (_time.time() - cached[0] < 3600):
        return cached[1]

    top_model_names = get_top_models(lottery_type, top_k=top_k)
    if not top_model_names:
        return {}

    model_dir = os.path.join(settings.MODEL_SAVE_DIR, lottery_type)
    epochs_list, batch_sizes_list, lr_logs = [], [], []
    for model_name in top_model_names:
        if not model_name.endswith('.pt'):
            model_name = model_name + '.pt'
        run_id = os.path.splitext(model_name)[0]
        meta_path = os.path.join(model_dir, f"{run_id}_meta.json")
        if not os.path.exists(meta_path):
            continue
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
            ep = int(meta.get("epochs", 0))
            bs = int(meta.get("batch_size", 0))
            lr = float(meta.get("learning_rate", 0))
            if ep > 0 and bs > 0 and lr > 0:
                epochs_list.append(ep)
                batch_sizes_list.append(bs)
                lr_logs.append(_math.log10(lr))
        except Exception:
            continue

    if not epochs_list:
        return {}

    # epochs：中位数 ± 20%，整数边界
    ep_median = statistics.median(epochs_list)
    ep_low = max(1, int(ep_median * 0.8))
    ep_high = int(ep_median * 1.2)
    if ep_low > ep_high:
        ep_low, ep_high = ep_high, ep_low

    # batch_size：频次最高的前 2 个
    bs_top = [bs for bs, _ in Counter(batch_sizes_list).most_common(2)]

    # lr：对数空间均值 ± 0.5
    lr_mean = statistics.mean(lr_logs)
    lr_low = 10 ** (lr_mean - 0.5)
    lr_high = 10 ** (lr_mean + 0.5)
    if lr_low > lr_high:
        lr_low, lr_high = lr_high, lr_low

    result = {
        "epochs_range": (ep_low, ep_high),
        "batch_sizes": bs_top,
        "lr_log_range": (lr_low, lr_high),
    }
    _TOP_HYPERPARAMS_CACHE[lottery_type] = (_time.time(), result)
    return result


def sample_recommended_params(lottery_type: str) -> dict | None:
    """
    从高命中率模型的超参区间中采样一组具体训练参数（P2 超参元学习）。
    复用 get_top_hyperparams 的缓存结果。
    无 Top-K 模型数据时返回 None，调用方回退到请求默认值。
    """
    import math
    import random

    hp = get_top_hyperparams(lottery_type)
    if not hp:
        return None

    # epochs: 从中位区间均匀采样
    ep_low, ep_high = hp["epochs_range"]
    epochs = random.randint(min(ep_low, ep_high), max(ep_low, ep_high))

    # batch_size: 从频次最高的候选中随机选
    batch_size = random.choice(hp["batch_sizes"])

    # learning_rate: 对数空间均匀采样
    lr_low, lr_high = hp["lr_log_range"]
    learning_rate = 10 ** random.uniform(
        math.log10(lr_low), math.log10(lr_high))

    return {
        "epochs": epochs,
        "batch_size": batch_size,
        "learning_rate": round(learning_rate, 8),
    }


# 弱点号码缓存：{lottery_type: (timestamp, {"red": set, "blue": set})}，1 小时失效
_WEAK_NUMBERS_CACHE = {}


def get_weak_numbers(lottery_type: str, top_k: int = 5, n_periods: int = 50,
                     threshold: float = 0.7) -> dict:
    """
    返回经常被漏掉的号码集合（供 trainer 训练时对这些号码 loss 加权，P3 弱点强化）。

    弱点定义：真实出现该号码的期次中，Top-K 模型漏掉的比例 > threshold。
    返回 {"red": set(号码索引), "blue": set(号码索引)}（0-based 索引）。
    无 Top-K 模型时返回空集合。结果缓存 1 小时。
    """
    import time as _time
    cached = _WEAK_NUMBERS_CACHE.get(lottery_type)
    if cached and (_time.time() - cached[0] < 3600):
        return cached[1]

    cfg = _load_lottery_config(lottery_type)
    load_fn = cfg["load_fn"]
    feature_cols, target_cols = cfg["feature_cols"], cfg["target_cols"]
    num_red, num_blue = cfg["num_red"], cfg["num_blue"]
    red_pick, blue_pick = cfg["red_pick"], cfg["blue_pick"]
    is_digit_game = cfg["family"] == "digit"
    positions = cfg["positions"]

    df = load_fn()
    if df is None or len(df) < 60:
        return {"red": set(), "blue": set()}

    total = len(df)
    feature_dim = len(feature_cols)

    top_model_names = get_top_models(lottery_type, top_k=top_k)
    if not top_model_names:
        return {"red": set(), "blue": set()}

    model_dir = os.path.join(settings.MODEL_SAVE_DIR, lottery_type)
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')

    # miss[n] = 该号码被漏掉的总次数（跨所有模型和期次）
    red_miss = np.zeros(num_red, dtype=np.float32)
    blue_miss = np.zeros(num_blue, dtype=np.float32)
    # appear[n] = 该号码在真实开奖中出现的次数（所有期次，不乘 K）
    red_appear = np.zeros(num_red, dtype=np.float32)
    blue_appear = np.zeros(num_blue, dtype=np.float32)
    K = 0  # 实际参与统计的模型数

    for model_name in top_model_names:
        if not model_name.endswith('.pt'):
            model_name = model_name + '.pt'
        run_id = os.path.splitext(model_name)[0]
        model_path = os.path.join(model_dir, model_name)
        meta_path = os.path.join(model_dir, f"{run_id}_meta.json")
        scaler_path = os.path.join(model_dir, f"{run_id}_scaler.joblib")
        if not (os.path.exists(model_path) and os.path.exists(meta_path)
                and os.path.exists(scaler_path)):
            continue

        model = None
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
            if meta.get("model_type") != "classifier":
                continue
            seq_len = int(meta.get("pred_seq_len", 30))
            periods = max(1, min(n_periods, total - seq_len - 1))

            period_rows = list(range(total - periods, total))
            windows, targets = [], []
            for t in period_rows:
                windows.append(df.values[t - seq_len:t])
                targets.append(df[target_cols].values[t])
            batch = np.array(windows, dtype=np.float32)
            targets = np.array(targets, dtype=np.float32)

            scaler = joblib.load(scaler_path)
            scaled_feats = scaler.transform(
                batch[:, :, :feature_dim].reshape(-1, feature_dim))
            scaled_feats = scaled_feats.reshape(
                batch.shape[0], batch.shape[1], feature_dim)
            batch = np.concatenate([scaled_feats, batch[:, :, feature_dim:]], axis=2)

            model = _build_model(meta, cfg, feature_dim)
            state = torch.load(model_path, map_location='cpu', weights_only=False)
            model.load_state_dict(state)
            model.to(device).eval()

            x = torch.tensor(batch, dtype=torch.float32, device=device)
            with torch.no_grad(), torch.autocast(
                    device_type='cuda', dtype=torch.float16,
                    enabled=device.type == 'cuda'):
                logits = model(x).float().cpu().numpy()
            probs = 1.0 / (1.0 + np.exp(-logits))

            if is_digit_game:
                # 数字型：每位 argmax 得到预测数字，再展开成 one-hot 参与漏号统计
                n_batch = probs.shape[0]
                pred_idx = probs.reshape(n_batch, positions, DIGIT_RANGE).argmax(axis=2)
                pred_oh = np.zeros((n_batch, positions, DIGIT_RANGE), dtype=np.float32)
                np.put_along_axis(pred_oh, pred_idx[:, :, None], 1.0, axis=2)
                pred_red_oh = pred_oh.reshape(n_batch, num_red)
                pred_blue_oh = np.zeros((n_batch, 0), dtype=np.float32)
            else:
                # 预测的 Top-K 号码 one-hot
                red_probs = probs[:, :num_red]
                blue_probs = probs[:, num_red:]
                pred_red_idx = np.argsort(-red_probs, axis=1)[:, :red_pick]
                pred_blue_idx = np.argsort(-blue_probs, axis=1)[:, :blue_pick]
                pred_red_oh = np.zeros_like(red_probs, dtype=np.float32)
                pred_blue_oh = np.zeros_like(blue_probs, dtype=np.float32)
                np.put_along_axis(pred_red_oh, pred_red_idx, 1.0, axis=1)
                np.put_along_axis(pred_blue_oh, pred_blue_idx, 1.0, axis=1)

            true_red = targets[:, :num_red]
            true_blue = targets[:, num_red:]

            # 漏球：真实出现但未预测
            red_miss += (true_red * (1 - pred_red_oh)).sum(axis=0)
            blue_miss += (true_blue * (1 - pred_blue_oh)).sum(axis=0)
            # appear 只累加一次（真实开奖固定，每模型相同）
            if K == 0:
                red_appear += true_red.sum(axis=0)
                blue_appear += true_blue.sum(axis=0)
            K += 1
        except Exception:
            continue
        finally:
            del model
            if device.type == 'cuda':
                torch.cuda.empty_cache()

    if K == 0:
        return {"red": set(), "blue": set()}

    # 漏球率 = miss / (appear * K)
    red_miss_rate = red_miss / np.clip(red_appear * K, 1, None)
    blue_miss_rate = blue_miss / np.clip(blue_appear * K, 1, None)

    red_weak = set(np.where(red_miss_rate > threshold)[0].tolist())
    blue_weak = set(np.where(blue_miss_rate > threshold)[0].tolist())

    result = {"red": red_weak, "blue": blue_weak}
    _WEAK_NUMBERS_CACHE[lottery_type] = (_time.time(), result)
    if device.type == 'cuda':
        torch.cuda.empty_cache()
    return result

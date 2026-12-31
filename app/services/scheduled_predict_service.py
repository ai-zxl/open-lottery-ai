# -*- coding: utf-8 -*-
"""
定时一键预测：在停售前自动跑完「回测评分 → 本期模型批量预测 → 集成预测」。

与前端「一键智能预测」等价，区别是使用**本期训练的全部模型**（最近一期开奖后训练的），
而不是浏览器里手动勾选的模型。

调度方式：随 FastAPI 进程启动一个轻量 asyncio 循环，到点触发；
不走 Celery 队列，避免排在长时间训练任务后面错过停售时间。
"""
import asyncio
import logging
from datetime import date, datetime

from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.services.analysis_service import get_target_draw_date
from app.services.game_registry import (
    all_lottery_types, forecast_model, is_supported, scheduled_time,
)
from app.services.model_registry import list_current_period_models

logger = logging.getLogger(__name__)

# 最近一次运行结果（供状态查询）
LAST_RUN = {}


def _schedule_of(lottery_type: str):
    """返回该彩种的(小时, 分钟)计划时间"""
    return scheduled_time(lottery_type)


def _forecast_model(lottery_type: str):
    return forecast_model(lottery_type)


async def _count_existing_forecasts(lottery_type: str, target_date: date, model_names: list) -> int:
    """统计目标开奖日下、这批模型已生成的预测条数"""
    if not model_names:
        return 0
    model = _forecast_model(lottery_type)
    async with AsyncSessionLocal() as db:
        return (await db.execute(
            select(func.count(model.id)).where(
                model.forecast_date == target_date,
                model.model_version.in_(model_names),
            )
        )).scalar() or 0


async def run_scheduled_prediction(
    lottery_type: str,
    *,
    force: bool = False,
    run_backtest: bool = None,
    max_workers: int = 4,
) -> dict:
    """
    执行一次自动一键预测。

    Args:
        lottery_type: ssq | dlt | fc3d | pl3 | pl5
        force: True 时忽略「本期已生成」跳过逻辑，强制重跑
        run_backtest: None 取配置；True 先刷新回测评分（已评分的模型会跳过，通常很快）
        max_workers: 并行推理线程数
    """
    if not is_supported(lottery_type):
        raise ValueError(f"未知彩种: {lottery_type}")

    run_backtest = settings.SCHEDULED_PREDICT_RUN_BACKTEST if run_backtest is None else run_backtest
    started_at = datetime.now()
    summary = {
        "lottery_type": lottery_type,
        "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "skipped": False,
        "backtest_ok": None,
        "models_total": 0,
        "success_count": 0,
        "failed_count": 0,
        "forecast_date": None,
        "fushi": None,
        "ensemble": None,
    }

    # ---------- 1. 本期模型清单 ----------
    registry = await list_current_period_models(lottery_type)
    model_names = registry["models"]
    summary["models_total"] = len(model_names)
    summary["period"] = registry["period"]

    if not model_names:
        summary["skipped"] = True
        summary["reason"] = "本期无可用模型（最近一期开奖后没有新训练模型）"
        LAST_RUN[lottery_type] = summary
        return summary

    target_date = get_target_draw_date(lottery_type)
    summary["forecast_date"] = target_date.strftime("%Y-%m-%d") if target_date else None

    # ---------- 2. 幂等闸门：当天已生成过就跳过 ----------
    if not force and settings.SCHEDULED_PREDICT_SKIP_IF_EXISTS and target_date:
        existing = await _count_existing_forecasts(lottery_type, target_date, model_names)
        threshold = max(1, int(len(model_names) * 0.8))
        if existing >= threshold:
            summary["skipped"] = True
            summary["reason"] = (
                f"目标开奖日 {summary['forecast_date']} 已有 {existing} 条本期预测"
                f"（阈值 {threshold}），跳过自动预测"
            )
            LAST_RUN[lottery_type] = summary
            return summary

    # ---------- 3. 回测评分刷新（失败不阻塞预测） ----------
    if run_backtest:
        try:
            from app.services.backtest_service import backtest_all_models
            bt = await asyncio.to_thread(backtest_all_models, lottery_type)
            summary["backtest_ok"] = True
            summary["backtest"] = {"total": bt.get("total"), "scored": bt.get("scored")}
        except Exception as e:  # noqa: BLE001
            summary["backtest_ok"] = False
            summary["backtest_error"] = f"{type(e).__name__}: {e}"
            logger.warning("定时预测回测失败（%s），继续预测：%s", lottery_type, e)

    # ---------- 4. 批量预测（内部自动入库；选号型同步生成复式方案，数字型自动跳过） ----------
    try:
        from app.services.predictor import get_predictions_batch
        batch = await get_predictions_batch(lottery_type, model_names, max_workers=max_workers)
        summary["success_count"] = batch.get("success_count", 0)
        summary["failed_count"] = batch.get("failed_count", 0)
        summary["forecast_date"] = batch.get("forecast_date") or summary["forecast_date"]
    except Exception as e:  # noqa: BLE001
        summary["error"] = f"{type(e).__name__}: {e}"
        summary["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        LAST_RUN[lottery_type] = summary
        logger.exception("定时预测失败：%s", lottery_type)
        return summary

    # ---------- 5. 集成预测（依赖回测评分；失败不影响主流程） ----------
    try:
        from app.services.ensemble_service import ensemble_predict
        ens = await ensemble_predict(lottery_type)
        summary["ensemble"] = {
            "red": ens.get("red"), "blue": ens.get("blue"),
            "top_k": len(ens.get("members", []) or []),
        } if isinstance(ens, dict) else None
    except Exception as e:  # noqa: BLE001
        summary["ensemble_error"] = f"{type(e).__name__}: {e}"
        logger.warning("定时集成预测失败（%s）：%s", lottery_type, e)

    # 复式方案由批量预测内部生成（数字型彩种无复式，计数为 0），这里只读取生成结果供日志/状态展示
    try:
        from app.models.hit_analysis import HitAnalysis
        async with AsyncSessionLocal() as db:
            n = (await db.execute(
                select(func.count(HitAnalysis.id)).where(
                    HitAnalysis.lottery_type == lottery_type,
                    HitAnalysis.forecast_date == target_date,
                )
            )).scalar() or 0
        summary["fushi"] = {"plans": n}
    except Exception:  # noqa: BLE001
        pass

    summary["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    summary["elapsed_seconds"] = round((datetime.now() - started_at).total_seconds(), 1)
    LAST_RUN[lottery_type] = summary
    logger.info("定时预测完成：%s", summary)
    return summary


async def _run_guarded(lottery_type: str):
    """调度器调用入口：吞掉异常，避免单个彩种失败拖垮循环"""
    try:
        await run_scheduled_prediction(lottery_type)
    except Exception:  # noqa: BLE001
        logger.exception("定时预测异常：%s", lottery_type)


async def daily_scheduler_loop():
    """
    每日调度循环：到点触发一次（当天只触发一次）。

    服务在计划时间之后启动时会补跑一次（幂等闸门会阻止重复生成），
    避免因重启错过当天的自动预测。
    """
    if not settings.SCHEDULED_PREDICT_ENABLED:
        logger.info("定时预测已关闭（SCHEDULED_PREDICT_ENABLED=false）")
        return

    last_run_date = {}
    schedule_text = " / ".join(
        f"{lt} {_schedule_of(lt)[0]:02d}:{_schedule_of(lt)[1]:02d}"
        for lt in all_lottery_types())
    logger.info("⏰ 定时预测已启动：%s（Asia/Shanghai）", schedule_text)
    while True:
        now = datetime.now()
        for lt in all_lottery_types():
            hour, minute = _schedule_of(lt)
            scheduled = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if now >= scheduled and last_run_date.get(lt) != now.date():
                last_run_date[lt] = now.date()
                asyncio.create_task(_run_guarded(lt))
                logger.info("⏰ 触发定时预测：%s", lt)
        await asyncio.sleep(30)

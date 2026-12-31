# -*- coding: utf-8 -*-
"""
模型清单注册表：统一「本期模型」判定逻辑。

本期 = 最近一期开奖日次日 00:00 之后训练的模型。
开奖日白天训练时开奖号码尚未产生，用的是上一期数据，不计入本期。

预测页（/models/list）与定时预测任务共用这一份判定，避免两处口径漂移。
"""
import glob
import os
from datetime import datetime, time as dtime, timedelta

from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.services.analysis_service import get_target_draw_date
from app.services.game_registry import history_model


def train_ts_of(filename: str):
    """
    从模型文件名末尾提取训练 Unix 时间戳。
    如 ssq_epochs50_bs64_seq100_lr0_00005_1757300000.pt → 1757300000。
    解析失败返回 None（早期/异常命名的文件）。
    """
    base = os.path.basename(filename)
    if not base.endswith('.pt'):
        return None
    tail = base[:-3].rsplit('_', 1)[-1]
    try:
        return int(tail)
    except ValueError:
        return None


async def get_last_draw_date(lottery_type: str):
    """查询历史表中最近一期已开奖日期（本期时间窗的起点）"""
    model = history_model(lottery_type)
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(func.max(model.draw_date)))).scalar()


async def list_current_period_models(lottery_type: str) -> dict:
    """
    返回本期可用模型清单。

    Returns:
        {
          "models": [模型文件名...],      # 已按文件名排序
          "period": {
              "lottery_type", "last_draw_date", "target_draw_date",
              "total_all", "total"
          }
        }
    """
    sub_dir = os.path.join(settings.MODEL_SAVE_DIR, lottery_type)
    last_draw = await get_last_draw_date(lottery_type)
    target_draw = get_target_draw_date(lottery_type)

    period_info = {
        "lottery_type": lottery_type,
        "last_draw_date": last_draw.strftime("%Y-%m-%d") if last_draw else None,
        "target_draw_date": target_draw.strftime("%Y-%m-%d") if target_draw else None,
        "total_all": 0,
        "total": 0,
    }
    if not os.path.exists(sub_dir):
        return {"models": [], "period": period_info}

    pt_files = glob.glob(os.path.join(sub_dir, "*.pt"))
    models = []

    if last_draw is not None:
        # 时间窗起点 = 最近一期开奖日 + 1 天 00:00
        period_start_ts = int(datetime.combine(
            last_draw + timedelta(days=1), dtime.min
        ).timestamp())
        for f in pt_files:
            name = os.path.basename(f)
            if name.endswith('_final.pt'):
                continue
            period_info["total_all"] += 1
            ts = train_ts_of(name)
            if ts is None:
                continue  # 无时间戳无法判定是否本期
            if ts >= period_start_ts:
                models.append(name)
    else:
        # 历史表为空无法界定本期，退回全部普通模型
        for f in pt_files:
            name = os.path.basename(f)
            if not name.endswith('_final.pt'):
                models.append(name)
        period_info["total_all"] = len(models)

    period_info["total"] = len(models)
    return {"models": sorted(models), "period": period_info}

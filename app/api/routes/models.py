# -*- coding: utf-8 -*-
"""
模型管理接口：列出已训练模型、下载模型文件。

模型保存时文件名末尾带训练 Unix 时间戳（trainer.py 生成 run_id），
本期过滤即基于该时间戳：只返回最近一期已开奖之后训练的模型，
旧期模型（训练数据缺少最近开奖）不再返回给预测页。
"""
import glob
import os

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.core.config import settings
from app.services.game_registry import all_lottery_types, is_supported
from app.services.model_registry import list_current_period_models

router = APIRouter(prefix="/models", tags=["Models"])


@router.get("/list")
async def list_models(
    lottery_type: str = Query(None, description="彩种 ssq/dlt/fc3d/pl3/pl5，配合 current_period 使用"),
    current_period: bool = Query(False, description="仅返回本期（最近一期开奖后训练）的模型"),
):
    """
    列出已保存的模型文件。
    - 不带参数：兼容旧调用（仪表盘），返回全部彩种的 .pt + scaler 文件。
    - lottery_type + current_period=true：预测页专用，只返回本期模型——
      文件名训练时间戳 >= 最近一期已开奖日 00:00 的 .pt（不含 _final 与 scaler）。
    """
    base_dir = settings.MODEL_SAVE_DIR

    if not current_period or not is_supported(lottery_type):
        # ---------- 旧行为：返回全部文件 ----------
        if not os.path.exists(base_dir):
            return {"models": []}
        all_models = []
        for lt in all_lottery_types():
            sub_dir = os.path.join(base_dir, lt)
            if os.path.exists(sub_dir):
                pt_files = glob.glob(os.path.join(sub_dir, "*.pt"))
                scaler_files = glob.glob(os.path.join(sub_dir, "*_scaler.joblib"))
                for f in pt_files + scaler_files:
                    all_models.append(os.path.basename(f))
        return {"models": sorted(all_models)}

    # ---------- 本期过滤模式（预测页） ----------
    return await list_current_period_models(lottery_type)


@router.get("/download/{model_name}")
async def download_model(model_name: str):
    """下载指定的模型文件，自动搜索 ssq 和 dlt 子目录"""
    # 防止路径遍历攻击
    if ".." in model_name or "/" in model_name or "\\" in model_name:
        raise HTTPException(400, "Invalid file name")

    base_dir = settings.MODEL_SAVE_DIR
    # 尝试在各彩种子目录中查找
    for lottery_type in all_lottery_types():
        sub_dir = os.path.join(base_dir, lottery_type)
        model_path = os.path.join(sub_dir, model_name)
        if os.path.exists(model_path):
            return FileResponse(model_path, filename=model_name)

    raise HTTPException(404, "Model not found")

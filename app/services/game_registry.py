# -*- coding: utf-8 -*-
"""
彩种注册表：集中管理全部彩种的规则、数据表与 ORM 映射。

项目最初只有双色球(ssq)/大乐透(dlt)两种「选号型」彩种，新增福彩3D(fc3d)、
排列三(pl3)、排列五(pl5)三种「数字型」彩种后，凡是需要按彩种分支的地方
（数据加载、训练、预测、回测、调度、路由校验）统一从这里取配置，
避免彩种白名单散落在各个 service 里导致漏改。

两类彩种的区别：
- 选号型(numeric)：从 1~N 中选 K 个不重复号码，模型输出 multi-hot 概率
- 数字型(digit)：每位独立取 0~9，模型输出「位数 × 10」个位置分类概率
"""
import importlib

from app.core.config import settings

# 彩种大类
FAMILY_NUMERIC = "numeric"
FAMILY_DIGIT = "digit"

# 数字型彩种的每位取值范围（0~9）
DIGIT_RANGE = 10

# 历史开奖核对的高命中闸门：数字型彩种最多只能命中「位数」个，不能沿用选号型的 5 中
DIGIT_MIN_HITS = {"fc3d": 2, "pl3": 2, "pl5": 3}
NUMERIC_MIN_HITS = 5

# 彩种静态配置
GAMES = {
    "ssq": {
        "code": "ssq",
        "name": "双色球",
        "family": FAMILY_NUMERIC,
        "draw_days": [2, 4, 7],
        "draw_count": 3,
        "history_model": "app.models.ssq_history:SSQHistory",
        "forecast_model": "app.models.ssq_forecast:SSQForecast",
        "all_table": "ssq_all",
        "positions": 0,
        "digit_columns": [],
        "position_names": [],
        "red_count": 6,
        "blue_count": 1,
        "red_max": 33,
        "blue_max": 16,
        "schedule": ("SCHEDULED_PREDICT_SSQ_HOUR", "SCHEDULED_PREDICT_SSQ_MINUTE"),
    },
    "dlt": {
        "code": "dlt",
        "name": "大乐透",
        "family": FAMILY_NUMERIC,
        "draw_days": [1, 3, 6],
        "draw_count": 3,
        "history_model": "app.models.dlt_history:DLTHistory",
        "forecast_model": "app.models.dlt_forecast:DLTForecast",
        "all_table": "dlt_all",
        "positions": 0,
        "digit_columns": [],
        "position_names": [],
        "red_count": 5,
        "blue_count": 2,
        "red_max": 35,
        "blue_max": 12,
        "schedule": ("SCHEDULED_PREDICT_DLT_HOUR", "SCHEDULED_PREDICT_DLT_MINUTE"),
    },
    "fc3d": {
        "code": "fc3d",
        "name": "福彩3D",
        "family": FAMILY_DIGIT,
        "draw_days": [1, 2, 3, 4, 5, 6, 7],
        "draw_count": 7,
        "history_model": "app.models.fc3d_history:Fc3dHistory",
        "forecast_model": "app.models.fc3d_forecast:Fc3dForecast",
        "all_table": "fc3d_all",
        "positions": 3,
        "digit_columns": ["digit_one", "digit_two", "digit_three"],
        "position_names": ["百位", "十位", "个位"],
        "red_count": 3,
        "blue_count": 0,
        "red_max": DIGIT_RANGE - 1,
        "blue_max": 0,
        "schedule": ("SCHEDULED_PREDICT_FC3D_HOUR", "SCHEDULED_PREDICT_FC3D_MINUTE"),
    },
    "pl3": {
        "code": "pl3",
        "name": "排列三",
        "family": FAMILY_DIGIT,
        "draw_days": [1, 2, 3, 4, 5, 6, 7],
        "draw_count": 7,
        "history_model": "app.models.pl3_history:Pl3History",
        "forecast_model": "app.models.pl3_forecast:Pl3Forecast",
        "all_table": "pl3_all",
        "positions": 3,
        "digit_columns": ["digit_one", "digit_two", "digit_three"],
        "position_names": ["百位", "十位", "个位"],
        "red_count": 3,
        "blue_count": 0,
        "red_max": DIGIT_RANGE - 1,
        "blue_max": 0,
        "schedule": ("SCHEDULED_PREDICT_PL3_HOUR", "SCHEDULED_PREDICT_PL3_MINUTE"),
    },
    "pl5": {
        "code": "pl5",
        "name": "排列五",
        "family": FAMILY_DIGIT,
        "draw_days": [1, 2, 3, 4, 5, 6, 7],
        "draw_count": 7,
        "history_model": "app.models.pl5_history:Pl5History",
        "forecast_model": "app.models.pl5_forecast:Pl5Forecast",
        "all_table": "pl5_all",
        "positions": 5,
        "digit_columns": ["digit_one", "digit_two", "digit_three", "digit_four", "digit_five"],
        "position_names": ["万位", "千位", "百位", "十位", "个位"],
        "red_count": 5,
        "blue_count": 0,
        "red_max": DIGIT_RANGE - 1,
        "blue_max": 0,
        "schedule": ("SCHEDULED_PREDICT_PL5_HOUR", "SCHEDULED_PREDICT_PL5_MINUTE"),
    },
}


def all_lottery_types() -> list:
    """全部彩种代码（顺序与前端展示一致）"""
    return ["ssq", "dlt", "fc3d", "pl3", "pl5"]


def is_supported(lottery_type: str) -> bool:
    """是否为已支持彩种"""
    return lottery_type in GAMES


def is_digit(lottery_type: str) -> bool:
    """是否为数字型彩种（福彩3D/排列三/排列五）"""
    game = GAMES.get(lottery_type)
    return bool(game) and game["family"] == FAMILY_DIGIT


def get_game(lottery_type: str) -> dict:
    """取彩种配置，未知彩种抛 ValueError（路由层转 400）"""
    game = GAMES.get(lottery_type)
    if game is None:
        raise ValueError(f"未知彩种: {lottery_type}")
    return game


def load_model_class(lottery_type: str, key: str):
    """
    按注册表中的「模块:类名」惰性导入 ORM 类。

    惰性导入是为了避免 game_registry ←→ models 的循环依赖
    （models 依赖 database，database 不依赖 registry，但 registry 若顶层导入
    models 会让所有 service 在导入期强依赖 ORM，得不偿失）。
    """
    path = get_game(lottery_type)[key]
    module_name, class_name = path.split(":")
    module = importlib.import_module(module_name)
    return getattr(module, class_name)


def history_model(lottery_type: str):
    """历史开奖 ORM 类"""
    return load_model_class(lottery_type, "history_model")


def forecast_model(lottery_type: str):
    """预测结果 ORM 类"""
    return load_model_class(lottery_type, "forecast_model")


def digit_columns(lottery_type: str) -> list:
    """数字型彩种的号码列（按位置顺序，如 digit_one/digit_two/...）"""
    return list(get_game(lottery_type)["digit_columns"])


def position_names(lottery_type: str) -> list:
    """数字型彩种的位置名称（如 百位/十位/个位）"""
    return list(get_game(lottery_type)["position_names"])


def high_hit_min(lottery_type: str) -> int:
    """历史开奖核对的高命中闸门（选号型 5 中，数字型按位数取 2/2/3 中）"""
    if is_digit(lottery_type):
        return DIGIT_MIN_HITS.get(lottery_type, 2)
    return NUMERIC_MIN_HITS


def scheduled_time(lottery_type: str):
    """定时一键预测的计划时间 (小时, 分钟)，配置缺失时回退 17:30"""
    hour_key, minute_key = get_game(lottery_type)["schedule"]
    return (
        int(getattr(settings, hour_key, 17)),
        int(getattr(settings, minute_key, 30)),
    )

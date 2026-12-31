# -*- coding: utf-8 -*-
"""
Celery 队列深度闸门与调度互斥锁。

所有任务提交入口（API /train/start、/train/evolve、batch_train_seqlen.py）统一走这里，
防止「无限循环提交」与「Beat 定时进化」把 Redis 队列堆到数百上千条，
导致新任务长时间排队、GPU 长时间满载以及模型/显存资源被无意义消耗。
"""
import logging
from urllib.parse import urlparse

import redis

from .config import settings

logger = logging.getLogger(__name__)


def _broker_redis():
    """按 CELERY_BROKER_URL 连接 broker 所在 Redis 库"""
    url = urlparse(settings.CELERY_BROKER_URL)
    return redis.Redis(
        host=url.hostname or "localhost",
        port=url.port or 6379,
        password=url.password or None,
        db=int((url.path or "/0").lstrip("/") or 0),
        socket_connect_timeout=2,
        socket_timeout=2,
    )


def get_queue_length(queue: str = "celery") -> int:
    """当前待执行任务数；Redis 异常时返回 -1"""
    try:
        return int(_broker_redis().llen(queue))
    except Exception as exc:
        logger.warning("读取 Celery 队列 %s 长度失败: %s", queue, exc)
        return -1


def check_queue_capacity(queue: str = "celery", limit: int = None, label: str = "训练") -> tuple:
    """
    检查是否允许提交新任务。
    返回 (allowed: bool, current: int, limit: int, message: str)。
    Redis 不可用时放行，避免监控故障连带阻断训练。
    """
    limit = max(1, int(limit if limit is not None else settings.TRAIN_QUEUE_MAX))
    if not settings.TRAIN_QUEUE_CHECK_ENABLED:
        return True, -1, limit, ""
    current = get_queue_length(queue)
    if current < 0:
        return True, current, limit, ""
    if current >= limit:
        msg = (f"{label}队列已满（当前 {current} / 上限 {limit}），"
               "请等待 Worker 消化或清理积压队列后再提交")
        return False, current, limit, msg
    return True, current, limit, ""


def check_backtest_capacity() -> tuple:
    """回测独立队列闸门，不受训练任务积压影响"""
    return check_queue_capacity(
        queue="backtest",
        limit=settings.BACKTEST_QUEUE_MAX,
        label="回测",
    )


def acquire_lock(name: str, ttl: int = 600) -> bool:
    """
    获取调度互斥锁（Redis SET NX EX）。
    用于避免 Beat 与 API 内嵌调度在同一彩种上并发触发进化/预测。
    """
    key = f"lottery:scheduler_lock:{name}"
    try:
        return bool(_broker_redis().set(key, "1", ex=max(1, ttl), nx=True))
    except Exception as exc:
        logger.warning("获取调度锁 %s 失败: %s", name, exc)
        return True  # 锁服务不可用时退化为无锁，不阻断主流程


def release_lock(name: str) -> None:
    """释放调度互斥锁"""
    try:
        _broker_redis().delete(f"lottery:scheduler_lock:{name}")
    except Exception as exc:
        logger.warning("释放调度锁 %s 失败: %s", name, exc)

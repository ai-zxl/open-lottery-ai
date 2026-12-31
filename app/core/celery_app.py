# -*- coding: utf-8 -*-
"""
Celery 应用配置。broker 与结果后端均由配置注入，二者统一使用 Redis，
减少一个需要单独维护的中间件。

Redis 作为 broker 的两个关键约束：
- visibility_timeout 必须大于最长任务的 time_limit，否则任务还在执行时
  消息会被重新投递给其他 worker，导致同一任务被重复执行；
  本项目自我进化任务 time_limit=86400s，因此取 90000s。
- 队列不持久化到磁盘时 Redis 重启会丢排队任务，部署时需开启 AOF。
"""
from celery import Celery
from celery.schedules import crontab

from .config import settings
from app.services.game_registry import all_lottery_types

celery_app = Celery(
    "lottery_worker",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.tasks.training_jobs", "app.tasks.evolution_jobs"]
)

# ---------- 自我进化闭环定时调度（Celery Beat） ----------
# 每日定时触发；任务内部有「新数据闸门」，无新数据会自动跳过，避免空跑。
# 各彩种按 SELF_EVOLVE_STAGGER_MINUTES 错峰投递：同一时刻集中投递会让单进程 worker
# 串行排队，后面的彩种容易拖到第二天。
_beat_schedule = {}
if settings.SELF_EVOLVE_ENABLED:
    # 全部彩种（含数字型）共用一个随机参数批量训练 + 回测 + 集成流程
    for idx, lt in enumerate(all_lottery_types()):
        offset = idx * max(1, settings.SELF_EVOLVE_STAGGER_MINUTES)
        total_minute = settings.SELF_EVOLVE_MINUTE + offset
        hour = (settings.SELF_EVOLVE_HOUR + total_minute // 60) % 24
        minute = total_minute % 60
        _beat_schedule[f"self-evolve-{lt}"] = {
            "task": "app.tasks.evolution_jobs.run_self_evolution",
            "schedule": crontab(hour=hour, minute=minute),
            "args": (lt,),
        }

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_track_started=True,
    task_time_limit=7200,          # 2 小时硬超时
    task_soft_time_limit=6900,     # 软超时（提前 5 分钟）
    worker_concurrency=settings.CELERY_WORKER_CONCURRENCY,  # worker 并发进程数
    worker_prefetch_multiplier=1,  # 训练任务重，避免一个 worker 预取过多任务堆积
    task_acks_late=True,           # 任务执行完成后才 ack，worker 崩溃可重投
    timezone="Asia/Shanghai",      # Beat crontab 按本地时区解析
    beat_schedule=_beat_schedule,
    # Redis broker 专用配置
    broker_connection_retry_on_startup=True,   # Redis 晚于 worker 启动时自动重连
    broker_transport_options={
        "visibility_timeout": 90000,           # > 自我进化任务 time_limit(86400)
        "socket_keepalive": True,              # 断网后及时感知连接失效
    },
)

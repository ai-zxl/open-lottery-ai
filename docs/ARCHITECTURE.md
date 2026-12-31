# 系统架构

本文描述 Open-Lottery-AI 的分层结构、模块边界、数据流、存储与缓存、并发控制、任务调度及部署拓扑。

## 目录

1. [分层与模块边界](#1-分层与模块边界)
2. [核心数据流](#2-核心数据流)
3. [存储与缓存](#3-存储与缓存)
4. [并发与一致性](#4-并发与一致性)
5. [任务调度](#5-任务调度)
6. [部署拓扑](#6-部署拓扑)
7. [安全与演进建议](#7-安全与演进建议)

---

## 1. 分层与模块边界

```text
lottery-ui (Vue 3)
      │ HTTP / CORS
      ▼
app/api/routes/  ──►  app/schemas/ (Pydantic 校验)
      │
      ▼
app/services/    ──►  app/core/ (配置、数据库、Redis、Celery、队列闸门)
      │
      ▼
app/models/ (SQLAlchemy ORM) ──► MySQL 8.0
      │
      ├──► models/{彩种}/ (本地模型文件)
      └──► Celery Worker / Beat ──► app/tasks/
```

| 层 | 目录 | 职责与约束 |
|---|---|---|
| 接入层 | `app/main.py`、`app/api/routes/` | FastAPI 应用装配、路由注册、CORS、生命周期初始化；只做参数校验与响应封装 |
| 契约层 | `app/schemas/` | Pydantic 请求/响应模型，统一字段类型 |
| 业务层 | `app/services/` | 特征、模型、训练、推断、回测、评估、推荐、集成、分析、Agent；核心算法全部在此 |
| 基础设施 | `app/core/` | `config`（Pydantic Settings）、`database`（双引擎）、`redis_client`、`celery_app`、`queue_guard`、`migrations` |
| 持久层 | `app/models/` | 每彩种独立的 `history` / `forecast` 表，以及 `model_score`、`hit_analysis` |
| 任务层 | `app/tasks/` | `training_jobs`（单模型训练）、`evolution_jobs`（自我进化闭环） |
| 注册表 | `app/services/game_registry.py` | 集中声明五彩种规则与 ORM 映射，采用惰性导入避免循环依赖 |

### 彩种注册表

`game_registry.GAMES` 定义每个彩种的 `family`（numeric / digit）、号池、开奖个数、开奖日与 ORM 类；`evaluation/metrics.py:game_spec()` 由此派生 `GameSpec`，保证训练、回测、推荐与前端展示的彩种规则一致，不重复硬编码。

---

## 2. 核心数据流

### 训练流

```mermaid
sequenceDiagram
    participant U as 用户 / batch_train_seqlen
    participant API as FastAPI /train/start
    participant G as queue_guard
    participant R as Redis broker
    participant W as Celery Worker
    participant DB as MySQL
    participant FS as models/{彩种}

    U->>API: POST /train/start
    API->>G: check_queue_capacity()
    alt 队列已满
        G-->>API: False
        API-->>U: HTTP 429
    else 可提交
        API->>R: run_training.delay(...)
        API-->>U: task_id
        W->>DB: 读取历史开奖
        W->>W: 特征工程 + 训练 + 早停
        W->>FS: 写 .pt / _scaler / _meta / _history
        W->>R: 写任务结果
    end
```

### 预测流

1. `POST /predict/` 解析 `model_name`（默认 `latest` 指向 `{lottery_type}_final.pt`）
2. `_load_meta` 读取 `_meta.json`，**校验 `direction != 'backward'`**，否则返回 400
3. `_infer_sync` / `_infer_digit_sync` 加载因果特征与历史窗口，经有界 LRU 缓存的模型与 `StandardScaler` 推断
4. sigmoid 概率 → 确定性 Top-K 选号 → 批量 upsert 到 forecast 表
5. 批量/流式接口 `iter_predictions_batch` 使用线程池与 NDJSON `StreamingResponse` 逐条输出

### 评估与推荐流

1. `GET /evaluation/baseline/{lottery_type}`：`game_spec` → `random_baseline` → 精确分布
2. `POST /evaluation/benchmark/{lottery_type}`：`extract_draws` → `generate_splits` → `score_strategies`（L0/L1/L2 同测试集）→ 配对 bootstrap → BH-FDR → 置换检验 → `verdict`
3. `GET /evaluation/model-quality/{lottery_type}`：按 OOS 置信下界排序并统计门控通过数
4. `POST /evaluation/recommend/{lottery_type}`：`coverage_table` 枚举预算内档位 → 精确概率排序 → 依据 `signal_approved` 决定均匀分散或校准概率排序号池

---

## 3. 存储与缓存

### MySQL（SQLAlchemy 2.0）

| 表 | 说明 |
|---|---|
| `ssq_history` / `dlt_history` / `fc3d_history` / `pl3_history` / `pl5_history` | 各彩种历史开奖，含目标 multi-hot / one-hot 列 |
| `ssq_forecast` / `dlt_forecast` / `fc3d_forecast` / `pl3_forecast` / `pl5_forecast` | 预测结果、模型版本、quality_score、预测开奖日 |
| `model_score` | 模型逐期回测命中率、评估期数、置信下界与显著性字段 |
| `hit_analysis` | 预测与开奖命中核对记录 |

双引擎分工：FastAPI 使用 `asyncmy` 异步会话（`AsyncSessionLocal`），Celery Worker 与同步服务使用 `pymysql`（`SyncSessionLocal`）。`main.py init-db` 幂等创建数字型表并拒绝执行含 `DROP TABLE` 的全量脚本（除非 `--force-full`）。

### Redis

| DB | 用途 |
|---|---|
| `db=0` | 缓存（由 `REDIS_DB` 配置） |
| `db=1` | Celery 结果后端，保存 `celery-task-meta-*` |
| `db=2` | Celery broker 队列 |

### 进程内缓存

| 缓存 | 失效策略 |
|---|---|
| `_FEATURE_CACHE`（特征 DataFrame） | `max_issue_num` 变化时重算 |
| `_MODEL_CACHE` / `_SCALER_CACHE` / `_META_CACHE` | 有界 LRU + 双重检查锁 |
| `_ORPHAN_PURGE_CACHE` | TTL 600s，懒清理缺失模型的评分 |
| `_THRESHOLD_CACHE` / `_HISTORY_MASK_CACHE` / `_COMBO_ID_CACHE` | 动态阈值、掩码、组合 ID 映射（上限 50000） |
| `_PERSISTED_MARKS` | 相似度标记持久化去重（上限 500） |

### 本地模型文件

`models/{lottery_type}/` 存放 `.pt` 权重、`_scaler.joblib`、`_meta.json`、`_history.json`；`cleanup_old_models` 按 `MODEL_KEEP_LATEST` 与 `MODEL_KEEP_TOP_SCORED` 清理，且同步删除 `model_score` 对应记录。

---

## 4. 并发与一致性

- **队列深度闸门**：`app/core/queue_guard.py` 提供 `check_queue_capacity(queue, limit, label)` 与 `check_backtest_capacity()`。训练/进化走 `celery` 队列（`TRAIN_QUEUE_MAX=100`），回测走独立 `backtest` 队列（`BACKTEST_QUEUE_MAX=20`），Worker 通过 `-Q celery,backtest` 同时消费；训练积压不会阻断回测与预测链路。超限返回 HTTP 429 或由批量脚本跳过本轮；另提供 `acquire_lock()` 供调度互斥使用。
- **Celery 可靠性**：`worker_prefetch_multiplier=1`、`task_acks_late=True`、`task_track_started=True`、`visibility_timeout=90000 > 自我进化 time_limit=86400`，Redis 需开启 AOF 防止重启丢排队任务；回测任务单独 `acks_late=False`。
- **资源保护**：训练前 `_configure_resource_limits()` 设置 GPU 显存上限 `GPU_MEMORY_FRACTION=0.95` 与 CPU 线程上限；Windows 下 Worker 自动使用 `solo` 池。
- **双引擎隔离**：异步请求与同步 Celery 任务使用不同驱动和会话工厂，避免事件循环阻塞与连接争用。

---

## 5. 任务调度

当前存在三类调度入口，共享 `models/`、forecast 表与 `model_score` 表：

| 入口 | 位置 | 触发方式 | 风险 |
|---|---|---|---|
| Celery Beat | `app/core/celery_app.py` | `crontab` 按 `SELF_EVOLVE_*` 每日错峰触发 `run_self_evolution` | 低（错峰 + 新数据闸门） |
| API 内嵌定时预测 | `app/services/scheduled_predict_service.py` | 进程内按彩种停售前时间触发 | 多副本部署会重复触发 |
| 批量训练提交 | `batch_train_seqlen.py` | 每 `BATCH_ROUND_DELAY` 秒提交随机超参任务 | 无上限提交（现由队列闸门收口） |

可视化的调度拓扑见根 README 的架构图。生产部署建议收敛为单一编排入口，或让所有入口通过 `queue_guard.acquire_lock()` 获取 Redis 分布式锁后再写共享资源。

---

## 6. 部署拓扑

### 一键启动

`main.py all --with-ui` 由同一父进程编排 4 个子进程：

```text
main.py all --with-ui
├── uvicorn app.main:app --host ... --port 8010
├── celery -A app.core.celery_app worker --pool=solo (Windows)
├── celery -A app.core.celery_app beat
└── npm run dev (Vite, :8888)
```

### Docker Compose

`docker-compose.yml` 提供 MySQL 8.0 与 Redis（AOF 持久化）可选编排；`start.bat` 为 Windows 快捷启动脚本，需按实际路径修改 `PROJECT_DIR` 与 `PYTHON_EXE`。

---

## 7. 安全与演进建议

当前状态（仅限内网或本地学习环境）：

- 全链路无鉴权；`CORS_ORIGINS` 默认仅允许本地前端
- `config.py:mysql_url` 未对密码做 URL 编码；docker-compose 使用弱密码示例
- 权重加载使用 `torch.load(weights_only=False)`，仅应加载可信本地文件
- `migrations.py` 仅覆盖 ssq/dlt，新增彩种需 `python main.py init-db`

建议优先级：① 收敛调度为单入口 + 分布式锁；② 增加接口鉴权（API Token / OAuth2）与密码 URL 编码；③ GA 与 P3 阈值按精确概率与动态阈值重构；④ 补齐自动化测试与 CI。

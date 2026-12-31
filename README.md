# Open-Lottery-AI

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-blue?logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/PyTorch-2.5.1-EE4C2C?logo=pytorch&logoColor=white" alt="PyTorch">
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Celery-37814A?logo=celery&logoColor=white" alt="Celery">
  <img src="https://img.shields.io/badge/Vue%203-4FC08D?logo=vuedotjs&logoColor=white" alt="Vue 3">
  <img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="License: MIT">
</p>

基于 **FastAPI + PyTorch + Celery + Redis + MySQL + Vue 3** 的时序建模与统计评估工程实践项目，覆盖双色球、大乐透、福彩 3D、排列三、排列五五个彩种，提供因果特征工程、Transformer 多标签建模、严格样本外回测、显著性门控、预算内覆盖优化推荐与可视化展示。

> **统计前提与免责声明**
> - 开奖为独立随机事件。在公平开奖下，任意选号策略的长期期望命中数只由「选了几个号」决定，与「怎么选」无关；算法无法提高长期中奖概率。
> - 本项目的工程价值在于：统一评估口径、拒绝把回测噪声误判为预测能力、在给定注数预算下用精确概率匹配目标奖级。
> - 本项目仅用于机器学习与软件工程学习交流，**不构成任何投资或决策建议**，模型输出**不具备实际预测价值**，严禁用于商业或决策用途；不提供任何销售、交易、代购、代投类服务，请遵守所在地区法律法规。

## 目录

- [核心特性](#核心特性)
- [支持彩种与精确基线](#支持彩种与精确基线)
- [技术栈](#技术栈)
- [系统架构](#系统架构)
- [快速开始](#快速开始)
- [算法体系](#算法体系)
- [目录结构](#目录结构)
- [API 概览](#api-概览)
- [配置说明](#配置说明)
- [训练与调度](#训练与调度)
- [测试](#测试)
- [文档索引](#文档索引)
- [已知限制](#已知限制)
- [许可证与贡献](#许可证与贡献)

## 核心特性

- **因果特征工程**：滚动统计、移动均值/标准差、一阶差分、过去 10 期号码频次（cumsum 差分实现，严格排除当前期），`StandardScaler` 仅在训练段拟合。
- **双架构 Transformer**：选号型 `LotteryClassifier`（红/蓝双分类头）、数字型 `DigitClassifier`（按位独立分类头）；SDPA FlashAttention、TF32、正弦位置编码、梯度检查点。
- **工程化训练**：`BCEWithLogitsLoss` + `pos_weight` 类别平衡、AdamW + CosineAnnealingLR、fp16 混合精度、梯度累积与裁剪、显存感知 micro-batch 规划、早停与最佳权重恢复。
- **严格样本外评估**：按训练截止期号二分定位评估起点、walk-forward 隔离带 `seq_len + 1`、全系统统一加权命中口径、精确超几何/二项分布基线。
- **多重比较门控**：配对 bootstrap 置信区间、Benjamini-Hochberg FDR / Bonferroni 校正、置换检验「全池最优」零分布，未通过门控不参与推荐加权。
- **预算内覆盖推荐**：精确枚举可行复式档位，最大化目标奖级概率或期望命中，输出注数、成本、精确概率与诚实提示。
- **高并发工程细节**：有界 LRU + 双重检查锁缓存、NDJSON 流式批量推断、位掩码 popcount 向量化相似度、批量 upsert、队列深度闸门与孤儿评分懒清理。

## 支持彩种与精确基线

彩种规则由 `app/services/game_registry.py` 统一注册，配置、训练、回测、推荐与前端共用同一份定义。

| 代码 | 名称 | 族 | 规则 | 精确随机基线（统一加权口径） |
|---|---|---|---|---|
| `ssq` | 双色球 | numeric | 6/33 + 1/16 | 16.4773% |
| `dlt` | 大乐透 | numeric | 5/35 + 2/12 | 14.9660% |
| `fc3d` | 福彩 3D | digit | 3 位，每位 0–9 | 10.0000%（每位） |
| `pl3` | 排列三 | digit | 3 位，每位 0–9 | 10.0000%（每位） |
| `pl5` | 排列五 | digit | 5 位，每位 0–9 | 10.0000%（每位） |

## 技术栈

| 层 | 技术与实现 |
|---|---|
| Web 框架 | FastAPI 0.115 + Uvicorn 0.34 + Pydantic v2 / Pydantic Settings |
| 深度学习 | PyTorch 2.5.1（`nn.TransformerEncoder`、SDPA/FlashAttention、AMP `GradScaler`、`torch.utils.checkpoint`） |
| 机器学习 | scikit-learn 1.6（`StandardScaler`）、NumPy 1.26、Pandas 2.2 |
| 统计评估 | 精确超几何 / 二项分布、Wilson 与正态区间、配对 bootstrap、BH-FDR、置换检验（纯 NumPy/math 实现，无 scipy 依赖） |
| 任务队列 | Celery 5.6 + Redis broker（`db=2`）/ 结果后端（`db=1`），`visibility_timeout=90000 > time_limit=86400` |
| 存储 | MySQL 8.0 + SQLAlchemy 2.0（asyncmy 异步 / pymysql 同步）、Redis `db=0` 缓存 |
| 缓存与并发 | 有界 LRU（模型/标准化器/meta）、`max_issue` 特征失效、双重检查锁、TTL 懒清理、Redis 分布式锁接口 |
| 智能体 | SentenceTransformer（本地离线缓存嵌入）+ OpenAI 兼容客户端（DeepSeek）+ RAG 提示词模板 |
| 前端 | Vue 3 + Vite + Element Plus + ECharts + Vue Router |
| 部署 | `main.py` 一键进程编排、Docker Compose（可选）、Windows `start.bat` |

## 系统架构

```mermaid
flowchart LR
  UI["Vue 3 / Vite<br/>:8888"] -->|HTTP / CORS| API["FastAPI<br/>:8010"]
  API --> ROUTES["api/routes<br/>health · data · train · predict<br/>models · analysis · evaluation · agent"]
  ROUTES --> SVC["services<br/>特征 · 模型 · 训练 · 推断 · 回测<br/>评估 · 推荐 · 集成 · 分析"]
  SVC --> CORE["core<br/>config · database · redis_client<br/>celery_app · queue_guard · migrations"]
  SVC --> ORM["SQLAlchemy ORM<br/>history · forecast · model_score"]
  CORE --> MYSQL[("MySQL 8.0")]
  CORE --> REDIS[("Redis<br/>db0 缓存 / db1 结果 / db2 broker")]
  API -->|delay| CELERY["Celery Worker / Beat"]
  CELERY --> TASKS["tasks<br/>training_jobs · evolution_jobs"]
  TASKS --> SVC
  SVC --> FILES[("models/{彩种}<br/>.pt · _meta.json · _scaler.joblib")]
```

分层约束：`routes → services → core/ORM` 单向依赖；彩种规则通过 `game_registry` 惰性导入集中管理，避免循环依赖。写操作共享 `models/`、forecast 表与 `model_score` 表，由 `queue_guard` 统一做队列深度闸门。

详见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 快速开始

### 环境要求

- Python 3.10+（已验证 Python 3.10.20 / torch 2.5.1 / CUDA 可用）
- MySQL 8.0、Redis 6+
- Node.js 18+（仅前端开发需要）

### 一键启动

```bash
python main.py all --with-ui
```

同时拉起 API、Celery Worker、Celery Beat 与前端 Vite：

- 前端：`http://localhost:8888`
- API 文档：`http://127.0.0.1:8010/docs`
- 健康检查：`http://127.0.0.1:8010/health`

常用子命令：

```bash
python main.py init-db                    # 幂等创建 fc3d/pl3/pl5 表（拒绝含 DROP TABLE 的全量脚本）
python main.py api                        # 仅 FastAPI
python main.py worker                     # 仅 Celery Worker（Windows 自动使用 solo 池）
python main.py beat                       # 仅 Celery Beat
python main.py ui                         # 仅前端 Vite
python main.py all --no-worker --no-beat  # 组合启动
```

依赖服务可用 `docker-compose up -d` 启动；首次建库执行 `python main.py init-db`（主库脚本 `sql/open-lottery.sql` 含 `DROP TABLE`，需显式 `--force-full` 才执行）。Windows 下可使用 `start.bat`（按实际路径修改 `PROJECT_DIR` 与 `PYTHON_EXE`）。

## 算法体系

全系统统一命中口径为按选号数加权的期望命中率：

```text
hit_total = (hit_red × red_pick + hit_blue × blue_pick) / (red_pick + blue_pick)
```

独立公平开奖下，选号型单区命中数服从超几何分布 `Hypergeometric(N=号池, K=开奖个数, n=选号个数)`，数字型总命中位数服从二项分布 `Binomial(pos, 1/10)`，红蓝区独立联合分布为边缘分布之积。所有概率均为**精确值**，不依赖蒙特卡洛或历史拟合。

| 层级 | 算法 / 技术 | 实现位置 | 定位 |
|---|---|---|---|
| 数据层 | cumsum 差分频次、5/10 期滚动统计、一阶差分、multi-hot / one-hot 编码 | `services/data_loader.py` | 因果特征构造 |
| L0 | 均匀随机选号 | `evaluation/benchmark.py` | 护栏基准，任何模型须显著优于它 |
| L1 | 历史频率（Dirichlet 平滑）、遗漏值、一阶马尔可夫转移 | `evaluation/benchmark.py` | 特征来源与对照策略 |
| L2 | Transformer 多标签分类 + 等权集成 + OOS 置信下界选模 | `transformer_model.py` / `trainer.py` / `ensemble_service.py` | 仅在通过置换检验与 BH-FDR 门控时参与推荐 |
| L3 | 预算内复式覆盖优化（精确超几何/二项 + 档位枚举） | `recommendation/coverage.py` | **默认推荐引擎** |
| 辅助 | GA 号码池优化（锦标赛选择、精英保留）、位掩码 popcount 相似度、动态阈值、奖级判定 | `ga_optimizer.py` / `analysis_service.py` / `fushi_service.py` | 复式方案与历史分析 |
| 门控 | 配对 bootstrap、BH-FDR、置换检验零分布、Wilson 区间 | `evaluation/significance.py` / `metrics.py` | 拒绝噪声极值 |

**关键结论**：`L0` 随机基准在严格回测中的表现通常不劣于 `L1` 与 `L2`。`L3` 不承诺「预测下期号码」，而是在给定注数预算下精确匹配目标奖级；当门控未通过时，页面明确标注「与随机无显著差异」并回退均匀分散覆盖。

完整的数学公式、网络结构、训练策略、回测协议与参数表见 [docs/ALGORITHMS.md](docs/ALGORITHMS.md)。

## 目录结构

```text
open-lottery-ai/
├── main.py                           # 一键启动入口（api/worker/beat/ui/init-db）
├── batch_train_seqlen.py             # 随机超参训练提交脚本（受队列闸门保护）
├── docker-compose.yml                # MySQL / Redis 可选编排
├── requirements.txt
├── docs/                             # 标准技术文档
│   ├── ARCHITECTURE.md               # 系统架构、数据流、并发与部署
│   ├── ALGORITHMS.md                 # 算法与数学原理
│   └── API.md                        # 完整 API 参考
├── sql/                              # 建表与增量 DDL
├── tests/test_evaluation.py          # 不依赖 DB 的数学与门控单元测试
├── app/
│   ├── main.py                       # FastAPI 应用与路由注册、生命周期
│   ├── api/routes/                   # health/data/train/predict/models/analysis/hit_analysis/evaluation/agent
│   ├── core/                         # config/database/redis_client/celery_app/queue_guard/migrations
│   ├── models/                       # SQLAlchemy ORM（历史、预测、评分、命中分析）
│   ├── schemas/                      # Pydantic 请求/响应模型
│   ├── services/
│   │   ├── game_registry.py          # 五彩种规则注册与惰性导入
│   │   ├── data_loader.py            # 数据加载与因果特征工程
│   │   ├── transformer_model.py      # LotteryClassifier / DigitClassifier
│   │   ├── trainer.py                # 训练器（AMP、显存规划、梯度检查点、早停）
│   │   ├── predictor.py              # 单模型/批量/流式推断与有界 LRU 缓存
│   │   ├── backtest_service.py       # 逐期回测、评分写库、孤儿记录清理
│   │   ├── ensemble_service.py       # OOS 置信下界选模 + 等权集成
│   │   ├── evaluation/               # metrics/significance/walk_forward/benchmark
│   │   ├── recommendation/coverage.py# 预算内覆盖优化推荐
│   │   ├── scheduled_predict_service.py
│   │   ├── fushi_service.py / ga_optimizer.py
│   │   ├── analysis_service.py / hit_analysis_service.py
│   │   └── agent_service.py
│   ├── scripts/                      # 增量抓取与全组合表生成
│   └── tasks/                        # training_jobs / evolution_jobs
├── lottery-ui/                       # Vue 3 前端（详见 lottery-ui/README.md）
│   └── src/views/                    # dashboard/data/training/predict/analysis/hit-analysis/evaluation
└── models/{ssq,dlt,fc3d,pl3,pl5}/    # 训练产物（.pt / _meta.json / _scaler.joblib / _history.json）
```

## API 概览

完整交互式文档见 `http://127.0.0.1:8010/docs`，逐接口参数与返回见 [docs/API.md](docs/API.md)。

| 模块 | 路由 | 说明 |
|---|---|---|
| 健康 | `GET /health` | 服务与数据库连通性 |
| 数据 | `GET /data/list/{lottery_type}`、`/data/latest/{lottery_type}`、`/data/trend/{lottery_type}`、`/data/similarity/{lottery_type}` | 历史数据、趋势统计、相似度分析 |
| 训练 | `POST /train/start`、`/train/evolve`；`GET /train/queue/status`、`/train/recommended-params`、`/train/status/{task_id}` | 提交训练/进化、队列深度、参数推荐与任务状态 |
| 预测 | `POST /predict/`、`/predict/batch/{lottery_type}`、`/predict/batch-stream/{lottery_type}`、`/predict/ensemble/{lottery_type}`、`/predict/backtest/{lottery_type}`、`/predict/scheduled/{lottery_type}`；`GET /predict/leaderboard/{lottery_type}`、`/predict/scheduled/status` | 单模型/批量/流式/集成/回测/定时预测与榜单 |
| 评估 | `GET /evaluation/baseline/{lottery_type}`、`/evaluation/model-quality/{lottery_type}`；`POST /evaluation/benchmark/{lottery_type}`、`/evaluation/recommend/{lottery_type}` | 精确基线、模型门控、算法对照、预算推荐 |
| 分析 | `/analysis/*`、`/hit-analysis/*` | 预测分析、复式方案、开奖核对与命中聚合 |
| 模型 | `GET /models/list`、`/models/download/{model_name}` | 模型文件列表与下载 |
| Agent | `/agent/*` | 超参/选模推荐与对话 |

> 训练/进化任务走 `celery` 队列，受 `TRAIN_QUEUE_MAX`（默认 100）闸门保护；回测任务走独立 `backtest` 队列，受 `BACKTEST_QUEUE_MAX`（默认 20）保护，不会被训练积压阻断。超限时返回 HTTP 429。

## 配置说明

按 `APP_ENV` 读取 `.env.development` / `.env.production`（默认 development），字段定义见 `app/core/config.py`。

| 变量 | 说明 |
|---|---|
| `MYSQL_HOST/PORT/USER/PASSWORD/DATABASE` | MySQL 连接 |
| `REDIS_HOST/PORT/PASSWORD/DB` | Redis 连接 |
| `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | Celery broker 与结果后端（默认 Redis `db=2` / `db=1`） |
| `MODEL_SAVE_DIR` / `DEVICE` | 模型目录与训练设备（`cuda` / `cpu`） |
| `GPU_MEMORY_FRACTION` / `CPU_THREADS_LIMIT` | GPU 显存上限（默认 0.95）与 CPU 线程上限 |
| `TRAIN_QUEUE_MAX` / `BACKTEST_QUEUE_MAX` / `TRAIN_QUEUE_CHECK_ENABLED` | 训练队列上限（100）、回测独立队列上限（20）与闸门开关 |
| `BACKTEST_PERIODS` / `BACKTEST_MAX_MODELS` / `MODEL_KEEP_LATEST` / `MODEL_KEEP_TOP_SCORED` | 回测窗口、回测收口与磁盘清理策略 |
| `ENSEMBLE_TOP_K` / `AGENT_MODEL_TOP_K` | 集成与智能选模成员数 |
| `SELF_EVOLVE_*` | Beat 每日自我进化任务配置（错峰触发） |
| `SCHEDULED_PREDICT_*` | API 内嵌停售前定时预测计划与开关 |
| `LOTTERY_HOLIDAYS` | 休市日期（逗号分隔 ISO 日期） |
| `CORS_ORIGINS` | 跨域允许来源 |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `EMBEDDING_MODEL_NAME` / `RAG_ENABLED` | Agent 与本地 RAG 配置 |

## 训练与调度

### 批量训练提交

```bash
python batch_train_seqlen.py
```

随机采样彩种、epochs、batch_size、学习率、seq_len 与方向（forward/backward），按 `BATCH_ROUND_DELAY` 间隔提交，记录追加到 `models/batch_train_results.csv`。提交前与 API 共用 `app/core/queue_guard.check_queue_capacity()`，达到 `TRAIN_QUEUE_MAX` 时跳过本轮。

### 定时调度

项目存在三类调度入口，共享 `models/`、forecast 表与 `model_score` 表：

1. **Celery Beat**（`app/core/celery_app.py`）：按 `SELF_EVOLVE_*` 每日错峰触发 `run_self_evolution`
2. **API 内嵌定时预测**（`app/services/scheduled_predict_service.py`）：按彩种停售前时间触发批量预测
3. **批量训练脚本**（`batch_train_seqlen.py`）：持续提交随机训练任务

多副本部署时需收敛为单一编排入口或配合 `queue_guard.acquire_lock()` 做互斥。

## 测试

```bash
python -m unittest discover -s tests -v
python -m compileall -q app tests main.py batch_train_seqlen.py
cd lottery-ui && npm run build
```

`tests/test_evaluation.py` 覆盖五彩种精确基线、联合分布归一化、超几何概率、预算约束、BH-FDR、配对 bootstrap、置换检验与隔离窗口，不依赖 MySQL/Torch；其中包含「纯随机序列上无任何策略通过门控」的防假阳性测试。

## 文档索引

| 文档 | 内容 |
|---|---|
| [docs/ALGORITHMS.md](docs/ALGORITHMS.md) | 特征工程、模型结构、训练优化、回测协议、显著性检验、推荐与 GA 算法的完整数学与实现说明 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分层架构、模块边界、数据流、缓存与并发、存储模型、调度与部署 |
| [docs/API.md](docs/API.md) | 全部 HTTP 接口、请求参数、响应结构与错误码 |
| [lottery-ui/README.md](lottery-ui/README.md) | 前端启动、页面路由、目录结构与算法展示对应关系 |

## 已知限制

- 公平独立开奖下无法预测未来结果；推荐引擎的价值是精确匹配预算与目标奖级、并避免将噪声当作信号。
- 三套调度源并存、无全局互斥锁；大规模部署前需收敛调度。
- GA 复式优化与 P3 弱点号码阈值仍有历史实现局限，正在按精确概率与动态阈值方向改造。
- 接口无鉴权，仅限内网或本地学习环境使用；`mysql_url` 未对密码做 URL 编码。
- `migrations.py` 当前仅覆盖 ssq/dlt，新增彩种需执行 `python main.py init-db`。

## 许可证与贡献

本项目采用 [MIT](LICENSE) 许可证。欢迎 Issue 与 Pull Request，提交信息遵循 [Conventional Commits](https://www.conventionalcommits.org/)；Python 遵循 PEP 8，Vue 遵循官方风格指南，新增 ORM 字段需同步 `app/core/migrations.py` 与对应 SQL 脚本。

Copyright (c) 2026 [ai-zxl](https://gitee.com/ai-zxl)

## 演示图

以下为各功能页面实机运行截图（不含首页，顺序与顶部导航一致），每行展示两张：

| 数据管理 | 模型训练 |
| :---: | :---: |
| <img src="https://openunknown-1419463292.cos.ap-chengdu.myqcloud.com/upload/2026/12/31/0560023596834a9bbb772e0fd2538c7d.png" alt="数据管理" width="100%" /> | <img src="https://openunknown-1419463292.cos.ap-chengdu.myqcloud.com/upload/2026/12/31/bcefb5a57212478198622170c162411d.png" alt="模型训练" width="100%" /> |

| 预测结果 | 预测分析 |
| :---: | :---: |
| <img src="https://openunknown-1419463292.cos.ap-chengdu.myqcloud.com/upload/2026/12/31/774881f2c5124d20beb36cfb3c05030a.png" alt="预测结果" width="100%" /> | <img src="https://openunknown-1419463292.cos.ap-chengdu.myqcloud.com/upload/2026/12/31/2089df6e5ee84ad5b508edf9ddd52846.png" alt="预测分析" width="100%" /> |

| 算法评估 | 历史数据分析 |
| :---: | :---: |
| <img src="https://openunknown-1419463292.cos.ap-chengdu.myqcloud.com/upload/2026/12/31/115652d2f58f4365ad636fa7d4bdd43d.png" alt="算法评估" width="100%" /> | <img src="https://openunknown-1419463292.cos.ap-chengdu.myqcloud.com/upload/2026/12/31/46185df2197547ca80f32c821040a32c.png" alt="历史数据分析" width="100%" /> |

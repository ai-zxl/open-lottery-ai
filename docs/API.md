# API 参考

所有接口前缀见 `app/main.py`，完整交互式文档见服务启动后的 `http://127.0.0.1:8010/docs`。

`lottery_type` 统一取值：`ssq`（双色球）、`dlt`（大乐透）、`fc3d`（福彩 3D）、`pl3`（排列三）、`pl5`（排列五）；非法值返回 HTTP 400。

## 公共约定

| 项 | 说明 |
|---|---|
| 请求格式 | `application/json`（GET 参数走 query string） |
| 响应格式 | JSON；流式批量推断为 NDJSON (`application/x-ndjson`) |
| 队列闸门 | 训练接口在 `TRAIN_QUEUE_MAX` 满、回测接口在 `BACKTEST_QUEUE_MAX` 满时返回 **HTTP 429**；两条队列相互隔离 |
| 方向约束 | `direction=backward` 模型调用实盘预测返回 **HTTP 400**；文件缺失返回 **HTTP 404** |
| 鉴权 | 当前未启用，仅限内网/本地环境 |

---

## 1. 健康检查

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/health` | 返回服务状态与 MySQL 连通性，例 `{"status":"ok","database":true}` |

---

## 2. 数据 `/data`

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/data/ssq`、`/data/ssq/latest` | 双色球历史与最新一期（专用路由） |
| `GET` | `/data/dlt`、`/data/dlt/latest` | 大乐透历史与最新一期（专用路由） |
| `GET` | `/data/list/{lottery_type}` | 历史开奖列表 |
| `GET` | `/data/latest/{lottery_type}` | 最新开奖 |
| `GET` | `/data/trend/{lottery_type}` | 和值/跨度/奇偶等趋势统计 |
| `GET` | `/data/similarity/{lottery_type}` | 历史相似度分析（位掩码 popcount） |

---

## 3. 训练 `/train`

| 方法 | 路径 | 请求/参数 | 说明 |
|---|---|---|---|
| `GET` | `/train/recommended-params` | `lottery_type` | 依据 `model_score` 推荐超参数 |
| `GET` | `/train/queue/status` | — | 返回 `celery` 与 `backtest` 两条队列的长度、上限与闸门开关 |
| `GET` | `/train/status/{task_id}` | — | 查询 Celery 任务状态 |
| `POST` | `/train/start` | `TrainRequest`：`lottery_type`、`epochs`、`batch_size`、`seq_len`、`lr`、`seed`、`direction`、`with_fetch` | 提交单模型训练；受队列闸门保护 |
| `POST` | `/train/evolve` | `EvolveRequest`：`lottery_type`、`n_models`、`force` | 提交自我进化闭环任务；受队列闸门保护 |

---

## 4. 预测 `/predict`

| 方法 | 路径 | 请求/参数 | 说明 |
|---|---|---|---|
| `POST` | `/predict/` | `PredictRequest`：`lottery_type`、`model_version="latest"`、`model_name` | 单模型预测，返回号码、预测开奖日、`quality_score`；拒绝 backward 模型 |
| `POST` | `/predict/batch/{lottery_type}` | `model_names` 列表、`max_workers` | 批量预测并返回全部结果 |
| `POST` | `/predict/batch-stream/{lottery_type}` | `model_names` 列表、`max_workers` | NDJSON 流式批量预测 |
| `POST` | `/predict/ensemble/{lottery_type}` | query `top_k` | OOS 置信下界选模 + 等权集成；返回 `signal_approved`、`baseline`、`candidate_pool`、`members`（含 `ci_low`、`q_value`）与 `note` |
| `POST` | `/predict/backtest/{lottery_type}` | query `n_periods` | 提交逐期回测任务至独立 `backtest` 队列，受 `BACKTEST_QUEUE_MAX` 保护 |
| `POST` | `/predict/scheduled/{lottery_type}` | — | 停售前定时批量预测 |
| `GET` | `/predict/leaderboard/{lottery_type}` | `page`、`page_size` | 模型榜单（服务端分页），含 `hit_total`、`hit_total_ci`、`ci_low`、显著性标记；懒清理孤儿评分 |
| `GET` | `/predict/scheduled/status` | — | 五个彩种的定时计划状态 |

---

## 5. 评估与推荐 `/evaluation`

| 方法 | 路径 | 请求/参数 | 说明 |
|---|---|---|---|
| `GET` | `/evaluation/baseline/{lottery_type}` | — | 返回精确随机基线、目标奖级规则与 `coverage_table` 档位覆盖表 |
| `GET` | `/evaluation/model-quality/{lottery_type}` | query `limit` | 按 OOS 置信下界排序的模型质量门控表，含 `total_models`、`approved_count` |
| `POST` | `/evaluation/benchmark/{lottery_type}` | `seq_len=30`、`min_train=200`、`test_size=100`、`n_folds=3`、`n_perm=40`、`seed=42` | L0/L1/L2 严格样本外对照：walk-forward 切分、配对 bootstrap、BH-FDR、置换检验与 `verdict`；返回 `recommended_strategy` 与 `conclusion` |
| `POST` | `/evaluation/recommend/{lottery_type}` | `budget`、`min_red_hits`、`min_blue_hits`、`objective`、`signal_approved`、`seed` | 预算内覆盖优化：返回 `plan`、`exact_metrics`、`alternatives`、`honesty_note` |

`/evaluation/benchmark` 响应中的 `strategies[]` 字段：`name`、`mean`、`baseline`、`lift_vs_baseline`、`lift_vs_random_sample`、`ci_low`、`ci_high`、`periods`、`p_value`、`q_value`、`fdr_reject`、`perm_p_value`、`verdict`。

---

## 6. 分析 `/analysis` 与命中核对 `/hit-analysis`

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/analysis/today` | 当日预测、趋势与相似度分析汇总 |
| `POST` | `/analysis/fushi/generate` | 生成复式方案（频率分数 + GA 优化） |
| `GET` | `/analysis/fushi/list` | 已生成复式方案列表 |
| `POST` | `/analysis/fushi/evaluate` | 按历史开奖评估复式命中与奖级金额 |
| `GET` | `/hit-analysis/draws` | 开奖记录与可核对期次 |
| `GET` | `/hit-analysis/detail` | 命中明细 |
| `GET` | `/hit-analysis/model-params` | 命中模型超参统计 |
| `GET` | `/hit-analysis/aggregate` | 命中聚合统计 |

---

## 7. 模型 `/models`

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/models/list` | 模型文件列表，支持 `current_period=true` 过滤本期模型 |
| `GET` | `/models/download/{model_name}` | 下载模型文件 |

---

## 8. 智能体 `/agent`

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/agent/recommend-hyperparams` | 基于历史训练任务与 RAG 检索推荐超参数 |
| `GET` | `/agent/recommend-models/{lottery_type}` | 推荐候选模型（返回 Top `AGENT_MODEL_TOP_K`） |

Agent 使用本地缓存的 SentenceTransformer 嵌入（`HF_HUB_OFFLINE=1`，禁止在线下载），在 `DEEPSEEK_API_KEY` 未配置或认证失败时熔断并回退本地兜底逻辑。

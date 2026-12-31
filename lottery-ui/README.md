# Open-Lottery-AI 前端

<p align="center">
  <img src="https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white" alt="Vue 3">
  <img src="https://img.shields.io/badge/Vite-8-646CFF?logo=vite&logoColor=white" alt="Vite">
  <img src="https://img.shields.io/badge/Element%20Plus-2.8-409EFF" alt="Element Plus">
  <img src="https://img.shields.io/badge/ECharts-5.6-EA1C4A" alt="ECharts">
</p>

基于 **Vue 3 + Vite + Element Plus + ECharts + Pinia + Axios** 的可视化界面，对应后端 API `http://127.0.0.1:8010`。前端将「精确基线、显著性门控、预算内覆盖推荐」等算法结论透明呈现，而不是只展示预测号码。

## 技术栈

| 层 | 技术 |
|---|---|
| 框架 | Vue 3（Composition API / `<script setup>`）+ Vue Router 4 + Pinia 2 |
| 构建 | Vite 8，`@` 别名指向 `src/`，开发端口 8888 |
| UI | Element Plus 2.8 + `@element-plus/icons-vue` |
| 图表 | ECharts 5.6（精确概率曲线、趋势统计） |
| 请求 | Axios 1.7，统一封装在 `src/utils/request.js` |

## 启动

```bash
npm install
npm run dev      # http://localhost:8888
npm run build    # 构建产物 dist/
npm run preview  # 预览构建产物
```

开发代理：`vite.config.js` 将 `/api` 转发至 `http://localhost:8010` 并去除 `/api` 前缀；后端 CORS 来源见根目录 `.env.development` 的 `CORS_ORIGINS`。亦可通过根项目 `python main.py all --with-ui` 一键同时拉起前后端。

## 页面与算法展示

| 路由 | 页面 | 对应后端算法 / 接口 |
|---|---|---|
| `/dashboard` | 仪表盘与模型评分概览，提供「算法评估」入口 | `/predict/leaderboard`、`/evaluation/model-quality` |
| `/data` | 历史数据、趋势统计与相似度分析 | `/data/list`、`/data/trend`、`/data/similarity`（位掩码 popcount + 动态阈值） |
| `/training` | 训练参数提交、队列状态与任务进度 | `/train/start`、`/train/queue/status`、`/train/recommended-params` |
| `/predict` | 单模型 / 批量 / 集成预测、严格回测、一键智能预测与模型榜单 | `/predict/`、`/predict/ensemble`、`/predict/backtest`；集成结果展示 `signal_approved`、置信下界 `ci_low`、q 值，并拒绝 backward 模型 |
| `/analysis` | 预测分析、复式方案与命中评估 | `/analysis/today`、`/analysis/fushi/*`（GA 号码池优化、奖级判定） |
| `/hit-analysis` | 开奖号码核对与匹配明细 | `/hit-analysis/*` |
| `/evaluation` | **算法评估**：精确基线、五彩种切换、预算滑块与推荐方案、ECharts 精确概率曲线、L0/L1/L2 对照回测与显著性门控、模型质量门控表 | `/evaluation/baseline`、`/evaluation/benchmark`、`/evaluation/model-quality`、`/evaluation/recommend` |

`/evaluation` 页面展示的核心指标：统一加权命中率、精确随机基线（超几何/二项分布）、预算内目标奖级概率、95% 置信区间、配对 bootstrap p 值、BH-FDR q 值、置换检验 p 值与门控结论；未通过门控时明确标注「与随机无显著差异」，推荐回退均匀覆盖。

## 目录

```text
src/
├── api/          # 后端接口封装（prediction / training / data / analysis / evaluation.js 等）
├── config/       # 彩种与展示配置（games.js）
├── router/       # 路由注册（含 /evaluation）
├── utils/        # Axios 请求封装（request.js）
├── views/        # 页面组件（dashboard/data/training/predict/analysis/hit-analysis/evaluation）
├── App.vue       # 布局与导航（PC 侧边栏 + 移动端抽屉）
└── permission.js # 路由守卫
```

后端接口契约与统计口径详见根目录 [README.md](../README.md) 与 [docs/ALGORITHMS.md](../docs/ALGORITHMS.md)、[docs/API.md](../docs/API.md)。

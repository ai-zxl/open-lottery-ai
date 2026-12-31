<template>
  <div class="eval-container">
    <!-- 顶部标题与方法说明 -->
    <el-card shadow="never" class="intro-card">
      <div class="intro-head">
        <div>
          <h2>📐 算法评估与智能推荐</h2>
          <p class="intro-sub">统一口径 · 严格样本外回测 · 显著性门控 · 预算内最优覆盖</p>
        </div>
        <el-button type="primary" @click="loadAll" :loading="loadingAll">刷新全部数据</el-button>
      </div>
      <el-alert
        type="info"
        :closable="false"
        show-icon
        class="honest-alert"
        title="方法前提"
        description="公平独立开奖下，任何选号策略的长期期望命中率都等于随机基线，算法无法提高中奖概率。本页真正可优化的是：① 用严格回测与显著性检验避免把噪声当信号；② 在给定注数预算下匹配精确概率最优的复式档位。所有概率均为超几何/二项分布精确值。"
      />
      <div class="game-bar">
        <el-radio-group v-model="lotteryType" @change="onGameChange" size="large">
          <el-radio-button v-for="g in GAME_LIST" :key="g.code" :value="g.code">
            {{ g.icon }} {{ g.name }}
          </el-radio-button>
        </el-radio-group>
      </div>
    </el-card>

    <!-- 精确基线指标 -->
    <el-row :gutter="16" class="metric-row" v-loading="baselineLoading">
      <el-col :xs="12" :sm="8" :md="6">
        <div class="metric-card">
          <div class="metric-label">随机基线（统一加权口径）</div>
          <div class="metric-value">{{ pct(baseline?.baseline?.total) }}</div>
          <div class="metric-hint">{{ baseline?.baseline?.note }}</div>
        </div>
      </el-col>
      <el-col :xs="12" :sm="8" :md="6">
        <div class="metric-card">
          <div class="metric-label">每注期望命中个数</div>
          <div class="metric-value">{{ num(baseline?.baseline?.expected_hits, 3) }}</div>
          <div class="metric-hint">标准差 {{ num(baseline?.baseline?.std_hits, 3) }}</div>
        </div>
      </el-col>
      <el-col :xs="12" :sm="8" :md="6">
        <div class="metric-card">
          <div class="metric-label">目标档位精确概率</div>
          <div class="metric-value">{{ pct4(targetProbability) }}</div>
          <div class="metric-hint">{{ targetRuleText }}</div>
        </div>
      </el-col>
      <el-col :xs="12" :sm="8" :md="6">
        <div class="metric-card">
          <div class="metric-label">旧口径对照（已废弃）</div>
          <div class="metric-value muted-value">{{ pct(baseline?.baseline?.legacy_total) }}</div>
          <div class="metric-hint">旧 (r+b)/2 会扭曲彩种排序</div>
        </div>
      </el-col>
    </el-row>

    <!-- 推荐方案 + 档位曲线 -->
    <el-row :gutter="16" class="section-row">
      <el-col :xs="24" :lg="11">
        <el-card shadow="hover" class="section-card">
          <template #header>
            <div class="card-head">
              <span>🎯 预算内覆盖推荐（L3）</span>
              <el-tag size="small" :type="signalApproved ? 'success' : 'warning'">
                {{ signalApproved ? '已通过显著性门控' : '无显著信号 · 均匀覆盖' }}
              </el-tag>
            </div>
          </template>

          <el-form :model="recForm" label-position="top" class="rec-form">
            <el-form-item :label="isDigitGame ? '可购注数预算' : '复式注数预算'">
              <el-slider
                v-model="recForm.budget"
                :min="1"
                :max="isDigitGame ? 100 : 1000"
                :step="isDigitGame ? 1 : 1"
                show-input
                @change="runRecommend"
              />
            </el-form-item>
            <el-row :gutter="12">
              <el-col :span="12">
                <el-form-item :label="isDigitGame ? '至少命中位数' : '前段至少中'">
                  <el-input-number
                    v-model="recForm.minRedHits"
                    :min="0"
                    :max="isDigitGame ? gameSpec.redCount : 6"
                    size="small"
                    style="width:100%"
                    @change="runRecommend"
                  />
                </el-form-item>
              </el-col>
              <el-col :span="12" v-if="!isDigitGame">
                <el-form-item label="后段至少中">
                  <el-input-number
                    v-model="recForm.minBlueHits"
                    :min="0"
                    :max="gameSpec.blueCount"
                    size="small"
                    style="width:100%"
                    @change="runRecommend"
                  />
                </el-form-item>
              </el-col>
              <el-col :span="12" v-if="!isDigitGame">
                <el-form-item label="优化目标">
                  <el-select v-model="recForm.objective" size="small" style="width:100%" @change="runRecommend">
                    <el-option label="最大化达标概率" value="target_probability" />
                    <el-option label="最大化期望命中" value="expected_hits" />
                  </el-select>
                </el-form-item>
              </el-col>
            </el-row>
            <el-form-item>
              <el-checkbox
                v-model="signalApproved"
                @change="runRecommend"
              >仅当算法对照通过置换检验 + BH-FDR 后才勾选此项</el-checkbox>
            </el-form-item>
            <el-button type="primary" @click="runRecommend" :loading="recLoading" style="width:100%">
              生成精确概率最优方案
            </el-button>
          </el-form>

          <div v-if="recommendation" class="rec-result" v-loading="recLoading">
            <el-divider content-position="left">推荐方案</el-divider>
            <div v-if="!isDigitGame" class="balls-line">
              <span class="ball-label">{{ redLabel(lotteryType) }}（{{ recommendation.plan.red_pick }} 个）：</span>
              <el-tag
                v-for="n in recommendation.plan.reds"
                :key="'rr' + n"
                class="num-ball red-ball"
                effect="dark"
              >{{ pad(n) }}</el-tag>
            </div>
            <div v-if="!isDigitGame && hasBlue(lotteryType)" class="balls-line">
              <span class="ball-label">{{ blueLabel(lotteryType) }}（{{ recommendation.plan.blue_pick }} 个）：</span>
              <el-tag
                v-for="n in recommendation.plan.blues"
                :key="'bb' + n"
                class="num-ball blue-ball"
                effect="dark"
              >{{ pad(n) }}</el-tag>
            </div>
            <div v-if="isDigitGame" class="digit-tickets">
              <div class="balls-line" v-for="(row, idx) in (recommendation.plan.digit_tickets || []).slice(0, 12)" :key="'dt'+idx">
                <span class="ball-label">第 {{ idx + 1 }} 注：</span>
                <el-tag v-for="(d, p) in row" :key="'d'+idx+p" class="num-ball red-ball" effect="dark">{{ d }}</el-tag>
              </div>
              <div v-if="recommendation.plan.digit_tickets_truncated" class="metric-hint">
                仅展示前 12 注，共 {{ recommendation.plan.tickets }} 注
              </div>
            </div>

            <el-row :gutter="10" class="rec-metrics">
              <el-col :span="8">
                <div class="mini-metric">
                  <div class="mini-label">注数 / 成本</div>
                  <div class="mini-value">{{ recommendation.plan.tickets }} 注 · ¥{{ recommendation.plan.total_cost }}</div>
                </div>
              </el-col>
              <el-col :span="8">
                <div class="mini-metric">
                  <div class="mini-label">目标概率</div>
                  <div class="mini-value">{{ pct4(recommendation.exact_metrics.target_probability) }}</div>
                </div>
              </el-col>
              <el-col :span="8">
                <div class="mini-metric">
                  <div class="mini-label">期望命中</div>
                  <div class="mini-value">{{ num(recommendation.exact_metrics.expected_hits, 3) }}</div>
                </div>
              </el-col>
            </el-row>

            <el-alert
              :type="signalApproved ? 'warning' : 'info'"
              :closable="false"
              :title="signalApproved ? '概率排序说明' : '诚实提示'"
              :description="recommendation.honesty_note"
              class="honest-alert"
            />

            <div v-if="recommendation.alternatives?.length" class="alt-block">
              <div class="alt-title">同预算可行档位（按目标概率排序）</div>
              <el-table :data="recommendation.alternatives.slice(0, 6)" size="small" max-height="200">
                <el-table-column label="档位" width="110">
                  <template #default="{ row }">
                    {{ row.red_pick }}{{ isDigitGame ? ' 位' : '+' + row.blue_pick }}
                  </template>
                </el-table-column>
                <el-table-column prop="tickets" label="注数" width="85" />
                <el-table-column label="目标概率" width="100">
                  <template #default="{ row }">{{ pct4(row.target_probability) }}</template>
                </el-table-column>
                <el-table-column label="期望命中">
                  <template #default="{ row }">{{ num(row.expected_hits, 3) }}</template>
                </el-table-column>
              </el-table>
            </div>
          </div>
        </el-card>
      </el-col>

      <el-col :xs="24" :lg="13">
        <el-card shadow="hover" class="section-card" v-loading="baselineLoading">
          <template #header>
            <div class="card-head">
              <span>📈 精确概率曲线</span>
              <span class="card-sub">超几何 / 二项分布理论值，非历史拟合</span>
            </div>
          </template>
          <div ref="curveChart" class="chart-box"></div>
          <p class="chart-note">
            {{ isDigitGame
              ? '数字型每位独立均匀，图示为单注命中位数分布；增加注数只扩大覆盖范围，不改变单注期望。'
              : '选号个数增加会提高达标概率与期望命中，但注数按组合数增长，单注期望回报不变。' }}
          </p>
        </el-card>
      </el-col>
    </el-row>

    <!-- 算法对照评测 -->
    <el-card shadow="hover" class="section-card" style="margin-top:16px;">
      <template #header>
        <div class="card-head">
          <span>🧪 算法对照回测与显著性门控</span>
          <div class="head-actions">
            <el-popover placement="bottom-end" :width="340" trigger="click">
              <template #reference>
                <el-button size="small">回测参数</el-button>
              </template>
              <el-form :model="benchForm" label-position="top" size="small">
                <el-form-item label="输入窗口 seq_len">
                  <el-input-number v-model="benchForm.seq_len" :min="5" :max="1024" style="width:100%" />
                </el-form-item>
                <el-form-item label="最小训练期数">
                  <el-input-number v-model="benchForm.min_train" :min="50" :max="5000" style="width:100%" />
                </el-form-item>
                <el-form-item label="每折测试期数">
                  <el-input-number v-model="benchForm.test_size" :min="20" :max="1000" style="width:100%" />
                </el-form-item>
                <el-form-item label="滚动折数 / 置换次数">
                  <div style="display:flex;gap:8px;">
                    <el-input-number v-model="benchForm.n_folds" :min="1" :max="6" style="width:50%" />
                    <el-input-number v-model="benchForm.n_perm" :min="0" :max="100" style="width:50%" />
                  </div>
                </el-form-item>
              </el-form>
            </el-popover>
            <el-button type="primary" size="small" @click="runBenchmark" :loading="benchLoading">
              运行对照回测
            </el-button>
          </div>
        </div>
      </template>

      <el-alert
        v-if="benchmark"
        :type="benchmark.recommended_strategy === 'L0_random' ? 'info' : 'success'"
        :closable="false"
        show-icon
        class="honest-alert"
        :title="benchmark.recommended_strategy === 'L0_random' ? '门控结论：未发现显著预测信号' : '门控结论：存在通过检验的策略'"
        :description="benchmark.conclusion + `（样本外 ${benchmark.test_periods} 期，共 ${benchmark.total_draws} 期历史；置换检验阈值 ${pct(benchmark.permutation_null?.threshold)}）`"
      />

      <el-table v-if="benchmark?.strategies?.length" :data="benchmark.strategies" size="small" v-loading="benchLoading" style="margin-top:12px;">
        <el-table-column prop="name" label="候选算法" min-width="150" />
        <el-table-column label="样本外命中率" width="130">
          <template #default="{ row }">{{ pct(row.mean) }}</template>
        </el-table-column>
        <el-table-column label="相对基线提升" width="130">
          <template #default="{ row }">
            <span :class="row.lift_vs_baseline >= 0 ? 'lift-up' : 'lift-down'">
              {{ (row.lift_vs_baseline * 100).toFixed(2) }} pp
            </span>
          </template>
        </el-table-column>
        <el-table-column label="95% 置信区间" width="180">
          <template #default="{ row }">[{{ pct(row.ci_low) }}, {{ pct(row.ci_high) }}]</template>
        </el-table-column>
        <el-table-column prop="periods" label="期数" width="80" />
        <el-table-column label="p 值" width="90">
          <template #default="{ row }">{{ row.p_value.toFixed(4) }}</template>
        </el-table-column>
        <el-table-column label="FDR q 值" width="100">
          <template #default="{ row }">{{ row.q_value.toFixed(4) }}</template>
        </el-table-column>
        <el-table-column label="置换 p" width="90">
          <template #default="{ row }">{{ row.perm_p_value?.toFixed(3) }}</template>
        </el-table-column>
        <el-table-column label="门控结论" min-width="200">
          <template #default="{ row }">
            <el-tag :type="row.verdict?.approved ? 'success' : 'info'" size="small">
              {{ row.verdict?.text }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-else-if="!benchLoading" description="点击「运行对照回测」生成 L0/L1 算法对照与显著性检验结果" :image-size="70" />
    </el-card>

    <!-- 模型质量门控 -->
    <el-card shadow="hover" class="section-card" style="margin-top:16px;" v-loading="qualityLoading">
      <template #header>
        <div class="card-head">
          <span>🏛️ 模型评分质量门控（基于 model_score）</span>
          <el-button size="small" @click="loadQuality">刷新</el-button>
        </div>
      </template>
      <div class="quality-summary" v-if="quality">
        <el-tag size="small">模型总数 {{ quality.total_models }}</el-tag>
        <el-tag size="small" type="success">通过 BH-FDR {{ quality.approved_count }}</el-tag>
        <el-tag size="small" type="info">基线 {{ pct(quality.baseline?.total) }}</el-tag>
        <span class="metric-hint">{{ quality.note }}</span>
      </div>
      <el-table v-if="quality?.top_models?.length" :data="quality.top_models" size="small" max-height="320">
        <el-table-column type="index" label="#" width="50" />
        <el-table-column prop="model_name" label="模型" min-width="240" show-overflow-tooltip />
        <el-table-column label="综合命中" width="110">
          <template #default="{ row }">{{ num(row.hit_total, 4) }}</template>
        </el-table-column>
        <el-table-column label="95% 下界" width="110">
          <template #default="{ row }">{{ num(row.ci_low, 4) }}</template>
        </el-table-column>
        <el-table-column prop="evaluated_periods" label="回测期数" width="90" />
        <el-table-column prop="z_score" label="z" width="85" />
        <el-table-column label="p 值" width="95">
          <template #default="{ row }">{{ row.p_value.toExponential(2) }}</template>
        </el-table-column>
        <el-table-column label="q 值" width="95">
          <template #default="{ row }">{{ row.q_value.toExponential(2) }}</template>
        </el-table-column>
        <el-table-column label="门控" width="100">
          <template #default="{ row }">
            <el-tag :type="row.approved ? 'success' : 'info'" size="small">
              {{ row.approved ? '通过' : '未通过' }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-else-if="!qualityLoading" description="暂无模型回测评分" :image-size="70" />
    </el-card>
  </div>
</template>

<script setup>
/**
 * 算法评估与智能推荐页面
 * 展示统一口径随机基线、预算内最优复式覆盖、L0/L1 对照回测与显著性门控、
 * 以及基于 model_score 的置信下界排序（替代历史最高命中率选模）。
 */
import {computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch} from 'vue'
import * as echarts from 'echarts'
import {ElMessage} from 'element-plus'
import {
  getBaseline, getModelQuality, getRecommendation, runBenchmark as runBenchmarkApi
} from '@/api/evaluation'
import {
  GAME_LIST, GAMES, blueLabel, hasBlue, isDigit, redLabel
} from '@/config/games'

const lotteryType = ref('ssq')
const isDigitGame = computed(() => isDigit(lotteryType.value))
const gameSpec = computed(() => GAMES[lotteryType.value] || GAMES.ssq)

const baseline = ref(null)
const baselineLoading = ref(false)
const recommendation = ref(null)
const recLoading = ref(false)
const benchmark = ref(null)
const benchLoading = ref(false)
const quality = ref(null)
const qualityLoading = ref(false)
const loadingAll = ref(false)
const signalApproved = ref(false)
const curveChart = ref(null)
let chartInstance = null

const recForm = reactive({
  budget: 28,
  minRedHits: 4,
  minBlueHits: 1,
  objective: 'target_probability'
})
const benchForm = reactive({
  seq_len: 30,
  min_train: 200,
  test_size: 100,
  n_folds: 3,
  n_perm: 40
})

const pct = (v) => (v == null ? '—' : (Number(v) * 100).toFixed(2) + '%')
const pct4 = (v) => (v == null ? '—' : (Number(v) * 100).toFixed(4) + '%')
const num = (v, d = 2) => (v == null ? '—' : Number(v).toFixed(d))
const pad = (n) => String(n).padStart(2, '0')

const targetRuleText = computed(() => {
  if (!baseline.value) return ''
  const mr = baseline.value.target_rule?.min_red_hits ?? 0
  const mb = baseline.value.target_rule?.min_blue_hits ?? 0
  return isDigitGame.value
    ? `单注至少中 ${mr} 位`
    : `${redLabel(lotteryType.value)}≥${mr}` + (hasBlue(lotteryType.value) ? ` 且 ${blueLabel(lotteryType.value)}≥${mb}` : '')
})

const targetProbability = computed(() => {
  if (!baseline.value) return null
  if (isDigitGame.value) {
    const rows = baseline.value.digit_target_probabilities || []
    const hit = rows.find((r) => r.min_hits === (baseline.value.target_rule?.min_red_hits ?? 0))
    return hit?.probability ?? null
  }
  const rows = baseline.value.coverage_table || []
  const single = rows.find((r) => r.red_pick === gameSpec.value.redCount && r.blue_pick === gameSpec.value.blueCount)
  return single?.target_probability ?? null
})

function defaultFormFor(code) {
  const g = GAMES[code]
  recForm.budget = isDigit(code) ? 10 : (code === 'dlt' ? 56 : 28)
  recForm.minRedHits = isDigit(code) ? Math.max(1, g.redCount - 1) : Math.max(1, g.redCount - 2)
  recForm.minBlueHits = g.blueCount > 0 ? 1 : 0
}

async function loadBaseline() {
  baselineLoading.value = true
  try {
    baseline.value = await getBaseline(lotteryType.value, {
      min_red_hits: recForm.minRedHits,
      min_blue_hits: recForm.minBlueHits
    })
    await nextTick()
    renderCurve()
  } catch (e) {
    ElMessage.error('加载基线失败')
  } finally {
    baselineLoading.value = false
  }
}

async function runRecommend() {
  recLoading.value = true
  try {
    recommendation.value = await getRecommendation(lotteryType.value, {
      budget: recForm.budget,
      min_red_hits: recForm.minRedHits,
      min_blue_hits: recForm.minBlueHits,
      objective: recForm.objective,
      signal_approved: signalApproved.value
    })
    await loadBaseline()
  } catch (e) {
    ElMessage.error('生成推荐方案失败')
  } finally {
    recLoading.value = false
  }
}

async function runBenchmark() {
  benchLoading.value = true
  try {
    benchmark.value = await runBenchmarkApi(lotteryType.value, { ...benchForm })
    ElMessage.success('对照回测完成')
  } catch (e) {
    ElMessage.error('对照回测失败：' + (e.response?.data?.detail || e.message))
  } finally {
    benchLoading.value = false
  }
}

async function loadQuality() {
  qualityLoading.value = true
  try {
    quality.value = await getModelQuality(lotteryType.value)
  } catch (e) {
    ElMessage.error('加载模型质量分析失败')
  } finally {
    qualityLoading.value = false
  }
}

async function loadAll() {
  loadingAll.value = true
  try {
    await Promise.all([loadBaseline(), loadQuality()])
    await runRecommend()
  } finally {
    loadingAll.value = false
  }
}

function onGameChange() {
  defaultFormFor(lotteryType.value)
  benchmark.value = null
  loadAll()
}

function renderCurve() {
  if (!curveChart.value || !baseline.value) return
  if (!chartInstance) chartInstance = echarts.init(curveChart.value)
  const rows = baseline.value.coverage_table || []
  const option = isDigitGame.value
    ? {
        tooltip: { trigger: 'axis' },
        grid: { left: 52, right: 24, top: 36, bottom: 40 },
        xAxis: { type: 'category', name: '命中位数', data: (baseline.value.digit_target_probabilities || []).map((r) => r.min_hits + ' 位') },
        yAxis: { type: 'value', name: '单注概率 (%)', axisLabel: { formatter: '{value}%' } },
        series: [{
          type: 'bar',
          barMaxWidth: 46,
          data: (baseline.value.digit_target_probabilities || []).map((r) => Number((r.probability * 100).toFixed(4))),
          itemStyle: { color: '#409EFF' }
        }]
      }
    : {
        tooltip: { trigger: 'axis' },
        legend: { data: ['期望命中数', '目标达标概率'], top: 0 },
        grid: { left: 52, right: 58, top: 44, bottom: 44 },
        xAxis: { type: 'category', name: '前段选号个数', data: rows.map((r) => r.red_pick) },
        yAxis: [
          { type: 'value', name: '期望命中', position: 'left' },
          { type: 'value', name: '达标概率 (%)', position: 'right', axisLabel: { formatter: '{value}%' } }
        ],
        series: [
          {
            name: '期望命中数', type: 'bar', barMaxWidth: 28, yAxisIndex: 0,
            data: rows.map((r) => r.expected_hits), itemStyle: { color: '#409EFF' }
          },
          {
            name: '目标达标概率', type: 'line', yAxisIndex: 1, smooth: true, symbolSize: 7,
            data: rows.map((r) => Number((r.target_probability * 100).toFixed(4))),
            itemStyle: { color: '#E6A23C' }
          }
        ]
      }
  chartInstance.setOption(option, true)
}

function handleResize() { chartInstance?.resize() }
watch(lotteryType, () => { benchmark.value = null })
onMounted(() => {
  defaultFormFor(lotteryType.value)
  loadAll()
  window.addEventListener('resize', handleResize)
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  chartInstance?.dispose()
  chartInstance = null
})
</script>

<style scoped>
.eval-container { max-width: 1480px; margin: 0 auto; }
.intro-card { margin-bottom: 16px; }
.intro-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.intro-head h2 { margin: 0; font-size: 20px; font-weight: 600; }
.intro-sub { margin: 4px 0 0; color: #909399; font-size: 13px; }
.honest-alert { margin-top: 12px; }
.game-bar { margin-top: 14px; }
.metric-row { margin-bottom: 16px; }
.metric-card { background: #fff; border: 1px solid #ebeef5; border-radius: 8px; padding: 14px 16px; height: 100%; }
.metric-label { color: #909399; font-size: 12px; }
.metric-value { font-size: 24px; font-weight: 600; color: #303133; margin: 6px 0 4px; }
.muted-value { color: #909399; }
.metric-hint { color: #909399; font-size: 12px; line-height: 1.5; }
.section-row { margin-bottom: 16px; }
.section-card { height: 100%; }
.card-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; font-weight: 600; }
.card-sub { font-size: 12px; color: #909399; font-weight: 400; }
.head-actions { display: flex; gap: 8px; align-items: center; }
.rec-form { margin-bottom: 4px; }
.rec-result { margin-top: 8px; }
.balls-line { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.ball-label { font-size: 13px; color: #606266; }
.num-ball { min-width: 30px; height: 30px; line-height: 28px; text-align: center; padding: 0 6px; font-size: 14px; font-weight: 600; border-radius: 50%; }
.red-ball { background: #f56c6c; border-color: #f56c6c; }
.blue-ball { background: #409eff; border-color: #409eff; }
.rec-metrics { margin: 14px 0; }
.mini-metric { background: #f5f7fa; border-radius: 6px; padding: 10px; text-align: center; }
.mini-label { font-size: 12px; color: #909399; }
.mini-value { font-size: 15px; font-weight: 600; color: #303133; margin-top: 4px; }
.alt-block { margin-top: 12px; }
.alt-title { font-size: 13px; color: #606266; margin-bottom: 8px; }
.chart-box { width: 100%; height: 340px; }
.chart-note { font-size: 12px; color: #909399; margin: 6px 0 0; line-height: 1.6; }
.quality-summary { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
.lift-up { color: #f56c6c; font-weight: 600; }
.lift-down { color: #67c23a; font-weight: 600; }
@media (max-width: 768px) {
  .metric-value { font-size: 20px; }
  .chart-box { height: 280px; }
}
</style>

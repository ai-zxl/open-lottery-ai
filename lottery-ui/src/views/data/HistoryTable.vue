<template>
  <div class="history-table-wrap">
    <!-- 彩种切换：数字彩 Tab 内可切换 3D / 排列三 / 排列五 -->
    <div class="ht-toolbar">
      <el-radio-group v-if="digitSwitch" v-model="currentGame" size="default" @change="onGameChange">
        <el-radio-button v-for="code in DIGIT_CODES" :key="code" :value="code">
          {{ gameName(code) }}
        </el-radio-button>
      </el-radio-group>

      <el-checkbox-group v-model="activeGroups" size="small" class="ht-groups">
        <el-checkbox-button v-for="g in GROUPS" :key="g.key" :value="g.key">
          {{ g.label }}
        </el-checkbox-button>
      </el-checkbox-group>

      <div class="ht-actions">
        <el-button size="small" @click="activeGroups = GROUPS.map(g => g.key)">全部字段</el-button>
        <el-button size="small" @click="activeGroups = ['core', 'parity']">默认字段</el-button>
      </div>
    </div>

    <div class="ht-meta">
      <span>共 <b>{{ total.toLocaleString() }}</b> 期</span>
      <span class="ht-divider">|</span>
      <span>当前显示 <b>{{ visibleColumns.length }}</b> 个统计字段（含期号/日期/号码）</span>
      <span class="ht-divider">|</span>
      <span class="ht-hint">表头悬停可查看字段口径 · 左右滑动表格查看更多列</span>
      <el-select v-model="pageSize" size="small" class="ht-page-size" @change="onPageSizeChange">
        <el-option :value="20" label="每页 20 条" />
        <el-option :value="50" label="每页 50 条" />
        <el-option :value="100" label="每页 100 条" />
      </el-select>
    </div>

    <el-table
      :data="rows"
      v-loading="loading"
      border
      stripe
      size="small"
      style="width: 100%"
      class="ht-table"
      empty-text="暂无开奖数据"
    >
      <el-table-column prop="issue_num" label="期号" width="105" fixed="left" align="center" />
      <el-table-column prop="draw_date" label="开奖日期" width="108" fixed="left" align="center" />

      <!-- 前段号码（红球 / 前区 / 数字位） -->
      <el-table-column :label="redLabel(currentGame)" min-width="200" align="center">
        <template #default="{ row }">
          <span
            v-for="(n, i) in numbersOf(currentGame, row).reds"
            :key="i"
            class="ht-ball"
            :class="isDigit(currentGame) ? 'ball-digit' : 'ball-red'"
            :title="isDigit(currentGame) ? (positionNames(currentGame)[i] || `第${i + 1}位`) : `${redLabel(currentGame)} ${i + 1}`"
          >{{ fmtBall(n) }}</span>
        </template>
      </el-table-column>

      <!-- 后段号码（蓝球 / 后区） -->
      <el-table-column v-if="hasBlue(currentGame)" :label="blueLabel(currentGame)" :min-width="hasBlue(currentGame) && currentGame === 'dlt' ? 96 : 72" align="center">
        <template #default="{ row }">
          <span
            v-for="(n, i) in numbersOf(currentGame, row).blues"
            :key="i"
            class="ht-ball"
            :class="currentGame === 'ssq' ? 'ball-blue' : 'ball-back'"
          >{{ fmtBall(n) }}</span>
        </template>
      </el-table-column>

      <!-- 动态统计字段 -->
      <el-table-column
        v-for="col in visibleColumns"
        :key="col.key"
        :prop="col.prop"
        :label="col.label"
        :width="col.width || 82"
        align="center"
      >
        <template #header>
          <el-tooltip v-if="col.tip" :content="col.tip" placement="top" :show-after="300">
            <span class="ht-header-label">{{ col.label }}</span>
          </el-tooltip>
          <span v-else class="ht-header-label">{{ col.label }}</span>
        </template>
        <template #default="{ row }">
          <span :class="valueClass(row, col)">{{ formatCell(row, col) }}</span>
        </template>
      </el-table-column>
    </el-table>

    <div class="ht-pagination">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        :layout="isMobile ? 'prev, pager, next' : 'total, sizes, prev, pager, next, jumper'"
        :page-sizes="[20, 50, 100]"
        size="small"
        background
        @current-change="loadData"
        @size-change="onPageSizeChange"
      />
    </div>
  </div>
</template>

<script setup>
/**
 * 历史开奖明细表（配置驱动，覆盖 ssq / dlt / fc3d / pl3 / pl5 全部彩种）。
 * 数据库已预计算完整的和值/跨度/奇偶/大小/质合/余数/区间/连号/重复/AC值等字段，
 * 按语义分组展示，支持字段组勾选、全部字段展开与分页条数切换。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useWindowSize } from '@vueuse/core'
import { listHistoryData } from '@/api/data'
import { gameName, hasBlue, isDigit, numbersOf, positionNames, redLabel, blueLabel } from '@/config/games'

const props = defineProps({
  game: { type: String, default: 'ssq' },
  digitSwitch: { type: Boolean, default: false }
})

const { width } = useWindowSize()
const isMobile = computed(() => width.value < 768)

const DIGIT_CODES = ['fc3d', 'pl3', 'pl5']
const GROUPS = [
  { key: 'core', label: '核心统计' },
  { key: 'parity', label: '奇偶大小 · 质合' },
  { key: 'zone', label: '区间 · 除3余数' },
  { key: 'continuity', label: '连号 · 重复 · 形态' },
  { key: 'detail', label: '后区 / 整体详情' }
]

const currentGame = ref(props.game)
const activeGroups = ref(['core', 'parity'])
const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const loading = ref(false)

watch(() => props.game, (v) => {
  currentGame.value = v
  onGameChange()
})

/** 按彩种生成统计列配置 */
function buildColumns(code) {
  const p = code === 'ssq' ? 'red' : code === 'dlt' ? 'front' : 'digit'
  const digit = isDigit(code)
  const smallBound = code === 'ssq' ? '16' : code === 'dlt' ? '17' : '4'
  const bigBound = code === 'ssq' ? '17' : code === 'dlt' ? '18' : '5'
  const c = (prop, label, group, width = 80, tip = '', type = '') =>
    ({ key: `${group}_${prop}`, prop, label, group, width, tip, type })

  const cols = [
    // ===== 核心统计 =====
    c('weekday', '星期', 'core', 68, '开奖日星期（1=周一，7=周日）', 'weekday'),
    c(`${p}_summation`, '和值', 'core', 72, `${digit ? '各位数字' : redLabel(code)}之和`),
    c(`${p}_summation_tail`, '和值尾', 'core', 78, '和值的个位数字'),
    c(`${p}_span`, '跨度', 'core', 72, '最大号 - 最小号'),
    c(`${p}_max`, '最大', 'core', 68, '最大号码'),
    c(`${p}_min`, '最小', 'core', 68, '最小号码'),
    c(`${p}_first_last_sum`, '首尾和', 'core', 78, '最小号 + 最大号'),
    c(`${p}_middle_avg`, '均值', 'core', 74, '号码算术平均值', 'decimal'),
    c(`${p}_std_dev`, '标准差', 'core', 82, '号码离散程度', 'decimal4'),
    c(`${p}_ac_value`, 'AC值', 'core', 74, '算术复杂度：不同差值数 - (号码个数 - 1)'),

    // ===== 奇偶大小 · 质合 =====
    c(`${p}_odd_count`, '奇数', 'parity', 68, '奇数个数'),
    c(`${p}_even_count`, '偶数', 'parity', 68, '偶数个数'),
    c(`${p}_big_count`, '大数', 'parity', 68, `大数个数（${bigBound} 及以上）`),
    c(`${p}_small_count`, '小数', 'parity', 68, `小数个数（${smallBound} 及以下）`),
    c(`${p}_prime_count`, '质数', 'parity', 68, digit ? '质数个数（2/3/5/7）' : '质数个数'),
    c(`${p}_composite_count`, '合数', 'parity', 68, digit ? '非质数个数（0/1/4/6/8/9）' : '合数个数'),
    c('__odd_even_ratio', '奇偶比', 'parity', 78, '奇数 : 偶数', 'odd_even_ratio'),
    c('__big_small_ratio', '大小比', 'parity', 78, '大数 : 小数', 'big_small_ratio'),

    // ===== 区间 · 除3余数 =====
    ...(digit
      ? [c('digit_unique_count', '不同数字', 'zone', 82, '本期不同数字的个数')]
      : [
          c(`${p}_zone1_count`, '一区', 'zone', 68, code === 'ssq' ? '一区个数（1-11）' : '一区个数（1-12）'),
          c(`${p}_zone2_count`, '二区', 'zone', 68, code === 'ssq' ? '二区个数（12-22）' : '二区个数（13-24）'),
          c(`${p}_zone3_count`, '三区', 'zone', 68, code === 'ssq' ? '三区个数（23-33）' : '三区个数（25-35）')
        ]),
    c(`${p}_mod0_count`, '除3余0', 'zone', 78, '除以 3 余 0 的个数'),
    c(`${p}_mod1_count`, '除3余1', 'zone', 78, '除以 3 余 1 的个数'),
    c(`${p}_mod2_count`, '除3余2', 'zone', 78, '除以 3 余 2 的个数'),

    // ===== 连号 · 重复 · 形态 =====
    c(`${p}_consecutive_groups`, '连号组数', 'continuity', 82, '相邻号码连续出现的组数'),
    c(`${p}_consecutive_max_len`, '最大连长', 'continuity', 82, '最长连续号码的长度'),
    c(`${p}_repeat_count`, '上期重号', 'continuity', 82, digit ? '与上期同位相同的个数' : '与上期相同号码的个数'),
    ...(digit
      ? [
          c('repeat_all_flag', '上期全同', 'continuity', 82, '是否与上期开奖号码完全相同', 'yesno'),
          c('pattern_type', '形态', 'continuity', 96, digit && code !== 'pl5' ? '豹子 / 组三 / 组六' : '重复数字形态')
        ]
      : [c('special_pattern', '特殊形态', 'continuity', 100, '特殊形态标记')]),

    // ===== 后区 / 整体详情 =====
    ...(code === 'ssq' ? [
      c('blue_odd_even', '蓝球奇偶', 'detail', 84, '蓝球奇数/偶数', 'en_oe'),
      c('blue_size', '蓝球大小', 'detail', 84, '蓝球大小（1-8 小，9-16 大）', 'en_bs'),
      c('blue_mod3', '蓝除3余', 'detail', 84, '蓝球除以 3 的余数'),
      c('blue_mod4', '蓝除4余', 'detail', 84, '蓝球除以 4 的余数'),
      c('blue_repeat_flag', '蓝球重号', 'detail', 84, '蓝球是否与上期相同', 'yesno'),
      c('total_sum', '整体和值', 'detail', 82, '红球 + 蓝球之和'),
      c('total_odd_count', '整体奇数', 'detail', 82, '全部号码中奇数个数'),
      c('total_even_count', '整体偶数', 'detail', 82, '全部号码中偶数个数'),
      c('total_small_count', '整体小数', 'detail', 82, '全部号码中小数个数'),
      c('total_big_count', '整体大数', 'detail', 82, '全部号码中大数个数')
    ] : code === 'dlt' ? [
      c('back_summation', '后区和值', 'detail', 82, '后区两号之和'),
      c('back_summation_tail', '后区尾', 'detail', 80, '后区和值个位'),
      c('back_span', '后区跨度', 'detail', 82, '后区两号之差'),
      c('back_odd_count', '后区奇数', 'detail', 82, '后区奇数个数'),
      c('back_even_count', '后区偶数', 'detail', 82, '后区偶数个数'),
      c('back_small_count', '后区小数', 'detail', 82, '后区小数个数（1-6）'),
      c('back_big_count', '后区大数', 'detail', 82, '后区大数个数（7-12）'),
      c('back_repeat_count', '后区重号', 'detail', 82, '后区与上期重复号码个数'),
      c('back_repeat_flag_front', '后前区重', 'detail', 84, '后区号码是否与前区重复', 'yesno'),
      c('total_summation', '总合值', 'detail', 80, '前区 + 后区之和'),
      c('total_odd_count', '整体奇数', 'detail', 82, '全部号码中奇数个数'),
      c('total_even_count', '整体偶数', 'detail', 82, '全部号码中偶数个数')
    ] : [
      c('total_summation', '整体和值', 'detail', 82, '各位数字之和'),
      c('total_odd_count', '整体奇数', 'detail', 82, '奇数个数'),
      c('total_even_count', '整体偶数', 'detail', 82, '偶数个数')
    ])
  ]
  return cols
}

const visibleColumns = computed(() => {
  const cols = buildColumns(currentGame.value)
  return cols.filter(col => activeGroups.value.includes(col.group))
})

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
const fmtBall = (n) => (n === null || n === undefined || n === '' ? '-' : String(n).padStart(2, '0'))
const formatCell = (row, col) => {
  const v = row[col.prop]
  if (v === null || v === undefined || v === '') return '-'
  switch (col.type) {
    case 'weekday': return WEEKDAYS[Number(v) - 1] || String(v)
    case 'decimal': return Number(v).toFixed(2)
    case 'decimal4': return Number(v).toFixed(4)
    case 'yesno': return Number(v) === 1 ? '是' : '否'
    case 'en_oe': return v === 'odd' ? '奇' : v === 'even' ? '偶' : String(v)
    case 'en_bs': return v === 'small' ? '小' : v === 'big' ? '大' : String(v)
    case 'odd_even_ratio': return `${row[`${prefix()}_odd_count`] ?? '-'} : ${row[`${prefix()}_even_count`] ?? '-'}`
    case 'big_small_ratio': return `${row[`${prefix()}_big_count`] ?? '-'} : ${row[`${prefix()}_small_count`] ?? '-'}`
    default: return String(v)
  }
}
const prefix = () => currentGame.value === 'ssq' ? 'red' : currentGame.value === 'dlt' ? 'front' : 'digit'
const valueClass = (row, col) => {
  const v = row[col.prop]
  return v === null || v === undefined || v === '' ? 'ht-empty' : ''
}

const loadData = async () => {
  loading.value = true
  try {
    const res = await listHistoryData(currentGame.value, {
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value
    })
    rows.value = res.items || []
    total.value = res.total || 0
  } catch (e) {
    console.error('加载历史开奖数据失败:', e)
    rows.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

const onGameChange = () => {
  page.value = 1
  rows.value = []
  total.value = 0
  loadData()
}
const onPageSizeChange = () => {
  page.value = 1
  loadData()
}

// 字段组变化时无需重新请求，仅切换列
onMounted(loadData)
</script>

<style scoped>
.history-table-wrap {
  width: 100%;
}
.ht-toolbar {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.ht-groups {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.ht-actions {
  margin-left: auto;
  display: flex;
  gap: 8px;
}
.ht-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #606266;
  background: #f5f7fa;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 8px 12px;
  margin-bottom: 10px;
}
.ht-meta b {
  color: #409eff;
}
.ht-divider {
  color: #dcdfe6;
}
.ht-hint {
  color: #909399;
}
.ht-page-size {
  margin-left: auto;
  width: 116px;
}
.ht-table {
  font-size: 12px;
}
.ht-table :deep(.el-table__header-wrapper th) {
  padding: 6px 0;
  background: #f5f7fa;
  color: #303133;
  font-weight: 600;
}
.ht-table :deep(.el-table__cell) {
  padding: 5px 0;
}
.ht-header-label {
  cursor: help;
  border-bottom: 1px dotted #c0c4cc;
}
.ht-ball {
  display: inline-block;
  min-width: 22px;
  height: 22px;
  line-height: 22px;
  text-align: center;
  border-radius: 50%;
  font-size: 11px;
  font-weight: 700;
  margin: 1px 2px;
  color: #fff;
}
.ball-red {
  background: linear-gradient(145deg, #f56c6c, #e64242);
}
.ball-blue {
  background: linear-gradient(145deg, #409eff, #1d7be0);
}
.ball-back {
  background: linear-gradient(145deg, #e6a23c, #d48806);
}
.ball-digit {
  background: linear-gradient(145deg, #606266, #303133);
}
.ht-empty {
  color: #c0c4cc;
}
.ht-pagination {
  margin-top: 14px;
  display: flex;
  justify-content: center;
}
@media (max-width: 768px) {
  .ht-actions {
    margin-left: 0;
  }
  .ht-page-size {
    margin-left: 0;
  }
}
</style>

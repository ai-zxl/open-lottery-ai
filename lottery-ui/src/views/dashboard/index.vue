<template>
  <div class="dashboard-container">
    <el-row :gutter="20">
      <!-- 各彩种最新一期（双色球/大乐透/福彩3D/排列三/排列五） -->
      <el-col v-for="game in GAME_LIST" :key="game.code" :xs="24" :sm="12" :md="8">
        <el-card shadow="hover" class="lottery-card">
          <template #header>
            <div class="card-header">
              <span>{{ game.icon }} {{ game.name }}最新一期</span>
              <el-button size="small" type="primary" plain @click="fetchLatest(game.code)">
                刷新
              </el-button>
            </div>
          </template>
          <div v-if="latest[game.code]" class="card-body">
            <div class="issue-row"><strong>期号：</strong>{{ latest[game.code].issue_num }}</div>
            <div class="ball-row">
              <span class="label">{{ redLabel(game.code) }}：</span>
              <el-tag
                v-for="(n, i) in numbersOf(game.code, latest[game.code]).reds"
                :key="i"
                size="small"
                :type="redTagType(game.code)"
                class="ball-tag"
              >
                {{ n }}
              </el-tag>
            </div>
            <div v-if="hasBlue(game.code)" class="ball-row">
              <span class="label">{{ blueLabel(game.code) }}：</span>
              <el-tag
                v-for="(n, i) in numbersOf(game.code, latest[game.code]).blues"
                :key="i"
                size="small"
                :type="game.code === 'ssq' ? 'primary' : 'success'"
                class="ball-tag"
              >
                {{ n }}
              </el-tag>
            </div>
            <div class="stats-row">
              <span><strong>和值：</strong>{{ sumValue(game.code, latest[game.code]) }}</span>
              <span><strong>跨度：</strong>{{ spanValue(game.code, latest[game.code]) }}</span>
            </div>
          </div>
          <div v-else class="empty-state">暂无数据</div>
        </el-card>
      </el-col>

      <!-- 模型列表卡片（带分页） -->
      <el-col :xs="24" :sm="24" :md="8">
        <el-card shadow="hover" class="lottery-card model-card">
          <template #header>
            <div class="card-header">
              <span>🧠 已训练模型</span>
              <div class="header-actions">
                <el-badge :value="totalModels" :hidden="totalModels === 0" type="primary">
                  <span style="font-size:13px;color:#909399;">共 {{ totalModels }} 个</span>
                </el-badge>
                <el-button size="small" type="primary" plain @click="fetchModels">
                  刷新
                </el-button>
              </div>
            </div>
          </template>

          <!-- 模型表格 -->
          <el-table
            v-if="paginatedModels.length > 0"
            :data="paginatedModels"
            stripe
            size="small"
            style="width:100%;"
            max-height="280"
          >
            <el-table-column
              prop="name"
              label="模型名称"
              min-width="180"
              show-overflow-tooltip
            >
              <template #default="{ row }">
                <span class="model-name">
                  <el-icon><Document /></el-icon>
                  {{ row.name }}
                </span>
              </template>
            </el-table-column>
            <el-table-column
              prop="size"
              label="大小"
              width="80"
              align="center"
            >
              <template #default="{ row }">
                <span class="model-size">{{ row.size || '-' }}</span>
              </template>
            </el-table-column>
            <el-table-column
              label="操作"
              width="80"
              align="center"
              fixed="right"
            >
              <template #default="{ row }">
                <el-button
                  type="primary"
                  link
                  size="small"
                  @click="handleDownload(row.name)"
                >
                  下载
                </el-button>
              </template>
            </el-table-column>
          </el-table>

          <!-- 空状态 -->
          <div v-else class="empty-state">暂无模型</div>

          <!-- 分页 -->
          <div v-if="totalModels > 0" class="pagination-wrapper">
            <el-pagination
              v-model:current-page="currentPage"
              v-model:page-size="pageSize"
              :page-sizes="[5, 10, 20, 50]"
              :total="totalModels"
              layout="total, sizes, prev, pager, next"
              small
              @size-change="onPageSizeChange"
              @current-change="onPageChange"
            />
          </div>
        </el-card>
      </el-col>

      <!-- 算法评估与推荐入口 -->
      <el-col :xs="24" :sm="24" :md="8">
        <el-card shadow="hover" class="lottery-card eval-entry-card">
          <template #header>
            <div class="card-header"><span>📐 算法评估与推荐</span></div>
          </template>
          <div class="eval-entry-body">
            <p>统一口径基线、严格样本外回测、置换检验 + BH-FDR 门控，以及预算内精确概率最优的复式覆盖方案。</p>
            <p class="eval-entry-hint">覆盖双色球、大乐透、福彩3D、排列三、排列五全部五个彩种。</p>
            <el-button type="primary" style="width:100%;margin-top:12px;" @click="$router.push('/evaluation')">
              进入评估与推荐
            </el-button>
          </div>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
/**
 * 仪表盘页面
 * 显示最新开奖数据和已训练模型
 */
import {computed, onMounted, ref} from 'vue'
import {getLatestData} from '@/api/data'
import {downloadModel, listModels} from '@/api/model'
import {GAME_LIST, blueLabel, hasBlue, isDigit, numbersOf, redLabel} from '@/config/games'
import {Document} from '@element-plus/icons-vue'
import {ElMessage} from 'element-plus'

// ----- 各彩种最新开奖数据：{ 彩种: 记录 } -----
const latest = ref({})

// ----- 模型列表（原始数据） -----
const allModels = ref([])
const loadingModels = ref(false)

// ----- 分页参数 -----
const currentPage = ref(1)
const pageSize = ref(10)

// ----- 计算属性：模型总数 -----
const totalModels = computed(() => allModels.value.length)

// ----- 计算属性：当前页模型数据 -----
const paginatedModels = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  const end = start + pageSize.value
  return allModels.value.slice(start, end)
})

// ----- 号码标签配色：数字型统一用 primary，选号型按前段区分 -----
const redTagType = (code) => {
  if (isDigit(code)) return 'primary'
  return code === 'ssq' ? 'danger' : 'warning'
}

// ----- 和值 / 跨度：数字型与选号型字段名不同 -----
const sumValue = (code, row) => {
  if (!row) return '-'
  if (isDigit(code)) return row.digit_summation
  return code === 'ssq' ? row.red_summation : row.front_summation
}

const spanValue = (code, row) => {
  if (!row) return '-'
  if (isDigit(code)) return row.digit_span
  return code === 'ssq' ? row.red_span : row.front_span
}

// ----- 获取指定彩种最新一期 -----
const fetchLatest = async (code) => {
  try {
    latest.value[code] = await getLatestData(code)
  } catch (e) {
    // 该彩种尚未导入数据时接口返回 404，页面显示空状态即可
    latest.value[code] = null
  }
}

// ----- 获取模型列表 -----
const fetchModels = async () => {
  loadingModels.value = true
  try {
    const res = await listModels()
    // 只保留 .pt 文件（模型文件），过滤掉 .joblib
    const modelFiles = (res.models || [])
      .filter(name => name.endsWith('.pt'))
      // 按时间戳降序排列（最新在前）
      .sort((a, b) => {
        const timeA = parseInt(a.split('_').pop().replace('.pt', '')) || 0
        const timeB = parseInt(b.split('_').pop().replace('.pt', '')) || 0
        return timeB - timeA
      })
      .map(name => ({
        name,
        size: formatFileSize(name) // 模拟文件大小
      }))
    allModels.value = modelFiles
    // 重置到第一页
    currentPage.value = 1
  } catch (e) {
    console.error('获取模型列表失败:', e)
    ElMessage.error('加载模型列表失败')
  } finally {
    loadingModels.value = false
  }
}

// ----- 格式化文件大小（模拟） -----
const formatFileSize = (name) => {
  // 实际项目可从后端获取文件大小，这里用随机值模拟
  const sizes = ['1.2 MB', '2.5 MB', '3.8 MB', '4.1 MB', '1.8 MB', '2.2 MB', '3.5 MB']
  const idx = name.length % sizes.length
  return sizes[idx] || '2.0 MB'
}

// ----- 下载模型 -----
const handleDownload = async (modelName) => {
  try {
    const blob = await downloadModel(modelName)
    // 创建下载链接
    const url = window.URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = modelName
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    window.URL.revokeObjectURL(url)
    ElMessage.success(`开始下载: ${modelName}`)
  } catch (e) {
    console.error('下载失败:', e)
    ElMessage.error('下载失败：' + (e.message || '未知错误'))
  }
}

// ----- 分页事件 -----
const onPageChange = (page) => {
  currentPage.value = page
}

const onPageSizeChange = (size) => {
  pageSize.value = size
  currentPage.value = 1
}

// ----- 生命周期 -----
onMounted(() => {
  GAME_LIST.forEach(game => fetchLatest(game.code))
  fetchModels()
})
</script>

<style scoped>
/* ===== 页面容器 ===== */
.dashboard-container {
  padding: 20px;
}

@media (max-width: 768px) {
  .dashboard-container {
    padding: 10px;
  }
}

/* ===== 卡片通用 ===== */
.lottery-card {
  height: 100%;
  transition: transform 0.2s;
}
.lottery-card:hover {
  transform: translateY(-2px);
}
.eval-entry-body { font-size: 13px; color: #606266; line-height: 1.7; }
.eval-entry-body p { margin: 0 0 8px; }
.eval-entry-hint { color: #909399; font-size: 12px; }

/* ===== 卡片头部 ===== */
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.header-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

/* ===== 卡片内容 ===== */
.card-body {
  font-size: 14px;
  line-height: 1.8;
}
.issue-row {
  margin-bottom: 8px;
  font-size: 15px;
  color: #303133;
}
.ball-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  margin-bottom: 6px;
}
.ball-row .label {
  font-weight: 500;
  margin-right: 6px;
  min-width: 36px;
  color: #606266;
}
.ball-tag {
  margin: 2px 4px 2px 0;
  font-weight: 600;
}
.stats-row {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid #ebeef5;
  color: #606266;
}
.stats-row strong {
  color: #303133;
}

/* ===== 空状态 ===== */
.empty-state {
  color: #909399;
  text-align: center;
  padding: 20px 0;
  font-size: 14px;
}

/* ===== 模型卡片 ===== */
.model-card :deep(.el-card__body) {
  padding: 12px 16px 8px;
}
.model-card :deep(.el-table) {
  font-size: 13px;
}
.model-card :deep(.el-table .cell) {
  padding: 4px 0;
}
.model-name {
  display: flex;
  align-items: center;
  gap: 6px;
  font-family: 'Consolas', 'Courier New', monospace;
  font-size: 13px;
}
.model-name .el-icon {
  font-size: 16px;
  color: #409EFF;
  flex-shrink: 0;
}
.model-size {
  font-size: 12px;
  color: #909399;
}

/* ===== 分页 ===== */
.pagination-wrapper {
  display: flex;
  justify-content: flex-end;
  padding-top: 12px;
  border-top: 1px solid #ebeef5;
  margin-top: 8px;
}
.pagination-wrapper :deep(.el-pagination) {
  padding: 0;
}

/* ===== 移动端适配 ===== */
@media (max-width: 768px) {
  .lottery-card {
    margin-bottom: 16px;
  }
  .card-body {
    font-size: 13px;
  }
  .ball-tag {
    font-size: 12px;
    padding: 0 8px;
    height: 24px;
  }
  .stats-row {
    gap: 12px;
    font-size: 13px;
  }
  .model-card :deep(.el-table) {
    font-size: 12px;
  }
  .model-name {
    font-size: 12px;
  }
  .pagination-wrapper {
    justify-content: center;
  }
  .header-actions {
    gap: 8px;
  }
  .header-actions .el-badge {
    font-size: 12px;
  }
}

@media (max-width: 480px) {
  .card-header {
    flex-direction: column;
    align-items: flex-start;
  }
  .header-actions {
    width: 100%;
    justify-content: space-between;
  }
  .model-card :deep(.el-table .cell) {
    padding: 2px 0;
  }
}
</style>
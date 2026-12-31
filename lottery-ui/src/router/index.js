/**
 * Vue Router 配置
 * 定义路由映射和页面懒加载
 */
import {createRouter, createWebHistory} from 'vue-router'
import {ElMessage} from 'element-plus'

const routes = [
  { path: '/', redirect: '/dashboard' },
  {
    path: '/dashboard',
    component: () => import('@/views/dashboard/index.vue'),
    meta: { title: '首页' }
  },
  {
    path: '/data',
    component: () => import('@/views/data/index.vue'),
    meta: { title: '数据管理' }
  },
  {
    path: '/training',
    component: () => import('@/views/training/index.vue'),
    meta: { title: '模型训练' }
  },
  {
    path: '/predict',
    component: () => import('@/views/predict/index.vue'),
    meta: { title: '预测结果' }
  },
  {
    path: '/analysis',
    component: () => import('@/views/analysis/index.vue'),
    meta: { title: '预测分析' }
  },
  {
    path: '/evaluation',
    component: () => import('@/views/evaluation/index.vue'),
    meta: { title: '算法评估' }
  },
  {
    path: '/hit-analysis',
    component: () => import('@/views/hit-analysis/index.vue'),
    meta: { title: '历史数据分析' }
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

// 切换页面时清理遗留的全局消息，避免上一页的提示跟随到所有页面
router.beforeEach(() => {
  ElMessage.closeAll()
})

export default router
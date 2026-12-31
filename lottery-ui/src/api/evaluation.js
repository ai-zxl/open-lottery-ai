/**
 * 评估与推荐 API
 * 覆盖双色球、大乐透、福彩3D、排列三、排列五全部五个彩种。
 */
import request from '@/utils/request'

/** 精确随机基线与档位覆盖表 */
export function getBaseline(lotteryType, params = {}) {
  return request({
    url: `/evaluation/baseline/${lotteryType}`,
    method: 'get',
    params
  })
}

/** 同测试集算法对照评测（L0/L1/L2 + 置换检验 + BH-FDR） */
export function runBenchmark(lotteryType, params = {}) {
  return request({
    url: `/evaluation/benchmark/${lotteryType}`,
    method: 'post',
    data: params,
    timeout: 300000
  })
}

/** 基于 model_score 的置信下界与 FDR 门控分析 */
export function getModelQuality(lotteryType, limit = 10) {
  return request({
    url: `/evaluation/model-quality/${lotteryType}`,
    method: 'get',
    params: { limit }
  })
}

/** 预算内复式覆盖优化推荐 */
export function getRecommendation(lotteryType, data = {}) {
  return request({
    url: `/evaluation/recommend/${lotteryType}`,
    method: 'post',
    data
  })
}

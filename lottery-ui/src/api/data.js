/**
 * 数据查询 API
 * 包含双色球（ssq）和大乐透（dlt）的历史数据接口
 */
import request from '@/utils/request'

/**
 * 获取双色球历史数据（分页）
 * @param {Object} params - 查询参数
 * @param {number} params.limit - 每页条数
 * @param {number} params.offset - 偏移量
 * @returns {Promise} 返回分页数据 { items, total }
 */
export function listSSQData(params) {
  return request({
    url: '/data/ssq',
    method: 'get',
    params
  })
}

/**
 * 获取最新一期双色球
 * @returns {Promise} 返回最新一条记录
 */
export function getLatestSSQ() {
  return request({
    url: '/data/ssq/latest',
    method: 'get'
  })
}

/**
 * 获取大乐透历史数据（分页）
 * @param {Object} params - 查询参数
 * @param {number} params.limit - 每页条数
 * @param {number} params.offset - 偏移量
 * @returns {Promise} 返回分页数据
 */
export function listDLTData(params) {
  return request({
    url: '/data/dlt',
    method: 'get',
    params
  })
}

/**
 * 获取最新一期大乐透
 * @returns {Promise} 返回最新一条记录
 */
export function getLatestDLT() {
  return request({
    url: '/data/dlt/latest',
    method: 'get'
  })
}

/**
 * 通用历史数据查询（支持全部彩种：ssq/dlt/fc3d/pl3/pl5）
 * @param {string} lotteryType - 彩种代码
 * @param {Object} params - { limit, offset }
 * @returns {Promise} 返回 { items, total }
 */
export function listHistoryData(lotteryType, params = {}) {
  return request({
    url: `/data/list/${lotteryType}`,
    method: 'get',
    params
  })
}

/**
 * 通用最新一期查询（支持全部彩种）
 * @param {string} lotteryType - 彩种代码
 * @returns {Promise} 返回最新一条记录
 */
export function getLatestData(lotteryType) {
  return request({
    url: `/data/latest/${lotteryType}`,
    method: 'get'
  })
}

/**
 * 历史开奖自相似度分析
 * @param {string} lotteryType - 彩种：ssq 或 dlt
 * @param {number} limit - 参与分析的最近 N 期（默认 500）
 * @returns {Promise} 返回 { items, summary, total, analyzed }
 */
export function getHistorySimilarity(lotteryType, limit = 500) {
  return request({
    url: `/data/similarity/${lotteryType}`,
    method: 'get',
    params: { limit }
  })
}

/**
 * 走势图统计：号码频率、当前遗漏、和值/跨度走势、冷热号
 * @param {string} lotteryType - 彩种：ssq 或 dlt
 * @param {number} periods - 统计窗口：最近 N 期（默认 100）
 * @returns {Promise} 返回 { red, blue, trend, summary, ... }
 */
export function getTrendData(lotteryType, periods = 100) {
  return request({
    url: `/data/trend/${lotteryType}`,
    method: 'get',
    params: { periods }
  })
}
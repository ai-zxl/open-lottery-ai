/**
 * 彩种配置：统一维护全部彩种的元信息与号码读取规则。
 *
 * 双色球/大乐透为「选号型」，号码分前段/后段；福彩3D/排列三/排列五为
 * 「数字型」，每位独立取 0~9，页面统称「号码」且没有后段。
 * 所有彩种切换、号码渲染都从这里取，避免各页面重复写三元判断。
 */

const RED_KEYS = ['one', 'two', 'three', 'four', 'five', 'six']
const DIGIT_KEYS_3 = ['digit_one', 'digit_two', 'digit_three']
const DIGIT_KEYS_5 = ['digit_one', 'digit_two', 'digit_three', 'digit_four', 'digit_five']

// 彩种顺序即页面展示顺序
export const GAME_LIST = [
  {
    code: 'ssq', name: '双色球', icon: '🟥', family: 'numeric',
    redCount: 6, blueCount: 1
  },
  {
    code: 'dlt', name: '大乐透', icon: '🟧', family: 'numeric',
    redCount: 5, blueCount: 2
  },
  {
    code: 'fc3d', name: '福彩3D', icon: '🎯', family: 'digit',
    redCount: 3, blueCount: 0,
    digitKeys: DIGIT_KEYS_3, positionNames: ['百位', '十位', '个位']
  },
  {
    code: 'pl3', name: '排列三', icon: '🔢', family: 'digit',
    redCount: 3, blueCount: 0,
    digitKeys: DIGIT_KEYS_3, positionNames: ['百位', '十位', '个位']
  },
  {
    code: 'pl5', name: '排列五', icon: '🎲', family: 'digit',
    redCount: 5, blueCount: 0,
    digitKeys: DIGIT_KEYS_5, positionNames: ['万位', '千位', '百位', '十位', '个位']
  }
]

export const GAMES = Object.fromEntries(GAME_LIST.map(g => [g.code, g]))

/** 是否数字型彩种（每位 0~9） */
export function isDigit(code) {
  return GAMES[code]?.family === 'digit'
}

/** 彩种中文名 */
export function gameName(code) {
  return GAMES[code]?.name || code
}

/** 前段名称：红球 / 前区 / 号码 */
export function redLabel(code) {
  if (isDigit(code)) return '号码'
  return code === 'ssq' ? '红球' : '前区'
}

/** 后段名称：蓝球 / 后区 */
export function blueLabel(code) {
  return code === 'ssq' ? '蓝球' : '后区'
}

/** 是否有后段（数字型没有） */
export function hasBlue(code) {
  return (GAMES[code]?.blueCount || 0) > 0
}

/** 前段号码个数 */
export function redCount(code) {
  return GAMES[code]?.redCount || 6
}

/** 后段号码个数 */
export function blueCount(code) {
  return GAMES[code]?.blueCount || 0
}

/** 数字型彩种的位名称（选号型返回空数组） */
export function positionNames(code) {
  return GAMES[code]?.positionNames || []
}

/**
 * 从一条记录中读取号码。
 * @param {string} code 彩种代码
 * @param {Object} row 记录（历史开奖行或预测行）
 * @param {'history'|'forecast'} source 记录来源，仅选号型需要区分字段名
 * @returns {{reds: Array<number|string>, blues: Array<number|string>}}
 */
export function numbersOf(code, row, source = 'history') {
  if (!row) return { reds: [], blues: [] }
  const game = GAMES[code]

  if (game?.family === 'digit') {
    return {
      reds: game.digitKeys.map(k => row[k]),
      blues: []
    }
  }

  if (code === 'ssq') {
    return {
      reds: RED_KEYS.slice(0, 6).map(k => row[`red_${k}`]),
      blues: [row.blue_one]
    }
  }

  // 大乐透：历史表用 front_*/back_*，预测表统一用 red_*/blue_*
  if (source === 'history') {
    return {
      reds: RED_KEYS.slice(0, 5).map(k => row[`front_${k}`]),
      blues: [row.back_one, row.back_two]
    }
  }
  return {
    reds: RED_KEYS.slice(0, 5).map(k => row[`red_${k}`]),
    blues: [row.blue_one, row.blue_two]
  }
}

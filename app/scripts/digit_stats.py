# -*- coding: utf-8 -*-
"""
数字型彩种（福彩3D/排列三/排列五）公共统计工具：开奖数字 -> 分析字段。

供 fetch_fc3d_incremental.py / fetch_pl3_pl5_incremental.py 复用，
字段含义与 sql/fc3d.sql、sql/pl3_pl5.sql 严格一致。

约定：
- 数字为 0~9，按位存储（如 902 表示百位9/十位0/个位2）
- 0/1 计为非质数，2/3/5/7 计为质数
- 0~4 为小，5~9 为大
"""
from collections import Counter

PRIME_DIGITS = (2, 3, 5, 7)


def calc_consecutive(digits):
    """
    连号组数 + 最大连号长度（按去重升序的最大连续段统计）。
    例：[1,2,3] -> (1, 3)；[0,2,3,5,6] -> (2, 2)
    """
    uniq = sorted(set(digits))
    groups = 0
    max_len = 1
    cur = 1
    for i in range(1, len(uniq)):
        if uniq[i] == uniq[i - 1] + 1:
            cur += 1
        else:
            if cur >= 2:
                groups += 1
                max_len = max(max_len, cur)
            cur = 1
    if cur >= 2:
        groups += 1
        max_len = max(max_len, cur)
    return groups, max_len


def calc_ac_value(digits):
    """AC值 = 不同差值个数 - (位数 - 1)，下限 0"""
    diffs = set()
    for i in range(len(digits)):
        for j in range(i + 1, len(digits)):
            diffs.add(abs(digits[i] - digits[j]))
    return max(0, len(diffs) - (len(digits) - 1))


def get_pattern_type(digits):
    """形态：3 位为 豹子/组三/组六；5 位为 五不同/一对/两对/三条/四条/五条"""
    counts = sorted(Counter(digits).values(), reverse=True)
    if len(digits) == 3:
        if counts[0] == 3:
            return '豹子'
        if counts[0] == 2:
            return '组三'
        return '组六'
    if counts[0] == 5:
        return '五条'
    if counts[0] == 4:
        return '四条'
    if counts[0] == 3:
        return '三条'
    pairs = sum(1 for c in counts if c == 2)
    if pairs == 2:
        return '两对'
    if pairs == 1:
        return '一对'
    return '五不同'


def get_special_pattern(digits):
    """特殊形态：全奇/全偶/全大/全小/顺子，多个用逗号拼接；无则 None"""
    parts = []
    if all(d % 2 == 1 for d in digits):
        parts.append('全奇')
    elif all(d % 2 == 0 for d in digits):
        parts.append('全偶')
    if all(d >= 5 for d in digits):
        parts.append('全大')
    elif all(d <= 4 for d in digits):
        parts.append('全小')
    uniq = sorted(set(digits))
    if len(uniq) == len(digits) and uniq == list(range(uniq[0], uniq[0] + len(uniq))):
        parts.append('顺子')
    return ','.join(parts) if parts else None


def compute_digit_stats(digits, prev_digits=None):
    """
    计算一条开奖记录的全部统计字段。

    Args:
        digits: 本期各位数字（0~9，按位顺序）
        prev_digits: 上一期各位数字，用于计算同位重复/直选重复；首期传 None
    Returns:
        dict: 与历史表字段名一一对应的统计值
    """
    n = len(digits)
    total = sum(digits)
    odd = sum(1 for d in digits if d % 2 == 1)
    big = sum(1 for d in digits if d >= 5)
    prime = sum(1 for d in digits if d in PRIME_DIGITS)
    mods = [sum(1 for d in digits if d % 3 == r) for r in range(3)]
    cons_groups, cons_max = calc_consecutive(digits)
    mean = total / n
    std = (sum((d - mean) ** 2 for d in digits) / n) ** 0.5

    if prev_digits and len(prev_digits) == n:
        repeat_count = sum(1 for a, b in zip(digits, prev_digits) if a == b)
        repeat_all = 1 if list(digits) == list(prev_digits) else 0
    else:
        repeat_count = 0
        repeat_all = 0

    return {
        'digit_max': max(digits),
        'digit_min': min(digits),
        'digit_span': max(digits) - min(digits),
        'digit_summation': total,
        'digit_summation_tail': total % 10,
        'digit_odd_count': odd,
        'digit_even_count': n - odd,
        'digit_big_count': big,
        'digit_small_count': n - big,
        'digit_prime_count': prime,
        'digit_composite_count': n - prime,
        'digit_mod0_count': mods[0],
        'digit_mod1_count': mods[1],
        'digit_mod2_count': mods[2],
        'digit_unique_count': len(set(digits)),
        'digit_repeat_count': repeat_count,
        'digit_consecutive_groups': cons_groups,
        'digit_consecutive_max_len': cons_max,
        'digit_ac_value': calc_ac_value(digits),
        'digit_first_last_sum': digits[0] + digits[-1],
        'digit_middle_avg': round(mean, 2),
        'digit_std_dev': round(std, 4),
        'repeat_all_flag': repeat_all,
        'pattern_type': get_pattern_type(digits),
        'total_summation': total,
        'total_odd_count': odd,
        'total_even_count': n - odd,
        'special_pattern': get_special_pattern(digits),
    }

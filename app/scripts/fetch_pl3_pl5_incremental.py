# -*- coding: utf-8 -*-
"""
排列三(pl3) / 排列五(pl5) 历史数据增量抓取脚本。

数据源：中国体彩网 getHistoryPageListV1 接口
  排列三 gameNo=35     -> 3 位，写入 pl3_history
  排列五 gameNo=350133 -> 5 位，写入 pl5_history
两者同一开奖仪式、同一期号，故共用一个脚本，用命令行参数区分彩种。

用法：
  python app/scripts/fetch_pl3_pl5_incremental.py pl3
  python app/scripts/fetch_pl3_pl5_incremental.py pl5
  python app/scripts/fetch_pl3_pl5_incremental.py        # 默认两个彩种都抓
"""
import sys
import time
import random
from datetime import datetime
from pathlib import Path

# 添加项目根目录到 Python 路径，以便导入 app.* 模块
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pymysql
import requests

from app.core.config import settings
from app.scripts.digit_stats import compute_digit_stats

DB_CONFIG = {
    'host': settings.MYSQL_HOST,
    'port': settings.MYSQL_PORT,
    'user': settings.MYSQL_USER,
    'password': settings.MYSQL_PASSWORD,
    'database': settings.MYSQL_DATABASE,
    'charset': 'utf8mb4',
}

API_URL = "https://webapi.sporttery.cn/gateway/lottery/getHistoryPageListV1.qry"
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Referer': 'https://www.lottery.gov.cn/',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'zh-CN,zh;q=0.9',
}
PAGE_SIZE = 100
MAX_PAGES = 300

# 彩种 -> (gameNo, 历史表, 号码列)
GAME_CONFIG = {
    'pl3': (35, 'pl3_history', ['digit_one', 'digit_two', 'digit_three']),
    'pl5': (350133, 'pl5_history',
            ['digit_one', 'digit_two', 'digit_three', 'digit_four', 'digit_five']),
}

# 与 sql/pl3_pl5.sql 的统计字段顺序保持一致
STAT_COLUMNS = [
    'digit_max', 'digit_min', 'digit_span',
    'digit_summation', 'digit_summation_tail',
    'digit_odd_count', 'digit_even_count',
    'digit_big_count', 'digit_small_count',
    'digit_prime_count', 'digit_composite_count',
    'digit_mod0_count', 'digit_mod1_count', 'digit_mod2_count',
    'digit_unique_count', 'digit_repeat_count',
    'digit_consecutive_groups', 'digit_consecutive_max_len',
    'digit_ac_value', 'digit_first_last_sum',
    'digit_middle_avg', 'digit_std_dev',
    'repeat_all_flag', 'pattern_type',
    'total_summation', 'total_odd_count', 'total_even_count',
    'special_pattern',
]


def fetch_page(game_no, page_no):
    """抓取一页开奖记录（新→旧），无数据返回空列表"""
    params = {
        'gameNo': str(game_no),
        'provinceId': '0',
        'pageSize': str(PAGE_SIZE),
        'isVerify': '1',
        'pageNo': str(page_no),
    }
    resp = requests.get(API_URL, params=params, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    payload = resp.json()
    value = (payload.get('value') or {})
    return value.get('list') or []


def parse_item(item, expected_len):
    """把接口返回的一条记录解析为 (期号, 开奖日期, 各位数字)；异常记录返回 None"""
    issue = str(item.get('lotteryDrawNum') or '').strip()
    date_str = str(item.get('lotteryDrawTime') or '')[:10]
    raw = str(item.get('lotteryDrawResult') or '').replace(' ', ',')
    parts = [p for p in raw.split(',') if p != '']

    if not issue or len(parts) != expected_len:
        return None
    try:
        digits = [int(p) for p in parts]
    except ValueError:
        return None
    if any(d < 0 or d > 9 for d in digits):
        return None
    try:
        draw_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return None
    return issue, draw_date, digits


def load_max_issue(cursor, table):
    """库中最新期号（int）；空表返回 0"""
    cursor.execute(f"SELECT MAX(issue_num) FROM {table}")
    val = cursor.fetchone()[0]
    if val is None:
        return 0
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def load_last_digits(cursor, table, digit_columns):
    """库中最新一期的各位数字（用于计算同位重复），空表返回 None"""
    cols = ','.join(digit_columns)
    cursor.execute(f"SELECT {cols} FROM {table} ORDER BY issue_num DESC LIMIT 1")
    row = cursor.fetchone()
    return list(row) if row else None


def collect_new_items(game_no, expected_len, max_issue):
    """从最新页往旧页抓取，遇到不晚于库中最新期号的记录即停止"""
    collected = []
    for page_no in range(1, MAX_PAGES + 1):
        rows = fetch_page(game_no, page_no)
        if not rows:
            break

        reached_old = False
        for item in rows:
            parsed = parse_item(item, expected_len)
            if parsed is None:
                continue
            if max_issue and int(parsed[0]) <= max_issue:
                reached_old = True
                continue
            collected.append(parsed)

        if reached_old:
            break
        # 反爬：页间随机间隔；首次全量回填约 80 页/彩种，建议直接在命令行执行
        time.sleep(random.uniform(0.1, 0.25))
    return collected


def build_columns(digit_columns):
    """动态构造列顺序（3 位与 5 位共用同一段统计字段）"""
    return (['issue_num', 'draw_date', 'weekday', 'year', 'month', 'quarter']
            + digit_columns + STAT_COLUMNS)


def build_row(columns, digit_columns, issue, draw_date, digits, prev_digits):
    """按列顺序组装一行 INSERT 参数"""
    stats = compute_digit_stats(digits, prev_digits)
    quarter = (draw_date.month - 1) // 3 + 1
    values = {
        'issue_num': issue,
        'draw_date': draw_date,
        'weekday': str(draw_date.isoweekday()),
        'year': draw_date.year,
        'month': draw_date.month,
        'quarter': quarter,
    }
    for i, col in enumerate(digit_columns):
        values[col] = digits[i]
    values.update({c: stats[c] for c in STAT_COLUMNS})
    return [values[c] for c in columns]


def build_upsert_sql(table, columns):
    """生成幂等 upsert 语句（重复执行只刷新字段，不产生重复行）"""
    placeholders = ','.join(['%s'] * len(columns))
    updates = ','.join(f"{c}=VALUES({c})" for c in columns if c != 'issue_num')
    return (f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders}) "
            f"ON DUPLICATE KEY UPDATE {updates}")


def sync_one(lottery_type):
    """同步单个彩种，返回新增/更新期数"""
    game_no, table, digit_columns = GAME_CONFIG[lottery_type]
    expected_len = len(digit_columns)
    columns = build_columns(digit_columns)

    conn = pymysql.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cursor:
            max_issue = load_max_issue(cursor, table)
            prev_digits = load_last_digits(cursor, table, digit_columns)

        new_items = collect_new_items(game_no, expected_len, max_issue)
        if not new_items:
            print(f"{lottery_type} 已是最新（库中最新期号 {max_issue}），无需更新")
            return 0

        # 接口按新→旧返回，落库按旧→新处理，保证同位重复计算的前后顺序正确
        new_items.sort(key=lambda x: int(x[0]))

        rows = []
        for issue, draw_date, digits in new_items:
            rows.append(
                build_row(columns, digit_columns, issue, draw_date, digits, prev_digits))
            prev_digits = digits

        with conn.cursor() as cursor:
            cursor.executemany(build_upsert_sql(table, columns), rows)
        conn.commit()

        print(f"{lottery_type} 新增/更新 {len(rows)} 期"
              f"（{new_items[0][0]} ~ {new_items[-1][0]}）")
        return len(rows)
    finally:
        conn.close()


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else 'all'
    if target not in ('all', 'pl3', 'pl5'):
        print(f"未知彩种参数: {target}（可选 pl3 / pl5 / all）", file=sys.stderr)
        return 2

    types = ['pl3', 'pl5'] if target == 'all' else [target]
    for lottery_type in types:
        sync_one(lottery_type)
    return 0


if __name__ == '__main__':
    sys.exit(main())

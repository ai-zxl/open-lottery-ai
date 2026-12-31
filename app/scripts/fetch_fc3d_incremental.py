# -*- coding: utf-8 -*-
"""
福彩3D历史数据增量抓取脚本。

数据源：中国福彩网 findDrawNotice 接口（name=3d）
功能：只抓取比库中最新期号更新的记录，计算分析字段后写入 fc3d_history 表；
      无新数据时直接退出（退出码 0），供自我进化/训练流程的「新数据闸门」使用。

用法：python app/scripts/fetch_fc3d_incremental.py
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
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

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

API_URL = "https://www.cwl.gov.cn/cwl_admin/front/cwlkj/search/kjxx/findDrawNotice"
PAGE_SIZE = 30
MAX_PAGES = 400

TABLE = 'fc3d_history'
DIGIT_COLUMNS = ['digit_one', 'digit_two', 'digit_three']

# 与 sql/fc3d.sql 的字段顺序保持一致（issue_num/draw_date/weekday/year/month/quarter/digit_* 之外的统计列）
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

COLUMNS = (['issue_num', 'draw_date', 'weekday', 'year', 'month', 'quarter']
           + DIGIT_COLUMNS + STAT_COLUMNS)


def create_session():
    """创建带重试机制的 requests Session"""
    session = requests.Session()
    retry_strategy = Retry(
        total=3,
        backoff_factor=2,
        status_forcelist=[403, 429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry_strategy, pool_connections=10, pool_maxsize=10)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def get_headers():
    """动态生成请求头，模拟真实浏览器"""
    user_agents = [
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36',
    ]
    return {
        'User-Agent': random.choice(user_agents),
        'Accept': 'application/json, text/plain, */*',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        'Referer': 'https://www.cwl.gov.cn/',
        'Origin': 'https://www.cwl.gov.cn',
        'Connection': 'keep-alive',
    }


def fetch_page(session, page_no):
    """抓取一页开奖记录，返回 result 列表（无数据返回空列表）"""
    params = {
        'name': '3d',
        'pageNo': page_no,
        'pageSize': PAGE_SIZE,
        'systemType': 'PC',
    }
    resp = session.get(API_URL, params=params, headers=get_headers(), timeout=30)
    resp.raise_for_status()
    payload = resp.json()
    return payload.get('result') or []


def parse_item(item):
    """把接口返回的一条记录解析为 (期号, 开奖日期, 各位数字)；异常记录返回 None"""
    issue = str(item.get('code') or '').strip()
    date_str = str(item.get('date') or '')[:10]
    raw = str(item.get('red') or '').replace(' ', ',')
    parts = [p for p in raw.split(',') if p != '']

    if not issue or len(parts) != len(DIGIT_COLUMNS):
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


def load_max_issue(cursor):
    """库中最新期号（int）；空表返回 0"""
    cursor.execute(f"SELECT MAX(issue_num) FROM {TABLE}")
    val = cursor.fetchone()[0]
    if val is None:
        return 0
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def load_last_digits(cursor):
    """库中最新一期的各位数字（用于计算同位重复），空表返回 None"""
    cols = ','.join(DIGIT_COLUMNS)
    cursor.execute(f"SELECT {cols} FROM {TABLE} ORDER BY issue_num DESC LIMIT 1")
    row = cursor.fetchone()
    return list(row) if row else None


def collect_new_items(session, max_issue):
    """从最新页往旧页抓取，遇到不晚于库中最新期号的记录即停止"""
    collected = []
    for page_no in range(1, MAX_PAGES + 1):
        rows = fetch_page(session, page_no)
        if not rows:
            break

        reached_old = False
        for item in rows:
            parsed = parse_item(item)
            if parsed is None:
                continue
            if max_issue and int(parsed[0]) <= max_issue:
                reached_old = True
                continue
            collected.append(parsed)

        if reached_old:
            break
        # 反爬：页间随机间隔；首次全量回填约 160 页，控制间隔避免触发接口超时
        time.sleep(random.uniform(0.15, 0.35))
    return collected


def build_row(issue, draw_date, digits, prev_digits):
    """组装一行 INSERT 参数"""
    stats = compute_digit_stats(digits, prev_digits)
    quarter = (draw_date.month - 1) // 3 + 1
    head = [issue, draw_date, str(draw_date.isoweekday()),
            draw_date.year, draw_date.month, quarter]
    return head + list(digits) + [stats[c] for c in STAT_COLUMNS]


def build_upsert_sql():
    """生成幂等 upsert 语句（重复执行只刷新字段，不产生重复行）"""
    placeholders = ','.join(['%s'] * len(COLUMNS))
    updates = ','.join(f"{c}=VALUES({c})" for c in COLUMNS if c != 'issue_num')
    return (f"INSERT INTO {TABLE} ({','.join(COLUMNS)}) VALUES ({placeholders}) "
            f"ON DUPLICATE KEY UPDATE {updates}")


def main():
    conn = pymysql.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cursor:
            max_issue = load_max_issue(cursor)
            prev_digits = load_last_digits(cursor)

        session = create_session()
        new_items = collect_new_items(session, max_issue)
        if not new_items:
            print(f"福彩3D 已是最新（库中最新期号 {max_issue}），无需更新")
            return 0

        # 接口按新→旧返回，落库按旧→新处理，保证同位重复计算的前后顺序正确
        new_items.sort(key=lambda x: int(x[0]))

        sql = build_upsert_sql()
        rows = []
        for issue, draw_date, digits in new_items:
            rows.append(build_row(issue, draw_date, digits, prev_digits))
            prev_digits = digits

        with conn.cursor() as cursor:
            cursor.executemany(sql, rows)
        conn.commit()

        issues = f"{new_items[0][0]} ~ {new_items[-1][0]}"
        print(f"福彩3D 新增/更新 {len(rows)} 期（{issues}）")
        return 0
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())

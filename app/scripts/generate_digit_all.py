# -*- coding: utf-8 -*-
"""
数字型彩种全组合表生成脚本。

功能：重建 fc3d_all / pl3_all（000~999，共 1000 行）与 pl5_all（00000~99999，共 100000 行）。
全组合表用途：把一组预测数字映射为固定的组合 ID（分析页展示用），属离线静态数据。

用法：
  python app/scripts/generate_digit_all.py            # 三个彩种全部重建
  python app/scripts/generate_digit_all.py fc3d       # 只重建福彩3D
  python app/scripts/generate_digit_all.py pl3 pl5    # 只重建排列三/排列五
"""
import sys
from itertools import product
from pathlib import Path

# 添加项目根目录到 Python 路径，以便导入 app.* 模块
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pymysql

from app.core.config import settings

DB_CONFIG = {
    'host': settings.MYSQL_HOST,
    'port': settings.MYSQL_PORT,
    'user': settings.MYSQL_USER,
    'password': settings.MYSQL_PASSWORD,
    'database': settings.MYSQL_DATABASE,
    'charset': 'utf8mb4',
}

# 彩种 -> (全组合表, 号码列)
GAME_CONFIG = {
    'fc3d': ('fc3d_all', ['digit_one', 'digit_two', 'digit_three']),
    'pl3': ('pl3_all', ['digit_one', 'digit_two', 'digit_three']),
    'pl5': ('pl5_all', ['digit_one', 'digit_two', 'digit_three', 'digit_four', 'digit_five']),
}

BATCH_SIZE = 5000


def generate(lottery_type):
    """重建单个彩种的全组合表，返回写入行数"""
    table, columns = GAME_CONFIG[lottery_type]
    digits_count = len(columns)
    insert_sql = (f"INSERT INTO {table} ({','.join(columns)}) "
                  f"VALUES ({','.join(['%s'] * digits_count)})")

    conn = pymysql.connect(**DB_CONFIG)
    total = 0
    try:
        with conn.cursor() as cursor:
            # 全组合是纯静态映射表，重建前清空，避免重复执行堆叠主键
            # 用 DELETE 而非 TRUNCATE：TRUNCATE 需要 DROP 权限，普通业务账号通常没有
            cursor.execute(f"DELETE FROM {table}")
            batch = []
            for combo in product(range(10), repeat=digits_count):
                batch.append(combo)
                if len(batch) >= BATCH_SIZE:
                    cursor.executemany(insert_sql, batch)
                    total += len(batch)
                    batch = []
            if batch:
                cursor.executemany(insert_sql, batch)
                total += len(batch)
        conn.commit()
        print(f"{lottery_type}: {table} 重建完成，共 {total} 行")
        return total
    finally:
        conn.close()


def main():
    types = sys.argv[1:] or list(GAME_CONFIG.keys())
    for lottery_type in types:
        if lottery_type not in GAME_CONFIG:
            print(f"未知彩种: {lottery_type}（可选 {'/'.join(GAME_CONFIG)}）", file=sys.stderr)
            return 2
        generate(lottery_type)
    return 0


if __name__ == '__main__':
    sys.exit(main())

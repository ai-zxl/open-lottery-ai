# -*- coding: utf-8 -*-
"""
排列五历史开奖结果表 (pl5_history) 的 ORM 模型。
字段与 sql/pl3_pl5.sql 完全对齐，号码为万位/千位/百位/十位/个位（0~9）。
"""
from sqlalchemy import Column, BigInteger, String, Date, Integer, DECIMAL, DateTime, func

from app.core.database import Base


class Pl5History(Base):
    __tablename__ = "pl5_history"

    id = Column(BigInteger, primary_key=True, autoincrement=True, comment="主键ID")
    issue_num = Column(String(20), nullable=False, unique=True, index=True, comment="期号")
    draw_date = Column(Date, nullable=False, index=True, comment="开奖日期")
    weekday = Column(String(10), comment="星期几")
    year = Column(Integer, comment="年份")
    month = Column(Integer, comment="月份")
    quarter = Column(Integer, comment="季度")

    digit_one = Column(Integer, nullable=False, comment="万位")
    digit_two = Column(Integer, nullable=False, comment="千位")
    digit_three = Column(Integer, nullable=False, comment="百位")
    digit_four = Column(Integer, nullable=False, comment="十位")
    digit_five = Column(Integer, nullable=False, comment="个位")

    digit_max = Column(Integer, comment="五位的最大值")
    digit_min = Column(Integer, comment="五位的最小值")
    digit_span = Column(Integer, comment="跨度")
    digit_summation = Column(Integer, comment="和值")
    digit_summation_tail = Column(Integer, comment="和值尾数")
    digit_odd_count = Column(Integer, comment="奇数个数")
    digit_even_count = Column(Integer, comment="偶数个数")
    digit_big_count = Column(Integer, comment="大数个数(5-9为大)")
    digit_small_count = Column(Integer, comment="小数个数(0-4为小)")
    digit_prime_count = Column(Integer, comment="质数个数(2/3/5/7)")
    digit_composite_count = Column(Integer, comment="非质数个数(0/1/4/6/8/9)")
    digit_mod0_count = Column(Integer, comment="除3余0个数")
    digit_mod1_count = Column(Integer, comment="除3余1个数")
    digit_mod2_count = Column(Integer, comment="除3余2个数")
    digit_unique_count = Column(Integer, comment="不同数字个数")
    digit_repeat_count = Column(Integer, comment="与上期同位重复个数")
    digit_consecutive_groups = Column(Integer, comment="连号组数")
    digit_consecutive_max_len = Column(Integer, comment="最大连号长度")
    digit_ac_value = Column(Integer, comment="AC值")
    digit_first_last_sum = Column(Integer, comment="首尾和")
    digit_middle_avg = Column(DECIMAL(5, 2), comment="数字均值")
    digit_std_dev = Column(DECIMAL(8, 4), comment="数字标准差")
    repeat_all_flag = Column(Integer, nullable=False, default=0, comment="是否与上期完全相同")

    pattern_type = Column(String(10), comment="形态：五不同/一对/两对/三条/四条/五条")
    total_summation = Column(Integer, comment="整体和值")
    total_odd_count = Column(Integer, comment="整体奇数个数")
    total_even_count = Column(Integer, comment="整体偶数个数")
    special_pattern = Column(String(50), comment="特殊形态")

    created_at = Column(DateTime, server_default=func.now(), comment="创建时间")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), comment="更新时间")

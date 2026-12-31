# -*- coding: utf-8 -*-
"""
带隔离带的滚动样本外（Walk-forward）切分。

所有候选算法必须在完全相同的 test 期次上比较，才能做配对检验。
seq_len 窗口会让相邻样本共享输入，因此 train/val 与 test 之间必须留出
至少 seq_len + 1 期的 embargo（隔离带），否则窗口重叠就是数据泄漏。
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class FoldSplit:
    fold: int
    train_end: int          # 训练区间 [0, train_end)
    val_start: int          # 验证区间 [val_start, val_end)
    val_end: int
    embargo_end: int        # 隔离带 [train_end, embargo_end)
    test_start: int         # 测试区间 [test_start, test_end)
    test_end: int


def generate_splits(n: int, seq_len: int = 30, min_train: int = 200,
                    test_size: int = 100, n_folds: int = 3,
                    embargo: int | None = None) -> list:
    """
    生成扩展窗口滚动切分。

    - embargo 默认 seq_len + 1，保证任一输入窗口不跨越 train/val 与 test 边界
    - val 占 train 末尾 15%，且 val 与 test 之间同样有隔离带
    """
    if n <= 0:
        return []
    seq_len = max(1, int(seq_len))
    embargo = max(seq_len + 1, int(embargo)) if embargo is not None else seq_len + 1
    min_train = max(seq_len + 1, min(int(min_train), n - 1))
    test_size = max(1, int(test_size))
    n_folds = max(1, int(n_folds))

    # 自动压缩参数以适配较短历史，保证至少产出 1 个有效 fold
    if min_train + embargo + test_size > n:
        test_size = max(1, min(test_size, n - min_train - embargo))
        if test_size < 1:
            min_train = max(seq_len + 1, n - embargo - 1)
            test_size = max(1, n - min_train - embargo)

    remaining = n - min_train - embargo
    step = max(1, remaining // n_folds)
    splits = []
    for i in range(n_folds):
        train_end = min_train + i * step
        embargo_end = train_end + embargo
        test_start = embargo_end
        test_end = min(test_start + test_size, n)
        if test_end <= test_start:
            break
        val_len = max(1, int(train_end * 0.15))
        val_start = max(seq_len + 1, train_end - val_len)
        splits.append(FoldSplit(
            fold=i + 1,
            train_end=train_end,
            val_start=val_start,
            val_end=train_end,
            embargo_end=embargo_end,
            test_start=test_start,
            test_end=test_end,
        ))
    return splits

# -*- coding: utf-8 -*-
"""
Transformer 模型定义，用于彩票序列预测。

增强版：
- 双头输出（红球头 + 蓝球头），分别处理红球（连续型 / 较大号码区间）与蓝球（小号码区间），
  相比单一 7 维输出能更好地分离两类目标的分布差异；
- 输出端改为带 LayerNorm + 残差连接的两层 MLP，增强表达能力；
- Encoder 前加 Input LayerNorm，缓解未归一化特征的数值波动；
- Dropout 可配置，支持训练时启用、预测时自动关闭。
"""
import math

import torch
import torch.nn as nn
from torch.utils.checkpoint import checkpoint


def _enable_fast_attention():
    """
    启用显存高效的注意力后端（PyTorch 2.0+ SDPA）。

    作用：FlashAttention / memory-efficient 后端把注意力显存从 O(seq_len²)
    降到 O(seq_len)，这是长序列（seq_len 上千）能在 8G 显存上训练的关键。
    """
    if not torch.cuda.is_available():
        return
    try:
        torch.backends.cuda.enable_flash_sdp(True)
        torch.backends.cuda.enable_mem_efficient_sdp(True)
    except Exception:
        pass
    try:
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    except Exception:
        pass


_enable_fast_attention()


class PositionalEncoding(nn.Module):
    """位置编码，为序列添加位置信息"""
    def __init__(self, d_model, max_len=5000):
        super().__init__()
        pe = torch.zeros(max_len, d_model)
        position = torch.arange(0, max_len, dtype=torch.float).unsqueeze(1)
        div_term = torch.exp(torch.arange(0, d_model, 2).float() * (-math.log(10000.0) / d_model))
        pe[:, 0::2] = torch.sin(position * div_term)
        pe[:, 1::2] = torch.cos(position * div_term)
        pe = pe.unsqueeze(0)  # (1, max_len, d_model)
        self.register_buffer('pe', pe)

    def forward(self, x):
        return x + self.pe[:, :x.size(1), :]


class LotteryClassifier(nn.Module):
    """
    多标签分类彩票预测模型。

    输入: (batch, seq_len, input_dim) — 标准化特征 + multi-hot 历史
    输出: (batch, num_red + num_blue) — raw logits（配合 BCEWithLogitsLoss）

    核心改进：
    - 对每个可能号码输出独立概率（sigmoid），而非回归预测具体数值
    - 红/蓝分离双头，分别处理不同号码空间
    - 多层 MLP 残差头 + LayerNorm，增强表达力
    """
    def __init__(self, input_dim, d_model=128, nhead=4, num_layers=3,
                 num_red=33, num_blue=16, dropout=0.15, grad_checkpoint=False):
        super().__init__()
        self.input_dim = input_dim
        self.num_red = num_red
        self.num_blue = num_blue
        self.output_dim = num_red + num_blue
        # 梯度检查点：不保存中间激活，反向时重算。
        # 长序列下把激活显存压到约 1/√L，代价是约 30% 额外计算
        self.grad_checkpoint = grad_checkpoint

        # 输入投影 + 归一化
        self.input_proj = nn.Linear(input_dim, d_model)
        self.input_norm = nn.LayerNorm(d_model)
        self.pos_enc = PositionalEncoding(d_model)

        # Transformer Encoder
        encoder_layer = nn.TransformerEncoderLayer(
            d_model=d_model,
            nhead=nhead,
            dim_feedforward=d_model * 4,
            batch_first=True,
            dropout=dropout,
            activation='gelu'
        )
        self.encoder = nn.TransformerEncoder(encoder_layer, num_layers=num_layers)

        # 多层残差分类头
        self.red_head = self._build_classifier_head(d_model, num_red, dropout)
        self.blue_head = self._build_classifier_head(d_model, num_blue, dropout)

        # 辅助：序列级聚合（mean pooling + last step）
        self.seq_proj = nn.Linear(d_model * 2, d_model)

    @staticmethod
    def _build_classifier_head(d_model, output_dim, dropout):
        """构建带残差连接的分类头"""
        return nn.Sequential(
            nn.LayerNorm(d_model),
            nn.Linear(d_model, d_model),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(d_model, d_model // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(d_model // 2, output_dim)
        )

    def forward(self, x):
        # x: (batch, seq_len, input_dim)
        x = self.input_proj(x)
        x = self.input_norm(x)
        x = self.pos_enc(x)
        if self.grad_checkpoint and self.training:
            # 逐层做梯度检查点：不缓存中间激活，反向传播时重算
            for layer in self.encoder.layers:
                x = checkpoint(layer, x, use_reentrant=False)
        else:
            x = self.encoder(x)           # (batch, seq_len, d_model)

        # 序列特征聚合：最后一步 + 全局均值
        last_step = x[:, -1, :]           # (batch, d_model)
        mean_step = x.mean(dim=1)         # (batch, d_model)
        seq_feat = torch.cat([last_step, mean_step], dim=-1)  # (batch, d_model*2)
        seq_feat = self.seq_proj(seq_feat)  # (batch, d_model)

        red_logits = self.red_head(seq_feat)    # (batch, num_red)
        blue_logits = self.blue_head(seq_feat)  # (batch, num_blue)
        return torch.cat([red_logits, blue_logits], dim=-1)  # (batch, output_dim)


class DigitClassifier(nn.Module):
    """
    数字型彩种（福彩3D/排列三/排列五）预测模型。

    输入: (batch, seq_len, input_dim) — 标准化特征 + 每位历史 one-hot
    输出: (batch, num_positions * 10) — 每位 10 个数字的 raw logits

    与 LotteryClassifier 的差异：
    - 不存在「红球/蓝球」两类号码空间，改为「每位 0~9 分类」；
    - 共享同一个 Transformer Encoder，每位独立分类头，避免位置间互相干扰；
    - 每位输出 10 类，配合 BCEWithLogitsLoss（正样本权重 9）训练。
    """
    def __init__(self, input_dim, d_model=128, nhead=4, num_layers=3,
                 num_positions=3, dropout=0.15, grad_checkpoint=False, digit_range=10):
        super().__init__()
        self.input_dim = input_dim
        self.num_positions = num_positions
        self.digit_range = digit_range
        self.output_dim = num_positions * digit_range
        self.grad_checkpoint = grad_checkpoint

        self.input_proj = nn.Linear(input_dim, d_model)
        self.input_norm = nn.LayerNorm(d_model)
        self.pos_enc = PositionalEncoding(d_model)

        encoder_layer = nn.TransformerEncoderLayer(
            d_model=d_model,
            nhead=nhead,
            dim_feedforward=d_model * 4,
            batch_first=True,
            dropout=dropout,
            activation='gelu'
        )
        self.encoder = nn.TransformerEncoder(encoder_layer, num_layers=num_layers)

        # 每位一个分类头（10 类）
        self.heads = nn.ModuleList([
            LotteryClassifier._build_classifier_head(d_model, digit_range, dropout)
            for _ in range(num_positions)
        ])
        self.seq_proj = nn.Linear(d_model * 2, d_model)

    def forward(self, x):
        # x: (batch, seq_len, input_dim)
        x = self.input_proj(x)
        x = self.input_norm(x)
        x = self.pos_enc(x)
        if self.grad_checkpoint and self.training:
            for layer in self.encoder.layers:
                x = checkpoint(layer, x, use_reentrant=False)
        else:
            x = self.encoder(x)

        last_step = x[:, -1, :]
        mean_step = x.mean(dim=1)
        seq_feat = self.seq_proj(torch.cat([last_step, mean_step], dim=-1))

        return torch.cat([head(seq_feat) for head in self.heads], dim=-1)

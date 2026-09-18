"""定价相关模型：规则定义 / 商品覆盖 / 全局设置。"""
from typing import Optional

from sqlalchemy import Boolean, Float, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.base import TimestampMixin

RULE_GROUPS = ("discount", "cost")
CALCULATION_TYPES = ("fixed_amount", "percentage", "system_formula")
CALCULATION_BASES = ("list_price", "sale_price", "none")
# V2.1 §11：新增三种计算基准（按重量 / 按市场 / 按平台），多值配置存 basis_config_json
BASIS_WEIGHT = "weight"
BASIS_MARKET = "market"
BASIS_PLATFORM = "platform"
EXTENDED_BASES = CALCULATION_BASES + (BASIS_WEIGHT, BASIS_MARKET, BASIS_PLATFORM)

# 系统规则 key（普通用户新增的项目 system_key = null）
SYSTEM_KEYS = (
    "shipping",               # 预计采购运费
    "platform_commission",    # 平台佣金
    "shipping_insurance",     # 运费宝
    "expected_return_loss",   # 预计退货损失（公式：退货率×退货亏损/单）
    "advertising",            # 广告预算
    "business_tax",           # 企业税负
    # V2.1 §11 跨境成本（默认关闭，关闭时不参与计算也不显示在成本明细）
    "payment_fee",            # 支付 / 提现手续费
    "cross_border_shipping",  # 跨境物流费（按重量分段）
    "tariff_vat",             # 关税 / 增值税（按市场）
    "packaging",              # 包装耗材
    "fx_buffer",              # 汇率缓冲
    "refund_loss",            # 仅退款 / 售后损耗
    "overseas_warehouse",     # 海外仓储费
)

# V2.1 §11：跨境成本项默认关闭——关闭时完全不参与计算，现有利润数字一分钱不变
CROSS_BORDER_KEYS = (
    "payment_fee", "cross_border_shipping", "tariff_vat", "packaging",
    "fx_buffer", "refund_loss", "overseas_warehouse",
)


class PricingRuleDefinition(TimestampMixin, Base):
    __tablename__ = "pricing_rule_definitions"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    rule_group: Mapped[str] = mapped_column(Text)          # discount | cost
    calculation_type: Mapped[str] = mapped_column(Text)    # fixed_amount | percentage | system_formula
    calculation_basis: Mapped[str] = mapped_column(Text, default="none")  # list_price|sale_price|none|weight|market|platform
    default_value: Mapped[int] = mapped_column(Integer, default=0)  # 分 或 bps
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    system_key: Mapped[Optional[str]] = mapped_column(Text)
    # 多值基准配置（V2.1 §11）：
    #   weight   → {"tiers": [{"max_kg": 0.5, "value": 1500}, ...]}   分
    #   market   → {"AU": 1000, "US": 0, "EU": 1900}                  bps
    #   platform → {"xiaohongshu": 500, "ebay": 1200}                 bps
    basis_config_json: Mapped[Optional[str]] = mapped_column(Text)
    # 标记为跨境成本（设置页放进可折叠的「跨境成本（未启用）」分组，默认收起）
    is_cross_border: Mapped[bool] = mapped_column(Boolean, default=False)


class ProductRuleOverride(TimestampMixin, Base):
    __tablename__ = "product_rule_overrides"
    __table_args__ = (
        UniqueConstraint("product_id", "rule_definition_id",
                         name="uq_override_product_rule"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    rule_definition_id: Mapped[int] = mapped_column(
        ForeignKey("pricing_rule_definitions.id", ondelete="CASCADE"), index=True)
    override_value: Mapped[Optional[int]] = mapped_column(Integer)      # 分 或 bps
    enabled_override: Mapped[Optional[bool]] = mapped_column(Boolean)   # True/False 覆盖启用状态

    product: Mapped["Product"] = relationship()
    rule: Mapped["PricingRuleDefinition"] = relationship()


class AppSettings(TimestampMixin, Base):
    """全局设置，单行表（id=1）。"""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    low_stock_threshold: Mapped[int] = mapped_column(Integer, default=50)
    target_margin_bps: Mapped[int] = mapped_column(Integer, default=3000)
    price_rounding_step_cents: Mapped[int] = mapped_column(Integer, default=10)
    return_rate_bps: Mapped[int] = mapped_column(Integer, default=800)
    return_loss_per_order_cents: Mapped[int] = mapped_column(Integer, default=500)
    exchange_rate: Mapped[float] = mapped_column(Float, default=0.21)  # 1 CNY = x AUD
    exchange_rate_usd: Mapped[float] = mapped_column(Float, default=0.148)  # 1 CNY = x USD
    exchange_rate_date: Mapped[Optional[str]] = mapped_column(Text)
    exchange_rate_mode: Mapped[str] = mapped_column(Text, default="auto")  # auto | manual
    backup_keep_count: Mapped[int] = mapped_column(Integer, default=7)
    backup_dir: Mapped[Optional[str]] = mapped_column(Text)  # 备份目录；空 = data/backups
    firecrawl_fallback_1688: Mapped[bool] = mapped_column(Boolean, default=True)  # 1688 本地失败后用 Firecrawl 兜底（消耗配额）
    skip_1688_human_verification: Mapped[bool] = mapped_column(Boolean, default=False)  # 跳过人工验证弹窗，直接走云端（风控拉黑浏览器时自动置真）
    # V2.1 §13 唯一需要改现有表的地方（两处，已写迁移）
    price_rounding_strategy: Mapped[str] = mapped_column(Text, default="step")  # step|integer|x99|x9|currency_tier
    stale_source_days: Mapped[int] = mapped_column(Integer, default=15)  # 超过 N 天未刷新 → 标「数据陈旧」
    # V2.1 §9/F10：商品库「就绪度」列默认展示哪个平台方案的分数
    default_platform: Mapped[str] = mapped_column(Text, default="xiaohongshu")

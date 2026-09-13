"""定价相关模型：规则定义 / 商品覆盖 / 全局设置。"""
from typing import Optional

from sqlalchemy import Boolean, Float, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.base import TimestampMixin

RULE_GROUPS = ("discount", "cost")
CALCULATION_TYPES = ("fixed_amount", "percentage", "system_formula")
CALCULATION_BASES = ("list_price", "sale_price", "none")

# 系统规则 key（普通用户新增的项目 system_key = null）
SYSTEM_KEYS = (
    "shipping",               # 预计采购运费
    "platform_commission",    # 平台佣金
    "shipping_insurance",     # 运费宝
    "expected_return_loss",   # 预计退货损失（公式：退货率×退货亏损/单）
    "advertising",            # 广告预算
    "business_tax",           # 企业税负
)


class PricingRuleDefinition(TimestampMixin, Base):
    __tablename__ = "pricing_rule_definitions"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    rule_group: Mapped[str] = mapped_column(Text)          # discount | cost
    calculation_type: Mapped[str] = mapped_column(Text)    # fixed_amount | percentage | system_formula
    calculation_basis: Mapped[str] = mapped_column(Text, default="none")  # list_price | sale_price | none
    default_value: Mapped[int] = mapped_column(Integer, default=0)  # 分 或 bps
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    system_key: Mapped[Optional[str]] = mapped_column(Text)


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

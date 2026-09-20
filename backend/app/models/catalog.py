"""商品目录模型：Product / SKU / Image / Category / Supplier。"""
from typing import Optional

from sqlalchemy import ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.base import TimestampMixin

SALE_STATUSES = ("unlisted", "listed", "delisted", "paused")
EFFECTIVE_STATUSES = SALE_STATUSES + ("out_of_stock",)
SOURCE_PLATFORM_1688 = "1688"


class Category(TimestampMixin, Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # 货号字母代码（1 个字母，如 A/B/C/D；空 = 未设置，商品用默认前缀 A）
    code_prefix: Mapped[Optional[str]] = mapped_column(Text)

    products: Mapped[list["Product"]] = relationship(back_populates="category")


class Supplier(TimestampMixin, Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_supplier_id: Mapped[Optional[str]] = mapped_column(Text, index=True)
    company_name: Mapped[Optional[str]] = mapped_column(Text)
    shop_id: Mapped[Optional[str]] = mapped_column(Text)
    shop_name: Mapped[Optional[str]] = mapped_column(Text)
    shop_url: Mapped[Optional[str]] = mapped_column(Text)
    shipping_address: Mapped[Optional[str]] = mapped_column(Text)
    return_address: Mapped[Optional[str]] = mapped_column(Text)
    contact_info: Mapped[Optional[str]] = mapped_column(Text)
    notes: Mapped[Optional[str]] = mapped_column(Text)

    products: Mapped[list["Product"]] = relationship(back_populates="supplier")


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("source_platform", "source_product_id",
                         name="uq_product_source"),
        # 货号同库内唯一：国内与海外各自从 A0001 起独立编号
        UniqueConstraint("source_platform", "product_code",
                         name="uq_product_platform_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_code: Mapped[str] = mapped_column(Text, index=True)
    category_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL"))
    supplier_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"))
    manual_sale_status: Mapped[str] = mapped_column(Text, default="unlisted")

    # 1688 原始数据（source_*）
    source_platform: Mapped[str] = mapped_column(Text, default=SOURCE_PLATFORM_1688)
    source_product_id: Mapped[Optional[str]] = mapped_column(Text, index=True)
    source_url: Mapped[Optional[str]] = mapped_column(Text)
    source_title: Mapped[Optional[str]] = mapped_column(Text)
    source_description: Mapped[Optional[str]] = mapped_column(Text)
    source_attributes_json: Mapped[Optional[str]] = mapped_column(Text)
    # 商品属性模块（v0.2.5）：{"highlights": [{name,value}], "items": [{name,value}]}
    source_attr_table_json: Mapped[Optional[str]] = mapped_column(Text)
    # 包装信息模块（v0.2.5）：{"headers": [...], "rows": [[...], ...]}（商品件重尺）
    source_packaging_json: Mapped[Optional[str]] = mapped_column(Text)
    source_weight: Mapped[Optional[str]] = mapped_column(Text)
    source_min_order_quantity: Mapped[Optional[int]] = mapped_column(Integer)
    source_product_status: Mapped[Optional[str]] = mapped_column(Text)
    source_shipping_fee_cents: Mapped[Optional[int]] = mapped_column(Integer)
    source_currency: Mapped[Optional[str]] = mapped_column(Text, default="CNY")  # 采集源货币（amazon=USD）
    source_video_url: Mapped[Optional[str]] = mapped_column(Text)
    local_video_path: Mapped[Optional[str]] = mapped_column(Text)
    # 销量（有则展示；sales_text 为平台原始文案，sales_count 为解析出的数字）
    sales_text: Mapped[Optional[str]] = mapped_column(Text)
    sales_count: Mapped[Optional[int]] = mapped_column(Integer)

    # 工作数据（work_*，人工整理，重新采集时绝不覆盖）
    work_title: Mapped[Optional[str]] = mapped_column(Text)
    work_description: Mapped[Optional[str]] = mapped_column(Text)
    notes: Mapped[Optional[str]] = mapped_column(Text)

    category: Mapped[Optional["Category"]] = relationship(back_populates="products")
    supplier: Mapped[Optional["Supplier"]] = relationship(back_populates="products")
    skus: Mapped[list["ProductSku"]] = relationship(
        back_populates="product", cascade="all, delete-orphan",
        order_by="ProductSku.id")
    images: Mapped[list["ProductImage"]] = relationship(
        back_populates="product", cascade="all, delete-orphan",
        order_by="ProductImage.sort_order")
    rule_overrides: Mapped[list["ProductRuleOverride"]] = relationship(
        back_populates="product", cascade="all, delete-orphan")


class ProductSku(TimestampMixin, Base):
    __tablename__ = "product_skus"
    __table_args__ = (
        UniqueConstraint("product_id", "source_sku_id", name="uq_sku_source"),
        # SKU 编码商品内唯一（货号分库后国内/海外可各有一个 A0001-001）
        UniqueConstraint("product_id", "internal_sku_code",
                         name="uq_sku_product_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    internal_sku_code: Mapped[str] = mapped_column(Text, index=True)
    source_sku_id: Mapped[Optional[str]] = mapped_column(Text)
    source_specification_json: Mapped[Optional[str]] = mapped_column(Text)
    work_specification_json: Mapped[Optional[str]] = mapped_column(Text)
    source_sku_image_url: Mapped[Optional[str]] = mapped_column(Text)
    local_sku_image_path: Mapped[Optional[str]] = mapped_column(Text)
    source_unit_price_cents: Mapped[Optional[int]] = mapped_column(Integer)
    source_stock: Mapped[Optional[int]] = mapped_column(Integer)
    manual_sale_status: Mapped[str] = mapped_column(Text, default="unlisted")
    stock_status: Mapped[Optional[str]] = mapped_column(Text)
    tier_prices_json: Mapped[Optional[str]] = mapped_column(Text)
    source_weight: Mapped[Optional[str]] = mapped_column(Text)
    list_price_cents: Mapped[Optional[int]] = mapped_column(Integer)

    product: Mapped["Product"] = relationship(back_populates="skus")


class ProductImage(TimestampMixin, Base):
    __tablename__ = "product_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    image_type: Mapped[str] = mapped_column(Text)  # main | detail
    source_url: Mapped[Optional[str]] = mapped_column(Text)
    local_path: Mapped[Optional[str]] = mapped_column(Text)  # 相对 data/ 目录
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    file_hash: Mapped[Optional[str]] = mapped_column(Text)

    product: Mapped["Product"] = relationship(back_populates="images")

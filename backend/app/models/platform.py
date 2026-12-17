"""平台方案 / 规格子集 / 素材包 / 货源相关模型（需求规格说明书 V2.1 §13）。

设计要点（V2.1 §5/#6）：
- 「一个商品 = 基础素材池 + N 份平台方案」；基础素材（Product/ProductSku/ProductImage）
  完全不动，平台方案只新增自己的记录。
- 方案图片组共享文件：draft_images.image_id 引用基础素材记录（不复制文件），
  只有方案里替换/新上传的图才写 local_path 落到 platform/{平台}/ 目录。
- 规格上架子集：draft_skus.is_listed 是本平台要不要上这个规格，
  与 Product.manual_sale_status（商品级）、ProductSku.manual_sale_status（款式级全局兜底）三层并存。
- 金额一律 CNY 分（int cents）；方案币种只影响展示（V2.1 红线）。
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import (Boolean, DateTime, ForeignKey, Integer, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.base import TimestampMixin

# 平台方案状态机：草稿 → 已就绪 → 已导出 → 已上架（V2.1 §5）
DRAFT_STATUSES = ("draft", "ready", "exported", "listed")
DRAFT_STATUS_LABELS = {
    "draft": "草稿",
    "ready": "已就绪",
    "exported": "已导出",
    "listed": "已上架",
}

# 方案图片组的图片类型（V2.1 §7）
ASSET_IMAGE_TYPES = ("main", "detail", "spec", "video")

# 货源变更类型（V2.1 §9「变更记录」页签）
CHANGE_TYPES = (
    "price_up",        # 涨价
    "price_down",      # 降价
    "shipping_change",  # 运费变动
    "out_of_stock",    # 断货
    "restocked",       # 恢复有货
    "delisted",        # 上游下架
    "relisted",        # 上游重新上架
    "spec_added",      # 规格增（源站新增款式）
    "spec_removed",    # 规格删
    "first_seen",      # 首次采集（建立基线）
)
CHANGE_TYPE_LABELS = {
    "price_up": "货源涨价",
    "price_down": "货源降价",
    "shipping_change": "运费变动",
    "out_of_stock": "上游断货",
    "restocked": "恢复有货",
    "delisted": "上游已下架",
    "relisted": "上游重新上架",
    "spec_added": "新增规格",
    "spec_removed": "规格消失",
    "first_seen": "首次采集",
}

# 严重度：重要 / 注意 / 利好（V2.1 §9）
CHANGE_SEVERITIES = ("important", "notice", "good")
CHANGE_SEVERITY_LABELS = {"important": "重要", "notice": "注意", "good": "利好"}

PRICE_ROUNDING_STRATEGIES = ("step", "integer", "x99", "x9", "currency_tier")
PRICE_ROUNDING_LABELS = {
    "step": "按价格步长取整",
    "integer": "取整元",
    "x99": ".99 结尾",
    "x9": ".9 结尾",
    "currency_tier": "按货币档位",
}


class PlatformTemplate(TimestampMixin, Base):
    """平台定义与字段限制——按可配置处理，不硬编码（V2.1 红线）。"""

    __tablename__ = "platform_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(Text, unique=True)   # xiaohongshu | xianyu | ebay
    label: Mapped[str] = mapped_column(Text)               # 小红书 / 闲鱼 / eBay
    title_max: Mapped[int] = mapped_column(Integer, default=60)
    subtitle_max: Mapped[int] = mapped_column(Integer, default=60)
    description_max: Mapped[int] = mapped_column(Integer, default=2000)
    main_image_min: Mapped[int] = mapped_column(Integer, default=1)     # 就绪度：主图张数下限
    detail_image_min: Mapped[int] = mapped_column(Integer, default=0)   # 就绪度：详情图张数下限
    currency: Mapped[str] = mapped_column(Text, default="CNY")
    market: Mapped[str] = mapped_column(Text, default="CN")  # 关税/增值税按市场取值
    require_latin_spec: Mapped[bool] = mapped_column(Boolean, default=False)  # 规格值必须是英文
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class PlatformDraft(TimestampMixin, Base):
    """平台铺货方案（V2.1 §5 / F1）。"""

    __tablename__ = "platform_drafts"
    __table_args__ = (
        UniqueConstraint("product_id", "platform", name="uq_draft_product_platform"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(Text, index=True)
    title: Mapped[Optional[str]] = mapped_column(Text)
    subtitle: Mapped[Optional[str]] = mapped_column(Text)
    description: Mapped[Optional[str]] = mapped_column(Text)
    # 规格文案映射：{"黑色": "Black"}（V2.1 §5「规格文案映射」）
    spec_text_json: Mapped[Optional[str]] = mapped_column(Text)
    default_price_cents: Mapped[Optional[int]] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(Text, default="CNY")
    default_stock: Mapped[Optional[int]] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, default="draft")
    ready_score: Mapped[Optional[int]] = mapped_column(Integer)   # 最近一次就绪度评分
    note: Mapped[Optional[str]] = mapped_column(Text)
    # v0.2.12：方案级「商品属性 / 包装信息」AI 本地化副本（红线 8：只写方案表）
    attr_table_json: Mapped[Optional[str]] = mapped_column(Text)
    packaging_json: Mapped[Optional[str]] = mapped_column(Text)

    product: Mapped["Product"] = relationship()  # noqa: F821
    skus: Mapped[list["DraftSku"]] = relationship(
        back_populates="draft", cascade="all, delete-orphan")
    images: Mapped[list["DraftImage"]] = relationship(
        back_populates="draft", cascade="all, delete-orphan",
        order_by="DraftImage.sort_order")


class DraftSku(TimestampMixin, Base):
    """平台方案下的规格行 —— 基础 SKU 行的**完整镜像**。

    设计口径（用户 2026-09-18 明确）：平台方案是一份**可自由编辑的独立副本**：
    新建方案时把基础素材整套深拷贝过来，之后想怎么改都行（改价、换图、改规格文案、删行），
    改的是本方案自己的行，基础素材和其他平台完全不受影响。
    所以这张表与 `product_skus` 字段一一对应，前端才能用**同一套表格**编辑两种模式。

    与基础表的差异只有三处：
      base_sku_id / base_source_sku_id —— 记来源，供「从基础素材同步新增规格」匹配用
      platform_sku_code —— 导出上架包时的连续编号
    行自己的 `manual_sale_status` 表示「这个规格在本平台上架与否」。
    """

    __tablename__ = "draft_skus"
    __table_args__ = (
        UniqueConstraint("draft_id", "internal_sku_code",
                         name="uq_draft_sku_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    draft_id: Mapped[int] = mapped_column(
        ForeignKey("platform_drafts.id", ondelete="CASCADE"), index=True)
    # 来源基础 SKU（方案里手工新增的行为空）；base_source_sku_id 用于同步匹配
    base_sku_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("product_skus.id", ondelete="SET NULL"))
    base_source_sku_id: Mapped[Optional[str]] = mapped_column(Text, index=True)

    # ↓↓↓ 以下与 product_skus 一一对应 ↓↓↓
    internal_sku_code: Mapped[str] = mapped_column(Text)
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

    # ↓↓↓ 方案专属 ↓↓↓
    platform_sku_code: Mapped[Optional[str]] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[Optional[str]] = mapped_column(Text)

    draft: Mapped["PlatformDraft"] = relationship(back_populates="skus")


class DraftImage(TimestampMixin, Base):
    """平台方案图片组（V2.1 §5 / F3）：共享文件、记录独立。"""

    __tablename__ = "draft_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    draft_id: Mapped[int] = mapped_column(
        ForeignKey("platform_drafts.id", ondelete="CASCADE"), index=True)
    image_type: Mapped[str] = mapped_column(Text, default="main")  # main|detail|spec|video
    # 引用基础素材记录（共享文件，不占额外磁盘）；方案专属图该字段为空
    image_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("product_images.id", ondelete="SET NULL"))
    # 方案专属图路径（相对 data/）：data/products/{库}/{货号}/platform/{平台}/
    local_path: Mapped[Optional[str]] = mapped_column(Text)
    # 规格图对应的规格值（导出/传回按规格值归位要用）
    spec_value: Mapped[Optional[str]] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    draft: Mapped["PlatformDraft"] = relationship(back_populates="images")


class AssetBackup(TimestampMixin, Base):
    """素材传回前的原图清单备份，支持「撤销本次导入」（V2.1 §7 / F5）。"""

    __tablename__ = "asset_backups"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[str] = mapped_column(Text, index=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    draft_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("platform_drafts.id", ondelete="CASCADE"))
    image_type: Mapped[str] = mapped_column(Text)
    original_local_path: Mapped[Optional[str]] = mapped_column(Text)
    replaced_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now())


class AssetImportBatch(TimestampMixin, Base):
    """一次素材传回/清空批次：存传回前的完整图片快照，供「撤销本次导入」精确还原。

    V2.1 §7 要求「传回前自动备份原有图片清单，传回后提供撤销（保留最近一次）」；
    asset_backups 记逐张原图路径（清单与审计），本表存整批快照（还原依据）。
    """

    __tablename__ = "asset_import_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[str] = mapped_column(Text, unique=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    draft_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("platform_drafts.id", ondelete="SET NULL"))
    target: Mapped[str] = mapped_column(Text, default="base")   # base | draft
    snapshot_json: Mapped[Optional[str]] = mapped_column(Text)
    undone_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class SourcePriceHistory(TimestampMixin, Base):
    """每次刷新留下的一条货源快照（V2.1 §9 / F8）。"""

    __tablename__ = "source_price_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    sku_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("product_skus.id", ondelete="SET NULL"))
    offer_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("supplier_offers.id", ondelete="SET NULL"))
    captured_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), index=True)
    source_price_cents: Mapped[Optional[int]] = mapped_column(Integer)
    shipping_fee_cents: Mapped[Optional[int]] = mapped_column(Integer)
    stock: Mapped[Optional[int]] = mapped_column(Integer)
    upstream_status: Mapped[Optional[str]] = mapped_column(Text)


class SourceChangeLog(TimestampMixin, Base):
    """货源变更记录（V2.1 §9「变更记录」页签 / F8）。"""

    __tablename__ = "source_change_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), index=True)
    change_type: Mapped[str] = mapped_column(Text)     # CHANGE_TYPES
    # before / after 是 SQL 关键字，用 *_value 命名避免转义问题
    before_value: Mapped[Optional[str]] = mapped_column(Text)
    after_value: Mapped[Optional[str]] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text, default="notice")  # important|notice|good
    note: Mapped[Optional[str]] = mapped_column(Text)


class SupplierOffer(TimestampMixin, Base):
    """同一商品的备选货源（V2.1 §8 / F12，P1）。"""

    __tablename__ = "supplier_offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    supplier_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"))
    source_url: Mapped[Optional[str]] = mapped_column(Text)
    source_price_cents: Mapped[Optional[int]] = mapped_column(Integer)
    shipping_fee_cents: Mapped[Optional[int]] = mapped_column(Integer)
    stock: Mapped[Optional[int]] = mapped_column(Integer)
    # 该货源**自己 listing** 的规格价格清单快照（采集所得，[{spec, price_cents, stock}]）。
    # 备选货源采集只更新这张快照，不碰商品的规格列表（2026-09-24 用户口径）
    skus_json: Mapped[Optional[str]] = mapped_column(Text)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)  # 主货源=定价与成本依据
    last_captured_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    note: Mapped[Optional[str]] = mapped_column(Text)

    supplier: Mapped[Optional["Supplier"]] = relationship()  # noqa: F821


class ProductListing(TimestampMixin, Base):
    """自动化上架预留（V2.1 §12 F20，P2：本版只建表，不实现发布逻辑）。"""

    __tablename__ = "product_listings"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    draft_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("platform_drafts.id", ondelete="SET NULL"))
    platform: Mapped[str] = mapped_column(Text)
    shop_name: Mapped[Optional[str]] = mapped_column(Text)
    listing_url: Mapped[Optional[str]] = mapped_column(Text)
    listing_id: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="pending")
    listed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

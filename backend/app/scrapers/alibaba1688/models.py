"""采集结果数据结构（与数据库解耦，PRD #46）。"""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ScrapedSku:
    source_sku_id: str
    spec: list[dict] = field(default_factory=list)      # [{name, value}]
    price_cents: Optional[int] = None                   # 规格行显示的采购价；None=未取得
    price_certain: bool = True                          # False=未能唯一匹配规格行价格
    stock: Optional[int] = None                         # None=未知
    image_url: Optional[str] = None
    tier_prices: list[dict] = field(default_factory=list)
    sale_count: Optional[int] = None                    # SKU 级销量（1688 saleCount）


@dataclass
class ScrapedShop:
    supplier_id: Optional[str] = None
    company_name: Optional[str] = None
    shop_id: Optional[str] = None
    shop_name: Optional[str] = None
    shop_url: Optional[str] = None


@dataclass
class ScrapedProduct:
    source_product_id: str
    url: str
    title: str
    description: Optional[str] = None
    attributes: dict = field(default_factory=dict)      # {材质: ABS}
    # 商品属性模块（v0.2.5）：{"highlights": [{name,value}], "items": [{name,value}]}
    attr_table: dict = field(default_factory=dict)
    # 包装信息模块（v0.2.5）：{"headers": ["颜色", "长(cm)", ...], "rows": [[...], ...]}
    packaging: dict = field(default_factory=dict)
    main_images: list[str] = field(default_factory=list)
    detail_images: list[str] = field(default_factory=list)
    skus: list[ScrapedSku] = field(default_factory=list)
    shop: ScrapedShop = field(default_factory=ScrapedShop)
    weight: Optional[str] = None
    moq: Optional[int] = None
    product_status: Optional[str] = None
    shipping_fee_cents: Optional[int] = None
    video_url: Optional[str] = None
    sales_text: Optional[str] = None                    # 销量文案（如 "4.3万+"）
    sales_count: Optional[int] = None                   # 解析出的销量数字

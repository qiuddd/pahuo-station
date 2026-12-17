"""商品库一键导出 Excel（xlsx）：每 SKU 一行，金额以「元」计。

列序与商品库表格保持一致（红线），图片列为本地相对路径（可在
data/ 下直接找到文件）。
"""
from datetime import datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Product
from app.pricing.engine import compute_pricing, suggest_min_list_price
from app.services.product_service import effective_status, parse_spec

HEADERS = ["图片", "编码", "标题", "分类", "状态", "销量", "SKU编码", "规格",
           "库存", "货源价(元)", "定价(元)", "到手价(元)", "优惠(元)",
           "总成本(元)", "利润(元)", "利润率", "建议价(元)", "低于建议",
           "来源链接", "备注"]

HEADER_FILL = PatternFill("solid", fgColor="1677FF")
HEADER_FONT = Font(color="FFFFFF", bold=True)

STATUS_TEXT = {"unlisted": "未上架", "listed": "已上架", "delisted": "已下架",
               "paused": "暂停", "out_of_stock": "缺货"}


def _cents_to_yuan(cents) -> float | None:
    return round(cents / 100, 2) if cents is not None else None


def build_workbook(db: Session, library: str | None) -> tuple[BytesIO, str]:
    from app.services.product_service import spec_display

    stmt = (select(Product)
            .options(selectinload(Product.skus), selectinload(Product.images),
                     selectinload(Product.category))
            .order_by(Product.id))
    if library == "domestic":
        stmt = stmt.where(Product.source_platform == "1688")
    elif library == "overseas":
        stmt = stmt.where(Product.source_platform != "1688")
    products = db.execute(stmt).scalars().unique().all()

    # 导出的是「基础素材」那一套数字（v0.2.9）：固定用 base 规则集，
    # 否则在方案视图下导出的数字会与商品库对不上
    from app.models.pricing import BASE_PLATFORM
    from app.services.pricing_service import get_settings_row, rules_for_platform
    rules, esettings = rules_for_platform(db, BASE_PLATFORM)
    threshold = get_settings_row(db).low_stock_threshold

    wb = Workbook()
    ws = wb.active
    ws.title = "商品数据"

    ws.append(HEADERS)
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")

    suggest_cache: dict = {}
    for product in products:
        main_image = next(
            (i.local_path for i in product.images
             if i.image_type == "main" and i.local_path), None)
        status = STATUS_TEXT.get(effective_status(product, threshold),
                                 product.manual_sale_status)
        sales = product.sales_text or "无"
        first_row = True
        for sku in product.skus:
            # 全库共用 base 那一套规则，缓存键按货源价+运费即可
            ship = product.source_shipping_fee_cents
            cache_key = (sku.source_unit_price_cents, ship)
            if cache_key not in suggest_cache:
                suggest_cache[cache_key] = suggest_min_list_price(
                    sku.source_unit_price_cents, rules, esettings, ship)
            suggested = suggest_cache[cache_key]
            pricing = compute_pricing(
                sku.list_price_cents, sku.source_unit_price_cents, rules, esettings, ship)
            spec = spec_display(parse_spec(sku.work_specification_json)
                                or parse_spec(sku.source_specification_json))
            ws.append([
                f"data/{main_image}" if main_image and first_row else "",
                product.product_code if first_row else "",
                (product.work_title or product.source_title) if first_row else "",
                product.category.name if product.category and first_row else "",
                status if first_row else "",
                sales if first_row else "",
                sku.internal_sku_code,
                spec,
                sku.source_stock if sku.source_stock is not None else "未知",
                _cents_to_yuan(sku.source_unit_price_cents),
                _cents_to_yuan(pricing.list_price_cents),
                _cents_to_yuan(pricing.sale_price_cents),
                _cents_to_yuan(pricing.discount_total_cents),
                _cents_to_yuan(pricing.total_cost_cents),
                _cents_to_yuan(pricing.profit_cents),
                (f"{pricing.margin * 100:.1f}%" if pricing.margin is not None else ""),
                _cents_to_yuan(suggested),
                ("是" if pricing.list_price_cents is not None and suggested is not None
                 and pricing.list_price_cents < suggested else ""),
                product.source_url if first_row else "",
                product.notes if first_row else "",
            ])
            first_row = False
        if not product.skus:  # 无 SKU 的手工商品也占一行
            ws.append([
                f"data/{main_image}" if main_image else "",
                product.product_code,
                product.work_title or product.source_title,
                product.category.name if product.category else "",
                status, sales, "", "", "未知",
                None, None, None, None, None, "", None, "",
                product.source_url, product.notes,
            ])

    widths = [22, 10, 40, 10, 9, 10, 16, 28, 8, 11, 10, 11, 9, 11, 10, 9,
              11, 9, 36, 24]
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = w
    ws.freeze_panes = "A2"

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    label = {"domestic": "国内商品库", "overseas": "海外商品库"}.get(
        library, "全部商品")
    filename = f"爬货小站-{label}-{datetime.now():%Y%m%d-%H%M%S}.xlsx"
    return buf, filename

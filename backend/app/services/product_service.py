"""商品业务：序列化（含定价计算）、筛选/排序/分页、CRUD、批量操作、删除。"""
import json
import shutil
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import PRODUCTS_DIR, TRASH_DIR
from app.models import (EFFECTIVE_STATUSES, SALE_STATUSES, Category, Product,
                        ProductImage, ProductRuleOverride, ProductSku, Supplier)
from app.pricing.engine import (compute_pricing, cents_to_yuan,
                                yuan_to_cents)
from app.services import code_service
from app.services.pricing_service import resolve_rules


class DuplicateProductError(Exception):
    def __init__(self, product: Product):
        self.product = product


# ---------- 规格 JSON 工具 ----------

def parse_spec(raw: Optional[str]) -> list[dict]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [{"name": str(x.get("name", "")), "value": str(x.get("value", ""))}
                    for x in data if isinstance(x, dict)]
    except (ValueError, TypeError):
        pass
    return []


def spec_display(spec: list[dict]) -> str:
    return " / ".join(f"{p['name']}：{p['value']}" for p in spec if p.get("name"))


def stock_status(stock: Optional[int], threshold: int) -> str:
    if stock is None:
        return "unknown"
    if stock == 0:
        return "out_of_stock"
    if stock < threshold:
        return "low_stock"
    return "in_stock"


def _low_stock_threshold(db: Session) -> int:
    """低库存阈值（设置行缺失时回退默认 50，保证库存编辑不会 500）。"""
    try:
        from app.services.pricing_service import get_settings_row
        row = get_settings_row(db)
        return row.low_stock_threshold if row else 50
    except Exception:  # noqa: BLE001
        return 50


def effective_status(product: Product, threshold: int) -> str:
    """全部有效 SKU 库存为 0 → 缺货（PRD #32）；库存未知不算缺货。"""
    if product.skus and all(
            s.source_stock == 0 for s in product.skus):
        return "out_of_stock"
    return product.manual_sale_status


# ---------- 序列化 ----------

def serialize_sku(sku: ProductSku, rules, esettings, threshold: int,
                  suggest_cache: dict) -> dict:
    source_price = sku.source_unit_price_cents
    if source_price not in suggest_cache:
        from app.pricing.engine import suggest_min_list_price
        suggest_cache[source_price] = suggest_min_list_price(
            source_price, rules, esettings)
    pricing = compute_pricing(sku.list_price_cents, source_price, rules, esettings)
    suggested = suggest_cache[source_price]
    pricing_dict = {
        "list_price_cents": pricing.list_price_cents,
        "discount_total_cents": pricing.discount_total_cents,
        "discount_items": [i.__dict__ for i in pricing.discount_items],
        "sale_price_cents": pricing.sale_price_cents,
        "cost_items": [i.__dict__ for i in pricing.cost_items],
        "total_cost_cents": pricing.total_cost_cents,
        "profit_cents": pricing.profit_cents,
        "margin": pricing.margin,
        "recommended_min_list_price_cents": suggested,
        "below_min": (pricing.list_price_cents is not None and suggested is not None
                      and pricing.list_price_cents < suggested),
        "errors": pricing.errors,
    }
    source_spec = parse_spec(sku.source_specification_json)
    work_spec = parse_spec(sku.work_specification_json)
    return {
        "id": sku.id,
        "internal_sku_code": sku.internal_sku_code,
        "source_sku_id": sku.source_sku_id,
        "source_spec": source_spec,
        "work_spec": work_spec,
        "spec_display": spec_display(work_spec or source_spec),
        "source_sku_image_url": sku.source_sku_image_url,
        "local_sku_image_path": sku.local_sku_image_path,
        "source_unit_price_cents": source_price,
        "source_stock": sku.source_stock,
        "stock_status": stock_status(sku.source_stock, threshold),
        "tier_prices": json.loads(sku.tier_prices_json) if sku.tier_prices_json else None,
        "source_weight": sku.source_weight,
        "list_price_cents": sku.list_price_cents,
        "pricing": pricing_dict,
    }


def _minmax(values: list) -> dict:
    vals = [v for v in values if v is not None]
    return {"min": min(vals) if vals else None, "max": max(vals) if vals else None}


def serialize_product(db: Session, product: Product, rules, esettings,
                      threshold: int, override_map: dict[int, dict] | None = None
                      ) -> dict:
    suggest_cache: dict = {}
    skus = [serialize_sku(s, rules, esettings, threshold, suggest_cache)
            for s in product.skus]

    main_images = [i for i in product.images if i.image_type == "main"]
    detail_images = [i for i in product.images if i.image_type == "detail"]

    supplier = None
    if product.supplier:
        supplier = {"id": product.supplier.id,
                    "shop_name": product.supplier.shop_name,
                    "company_name": product.supplier.company_name}

    priced = any(s["list_price_cents"] is not None for s in skus)
    title_changed = (product.work_title or "") != (product.source_title or "")
    desc_changed = (product.work_description or "") != (product.source_description or "")

    # 运费叠加（公共参数 shipping 规则，商品覆盖后取覆盖值）
    shipping_addon = next((r.value for r in rules
                           if r.system_key == "shipping" and r.enabled), 0)

    source_prices = [s["source_unit_price_cents"] for s in skus]
    suggested = [s["pricing"]["recommended_min_list_price_cents"] for s in skus]
    # 未定价时给出仅含固定成本的快速成本（不含依赖到手价的百分比项）
    quick_costs = []
    if skus:
        fixed_cost = sum(r.value for r in rules
                         if r.rule_group == "cost" and r.enabled
                         and r.calculation_type == "fixed_amount")
        quick_costs = [(p + fixed_cost) if p is not None else None for p in source_prices]
    total_costs = [s["pricing"]["total_cost_cents"] for s in skus]
    cost_vals = [(t if t is not None else q) for t, q in zip(total_costs, quick_costs)] \
        if skus else []

    stocks = [s["source_stock"] for s in skus]

    return {
        "id": product.id,
        "product_code": product.product_code,
        "category": ({"id": product.category.id, "name": product.category.name}
                     if product.category else None),
        "supplier": supplier,
        "manual_sale_status": product.manual_sale_status,
        "effective_status": effective_status(product, threshold),
        "source_platform": product.source_platform,
        "source_product_id": product.source_product_id,
        "source_url": product.source_url,
        "source_title": product.source_title,
        "source_description": product.source_description,
        "source_attributes": (json.loads(product.source_attributes_json)
                              if product.source_attributes_json else None),
        "source_weight": product.source_weight,
        "source_min_order_quantity": product.source_min_order_quantity,
        "source_product_status": product.source_product_status,
        "source_shipping_fee_cents": product.source_shipping_fee_cents,
        "shipping_addon_cents": shipping_addon,
        "source_currency": product.source_currency or "CNY",
        "source_video_url": product.source_video_url,
        "sales_text": product.sales_text,
        "sales_count": product.sales_count,
        "local_video_url": (f"/files/{product.local_video_path}"
                            if product.local_video_path else None),
        "work_title": product.work_title,
        "work_description": product.work_description,
        "notes": product.notes,
        "main_image_url": (f"/files/{main_images[0].local_path}"
                           if main_images and main_images[0].local_path else None),
        "main_image_count": len(main_images),
        "detail_image_count": len(detail_images),
        "is_priced": priced,
        "is_organized": priced or title_changed or desc_changed,
        "has_override": bool(override_map and override_map.get(product.id)),
        "override_rules": (list(override_map.get(product.id, {}).values())
                           if override_map else []),
        "created_at": product.created_at.isoformat() if product.created_at else None,
        "updated_at": product.updated_at.isoformat() if product.updated_at else None,
        "stock_summary": {
            "total_skus": len(skus),
            "min_stock": min([s for s in stocks if s is not None], default=None),
            "unknown_count": sum(1 for s in stocks if s is None),
            "out_count": sum(1 for s in stocks if s == 0),
        },
        "price_range": {
            "source": _minmax(source_prices),
            "suggested": _minmax(suggested),
            "cost": _minmax(cost_vals),
        },
        "skus": skus,
    }


# ---------- 列表（搜索/筛选/排序/分页） ----------

def list_products(db: Session, *, q: str | None = None,
                  category_id: int | None = None, status: str | None = None,
                  stock: str | None = None, margin_below_target: bool = False,
                  has_override: bool = False, unorganized: bool = False,
                  library: str | None = None,
                  sort: str = "created_desc", page: int = 1,
                  page_size: int = 50) -> dict:
    stmt = (select(Product)
            .options(selectinload(Product.skus), selectinload(Product.images),
                     selectinload(Product.category), selectinload(Product.supplier))
            .order_by(Product.id))
    # 库类型筛选：domestic=国内(1688)，overseas=海外(amazon 等)
    if library == "domestic":
        stmt = stmt.where(Product.source_platform == "1688")
    elif library == "overseas":
        stmt = stmt.where(Product.source_platform != "1688")
    products = db.execute(stmt).scalars().unique().all()

    rules, esettings = resolve_rules(db)
    settings_row = db.execute(select(ProductRuleOverride.product_id)
                              ).scalars().all()
    override_product_ids = set(settings_row)
    override_map: dict[int, dict[int, dict]] = {}
    if products:
        ovs = db.execute(select(ProductRuleOverride).where(
            ProductRuleOverride.product_id.in_([p.id for p in products]))
        ).scalars().all()
        for o in ovs:
            override_map.setdefault(o.product_id, {})[o.rule_definition_id] = {
                "rule_definition_id": o.rule_definition_id,
                "override_value": o.override_value,
                "enabled_override": o.enabled_override,
            }

    from app.services.pricing_service import get_settings_row
    threshold = get_settings_row(db).low_stock_threshold
    target = esettings.target_margin_bps / 10000

    q_lower = (q or "").strip().lower()
    items = []
    for p in products:
        if q_lower:
            hay = " ".join(filter(None, [
                p.product_code, p.work_title, p.source_title,
                p.source_product_id, p.source_url, p.notes,
                p.supplier.shop_name if p.supplier else None,
                p.supplier.company_name if p.supplier else None,
                " ".join(s.internal_sku_code for s in p.skus),
                " ".join(spec_display(parse_spec(s.work_specification_json))
                         or spec_display(parse_spec(s.source_specification_json))
                         for s in p.skus),
            ])).lower()
            if q_lower not in hay:
                continue
        if category_id is not None and (p.category_id or 0) != category_id:
            continue
        if status:
            eff = effective_status(p, threshold)
            if status == "out_of_stock":
                if eff != "out_of_stock":
                    continue
            elif p.manual_sale_status != status:
                continue
        if unorganized:
            title_changed = (p.work_title or "") != (p.source_title or "")
            priced = any(s.list_price_cents is not None for s in p.skus)
            if title_changed and priced:
                continue
        if has_override and p.id not in override_product_ids:
            continue

        serialized = serialize_product(db, p, rules, esettings, threshold,
                                       override_map=override_map)
        if stock == "low":
            ss = serialized["stock_summary"]
            if not (ss["out_count"] == 0 and ss["min_stock"] is not None
                    and ss["min_stock"] < threshold):
                continue
        elif stock == "out":
            if serialized["stock_summary"]["out_count"] == 0:
                continue
        if margin_below_target:
            # 加成率口径与全局目标一致：利润 ÷ 总成本
            markups = []
            for s in serialized["skus"]:
                pr = s["pricing"]
                if pr["profit_cents"] is not None and pr["total_cost_cents"]:
                    markups.append(pr["profit_cents"] / pr["total_cost_cents"])
            if not markups or min(markups) >= target:
                continue
        items.append((p, serialized))

    # 排序
    def sort_key(pair):
        p, s = pair
        return _sort_value(p, s, sort)

    items.sort(key=sort_key, reverse=sort.endswith("_desc"))

    total = len(items)
    start = (page - 1) * page_size
    page_items = items[start:start + page_size]
    return {
        "items": [s for _, s in page_items],
        "total": total,
        "page": page,
        "page_size": page_size,
        "sort": sort,
    }


def _sort_value(p: Product, s: dict, sort: str) -> Any:
    if sort in ("created_desc", "created_asc"):
        return p.created_at or datetime.min
    if sort.startswith("source_price"):
        rng = s["price_range"]["source"]
        return rng["min"] if rng["min"] is not None else -1
    if sort.startswith("list_price"):
        vals = [sk["list_price_cents"] for sk in s["skus"]]
        vals = [v for v in vals if v is not None]
        return min(vals) if vals else -1
    if sort.startswith("profit"):
        vals = [sk["pricing"]["profit_cents"] for sk in s["skus"]]
        vals = [v for v in vals if v is not None]
        return min(vals) if vals else -10**12
    if sort.startswith("margin"):
        vals = [sk["pricing"]["margin"] for sk in s["skus"]]
        vals = [v for v in vals if v is not None]
        return min(vals) if vals else -10.0
    if sort.startswith("stock"):
        return (s["stock_summary"]["min_stock"]
                if s["stock_summary"]["min_stock"] is not None else -1)
    return p.id


def get_product_detail(db: Session, product_id: int) -> dict | None:
    stmt = (select(Product)
            .options(selectinload(Product.skus), selectinload(Product.images),
                     selectinload(Product.category), selectinload(Product.supplier))
            .where(Product.id == product_id))
    product = db.execute(stmt).scalars().unique().first()
    if not product:
        return None
    rules, esettings = resolve_rules(db, product_id)
    from app.services.pricing_service import get_settings_row
    threshold = get_settings_row(db).low_stock_threshold
    serialized = serialize_product(db, product, rules, esettings, threshold)
    serialized["images"] = [
        {"id": i.id, "image_type": i.image_type, "source_url": i.source_url,
         "url": f"/files/{i.local_path}" if i.local_path else None,
         "sort_order": i.sort_order}
        for i in product.images
    ]
    # 该商品生效的规则（用于详情展示与覆盖编辑）
    serialized["effective_rules"] = [
        {"id": r.id, "name": r.name, "rule_group": r.rule_group,
         "calculation_type": r.calculation_type,
         "calculation_basis": r.calculation_basis, "value": r.value,
         "enabled": r.enabled, "system_key": r.system_key,
         "overridden": r.overridden}
        for r in rules
    ]
    return serialized


# ---------- 商品 CRUD ----------

def create_product_manual(db: Session, data: dict) -> Product:
    work_title = (data.get("work_title") or "").strip()
    if not work_title:
        raise ValueError("商品标题不能为空")
    product = Product(
        product_code=code_service.next_product_code(db),
        category_id=data.get("category_id"),
        manual_sale_status=data.get("manual_sale_status") or "unlisted",
        source_platform="manual",
        work_title=work_title,
        work_description=data.get("work_description"),
        notes=data.get("notes"),
    )
    db.add(product)
    db.flush()
    for i, sku_data in enumerate(data.get("skus") or [], start=1):
        spec_text = (sku_data.get("spec") or "").strip()
        spec = ([{"name": p.split("：", 1)[0], "value": p.split("：", 1)[1]}
                 for p in spec_text.split(" / ") if "：" in p]
                if spec_text else [])
        db.add(ProductSku(
            product_id=product.id,
            internal_sku_code=f"{product.product_code}-{i:03d}",
            source_sku_id=f"manual-{product.id}-{i}",
            source_specification_json=json.dumps(spec, ensure_ascii=False),
            work_specification_json=json.dumps(spec, ensure_ascii=False),
            source_unit_price_cents=yuan_to_cents(sku_data.get("source_price")),
            source_stock=sku_data.get("stock"),
        ))
    db.commit()
    db.refresh(product)
    return product


def update_product(db: Session, product: Product, data: dict) -> Product:
    allowed = {"work_title", "work_description", "notes", "category_id",
               "manual_sale_status", "product_code", "source_shipping_fee_cents"}
    for key, value in data.items():
        if key not in allowed:
            continue
        if key == "manual_sale_status" and value not in SALE_STATUSES:
            raise ValueError(f"非法商品状态：{value}")
        if key == "product_code" and value:
            exists = db.execute(select(Product).where(
                Product.product_code == value, Product.id != product.id)
            ).scalars().first()
            if exists:
                raise ValueError(f"货号 {value} 已被其他商品使用")
        setattr(product, key, value)
    db.commit()
    db.refresh(product)
    return product


def update_sku(db: Session, sku: ProductSku, data: dict) -> ProductSku:
    if "work_specification" in data:
        spec_in = data["work_specification"]
        if isinstance(spec_in, str):
            spec = ([{"name": p.split("：", 1)[0], "value": p.split("：", 1)[1]}
                     for p in spec_in.split(" / ") if "：" in p]
                    if spec_in.strip() else [])
        else:
            spec = spec_in or []
        sku.work_specification_json = json.dumps(spec, ensure_ascii=False)
    if "list_price_cents" in data:
        v = data["list_price_cents"]
        sku.list_price_cents = v if v is None else int(v)
    if "local_sku_image_path" in data:
        sku.local_sku_image_path = data["local_sku_image_path"]
    if "source_stock" in data:
        v = data["source_stock"]
        sku.source_stock = v if v is None else int(v)
        sku.stock_status = stock_status(sku.source_stock, _low_stock_threshold(db))
    db.commit()
    db.refresh(sku)
    return sku


def bulk_update_stock(db: Session, product: Product, value: Optional[int]) -> None:
    """一键把商品全部 SKU 的库存同步为指定值（None=未知），一个事务提交。"""
    threshold = _low_stock_threshold(db)
    for sku in product.skus:
        sku.source_stock = value
        sku.stock_status = stock_status(value, threshold)
    db.commit()


def delete_product(db: Session, product: Product) -> None:
    """数据库删除 + 图片目录移动到 trash（PRD #131）。"""
    product_dir = PRODUCTS_DIR / product.product_code
    if product_dir.exists():
        target = TRASH_DIR / f"{product.product_code}-{datetime.now():%Y%m%d%H%M%S}"
        shutil.move(str(product_dir), str(target))
    db.delete(product)
    db.commit()


def bulk_update(db: Session, action: str, product_ids: list[int],
                params: dict) -> int:
    products = db.execute(select(Product).where(
        Product.id.in_(product_ids))).scalars().all()
    if action == "set_category":
        for p in products:
            p.category_id = params.get("category_id")
    elif action == "set_status":
        status = params.get("status")
        if status not in SALE_STATUSES:
            raise ValueError(f"非法商品状态：{status}")
        for p in products:
            p.manual_sale_status = status
    elif action == "delete":
        for p in products:
            db.refresh(p)
            delete_product_without_commit(db, p)
    elif action == "clear_overrides":
        rule_id = params.get("rule_definition_id")
        stmt = select(ProductRuleOverride).where(
            ProductRuleOverride.product_id.in_(product_ids))
        if rule_id:
            stmt = stmt.where(ProductRuleOverride.rule_definition_id == rule_id)
        for ov in db.execute(stmt).scalars().all():
            db.delete(ov)
    else:
        raise ValueError(f"不支持的批量操作：{action}")
    db.commit()
    return len(products)


def delete_product_without_commit(db: Session, product: Product) -> None:
    product_dir = PRODUCTS_DIR / product.product_code
    if product_dir.exists():
        target = TRASH_DIR / f"{product.product_code}-{datetime.now():%Y%m%d%H%M%S%f}"
        shutil.move(str(product_dir), str(target))
    db.delete(product)

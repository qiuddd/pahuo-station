"""商品业务：序列化（含定价计算）、筛选/排序/分页、CRUD、批量操作、删除。"""
import json
import re
import shutil
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import DATA_DIR, PRODUCTS_DIR, RAW_DIR, TRASH_DIR
from app.models import (EFFECTIVE_STATUSES, SALE_STATUSES, Category, Product,
                        ProductImage, ProductSku, Supplier)
from app.models.pricing import BASE_PLATFORM
from app.pricing.engine import (compute_pricing, cents_to_yuan,
                                yuan_to_cents)
from app.scrapers.alibaba1688.parsers import (clean_text, unescape_text,
                                              extract_sku_container_from_html)
from app.services import code_service
from app.services.pricing_service import rules_for_platform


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


# ---------- SKU 页面顺序（读采集快照 skuProps，让规格顺序与源网页一致） ----------

_sku_order_cache: dict[str, list] = {}


def _load_snapshot_file(db: Session, product: Product):
    from app.models import SourceSnapshot
    row = db.execute(
        select(SourceSnapshot)
        .where(SourceSnapshot.product_id == product.id)
        .order_by(SourceSnapshot.id.desc())
    ).scalars().first()
    candidates = []
    if row and row.file_path:
        candidates.append(DATA_DIR / row.file_path)
    lib = "domestic" if product.source_platform == "1688" else "overseas"
    code_dir = RAW_DIR / lib / product.product_code
    if row and row.file_path:
        candidates.append(code_dir / row.file_path.replace("\\", "/").split("/")[-1])
    if code_dir.exists():
        initial = sorted(code_dir.glob("initial-*.json"))
        if initial:
            candidates.append(initial[-1])
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:  # noqa: PERF203
            continue
    return None


def page_prop_order(db: Session, product: Product) -> list | None:
    """解析采集快照里页面原始的规格取值顺序（1688 skuProps，与网页展示一致）。

    返回 [(维度名, [值, ...]), ...]；无快照 / 解析失败返回 None（调用方保持原顺序）。
    按文件路径+mtime 缓存，列表页批量序列化不重复解析。
    """
    path = _load_snapshot_file(db, product)
    if not path:
        return None
    try:
        st = path.stat()
        cache_key = f"{path}|{st.st_mtime_ns}|{st.st_size}"
    except OSError:
        return None
    if cache_key in _sku_order_cache:
        return _sku_order_cache[cache_key]
    props: list | None = None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        html = data.get("html") if isinstance(data, dict) else None
        biz = extract_sku_container_from_html(html) if html else None
        parsed = []
        for prop in (biz or {}).get("skuProps") or []:
            if not isinstance(prop, dict):
                continue
            values = []
            for v in prop.get("value") or []:
                if isinstance(v, dict):
                    name = clean_text(unescape_text(v.get("name")))
                    if name:
                        values.append(name)
            if values:
                parsed.append((clean_text(unescape_text(prop.get("prop"))) or "",
                               values))
        props = parsed or None
    except Exception:  # noqa: BLE001 — 快照缺失/损坏时保持数据库原顺序
        props = None
    if props:
        if len(_sku_order_cache) > 64:
            _sku_order_cache.clear()
        _sku_order_cache[cache_key] = props
    return props


def sort_skus_by_page_order(db: Session, product: Product, skus: list) -> list:
    """按源页面规格顺序稳定排序 SKU：逐维度取值先后对齐网页，未知取值排后面。

    以 SKU id 收尾保证同取值时顺序稳定；无快照或页面结构变化时原样返回。
    """
    prop_order_maps = []
    for _name, values in (page_prop_order(db, product) or []):
        order: dict[str, int] = {}
        for i, v in enumerate(values):
            order.setdefault(v, i)
        prop_order_maps.append(order)
    if not prop_order_maps:
        return skus
    unknown = 10 ** 6

    def key(s):
        spec = parse_spec(s.work_specification_json) \
            or parse_spec(s.source_specification_json)
        parts = []
        for i, item in enumerate(spec):
            order = prop_order_maps[i] if i < len(prop_order_maps) else {}
            parts.append(order.get((item.get("value") or "").strip(), unknown))
        parts.extend([unknown] * (len(prop_order_maps) - len(parts)))
        parts.append(s.id)
        return tuple(parts)

    return sorted(skus, key=key)


# ---------- 序列化 ----------

def serialize_sku(sku: ProductSku, rules, esettings, threshold: int,
                  suggest_cache: dict,
                  source_shipping_fee_cents: Optional[int] = None,
                  context=None,
                  list_price_override: Optional[int] = None) -> dict:
    """把一条 SKU 行序列化成前端表格用的形状。

    context（V2.1）：平台方案要用自己的市场/平台/重量算成本（关税、跨境物流等），
    基础素材不传（None）—— 引擎里新基准默认关闭，不传的行为与以前完全一致。
    list_price_override：平台方案传入「行自己的定价」（v0.2.12 起无方案默认价兜底），
    只影响本次计算；基础素材不传，行为与以前完全一致。
    """
    source_price = sku.source_unit_price_cents
    price_for_calc = (list_price_override if list_price_override is not None
                      else sku.list_price_cents)
    cache_key = source_price if context is None else (
        source_price, getattr(context, "market", None),
        getattr(context, "platform", None), getattr(context, "weight_kg", None))
    if cache_key not in suggest_cache:
        from app.pricing.engine import suggest_min_list_price
        suggest_cache[cache_key] = suggest_min_list_price(
            source_price, rules, esettings, source_shipping_fee_cents, context)
    pricing = compute_pricing(price_for_calc, source_price, rules, esettings,
                              source_shipping_fee_cents, context)
    suggested = suggest_cache[cache_key]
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
        "manual_sale_status": sku.manual_sale_status or "unlisted",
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


def shipping_addon_cents(rules) -> int:
    """当前这套规则里的「运费叠加」（公共参数 shipping 规则；未启用/没配置 = 0）。

    必须传**当前视图那一套** rules：底座与各方案的覆盖不同，取错了会出现
    「总成本里算了运费叠加、运费列却显示 +0.00」这种对不上的情况（v0.2.8 修）。
    """
    return next((r.value for r in rules
                 if r.system_key == "shipping" and r.enabled), 0)


def serialize_product(db: Session, product: Product, rules, esettings,
                      threshold: int) -> dict:
    suggest_cache: dict = {}
    ordered_skus = sort_skus_by_page_order(db, product, list(product.skus))
    skus = [serialize_sku(s, rules, esettings, threshold, suggest_cache,
                          product.source_shipping_fee_cents)
            for s in ordered_skus]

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
    shipping_addon = shipping_addon_cents(rules)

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
        # 商品属性 / 包装信息（v0.2.5，只在详情抽屉里用）
        "attr_table": (json.loads(product.source_attr_table_json)
                       if product.source_attr_table_json else None),
        "packaging": (json.loads(product.source_packaging_json)
                      if product.source_packaging_json else None),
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
        "created_at": product.created_at.isoformat() if product.created_at else None,
        "updated_at": product.updated_at.isoformat() if product.updated_at else None,
        "stock_summary": {
            "total_skus": len(skus),
            "min_stock": min([s for s in stocks if s is not None], default=None),
            "unknown_count": sum(1 for s in stocks if s is None),
            "out_count": sum(1 for s in stocks if s == 0),
        },
        # 款式上架汇总（上架=SKU 级 manual_sale_status 为 listed）
        "sku_status_summary": {
            "listed": sum(1 for s in skus if s["manual_sale_status"] == "listed"),
            "total": len(skus),
        },
        "price_range": {
            "source": _minmax(source_prices),
            "suggested": _minmax(suggested),
            "cost": _minmax(cost_vals),
        },
        "skus": skus,
    }


# ---------- 列表（搜索/筛选/排序/分页） ----------

def serialize_for_view(db: Session, product: Product, *,
                       plan_mode: bool, plan, platform: str,
                       plan_rules, esettings, threshold: int) -> dict:
    """按**当前视图**序列化一行：整表统一用「当前方案那一套规则」。

    有该方案的行出方案自己的数据；还没建该方案的行按**本方案的规则**试算
    （**绝不回落基础素材那套规则**——否则在 1688 方案里改一个开关，会牵动
    其他方案视图里那些「还没建该方案」的商品数字，用户实测反馈过，v0.2.10 修）。

    列表与「概览条」共用这一个函数——两边口径必须同源（概览条数字与
    点进去筛选出的条数要对得上，DEVELOPMENT 里的红线）。
    """
    if plan_mode and plan is not None:
        from app.services import draft_service as _ds
        return _ds.serialize_product_plan(
            db, product, plan, plan_rules, esettings, threshold)
    serialized = serialize_product(db, product, plan_rules, esettings, threshold)
    if plan_mode:
        # 这个商品还没有该平台的方案：按本方案规则试算，并明确标出来
        serialized["plan"] = {"exists": False, "platform": platform}
    return serialized


def list_products(db: Session, *, q: str | None = None,
                  category_id: int | None = None, status: str | None = None,
                  stock: str | None = None, margin_below_target: bool = False,
                  unorganized: bool = False,
                  library: str | None = None,
                  not_ready: bool = False, stale_source: bool = False,
                  loss: bool = False, missing_images: bool = False,
                  duplicate: bool = False, platform: str | None = None,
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

    # V2.1：商品库顶部的「当前方案」—— 选了某个平台就整表切到那个方案的数据；
    # v0.2.9：规则也按这个平台取（base = 基础素材那一套）
    view_platform = platform if (platform and platform != "base") else BASE_PLATFORM
    plan_mode = view_platform != BASE_PLATFORM
    from app.services.pricing_service import (get_settings_row,
                                              rules_for_platform)
    view_rules, esettings = rules_for_platform(db, view_platform)

    settings_row = get_settings_row(db)
    threshold = settings_row.low_stock_threshold
    target = esettings.target_margin_bps / 10000

    # V2.1 F10/F19：就绪度（当前选中平台）+ 数据陈旧标记，商品库列与筛选共用同一份计算，
    # 保证「概览条的数字」与「点进去筛选出的条数」一致。
    from app.services import draft_service as dsvc
    active_platform = (platform or getattr(settings_row, "default_platform", None)
                       or "xiaohongshu")
    ready_map = dsvc.ready_summary(db, products, active_platform)

    from datetime import timedelta

    from app.models import SourcePriceHistory
    stale_days = getattr(settings_row, "stale_source_days", 15) or 15
    cutoff = datetime.now() - timedelta(days=stale_days)
    latest_refresh: dict[int, datetime] = {}
    if products:
        for pid, ts in db.execute(select(SourcePriceHistory.product_id,
                                         SourcePriceHistory.captured_at).where(
                SourcePriceHistory.product_id.in_([p.id for p in products]))).all():
            if ts and (pid not in latest_refresh or ts > latest_refresh[pid]):
                latest_refresh[pid] = ts
    stale_ids = {p.id for p in products
                 if latest_refresh.get(p.id) is None
                 or latest_refresh[p.id] < cutoff}

    # V2.1：商品库顶部的「当前方案」—— 选了某个平台就整表切到那个方案的数据
    plan_map: dict[int, object] = {}
    if plan_mode:
        from app.models import PlatformDraft
        drafts = db.execute(select(PlatformDraft).where(
            PlatformDraft.product_id.in_([p.id for p in products]),
            PlatformDraft.platform == view_platform)
            .options(selectinload(PlatformDraft.skus))).scalars().all()
        plan_map = {d.product_id: d for d in drafts}
        # 2026-09-21 用户口径：方案视图**只显示已建该方案的商品**。
        # 以前没建方案的商品按底座数据兜底混进来，看起来像「方案里的商品删不掉」——
        # 实际那是底座行；删除方案后行也退回底座展示，怎么删都「还在」。
        products = [p for p in products if p.id in plan_map]

    # 「有参数覆盖」筛选已随 v0.2.9 取消（规则改成方案一套，不再有商品级例外）

    dup_ids: set[int] = set()
    if duplicate:
        from app.services.audit_service import duplicate_product_ids
        dup_ids = duplicate_product_ids(db, library)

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
        # V2.1 新筛选（口径与概览条、就绪度列完全一致）
        if stale_source and p.id not in stale_ids:
            continue
        if duplicate and p.id not in dup_ids:
            continue
        if missing_images:
            no_main = not any(i.image_type == "main" and i.local_path
                              for i in p.images)
            no_spec = any(not s.local_sku_image_path for s in p.skus)
            if not (no_main or no_spec or not p.images):
                continue
        if not_ready:
            if not ready_map.get(p.id, {}).get("not_ready"):
                continue

        serialized = serialize_for_view(
            db, p,
            plan_mode=plan_mode, plan=plan_map.get(p.id),
            platform=view_platform,
            plan_rules=view_rules,
            esettings=esettings, threshold=threshold)
        # 就绪度 / 数据陈旧标记（V2.1 F10、§9）
        serialized["readiness"] = ready_map.get(p.id, {})
        serialized["active_platform"] = active_platform
        serialized["stale_source"] = p.id in stale_ids
        if loss:
            if not any(s["pricing"]["profit_cents"] is not None
                       and s["pricing"]["profit_cents"] < 0
                       for s in serialized["skus"]):
                continue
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

    # v0.2.11：库存总成本 = 范围内**全部**商品（不只本页）每个 SKU 的
    # 库存数量 × 单件总成本 之和。单件总成本走与表格「总成本」列完全同一份序列化
    # （含参数覆盖的运费叠加/运费宝/佣金/提现费等），参数一改这个值就跟着变；
    # 库存未知或算不出成本的规格不计入。
    stock_total_cost_cents = 0
    for _, s in items:
        for sk in s["skus"]:
            st = sk.get("source_stock")
            tc = sk["pricing"].get("total_cost_cents")
            if st and tc:
                stock_total_cost_cents += st * tc

    total = len(items)
    start = (page - 1) * page_size
    page_items = items[start:start + page_size]
    return {
        "items": [s for _, s in page_items],
        "total": total,
        "page": page,
        "page_size": page_size,
        "sort": sort,
        "stock_total_cost_cents": stock_total_cost_cents,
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


def get_product_detail(db: Session, product_id: int,
                       platform: str | None = None) -> dict | None:
    """商品详情。platform 指定按哪个方案口径算（默认基础素材 base）。"""
    stmt = (select(Product)
            .options(selectinload(Product.skus), selectinload(Product.images),
                     selectinload(Product.category), selectinload(Product.supplier))
            .where(Product.id == product_id))
    product = db.execute(stmt).scalars().unique().first()
    if not product:
        return None
    rules, esettings = rules_for_platform(db, platform or BASE_PLATFORM)
    from app.services.pricing_service import get_settings_row
    threshold = get_settings_row(db).low_stock_threshold
    serialized = serialize_product(db, product, rules, esettings, threshold)
    serialized["images"] = [
        {"id": i.id, "image_type": i.image_type, "source_url": i.source_url,
         "url": f"/files/{i.local_path}" if i.local_path else None,
         "sort_order": i.sort_order}
        for i in product.images
    ]
    return serialized


# ---------- 商品 CRUD ----------

def create_product_manual(db: Session, data: dict) -> Product:
    work_title = (data.get("work_title") or "").strip()
    if not work_title:
        raise ValueError("商品标题不能为空")
    product = Product(
        product_code=code_service.next_product_code(db, "manual",
                                                    data.get("category_id")),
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


def renumber_product(db: Session, product: Product, new_code: str) -> None:
    """重编货号：同步更新 SKU 编码、图片/原始数据目录名、快照记录路径。

    新货号唯一性按"同库内"校验（国内/海外可各有一个 A0001）。
    """
    old_code = product.product_code
    if old_code == new_code:
        return
    lib_dir = "domestic" if product.source_platform == "1688" else "overseas"
    exists = db.execute(select(Product).where(
        Product.product_code == new_code,
        Product.id != product.id,
        Product.source_platform == product.source_platform,
    )).scalars().first()
    if exists:
        raise ValueError(f"货号 {new_code} 在本库已被其他商品使用")

    # 1) 数据库：货号 + SKU 编码前缀 + 规格图路径（路径里含货号目录与文件名）
    product.product_code = new_code
    for sku in product.skus:
        if sku.internal_sku_code.startswith(f"{old_code}-"):
            sku.internal_sku_code = new_code + sku.internal_sku_code[len(old_code):]
        if sku.local_sku_image_path and old_code in sku.local_sku_image_path:
            sku.local_sku_image_path = sku.local_sku_image_path.replace(old_code, new_code)
    # 商品主图/详情图的本地路径里也含货号目录
    from app.models import ProductImage
    for img in db.execute(select(ProductImage).where(
            ProductImage.product_id == product.id)).scalars().all():
        if img.local_path and old_code in img.local_path:
            img.local_path = img.local_path.replace(old_code, new_code)

    # 2) 图片目录与原始数据目录改名（目录按库分桶：products/{lib}/{code}）
    for base in (PRODUCTS_DIR, RAW_DIR):
        old_dir = base / lib_dir / old_code if (base / lib_dir).exists() else base / old_code
        new_dir = base / lib_dir / new_code
        if old_dir.exists():
            if new_dir.exists():
                raise ValueError(f"目录 {new_dir} 已存在，无法重命名")
            import shutil
            shutil.move(str(old_dir), str(new_dir))

    # 2b) 规格图文件名里含货号（{code}-{序号}.jpg），目录改名后同步重命名文件
    sku_dir = PRODUCTS_DIR / lib_dir / new_code / "sku"
    if sku_dir.is_dir():
        for f in sku_dir.iterdir():
            if f.is_file() and old_code in f.name:
                f.rename(f.with_name(f.name.replace(old_code, new_code)))

    # 2c) 方案专属图目录（…/{code}/platform/{平台}/）里也可能有含旧货号的文件名
    #     （方案里上传的规格图名为 spec-{规格值}-{SKU编码}.jpg）
    platform_root = PRODUCTS_DIR / lib_dir / new_code / "platform"
    if platform_root.is_dir():
        for f in platform_root.rglob("*"):
            if f.is_file() and old_code in f.name:
                f.rename(f.with_name(f.name.replace(old_code, new_code)))

    # 3) 快照记录路径里的旧货号（路径形如 raw/{库}/{货号}/xxx.json，只换货号段）
    from app.models import SourceSnapshot
    for snap in db.execute(select(SourceSnapshot).where(
            SourceSnapshot.product_id == product.id)).scalars().all():
        if snap.file_path and old_code in snap.file_path:
            # 只替换货号那一段：早先的写法会把库名再插一遍，
            # 每次重编就多一层 raw/domestic/domestic/…（2026-09-20 修）
            snap.file_path = snap.file_path.replace(f"/{old_code}/", f"/{new_code}/")

    # 3b) 平台方案副本里的路径也含货号（方案行规格图 + 方案专属图），不同步就会全变死路径
    from app.models import DraftImage, DraftSku, PlatformDraft
    draft_ids = [d.id for d in db.execute(select(PlatformDraft).where(
        PlatformDraft.product_id == product.id)).scalars().all()]
    if draft_ids:
        for row in db.execute(select(DraftSku).where(
                DraftSku.draft_id.in_(draft_ids))).scalars().all():
            if row.local_sku_image_path and old_code in row.local_sku_image_path:
                row.local_sku_image_path = row.local_sku_image_path.replace(
                    old_code, new_code)
        for img in db.execute(select(DraftImage).where(
                DraftImage.draft_id.in_(draft_ids))).scalars().all():
            if img.local_path and old_code in img.local_path:
                img.local_path = img.local_path.replace(old_code, new_code)

    # 4) 视频路径（local_video_path 含 products/.../{code}/...）
    if product.local_video_path and old_code in product.local_video_path:
        product.local_video_path = product.local_video_path.replace(old_code, new_code)

    db.commit()
    db.refresh(product)


def update_product(db: Session, product: Product, data: dict) -> Product:
    old_category_id = product.category_id
    allowed = {"work_title", "work_description", "notes", "category_id",
               "manual_sale_status", "product_code", "source_shipping_fee_cents"}
    for key, value in data.items():
        if key not in allowed:
            continue
        if key == "manual_sale_status" and value not in SALE_STATUSES:
            raise ValueError(f"非法商品状态：{value}")
        if key == "category_id" and value == 0:
            value = None  # 前端用 0 表示「未分类」（外键需要 NULL）
        if key == "product_code" and value:
            exists = db.execute(select(Product).where(
                Product.product_code == value,
                Product.id != product.id,
                Product.source_platform == product.source_platform,
            )).scalars().first()
            if exists:
                raise ValueError(f"货号 {value} 在本库已被其他商品使用")
        setattr(product, key, value)
    db.commit()

    # 分类变化且新分类设置了字母代码 → 自动按分类重编货号（前缀=分类字母，序号本库递增）
    new_category_id = product.category_id
    if new_category_id != old_category_id:
        from app.services import code_service
        prefix = code_service.category_prefix(db, new_category_id)
        if product.product_code and not product.product_code.startswith(prefix):
            # 优先沿用原数字（补齐 4 位）；该号已被占用则取本库该前缀下一个号
            num_part = re.sub(r"^[A-Z]+", "", product.product_code)
            candidate = f"{prefix}{int(num_part):04d}" if num_part.isdigit() else None
            taken = db.execute(select(Product).where(
                Product.product_code == candidate,
                Product.id != product.id)).scalars().first() if candidate else True
            if candidate and not taken:
                renumber_product(db, product, candidate)
            else:
                renumber_product(db, product, code_service.next_product_code(
                    db, product.source_platform, new_category_id))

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
    if "manual_sale_status" in data:
        v = data["manual_sale_status"]
        if v not in SALE_STATUSES:
            raise ValueError(f"非法 SKU 上架状态：{v}")
        sku.manual_sale_status = v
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


def bulk_update_status(db: Session, product: Product, status: str,
                       sku_ids: Optional[list[int]] = None) -> int:
    """批量设置 SKU 上架状态（sku_ids 为空 = 全部款式），一个事务提交，返回更新数。

    只会在本商品的 SKU 里生效（先按 product.skus 过滤，外部 id 自动忽略）。
    """
    if status not in SALE_STATUSES:
        raise ValueError(f"非法 SKU 上架状态：{status}")
    id_set = set(sku_ids) if sku_ids else None
    skus = [s for s in product.skus if id_set is None or s.id in id_set]
    for sku in skus:
        sku.manual_sale_status = status
    db.commit()
    return len(skus)


def _product_dir(product: Product):
    """商品图片目录：**按库分桶**（products/{lib}/{货号}）——返回 pathlib.Path。

    早先删除商品时写的是 `PRODUCTS_DIR / product_code`（少了库这一段），
    该路径从来不存在，于是「删除 = 图片进回收站」实际从没生效过（2026-09-20 修）。
    """
    lib = "domestic" if product.source_platform == "1688" else "overseas"
    return PRODUCTS_DIR / lib / product.product_code


def delete_product(db: Session, product: Product) -> None:
    """数据库删除 + 图片目录移动到 trash（PRD #131）。"""
    product_dir = _product_dir(product)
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
    elif action == "set_shipping_fee":
        # 批量修改原运费（v0.2.12 用户口径）：1688 采到的是「单件发货」运费，
        # 自己进货（如 10 件起批）往往免运费，手动改 0 才是真实进货成本。
        # 运费是商品（底座）字段，方案成本试算实时读它，改完全部方案即时联动。
        v = params.get("shipping_fee_cents")
        if v in (None, ""):
            fee = None
        else:
            try:
                fee = int(v)
            except (TypeError, ValueError):
                raise ValueError("运费格式不对（应为分或留空清除）")
            if fee < 0:
                raise ValueError("运费不能为负数")
        for p in products:
            p.source_shipping_fee_cents = fee
    elif action == "delete":
        for p in products:
            db.refresh(p)
            delete_product_without_commit(db, p)
    else:
        raise ValueError(f"不支持的批量操作：{action}")
    db.commit()
    return len(products)


def delete_product_without_commit(db: Session, product: Product) -> None:
    product_dir = _product_dir(product)      # 同 delete_product：必须带库分桶
    if product_dir.exists():
        target = TRASH_DIR / f"{product.product_code}-{datetime.now():%Y%m%d%H%M%S%f}"
        shutil.move(str(product_dir), str(target))
    db.delete(product)

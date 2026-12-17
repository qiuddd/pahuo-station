"""货源监看 / 变更留痕 / 重新采集 / 备选货源 / 供应商（V2.1 §8/§9：F7~F9 + F12/F13）。

红线（V2.1 §9/§15）：
- 重新采集**绝不覆盖 work_* 工作数据**（人工整理的标题/描述/备注/规格是命根子）；
- 刷新一律走现有 10 秒限速队列，绝不秒抓；
- 只做手动刷新（单个「重新采集」+ 批量「刷新选中」），不做定时任务、不做弹窗推送。
"""
import asyncio
import json
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.logging_setup import init_logging
from app.models import (CHANGE_SEVERITY_LABELS, CHANGE_TYPE_LABELS, Product,
                        ProductSku, SourceChangeLog, SourcePriceHistory,
                        Supplier, SupplierOffer)
from app.services.product_service import parse_spec, spec_display, stock_status

logger = init_logging()

# 按严重度给变更定级（V2.1 §9 的「重要 / 注意 / 利好」）
_SEVERITY_BY_TYPE = {
    "price_up": "important",
    "delisted": "important",
    "out_of_stock": "important",
    "price_down": "good",
    "restocked": "good",
    "relisted": "good",
    "shipping_change": "notice",
    "spec_added": "notice",
    "spec_removed": "notice",
    "first_seen": "notice",
}


def _spec_items(spec) -> list[dict]:
    """把爬虫给的规格规整成 [{name, value}]：允许 list / 单个 dict / None。"""
    if not spec:
        return []
    if isinstance(spec, dict):
        return [spec]
    if isinstance(spec, list):
        return [i for i in spec if isinstance(i, dict)]
    return []


def _min_source_price(product: Product) -> Optional[int]:
    vals = [s.source_unit_price_cents for s in product.skus
            if s.source_unit_price_cents is not None]
    return min(vals) if vals else None


def _all_out_of_stock(product: Product) -> bool:
    return bool(product.skus) and all(s.source_stock == 0 for s in product.skus)


# ---------- 货源（SupplierOffer） ----------

def ensure_primary_offer(db: Session, product: Product) -> SupplierOffer:
    """保证商品有一条主货源记录（与商品的采集来源一致）。

    货源监看「一行一个货源」：没有手工加过备选货源时，这条主货源就是商品自身的采集来源。
    """
    row = db.execute(select(SupplierOffer).where(
        SupplierOffer.product_id == product.id,
        SupplierOffer.is_primary.is_(True))).scalars().first()
    if row is None:
        row = SupplierOffer(
            product_id=product.id, supplier_id=product.supplier_id,
            source_url=product.source_url,
            source_price_cents=_min_source_price(product),
            shipping_fee_cents=product.source_shipping_fee_cents,
            stock=min([s.source_stock for s in product.skus
                       if s.source_stock is not None], default=None),
            is_primary=True)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def get_primary_offer(db: Session, product: Product) -> Optional[SupplierOffer]:
    return db.execute(select(SupplierOffer).where(
        SupplierOffer.product_id == product.id,
        SupplierOffer.is_primary.is_(True))).scalars().first()


def set_primary_offer(db: Session, product: Product, offer_id: int) -> dict:
    """切换主货源：改标记 + 把该货源的价/运费同步到商品成本口径，并提示重算定价。"""
    offer = db.execute(select(SupplierOffer).where(
        SupplierOffer.id == offer_id,
        SupplierOffer.product_id == product.id)).scalars().first()
    if offer is None:
        raise ValueError("货源不属于该商品")
    old_price = _min_source_price(product)
    for row in db.execute(select(SupplierOffer).where(
            SupplierOffer.product_id == product.id)).scalars().all():
        row.is_primary = row.id == offer_id
    # 主货源是定价与成本的依据：把价格/运费搬到商品与 SKU 上（只动 source_*）
    if offer.shipping_fee_cents is not None:
        product.source_shipping_fee_cents = offer.shipping_fee_cents
    db.commit()
    new_price = offer.source_price_cents
    return {
        "ok": True, "offer_id": offer_id,
        "old_price_cents": old_price, "new_price_cents": new_price,
        "price_changed": old_price != new_price,
        "message": ("主货源已切换。成本变了，建议重算定价——"
                    "可点下方「按新成本重算定价」一键处理。"
                    if old_price != new_price else "主货源已切换。"),
    }


def serialize_offer(db: Session, offer: SupplierOffer) -> dict:
    supplier = db.get(Supplier, offer.supplier_id) if offer.supplier_id else None
    # 快照里的规格价格区间（该 listing 自己的最低~最高）
    try:
        snap = json.loads(offer.skus_json or "[]")
    except Exception:
        snap = []
    snap_prices = [s.get("price_cents") for s in snap
                   if isinstance(s, dict) and s.get("price_cents") is not None]
    return {
        "id": offer.id, "product_id": offer.product_id,
        "supplier_id": offer.supplier_id,
        "supplier_name": (supplier.shop_name or supplier.company_name
                          if supplier else None),
        "source_url": offer.source_url,
        "source_price_cents": offer.source_price_cents,
        "price_min_cents": min(snap_prices) if snap_prices else None,
        "price_max_cents": max(snap_prices) if snap_prices else None,
        "skus_json": offer.skus_json,
        "shipping_fee_cents": offer.shipping_fee_cents,
        "stock": offer.stock,
        "is_primary": bool(offer.is_primary),
        "last_captured_at": (offer.last_captured_at.isoformat()
                             if offer.last_captured_at else None),
        "note": offer.note,
    }


def offers_for_product(db: Session, product: Product) -> list[dict]:
    ensure_primary_offer(db, product)
    rows = db.execute(select(SupplierOffer).where(
        SupplierOffer.product_id == product.id).order_by(
        SupplierOffer.is_primary.desc(), SupplierOffer.source_price_cents)).scalars().all()
    out = [serialize_offer(db, r) for r in rows]
    cheap = min([r["source_price_cents"] for r in out
                 if r["source_price_cents"] is not None], default=None)
    for r in out:
        r["is_cheapest"] = (r["source_price_cents"] is not None
                            and r["source_price_cents"] == cheap)
    return out


def add_offer(db: Session, product: Product, data: dict) -> SupplierOffer:
    url = (data.get("source_url") or "").strip()
    if not url:
        raise ValueError("请填写货源链接")
    if any(r.source_url == url for r in db.execute(select(SupplierOffer).where(
            SupplierOffer.product_id == product.id)).scalars().all()):
        raise ValueError("这个货源链接已经加过了")
    offer = SupplierOffer(
        product_id=product.id,
        supplier_id=data.get("supplier_id"),
        source_url=url,
        source_price_cents=data.get("source_price_cents"),
        shipping_fee_cents=data.get("shipping_fee_cents"),
        stock=data.get("stock"),
        is_primary=False,
        note=data.get("note"))
    db.add(offer)
    db.commit()
    db.refresh(offer)
    return offer


def update_offer(db: Session, product: Product, offer_id: int, data: dict) -> SupplierOffer:
    offer = db.execute(select(SupplierOffer).where(
        SupplierOffer.id == offer_id,
        SupplierOffer.product_id == product.id)).scalars().first()
    if offer is None:
        raise ValueError("货源不存在")
    allowed = {"source_url", "supplier_id", "source_price_cents",
               "shipping_fee_cents", "stock", "note"}
    for k, v in data.items():
        if k in allowed:
            setattr(offer, k, v)
    db.commit()
    db.refresh(offer)
    return offer


def delete_offer(db: Session, product: Product, offer_id: int) -> None:
    offer = db.execute(select(SupplierOffer).where(
        SupplierOffer.id == offer_id,
        SupplierOffer.product_id == product.id)).scalars().first()
    if offer is None:
        raise ValueError("货源不存在")
    if offer.is_primary:
        raise ValueError("主货源不能删除，请先切换主货源")
    db.delete(offer)
    db.commit()


# ---------- 变更留痕（F8） ----------

def log_change(db: Session, product_id: int, change_type: str,
               before: Optional[str] = None, after: Optional[str] = None,
               note: Optional[str] = None) -> None:
    db.add(SourceChangeLog(
        product_id=product_id, change_type=change_type,
        before_value=before, after_value=after,
        severity=_SEVERITY_BY_TYPE.get(change_type, "notice"),
        note=note, changed_at=datetime.now()))


def _fmt_cents(v: Optional[int]) -> Optional[str]:
    return f"¥{v / 100:.2f}" if v is not None else None


def record_snapshot(db: Session, product: Product,
                    offer: Optional[SupplierOffer] = None,
                    upstream_status: Optional[str] = None) -> None:
    """写货源快照（每次刷新留痕）。

    商品级一条 + **每条规格一条**（带 sku_id）—— 货源监想要能定位到
    「具体哪个规格断货了 / 哪个规格涨价了」，只记商品级是不够的。
    """
    min_stock = min([s.source_stock for s in product.skus
                     if s.source_stock is not None], default=None)
    now = datetime.now()
    db.add(SourcePriceHistory(
        product_id=product.id,
        offer_id=offer.id if offer else None,
        captured_at=now,
        source_price_cents=_min_source_price(product),
        shipping_fee_cents=product.source_shipping_fee_cents,
        stock=min_stock,
        upstream_status=upstream_status or product.source_product_status))
    for sku in product.skus:
        db.add(SourcePriceHistory(
            product_id=product.id,
            sku_id=sku.id,
            offer_id=offer.id if offer else None,
            captured_at=now,
            source_price_cents=sku.source_unit_price_cents,
            shipping_fee_cents=product.source_shipping_fee_cents,
            stock=sku.source_stock,
            upstream_status=upstream_status or product.source_product_status))
    if offer is not None:
        offer.source_price_cents = _min_source_price(product)
        offer.shipping_fee_cents = product.source_shipping_fee_cents
        offer.stock = min_stock
        offer.last_captured_at = now


def spec_rows(db: Session, product_id: int) -> list[dict]:
    """把某个商品的**每条规格**列出来：当前价、上次价、涨跌、库存、是否断货。

    这是「货源监看」下钻到规格级的数据源——断货常常只有某几个规格，
    只看商品级看不到是哪个。
    """
    product = db.get(Product, product_id)
    if product is None:
        return []
    # 每条 SKU 最近两次快照
    rows = db.execute(select(SourcePriceHistory).where(
        SourcePriceHistory.product_id == product_id,
        SourcePriceHistory.sku_id.is_not(None)).order_by(
        SourcePriceHistory.id.desc())).scalars().all()
    latest: dict[int, SourcePriceHistory] = {}
    prev: dict[int, SourcePriceHistory] = {}
    for r in rows:
        if r.sku_id not in latest:
            latest[r.sku_id] = r
        elif r.sku_id not in prev:
            prev[r.sku_id] = r

    out: list[dict] = []
    for sku in sorted(product.skus, key=lambda s: s.id):
        last = latest.get(sku.id)
        before = prev.get(sku.id)
        price = sku.source_unit_price_cents
        delta = None
        if before is not None and before.source_price_cents is not None \
                and price is not None:
            delta = price - before.source_price_cents
        out.append({
            "sku_id": sku.id,
            "internal_sku_code": sku.internal_sku_code,
            "spec": spec_display(parse_spec(sku.work_specification_json)
                                 or parse_spec(sku.source_specification_json)) or "—",
            "spec_values": [i.get("value", "") for i in (
                parse_spec(sku.work_specification_json)
                or parse_spec(sku.source_specification_json))],
            "source_price_cents": price,
            "prev_price_cents": before.source_price_cents if before else None,
            "price_delta_cents": delta,
            "stock": sku.source_stock,
            "stock_status": sku.stock_status or stock_status(sku.source_stock, 0),
            "out_of_stock": sku.source_stock == 0,
            "captured_at": last.captured_at.isoformat() if last else None,
            "listing": sku.manual_sale_status or "unlisted",
        })
    # 断货的排最前，其次有价格变动的
    out.sort(key=lambda r: (not r["out_of_stock"],
                            not (r["price_delta_cents"] or 0)))
    return out


def product_spec_summary(db: Session, product_id: int) -> dict:
    """商品级汇总（监看表里直接显示，不用展开就能看出这个货有没有规格断货）。"""
    rows = spec_rows(db, product_id)
    dead = [r for r in rows if r["out_of_stock"]]
    changed = [r for r in rows if r["price_delta_cents"]]
    return {
        "total_specs": len(rows),
        "out_of_stock_specs": len(dead),
        "out_of_stock_names": [r["spec"] for r in dead][:6],
        "price_changed_specs": len(changed),
        "changed_names": [r["spec"] for r in changed][:6],
    }


def diff_and_log(db: Session, product: Product, new_price: Optional[int],
                 new_shipping: Optional[int], new_status: Optional[str],
                 new_specs: list[str]) -> list[str]:
    """比对上一次快照并写变更记录，返回本次变更类型列表。

    只跟**商品级**快照比（`sku_id IS NULL`）：`record_snapshot` 每次会写「商品级 1 条 +
    每条规格 1 条」，规格级那批的价是单个 SKU 的价，id 又排在后面，
    不滤掉就会拿它当上一次的「商品最低价」，源站没动也会报出涨跌（2026-09-20 修）。
    """
    last = db.execute(select(SourcePriceHistory).where(
        SourcePriceHistory.product_id == product.id,
        SourcePriceHistory.sku_id.is_(None),
        SourcePriceHistory.offer_id.is_(None)).order_by(
        SourcePriceHistory.id.desc())).scalars().first()
    if last is None:
        last = db.execute(select(SourcePriceHistory).where(
            SourcePriceHistory.product_id == product.id,
            SourcePriceHistory.sku_id.is_(None)).order_by(
            SourcePriceHistory.id.desc())).scalars().first()

    changes: list[str] = []
    if last is None:
        log_change(db, product.id, "first_seen", None, None,
                   note="建立货源基线，之后的变化都会记录在这里")
        return ["first_seen"]

    old_price, old_shipping = last.source_price_cents, last.shipping_fee_cents
    if old_price is not None and new_price is not None and old_price != new_price:
        up = new_price > old_price
        pct = (new_price - old_price) / old_price * 100 if old_price else 0
        log_change(db, product.id, "price_up" if up else "price_down",
                   _fmt_cents(old_price), _fmt_cents(new_price),
                   note=f"{'+' if up else ''}{pct:.1f}%")
        changes.append("price_up" if up else "price_down")
    if old_shipping is not None and new_shipping is not None \
            and old_shipping != new_shipping:
        log_change(db, product.id, "shipping_change",
                   _fmt_cents(old_shipping), _fmt_cents(new_shipping))
        changes.append("shipping_change")

    old_status = last.upstream_status
    if new_status and old_status and new_status != old_status:
        down = ("下架" in new_status) or ("off" in new_status.lower())
        log_change(db, product.id, "delisted" if down else "relisted",
                   old_status, new_status)
        changes.append("delisted" if down else "relisted")

    # 断货 / 恢复：用「上次快照库存」与「本次是否全 0」对比
    now_out = _all_out_of_stock(product)
    was_out = last.stock == 0
    if now_out and not was_out:
        log_change(db, product.id, "out_of_stock", None, "库存 0")
        changes.append("out_of_stock")
    elif was_out and not now_out:
        log_change(db, product.id, "restocked", "库存 0", None)
        changes.append("restocked")
    return changes


def diff_specs(db: Session, product: Product, old_specs: list[str],
               new_specs: list[str]) -> list[str]:
    """规格增删留痕：拿「源站现在提供的规格」与「本地已有的规格」比对。

    本地保留而源站已无的规格**只记录不删除**——它可能已经人工整理过。
    """
    added = [s for s in new_specs if s not in old_specs]
    removed = [s for s in old_specs if s not in new_specs]
    changes = []
    if added:
        log_change(db, product.id, "spec_added", None,
                   "、".join(added[:5]), note="源站新增规格")
        changes.append("spec_added")
    if removed:
        log_change(db, product.id, "spec_removed", "、".join(removed[:5]), None,
                   note="源站已无此规格（本地保留，未删除）")
        changes.append("spec_removed")
    return changes


def cur_specs(product: Product) -> list[str]:
    out: list[str] = []
    for sku in product.skus:
        spec = parse_spec(sku.work_specification_json) or parse_spec(
            sku.source_specification_json)
        for item in spec:
            v = item.get("value", "")
            if v and v not in out:
                out.append(v)
    return out


# ---------- 重新采集（F9） ----------

def apply_scrape_to_product(db: Session, product: Product, scraped,
                            new_source_url: Optional[str] = None) -> dict:
    r"""把重新采集的结果写回商品：**只动 source_ 字段，绝不覆盖 work_**。

    SKU 按 source_sku_id 匹配：已存在的只更新 source 价/库存；
    新出现的规格补建 SKU；本地有而源站已无的**保留不删除**（可能已人工整理过）。
    """
    from app.services.exchange_rate_service import get_usd_rate
    from app.services.pricing_service import get_settings_row
    from app.services.import_service import upsert_supplier

    threshold = get_settings_row(db).low_stock_threshold
    platform = product.source_platform
    rate = None
    if platform in ("amazon", "ebay"):
        rate = get_usd_rate(db)
        if not rate or rate <= 0:
            raise ValueError("USD 汇率未配置，请先在设置页配置汇率后重试")

    def to_cny(cents: Optional[int]) -> Optional[int]:
        if cents is None:
            return None
        if rate is None:
            return cents
        return round(cents / rate)

    old_price = _min_source_price(product)
    old_shipping = product.source_shipping_fee_cents
    old_status = product.source_product_status
    old_specs = cur_specs(product)
    old_source_title = product.source_title
    old_source_description = product.source_description

    if new_source_url and scraped.source_product_id != product.source_product_id:
        # 换到另一 listing 时，旧 SKU 仍保留在基础池供人工资料追溯，
        # 但旧货源价格/库存不再参与当前主货源成本与断货计算。
        for row in product.skus:
            row.source_unit_price_cents = None
            row.source_stock = None
            row.stock_status = stock_status(None, threshold)
        product.source_url = new_source_url
        product.source_product_id = scraped.source_product_id
    elif new_source_url:
        product.source_url = new_source_url

    # ---- 只写 source_*（work_title/work_description/notes 一律不碰）----
    product.source_title = scraped.title
    product.source_description = scraped.description
    # 例外：工作文案若**与采集前那份原始文案一字不差**，说明它只是导入时自动继承的、
    # 用户从来没编辑过 —— 这种情况下跟着刷新，否则风控英文页留下的脏标题永远修不掉
    # （2026-09-20 用户实际踩到：重采后原始标题变中文，列表还是英文）。
    # 只要用户动过一个字，就绝不覆盖。
    if scraped.title and product.work_title \
            and product.work_title.strip() == (old_source_title or "").strip():
        product.work_title = scraped.title
    if scraped.description and product.work_description \
            and product.work_description.strip() == (old_source_description or "").strip():
        product.work_description = scraped.description
    product.source_attributes_json = (json.dumps(scraped.attributes,
                                                 ensure_ascii=False)
                                     if scraped.attributes else None)
    # 商品属性 / 包装信息（v0.2.5）：只写 source_*；本次没解析到就保留旧值，
    # 避免一次解析不完整把已有信息抹掉
    attr_table = getattr(scraped, "attr_table", None) or {}
    if attr_table.get("items") or attr_table.get("highlights"):
        product.source_attr_table_json = json.dumps(attr_table, ensure_ascii=False)
    packaging = getattr(scraped, "packaging", None) or {}
    if packaging.get("rows") or packaging.get("headers"):
        product.source_packaging_json = json.dumps(packaging, ensure_ascii=False)
    product.source_weight = scraped.weight
    product.source_min_order_quantity = scraped.moq
    product.source_product_status = scraped.product_status
    product.source_shipping_fee_cents = scraped.shipping_fee_cents
    product.source_video_url = scraped.video_url
    product.sales_text = getattr(scraped, "sales_text", None)
    product.sales_count = getattr(scraped, "sales_count", None)
    if scraped.shop is not None:
        supplier = upsert_supplier(db, scraped.shop)
        if supplier is not None and product.supplier_id is None:
            product.supplier_id = supplier.id

    existing = {s.source_sku_id: s for s in product.skus if s.source_sku_id}
    # 新规格的编码不能只看「现有行数 + 已加行数」：本地删过行时数量与最大编码会对不上
    # （例如 67 行但已用到 -068），直接算会撞上已有编码 → UNIQUE 冲突整条刷新失败。
    # 因此这里把已占用的编码收集起来，撞了就往后让（2026-09-20 修，A0003 实测踩到）。
    taken_codes = {s.internal_sku_code for s in product.skus}
    added_skus = 0
    for s in scraped.skus:
        row = existing.get(s.source_sku_id)
        if row is None:
            seq = len(product.skus) + added_skus + 1
            code = f"{product.product_code}-{seq:03d}"
            while code in taken_codes:
                seq += 1
                code = f"{product.product_code}-{seq:03d}"
            taken_codes.add(code)
            db.add(ProductSku(
                product_id=product.id, internal_sku_code=code,
                source_sku_id=s.source_sku_id,
                source_specification_json=json.dumps(s.spec, ensure_ascii=False),
                work_specification_json=json.dumps(s.spec, ensure_ascii=False),
                source_sku_image_url=s.image_url,
                source_unit_price_cents=(to_cny(s.price_cents)
                                         if s.price_certain else None),
                source_stock=s.stock,
                stock_status=stock_status(s.stock, threshold),
                tier_prices_json=(json.dumps(s.tier_prices, ensure_ascii=False)
                                  if s.tier_prices else None)))
            added_skus += 1
            continue
        # 已存在：只更新 source 侧
        row.source_unit_price_cents = (to_cny(s.price_cents)
                                       if s.price_certain else None)
        row.source_stock = s.stock
        row.stock_status = stock_status(s.stock, threshold)
        row.source_sku_image_url = s.image_url or row.source_sku_image_url
        if s.tier_prices:
            row.tier_prices_json = json.dumps(s.tier_prices, ensure_ascii=False)
    db.flush()
    db.refresh(product)

    offer = get_primary_offer(db, product)
    changes = diff_and_log(db, product, _min_source_price(product),
                           product.source_shipping_fee_cents,
                           product.source_product_status,
                           [i.get("value", "") for s in product.skus
                            for i in parse_spec(s.source_specification_json)])
    # 规格增删：源站现在给的规格 vs 这次刷新前本地已有的规格
    source_specs_now: list[str] = []
    for s in scraped.skus:
        for item in _spec_items(s.spec):
            v = (item or {}).get("value", "")
            if v and v not in source_specs_now:
                source_specs_now.append(v)
    changes += diff_specs(db, product, old_specs, source_specs_now)
    record_snapshot(db, product, offer)
    db.commit()
    return {
        "product_id": product.id, "product_code": product.product_code,
        "old_price_cents": old_price,
        "new_price_cents": _min_source_price(product),
        "old_shipping_cents": old_shipping,
        "new_shipping_cents": product.source_shipping_fee_cents,
        "old_status": old_status, "new_status": product.source_product_status,
        "added_skus": added_skus,
        "spec_count_before": len(old_specs),
        "spec_count_after": len(cur_specs(product)),
        "changes": changes,
        "change_labels": [CHANGE_TYPE_LABELS.get(c, c) for c in changes],
    }


async def refresh_one(db: Session, product: Product,
                      allow_firecrawl_fallback: bool = True,
                      allow_human_popup: bool = True) -> dict:
    """重新采集单个已入库商品（走与导入完全相同的采集通道）。"""
    from app.scrapers.alibaba1688 import reliable as s1688_reliable
    from app.services.import_service import (detect_platform, scrape_by_url,
                                             _allow_firecrawl_fallback)
    url = product.source_url
    if not url:
        raise ValueError("该商品没有来源链接，无法重新采集")
    fb = allow_firecrawl_fallback and _allow_firecrawl_fallback(db)
    scraped, _raw, missing = await scrape_by_url(
        url, allow_firecrawl_fallback=fb,
        allow_human_popup=allow_human_popup,
        wait_for_human=(product.source_platform == "1688"))
    data_missing = [x for x in missing if x not in ("主图", "规格图", "详情图")]
    if data_missing:
        raise ValueError(f"采集数据不完整，原数据未修改：{'、'.join(data_missing)}")
    result = apply_scrape_to_product(db, product, scraped)
    result["missing_fields"] = missing
    return result


async def scrape_offer_to_product(db: Session, product: Product, offer_id: int,
                                  allow_firecrawl_fallback: bool = True,
                                  allow_human_popup: bool = True) -> dict:
    """重新采集**指定货源**（换货源配套，2026-09-24 用户口径修订）。

    采集通道与商品导入完全同源（scrape_by_url → 可靠采集，采购价只认规格行价格），
    **素材一概不采**。语义按主/备分流：
    - 主货源：apply_scrape_to_product 把最新数据（价格/运费/库存/属性/参数/包装）
      应用到商品（只写 source_*，红线 13）；
    - 备选货源：**只更新该货源自己的快照**（规格价格清单 skus_json + 运费/库存/
      上次采集），**商品的规格列表与数据完全不动**——两家 listing 的规格集不同，
      混在一起会把最低价搅乱（实测 ¥2 贴片款拉低整个口径）。

    返回 result（apply 结果或快照摘要）+ missing_fields。
    """
    from app.services.import_service import (scrape_by_url,
                                             _allow_firecrawl_fallback)
    offer = db.execute(select(SupplierOffer).where(
        SupplierOffer.id == offer_id,
        SupplierOffer.product_id == product.id)).scalars().first()
    if offer is None:
        raise ValueError("货源不属于该商品")
    if not offer.source_url:
        raise ValueError("该货源没有链接，无法采集")
    fb = allow_firecrawl_fallback and _allow_firecrawl_fallback(db)
    scraped, _raw, missing = await scrape_by_url(
        offer.source_url, allow_firecrawl_fallback=fb,
        allow_human_popup=allow_human_popup,
        wait_for_human=(product.source_platform == "1688"))
    data_missing = [x for x in missing if x not in ("主图", "规格图", "详情图")]
    if data_missing:
        raise ValueError(f"采集数据不完整，原数据未修改：{'、'.join(data_missing)}")

    switching_source = (offer.is_primary and
                        scraped.source_product_id != product.source_product_id)
    if switching_source:
        existing_source = db.execute(select(Product).where(
            Product.id != product.id,
            Product.source_platform == product.source_platform,
            Product.source_product_id == scraped.source_product_id)).scalars().first()
        if existing_source:
            raise ValueError("这条新主货源已经属于另一商品，未修改当前商品")

    # 该 listing 自己的规格价格清单快照（主/备都存，行上可看每规格价格）
    rate = None
    if product.source_platform in ("amazon", "ebay"):
        from app.services.exchange_rate_service import get_usd_rate
        rate = get_usd_rate(db)

    def to_cny(cents: Optional[int]) -> Optional[int]:
        if cents is None:
            return None
        return cents if rate is None else round(cents / rate)

    prices = [to_cny(s.price_cents) for s in scraped.skus
              if s.price_certain and s.price_cents is not None]
    offer.skus_json = json.dumps(
        [{"spec": s.spec,
          "price_cents": to_cny(s.price_cents) if s.price_certain else None,
          "stock": s.stock} for s in scraped.skus],
        ensure_ascii=False)
    offer.last_captured_at = datetime.now()

    if offer.is_primary:
        # 主货源：数据应用到商品（红线 13 合并刷新），行价取商品口径最小值
        result = apply_scrape_to_product(
            db, product, scraped,
            new_source_url=offer.source_url if switching_source else None)
        offer.source_price_cents = _min_source_price(product)
        if scraped.shipping_fee_cents is not None:
            offer.shipping_fee_cents = scraped.shipping_fee_cents
        stocks = [s.stock for s in scraped.skus if s.stock is not None]
        if stocks:
            offer.stock = sum(stocks)
        result["mode"] = "primary"
    else:
        # 备选货源：只更新自己的快照，商品/SKU 完全不动
        offer.source_price_cents = min(prices) if prices else None
        if scraped.shipping_fee_cents is not None:
            offer.shipping_fee_cents = scraped.shipping_fee_cents
        stocks = [s.stock for s in scraped.skus if s.stock is not None]
        offer.stock = sum(stocks) if stocks else None
        result = {"product_id": product.id,
                  "product_code": product.product_code,
                  "offer_price_cents": offer.source_price_cents,
                  "snapshot_skus": len(scraped.skus), "mode": "snapshot"}
    result["missing_fields"] = missing
    db.commit()
    return result


# ---------- 刷新队列（10 秒限速，前端轮询进度） ----------

class RefreshRunner:
    """批量重新采集：串行执行 + 每条间隔 10 秒（复用导入的限速口径）。"""

    def __init__(self) -> None:
        self.task: Optional[asyncio.Task] = None
        self.status: str = "idle"          # idle | running | done | cancelled
        self.total: int = 0
        self.done: int = 0
        self.current_code: Optional[str] = None
        self.stage: str = ""
        self.results: list[dict] = []
        self.errors: list[dict] = []
        self.started_at: Optional[datetime] = None
        self.finished_at: Optional[datetime] = None
        self.firecrawl_calls: int = 0

    def snapshot(self) -> dict:
        remaining = max(0, self.total - self.done)
        eta_min = round(remaining * 10 / 60, 1)
        return {
            "status": self.status, "total": self.total, "done": self.done,
            "current_code": self.current_code, "stage": self.stage,
            "remaining": remaining, "eta_minutes": eta_min,
            "results": self.results[-200:], "errors": self.errors[-50:],
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": (self.finished_at.isoformat()
                            if self.finished_at else None),
        }

    def estimates(self, count: int) -> dict:
        return {"count": count, "minutes": round(count * 10 / 60, 1),
                "firecrawl_max": _firecrawl_estimate()}


def _firecrawl_estimate() -> int:
    """预计可能消耗的 Firecrawl 次数（国内商品本地失败才会走云端，按最坏估计）。"""
    return 1


_runner = RefreshRunner()


def get_runner() -> RefreshRunner:
    return _runner


def start_refresh(product_ids: list[int], interval: int = 10) -> dict:
    if _runner.status == "running":
        raise ValueError("已有刷新任务在进行中，请等它跑完或先取消")
    _runner.task = asyncio.create_task(_run_refresh(product_ids, interval))
    return _runner.snapshot()


def cancel_refresh() -> dict:
    if _runner.status == "running" and _runner.task is not None:
        _runner.task.cancel()
        _runner.status = "cancelled"
        _runner.finished_at = datetime.now()
    return _runner.snapshot()


async def _run_refresh(product_ids: list[int], interval: int) -> None:
    from app.db import SessionLocal
    # 异常类按**真实模块路径**导入（2026-09-20 修：原来写成 app.scrapers.xxx 顶层，
    # 那些包名根本不存在 → 任务一起步就 ImportError 静默死掉，批量刷新从来没跑起来过）
    from app.scrapers.alibaba1688.browser import BrowserLaunchError as BrowserErr1688
    from app.scrapers.alibaba1688.scraper import HumanVerificationRequired as HV1688
    from app.scrapers.amazon.browser import BrowserLaunchError as BrowserErrAmazon
    from app.scrapers.amazon.scraper import HumanVerificationRequired as HVAmazon
    from app.scrapers.ebay.browser import BrowserLaunchError as BrowserErrEbay
    from app.scrapers.ebay.scraper import HumanVerificationRequired as HVEbay
    from app.services.import_service import ScrapeError

    _runner.status = "running"
    _runner.total = len(product_ids)
    _runner.done = 0
    _runner.results = []
    _runner.errors = []
    _runner.started_at = datetime.now()
    _runner.finished_at = None
    try:
        with SessionLocal() as db:
            products = db.execute(select(Product).where(
                Product.id.in_(product_ids))).scalars().all()
            by_id = {p.id: p for p in products}
            for idx, pid in enumerate(product_ids):
                product = by_id.get(pid)
                if product is None:
                    continue
                _runner.current_code = product.product_code
                if idx > 0:
                    _runner.stage = f"限速等待（已完成 {idx} 条，每条间隔 {interval}s）"
                    await asyncio.sleep(interval)
                _runner.stage = ("正在重新采集；如遇登录或人机验证，"
                                 "请在浏览器完成，当前商品会等待")
                try:
                    result = await refresh_one(db, product)
                    _runner.results.append(result)
                except (HV1688, HVAmazon, HVEbay) as e:
                    _runner.errors.append({
                        "product_id": pid, "product_code": product.product_code,
                        "error": "需要人工验证，请在浏览器完成验证后重试"})
                    logger.warning("刷新需人工验证：%s", e)
                except (BrowserErr1688, BrowserErrAmazon, BrowserErrEbay):
                    raise
                except (ScrapeError, ValueError) as e:
                    db.rollback()
                    _runner.errors.append({
                        "product_id": pid, "product_code": product.product_code,
                        "error": str(getattr(e, "message", e))})
                except Exception as e:  # noqa: BLE001 — 单条失败不影响整批
                    db.rollback()
                    logger.exception("刷新失败：%s", product.product_code)
                    _runner.errors.append({
                        "product_id": pid, "product_code": product.product_code,
                        "error": str(e)})
                finally:
                    _runner.done = idx + 1
        _runner.status = "done"
    except asyncio.CancelledError:
        _runner.status = "cancelled"
        raise
    finally:
        _runner.current_code = None
        _runner.finished_at = datetime.now()


# ---------- 货源监看列表（F7） ----------

def _last_refresh_map(db: Session, product_ids: list[int]) -> dict[int, datetime]:
    if not product_ids:
        return {}
    rows = db.execute(select(
        SourcePriceHistory.product_id,
        func.max(SourcePriceHistory.captured_at)).where(
        SourcePriceHistory.product_id.in_(product_ids)).group_by(
        SourcePriceHistory.product_id)).all()
    return {pid: ts for pid, ts in rows}


def _last_history_map(db: Session, product_ids: list[int]) -> dict[int, SourcePriceHistory]:
    """每个商品最近一次的**商品级**快照（`sku_id IS NULL`）。

    规格级快照（带 sku_id）每次刷新也会写、id 还排在后面，不过滤就会把它们
    当成「上一次的价」来算涨跌 —— 涨了也显示 0、没变还显示变动（2026-09-20 修）。
    """
    out: dict[int, SourcePriceHistory] = {}
    if not product_ids:
        return out
    rows = db.execute(select(SourcePriceHistory).where(
        SourcePriceHistory.product_id.in_(product_ids),
        SourcePriceHistory.sku_id.is_(None)).order_by(
        SourcePriceHistory.id.desc())).scalars().all()
    for r in rows:
        out.setdefault(r.product_id, r)
    return out


def monitor_rows(db: Session, library: Optional[str] = None,
                 product_ids: Optional[list[int]] = None,
                 stale_days: Optional[int] = None,
                 q: Optional[str] = None) -> dict:
    """货源监看页：一行一个货源，展示价/运费/库存/上游状态/上次采集时间 + 涨跌。"""
    from app.services.pricing_service import get_settings_row
    if stale_days is None:
        stale_days = getattr(get_settings_row(db), "stale_source_days", 15) or 15

    stmt = select(Product).order_by(Product.id)
    if library == "domestic":
        stmt = stmt.where(Product.source_platform == "1688")
    elif library == "overseas":
        stmt = stmt.where(Product.source_platform != "1688")
    if product_ids:
        stmt = stmt.where(Product.id.in_(product_ids))
    products = db.execute(stmt).scalars().all()

    ids = [p.id for p in products]
    last_map = _last_history_map(db, ids)
    now = datetime.now()
    cutoff = now - timedelta(days=stale_days)

    rows: list[dict] = []
    for p in products:
        # 这里要 ORM 对象（要读 last_captured_at 等字段），不能复用序列化后的 dict
        ensure_primary_offer(db, p)
        # 规格级汇总：不用展开就能看出这个货有没有规格断货/涨价
        summary = product_spec_summary(db, p.id)
        offers = db.execute(select(SupplierOffer).where(
            SupplierOffer.product_id == p.id).order_by(
            SupplierOffer.is_primary.desc(),
            SupplierOffer.source_price_cents)).scalars().all()
        cheapest = min([o.source_price_cents for o in offers
                        if o.source_price_cents is not None], default=None)
        for offer in offers:
            last = last_map.get(p.id)
            prev = None
            if last is not None:
                prev_rows = db.execute(select(SourcePriceHistory).where(
                    SourcePriceHistory.product_id == p.id,
                    SourcePriceHistory.sku_id.is_(None),
                    SourcePriceHistory.id < last.id).order_by(
                    SourcePriceHistory.id.desc())).scalars().all()
                prev = next((r for r in prev_rows
                             if r.source_price_cents != last.source_price_cents
                             or r.shipping_fee_cents != last.shipping_fee_cents),
                            prev_rows[0] if prev_rows else None)
            captured = offer.last_captured_at or (last.captured_at if last else None)
            stale = bool(captured and captured < cutoff)
            price = offer.source_price_cents
            price_delta = None
            if prev is not None and prev.source_price_cents is not None \
                    and price is not None:
                price_delta = price - prev.source_price_cents
            ship_delta = None
            if prev is not None and prev.shipping_fee_cents is not None \
                    and offer.shipping_fee_cents is not None:
                ship_delta = offer.shipping_fee_cents - prev.shipping_fee_cents
            supplier = (db.get(Supplier, offer.supplier_id)
                        if offer.supplier_id else None)
            rows.append({
                "product_id": p.id, "product_code": p.product_code,
                "title": p.work_title or p.source_title,
                "library": "domestic" if p.source_platform == "1688" else "overseas",
                "offer_id": offer.id, "is_primary": bool(offer.is_primary),
                "is_cheapest": (price is not None and price == cheapest),
                "supplier_name": (supplier.shop_name or supplier.company_name
                                  if supplier else None),
                "source_url": offer.source_url,
                "source_price_cents": price,
                "price_delta_cents": price_delta,
                "shipping_fee_cents": offer.shipping_fee_cents,
                "shipping_delta_cents": ship_delta,
                "stock": offer.stock,
                "upstream_status": (last.upstream_status if last
                                    else p.source_product_status),
                "last_captured_at": captured.isoformat() if captured else None,
                "stale": stale,
                "out_of_stock": offer.stock == 0 if offer.stock is not None else False,
                # 规格级汇总（点开行看每条规格的明细）
                "total_specs": summary["total_specs"],
                "out_of_stock_specs": summary["out_of_stock_specs"],
                "out_of_stock_names": summary["out_of_stock_names"],
                "price_changed_specs": summary["price_changed_specs"],
                "changed_names": summary["changed_names"],
            })
    if q:
        needle = q.strip().lower()
        rows = [r for r in rows
                if needle in (r["product_code"] or "").lower()
                or needle in (r["title"] or "").lower()]
    # 排序：主货源永远第一（它是定价依据），其余按「断货 → 陈旧 → 变动幅度」排
    rows.sort(key=lambda r: (not r["is_primary"],
                             not r["out_of_stock"],
                             r["stale"],
                             -(abs(r["price_delta_cents"] or 0))))
    return {"items": rows, "total": len(rows), "stale_days": stale_days}


def change_log_rows(db: Session, library: Optional[str] = None,
                    limit: int = 200) -> list[dict]:
    """变更记录页签：按时间倒序（V2.1 §9）。"""
    stmt = select(SourceChangeLog).order_by(SourceChangeLog.id.desc()).limit(limit)
    rows = db.execute(stmt).scalars().all()
    out = []
    codes = {p.id: p for p in db.execute(select(Product)).scalars().all()}
    for r in rows:
        p = codes.get(r.product_id)
        if p is None:
            continue
        lib = "domestic" if p.source_platform == "1688" else "overseas"
        if library and lib != library:
            continue
        out.append({
            "id": r.id, "product_id": r.product_id,
            "product_code": p.product_code,
            "title": p.work_title or p.source_title,
            "library": lib,
            "changed_at": r.changed_at.isoformat() if r.changed_at else None,
            "change_type": r.change_type,
            "change_label": CHANGE_TYPE_LABELS.get(r.change_type, r.change_type),
            "severity": r.severity,
            "severity_label": CHANGE_SEVERITY_LABELS.get(r.severity, r.severity),
            "before": r.before_value, "after": r.after_value,
            "note": r.note,
        })
    return out


def stale_count(db: Session, product_ids: Optional[list[int]] = None) -> int:
    data = monitor_rows(db, product_ids=product_ids)
    return len({r["product_id"] for r in data["items"] if r["stale"]})


# ---------- 供应商管理（F13） ----------

def supplier_rows(db: Session) -> list[dict]:
    """供应商列表 + 名下商品数 + 累计采集次数 + 近 30 天涨价/断货次数。"""
    suppliers = db.execute(select(Supplier).order_by(Supplier.id)).scalars().all()
    since = datetime.now() - timedelta(days=30)
    out = []
    for s in suppliers:
        products = db.execute(select(Product).where(
            Product.supplier_id == s.id)).scalars().all()
        pids = [p.id for p in products]
        price_up = 0
        out_of_stock = 0
        if pids:
            price_up = db.execute(select(func.count(SourceChangeLog.id)).where(
                SourceChangeLog.product_id.in_(pids),
                SourceChangeLog.change_type == "price_up",
                SourceChangeLog.changed_at >= since)).scalar() or 0
            out_of_stock = db.execute(select(func.count(SourceChangeLog.id)).where(
                SourceChangeLog.product_id.in_(pids),
                SourceChangeLog.change_type == "out_of_stock",
                SourceChangeLog.changed_at >= since)).scalar() or 0
        captures = db.execute(select(func.count(SourcePriceHistory.id)).where(
            SourcePriceHistory.product_id.in_(pids))).scalar() if pids else 0
        out.append({
            "id": s.id, "shop_name": s.shop_name,
            "company_name": s.company_name, "shop_url": s.shop_url,
            "shop_id": s.shop_id,
            "product_count": len(products),
            "capture_count": captures or 0,
            "price_up_30d": price_up,
            "out_of_stock_30d": out_of_stock,
            "notes": s.notes,
        })
    out.sort(key=lambda r: (-r["product_count"], r["id"]))
    return out


def update_supplier_notes(db: Session, supplier_id: int, notes: str) -> Supplier:
    s = db.get(Supplier, supplier_id)
    if s is None:
        raise ValueError("供应商不存在")
    s.notes = notes
    db.commit()
    db.refresh(s)
    return s


def supplier_products(db: Session, supplier_id: int) -> list[dict]:
    rows = db.execute(select(Product).where(
        Product.supplier_id == supplier_id).order_by(Product.id)).scalars().all()
    return [{"id": p.id, "product_code": p.product_code,
             "title": p.work_title or p.source_title,
             "library": "domestic" if p.source_platform == "1688" else "overseas",
             "sku_count": len(p.skus),
             "min_source_price_cents": _min_source_price(p)}
            for p in rows]

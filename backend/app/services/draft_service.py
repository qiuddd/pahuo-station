"""平台方案服务（V2.1 §5/§6/§10：F1 平台方案 / F2 规格上架子集 / F3 方案图片组 / F10 就绪度体检）。

三层状态并存、互不干扰（V2.1 §6 设计的关键）：
  ① 商品级  Product.manual_sale_status    这个货整体在不在卖
  ② 款式级  ProductSku.manual_sale_status 全局兜底：这个规格整体要不要做
  ③ 方案级  DraftSku.is_listed            本平台要不要上这个规格（三个平台各自独立）

生效规则：② 是兜底（全局下架 → 所有平台都不上）；② 允许时由 ③ 决定。
所以「基础 SKU 池」永远是全量事实，平台方案只是经营决策，规格永不因某平台不上架而被删除。
"""
import json
from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (ASSET_IMAGE_TYPES, DRAFT_STATUSES, DraftImage,
                        DraftSku, PlatformDraft, PlatformTemplate, Product,
                        ProductImage, ProductSku, SourceChangeLog,
                        SupplierOffer)
from app.pricing.engine import CostContext, parse_weight_kg
from app.services.pricing_service import (get_settings_row, resolve_rules,
                                          to_engine_settings)
from app.services.product_service import (parse_spec, serialize_sku,
                                          stock_status)

# 就绪度检查项分值（V2.1 §10，合计 100）
READY_WEIGHTS = {
    "title": 15,          # 有标题且不超平台字数上限
    "description": 10,    # 有详情描述
    "spec_localized": 10,  # 规格文案已平台化
    "has_listed": 5,      # 至少勾选了 1 个规格
    "spec_images": 10,    # 上架规格都有规格图
    "priced": 15,         # 有定价
    "price_ok": 10,       # 定价不低于建议价
    "main_images": 15,    # 主图数量达标且本地无破图
    "detail_replaced": 10,  # 详情图已替换（不含源站原图）
}

_CJK_RE = None


def _has_cjk(text: str) -> bool:
    """文本里是否含中日韩字符（海外方案规格文案平台化检查用）。"""
    for ch in text or "":
        if "\u4e00" <= ch <= "\u9fff":
            return True
    return False


# ---------- 平台定义（可配置，不硬编码） ----------

def list_templates(db: Session, only_enabled: bool = False) -> list[PlatformTemplate]:
    stmt = select(PlatformTemplate).order_by(PlatformTemplate.sort_order,
                                             PlatformTemplate.id)
    if only_enabled:
        stmt = stmt.where(PlatformTemplate.enabled.is_(True))
    return list(db.execute(stmt).scalars().all())


def template_map(db: Session) -> dict[str, PlatformTemplate]:
    return {t.code: t for t in list_templates(db)}


def serialize_template(t: PlatformTemplate) -> dict:
    return {
        "id": t.id, "code": t.code, "label": t.label,
        "title_max": t.title_max, "subtitle_max": t.subtitle_max,
        "description_max": t.description_max,
        "main_image_min": t.main_image_min, "detail_image_min": t.detail_image_min,
        "currency": t.currency, "market": t.market,
        "require_latin_spec": bool(t.require_latin_spec),
        "enabled": bool(t.enabled), "sort_order": t.sort_order,
    }


def update_template(db: Session, code: str, data: dict) -> PlatformTemplate:
    t = db.execute(select(PlatformTemplate).where(
        PlatformTemplate.code == code)).scalars().first()
    if not t:
        raise ValueError(f"平台 {code} 不存在")
    allowed = {"label", "title_max", "subtitle_max", "description_max",
               "main_image_min", "detail_image_min", "currency", "market",
               "require_latin_spec", "enabled", "sort_order"}
    for k, v in data.items():
        if k in allowed and v is not None:
            setattr(t, k, v)
    db.commit()
    db.refresh(t)
    return t


# ---------- 规格文案映射 ----------

def spec_text_map(draft: PlatformDraft) -> dict[str, str]:
    if not draft.spec_text_json:
        return {}
    try:
        data = json.loads(draft.spec_text_json)
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def localized_spec(sku: ProductSku, draft: PlatformDraft) -> list[dict]:
    """该 SKU 在本平台的规格写法（逐项应用方案映射与单规格覆盖）。"""
    spec = parse_spec(sku.work_specification_json) or parse_spec(
        sku.source_specification_json)
    mapping = spec_text_map(draft)
    return [{"name": item.get("name", ""),
             "value": mapping.get(item.get("value", ""), item.get("value", ""))}
            for item in spec]


# ---------- 方案 CRUD ----------

BASE_PLATFORM = "base"   # 虚拟平台：基础素材（不落库，只作为前端视图标识）


def _next_sort(db: Session, draft_id: int, image_type: str) -> int:
    rows = db.execute(select(DraftImage.sort_order).where(
        DraftImage.draft_id == draft_id,
        DraftImage.image_type == image_type)).scalars().all()
    return (max(rows) + 10) if rows else 10


def create_draft(db: Session, product: Product, platform: str) -> PlatformDraft:
    """新建平台方案：默认从基础素材复制一份（文案 + 规格清单 + 图片组）。"""
    templates = template_map(db)
    if platform not in templates:
        raise ValueError(f"不支持的平台：{platform}")
    if platform == BASE_PLATFORM:
        raise ValueError("基础素材不是平台方案")
    exists = db.execute(select(PlatformDraft).where(
        PlatformDraft.product_id == product.id,
        PlatformDraft.platform == platform)).scalars().first()
    if exists:
        raise ValueError(f"该商品已有「{templates[platform].label}」方案")

    tpl = templates[platform]
    draft = PlatformDraft(
        product_id=product.id, platform=platform,
        title=product.work_title or product.source_title,
        description=product.work_description or product.source_description,
        currency=tpl.currency, status="draft")
    db.add(draft)
    db.flush()

    # 规格子集：默认「本平台全部上架」，用户再去掉不上的（V2.1 §6）
    for i, sku in enumerate(sorted(product.skus, key=lambda s: s.id)):
        draft.skus.append(DraftSku(
            product_sku_id=sku.id, is_listed=True,
            price_cents=sku.list_price_cents,   # 从基础素材复制定价，可再改
            sort_order=(i + 1) * 10))

    # 图片组：主图/详情图复制「记录」（共享文件，不占额外磁盘）；规格图按规格值登记
    for img in sorted(product.images, key=lambda x: (x.image_type, x.sort_order, x.id)):
        if img.image_type not in ("main", "detail"):
            continue
        draft.images.append(DraftImage(
            image_type=img.image_type, image_id=img.id,
            sort_order=_next_sort(db, draft.id, img.image_type)))
    for sku in sorted(product.skus, key=lambda s: s.id):
        if not sku.local_sku_image_path:
            continue
        value = _primary_spec_value(sku)
        draft.images.append(DraftImage(
            image_type="spec", local_path=sku.local_sku_image_path,
            spec_value=value, sort_order=_next_sort(db, draft.id, "spec")))
    if product.local_video_path:
        draft.images.append(DraftImage(
            image_type="video", local_path=product.local_video_path,
            sort_order=_next_sort(db, draft.id, "video")))

    db.commit()
    db.refresh(draft)
    return draft


def _primary_spec_value(sku: ProductSku) -> str:
    """规格图的归属规格值：取第一个规格维度的值（与导出命名口径一致）。"""
    spec = parse_spec(sku.work_specification_json) or parse_spec(
        sku.source_specification_json)
    return (spec[0].get("value") if spec else "") or ""


def delete_draft(db: Session, draft: PlatformDraft) -> None:
    """删方案：只删方案自己的记录（draft_skus/draft_images 级联），
    基础素材与其他方案的图片/定价完全不受影响（V2.1 红线）。"""
    db.delete(draft)
    db.commit()


def update_draft(db: Session, draft: PlatformDraft, data: dict) -> PlatformDraft:
    allowed = {"title", "subtitle", "description", "default_price_cents",
               "currency", "default_stock", "status", "note", "spec_text"}
    for k, v in data.items():
        if k not in allowed:
            continue
        if k == "status":
            if v not in DRAFT_STATUSES:
                raise ValueError(f"非法的方案状态：{v}")
            draft.status = v
        elif k == "spec_text":
            drafts_map = v if isinstance(v, dict) else {}
            draft.spec_text_json = json.dumps(drafts_map, ensure_ascii=False)
        elif k == "default_price_cents":
            draft.default_price_cents = None if v is None else int(v)
        elif k == "default_stock":
            draft.default_stock = None if v is None else int(v)
        else:
            setattr(draft, k, v)
    db.commit()
    db.refresh(draft)
    return draft


# ---------- 规格上架子集（F2 核心） ----------

def set_sku_listed(db: Session, draft: PlatformDraft, updates: list[dict]) -> int:
    """批量设置本平台上架标记 [{product_sku_id, is_listed, price_cents?, stock?}...]。"""
    by_sku = {d.product_sku_id: d for d in draft.skus}
    changed = 0
    for item in updates:
        row = by_sku.get(int(item["product_sku_id"]))
        if row is None:
            continue
        if "is_listed" in item and item["is_listed"] is not None:
            row.is_listed = bool(item["is_listed"])
        if "price_cents" in item:
            row.price_cents = None if item["price_cents"] is None else int(item["price_cents"])
        if "stock" in item:
            row.stock = None if item["stock"] is None else int(item["stock"])
        if "spec_text_override" in item:
            row.spec_text_override = item["spec_text_override"]
        if "note" in item:
            row.note = item["note"]
        changed += 1
    db.commit()
    return changed


def bulk_listed_by_rule(db: Session, product: Product, draft: PlatformDraft,
                        rule: str, is_listed: bool,
                        dim: Optional[str] = None,
                        value: Optional[str] = None) -> int:
    """三个快捷批量勾选（V2.1 §6）：
      all        全部规格
      spec_value 按某个规格值（跨颜色/跨尺码）——如「所有 XXL 全部不上架」
      out_of_stock 一键取消勾选所有「货源库存为 0」的规格
    """
    by_sku = {d.product_sku_id: d for d in draft.skus}
    changed = 0
    for sku in product.skus:
        row = by_sku.get(sku.id)
        if row is None:
            continue
        hit = False
        if rule == "all":
            hit = True
        elif rule == "out_of_stock":
            hit = sku.source_stock == 0
        elif rule == "spec_value":
            spec = parse_spec(sku.work_specification_json) or parse_spec(
                sku.source_specification_json)
            hit = any(
                (dim is None or item.get("name") == dim)
                and (item.get("value") or "") == value for item in spec)
        if hit:
            row.is_listed = is_listed
            changed += 1
    db.commit()
    return changed


def unspec_value_options(product: Product) -> list[dict]:
    """该商品所有规格维度与取值（按维度名聚合，供货源断货提醒与批量勾选用）。"""
    dims: dict[str, list[str]] = {}
    for sku in sorted(product.skus, key=lambda s: s.id):
        spec = parse_spec(sku.work_specification_json) or parse_spec(
            sku.source_specification_json)
        for item in spec:
            name, value = item.get("name", ""), item.get("value", "")
            if not name:
                continue
            values = dims.setdefault(name, [])
            if value not in values:
                values.append(value)
    return [{"name": name, "values": values} for name, values in dims.items()]


def out_of_stock_sku_ids_all_drafts(db: Session, product_id: int) -> list[int]:
    """在所有平台方案里取消勾选「货源库存为 0」的规格（V2.1 §6 联动点 1）。"""
    drafts = db.execute(select(PlatformDraft).where(
        PlatformDraft.product_id == product_id)
        .options(selectinload(PlatformDraft.skus))).scalars().all()
    skus = {s.id: s for s in db.execute(select(ProductSku).where(
        ProductSku.product_id == product_id)).scalars().all()}
    changed = 0
    for draft in drafts:
        for row in draft.skus:
            sku = skus.get(row.product_sku_id)
            if sku is not None and sku.source_stock == 0 and row.is_listed:
                row.is_listed = False
                changed += 1
    db.commit()
    return changed


# ---------- 图片组（F3） ----------

def is_own_draft_path(path: Optional[str]) -> bool:
    """是不是方案专属图（落在 platform/{平台}/ 下）。共享基础素材的图不算。"""
    return bool(path and "/platform/" in path.replace("\\", "/"))


def draft_image_for_sku(draft: PlatformDraft, sku: ProductSku,
                        base_images: dict[int, ProductImage]) -> Optional[str]:
    """该规格在本方案里用哪张规格图。

    方案专属图（本平台单独换过的）优先，其次方案里登记的共享图（指向基础素材），
    最后回退到基础素材 SKU 自己的规格图。
    """
    value = _primary_spec_value(sku)
    candidates: list[tuple[bool, str]] = []
    for img in draft.images:
        if img.image_type != "spec" or (img.spec_value or "") != value:
            continue
        path = img.local_path
        if not path and img.image_id and img.image_id in base_images:
            path = base_images[img.image_id].local_path
        if path:
            candidates.append((is_own_draft_path(path), path))
    if candidates:
        # 专属图优先；否则用登记的第一张共享图
        candidates.sort(key=lambda c: (not c[0],))
        return candidates[0][1]
    return sku.local_sku_image_path


def _resolve_image_path(img: DraftImage,
                        base_images: dict[int, ProductImage]) -> Optional[str]:
    if img.local_path:
        return img.local_path
    if img.image_id and img.image_id in base_images:
        return base_images[img.image_id].local_path
    return None


def serialize_draft_images(draft: PlatformDraft,
                           base_images: dict[int, ProductImage]) -> list[dict]:
    out = []
    for img in sorted(draft.images, key=lambda x: (x.image_type, x.sort_order, x.id)):
        path = _resolve_image_path(img, base_images)
        out.append({
            "id": img.id, "image_type": img.image_type,
            "image_id": img.image_id, "local_path": img.local_path,
            "spec_value": img.spec_value, "sort_order": img.sort_order,
            "url": f"/files/{path}" if path else None,
            # 方案专属图（落在 platform/ 目录）与共享图区分，前端可标注来源
            "own": bool(img.local_path and "/platform/" in img.local_path),
        })
    return out


def add_draft_image(db: Session, draft: PlatformDraft, image_type: str,
                    image_id: Optional[int] = None,
                    local_path: Optional[str] = None,
                    spec_value: Optional[str] = None) -> DraftImage:
    if image_type not in ASSET_IMAGE_TYPES:
        raise ValueError(f"不支持的图片类型：{image_type}")
    row = DraftImage(draft_id=draft.id, image_type=image_type,
                     image_id=image_id, local_path=local_path,
                     spec_value=spec_value,
                     sort_order=_next_sort(db, draft.id, image_type))
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def remove_draft_image(db: Session, draft: PlatformDraft, image_row_id: int) -> None:
    """删图只删记录：不影响基础素材和其他平台，文件不动（V2.1 红线）。"""
    row = db.execute(select(DraftImage).where(
        DraftImage.id == image_row_id,
        DraftImage.draft_id == draft.id)).scalars().first()
    if row is None:
        raise ValueError("图片记录不存在")
    db.delete(row)
    db.commit()


def reorder_draft_images(db: Session, draft: PlatformDraft, image_type: str,
                         ordered_ids: list[int]) -> None:
    rows = {r.id: r for r in draft.images if r.image_type == image_type}
    for i, rid in enumerate(ordered_ids, start=1):
        if rid in rows:
            rows[rid].sort_order = i * 10
    db.commit()


def copy_draft_images_from_base(db: Session, product: Product,
                                draft: Optional[PlatformDraft],
                                image_type: str) -> int:
    """把基础素材的某一类图复制进方案（只复制记录，共享文件）。

    去重依据直接查库（不依赖调用方传入对象上可能已过期的关系集合）。
    """
    added = 0
    if draft is None:
        return 0
    existing = list(db.execute(select(DraftImage).where(
        DraftImage.draft_id == draft.id)).scalars().all())

    def _next_sort() -> int:
        rows = [r.sort_order for r in existing if r.image_type == image_type]
        return (max(rows) + 10) if rows else 10

    if image_type in ("main", "detail"):
        for img in sorted(product.images, key=lambda x: (x.sort_order, x.id)):
            if img.image_type != image_type:
                continue
            if any(i.image_id == img.id and i.image_type == image_type
                   for i in existing):
                continue
            row = DraftImage(draft_id=draft.id, image_type=image_type,
                             image_id=img.id, sort_order=_next_sort())
            db.add(row)
            existing.append(row)
            added += 1
    elif image_type == "spec":
        for sku in sorted(product.skus, key=lambda s: s.id):
            if not sku.local_sku_image_path:
                continue
            value = _primary_spec_value(sku)
            if any(i.image_type == "spec" and (i.spec_value or "") == value
                   for i in existing):
                continue
            row = DraftImage(draft_id=draft.id, image_type="spec",
                             local_path=sku.local_sku_image_path,
                             spec_value=value, sort_order=_next_sort())
            db.add(row)
            existing.append(row)
            added += 1
    elif image_type == "video":
        if product.local_video_path and not any(
                i.image_type == "video" for i in existing):
            db.add(DraftImage(draft_id=draft.id, image_type="video",
                              local_path=product.local_video_path,
                              sort_order=_next_sort()))
            added += 1
    db.commit()
    return added


# ---------- 就绪度体检（F10） ----------

def _draft_cost_context(db: Session, product: Product, draft: PlatformDraft,
                        sku: Optional[ProductSku] = None) -> CostContext:
    tpl = template_map(db).get(draft.platform)
    raw_weight = (sku.source_weight if sku and sku.source_weight
                  else product.source_weight)
    return CostContext(weight_kg=parse_weight_kg(raw_weight),
                       market=tpl.market if tpl else None,
                       platform=draft.platform)


def score_draft(db: Session, product: Product, draft: PlatformDraft) -> dict:
    """按 V2.1 §10 的 9 项给方案打分（0~100）并**落库缓存**，返回分项明细。"""
    result = compute_ready_score(db, product, draft)
    draft.ready_score = result["score"]
    db.commit()
    return result


def compute_ready_score(db: Session, product: Product, draft: PlatformDraft,
                        suggest_cache: Optional[dict] = None) -> dict:
    """纯计算（不落库），供列表 / 概览条 / 筛选共同使用。

    商品库列表、概览条数字、就绪度列、筛选结果必须来自同一份计算，
    否则会出现「概览条说 3 个未就绪、点进去只有 1 个」这种对不上的情况。
    suggest_cache 在本函数内复用，避免同一货源价重复二分搜索。
    """
    tpl = template_map(db).get(draft.platform)
    base_images = {i.id: i for i in product.images}
    skus = list(product.skus)
    draft_rows = {d.product_sku_id: d for d in draft.skus}
    rules, esettings = resolve_rules(db, product.id)
    if suggest_cache is None:
        suggest_cache = {}

    items: list[dict] = []

    def add(key: str, ok: bool, detail: str = "") -> None:
        items.append({"key": key, "passed": bool(ok),
                      "weight": READY_WEIGHTS[key], "detail": detail})

    # 1) 有标题（不超平台字数上限）
    title = (draft.title or "").strip()
    title_max = tpl.title_max if tpl else 0
    add("title", bool(title) and len(title) <= title_max,
        f"当前 {len(title)} 字，上限 {title_max} 字" if title else "还没写标题")

    # 2) 有详情描述
    add("description", bool((draft.description or "").strip()), "还没写描述")

    # 3) 规格文案已平台化（海外方案要求已是英文）
    need_latin = bool(tpl.require_latin_spec) if tpl else False
    cjk_values = []
    for sku in skus:
        for item in localized_spec(sku, draft):
            if _has_cjk(item.get("value", "")):
                cjk_values.append(item.get("value", ""))
    if need_latin:
        add("spec_localized", not cjk_values,
            f"仍含中文的规格值：{'、'.join(cjk_values[:5])}" if cjk_values else "")
    else:
        add("spec_localized", any(
            localized_spec(s, draft) for s in skus), "规格文案为空")

    # 4) 有上架规格
    listed = [s for s in skus if draft_rows.get(s.id) and draft_rows[s.id].is_listed]
    add("has_listed", bool(listed), f"已勾选 {len(listed)} 个规格")

    # 5) 上架规格都有规格图（V2.1 §6 联动点 2）
    missing_img = [s for s in listed
                   if not draft_image_for_sku(draft, s, base_images)]
    add("spec_images", bool(listed) and not missing_img,
        f"缺规格图：{len(missing_img)} 个规格" if missing_img else "")

    # 6) 有定价（方案默认价或逐规格价）
    def price_of(sku: ProductSku) -> Optional[int]:
        row = draft_rows.get(sku.id)
        if row is not None and row.price_cents is not None:
            return row.price_cents
        return draft.default_price_cents

    unpriced = [s for s in listed if price_of(s) is None]
    add("priced", bool(listed) and not unpriced,
        f"{len(unpriced)} 个上架规格还没定价" if unpriced else "")

    # 7) 定价不低于建议价（建议价按货源价缓存，同一货源价只算一次）
    from app.pricing.engine import suggest_min_list_price
    tpl_market = tpl.market if tpl else None
    below: list[str] = []
    for sku in listed:
        price = price_of(sku)
        if price is None:
            continue
        ctx = _draft_cost_context(db, product, draft, sku)
        cache_key = (sku.source_unit_price_cents,
                     product.source_shipping_fee_cents, tpl_market,
                     draft.platform, ctx.weight_kg)
        if cache_key not in suggest_cache:
            suggest_cache[cache_key] = suggest_min_list_price(
                sku.source_unit_price_cents, rules, esettings,
                product.source_shipping_fee_cents, ctx)
        suggested = suggest_cache[cache_key]
        if suggested is not None and price < suggested:
            below.append(sku.internal_sku_code)
    add("price_ok", not below,
        f"低于建议价：{'、'.join(below[:5])}" if below else "")

    # 8) 主图数量达标且本地无破图
    from app.config import DATA_DIR
    mains = [i for i in draft.images if i.image_type == "main"]
    main_paths = [_resolve_image_path(i, base_images) for i in mains]
    broken = [p for p in main_paths if not p or not (DATA_DIR / p).is_file()]
    min_main = tpl.main_image_min if tpl else 1
    add("main_images", len(mains) >= min_main and not broken,
        f"主图 {len(mains)} 张（要求 ≥{min_main}）"
        + (f"，{len(broken)} 张本地文件缺失" if broken else ""))

    # 9) 详情图已替换（≥N 张且不含源站原图）
    details = [i for i in draft.images if i.image_type == "detail"]
    replaced = [i for i in details if i.local_path]
    source_left = [i for i in details if not i.local_path and i.image_id]
    min_detail = tpl.detail_image_min if tpl else 0
    add("detail_replaced",
        len(replaced) >= min_detail and not source_left,
        f"已替换 {len(replaced)} 张（要求 ≥{min_detail}）"
        + (f"，仍有 {len(source_left)} 张源站原图" if source_left else ""))

    total = sum(i["weight"] for i in items if i["passed"])
    return {"score": total, "items": items,
            "listed_count": len(listed), "total_count": len(skus),
            "draft_id": draft.id, "platform": draft.platform,
            "platform_label": tpl.label if tpl else draft.platform}


def ready_summary(db: Session, products: list[Product],
                  platform: Optional[str] = None,
                  ready_threshold: int = 80) -> dict[int, dict]:
    """列表页用：算出每个商品在各平台方案上的就绪度。

    返回 {product_id: {平台码: {score, status, listed, total}, "current": 分}}。
    "current" 是当前选中平台的分；没有该平台方案时为 None（= 未就绪）。

    性能取舍：只对**当前选中平台**现算（列表要按它筛选/显示），其他平台直接用
    上次落库的 ready_score —— 否则 100 个商品 × 3 个方案会把列表拖慢三倍。
    """
    out: dict[int, dict] = {}
    if not products:
        return out
    ids = [p.id for p in products]
    drafts = db.execute(select(PlatformDraft).where(
        PlatformDraft.product_id.in_(ids))
        .options(selectinload(PlatformDraft.skus),
                 selectinload(PlatformDraft.images))
    ).scalars().all()
    by_product: dict[int, dict[str, PlatformDraft]] = {}
    for d in drafts:
        by_product.setdefault(d.product_id, {})[d.platform] = d

    suggest_cache: dict = {}
    for p in products:
        per: dict = {}
        for code, d in by_product.get(p.id, {}).items():
            if code == platform:
                fresh = compute_ready_score(db, p, d, suggest_cache)
                per[code] = {"score": fresh["score"], "status": d.status,
                             "listed": fresh["listed_count"],
                             "total": fresh["total_count"]}
            else:
                per[code] = {"score": d.ready_score, "status": d.status,
                             "listed": sum(1 for s in d.skus if s.is_listed),
                             "total": len(d.skus)}
        out[p.id] = per
        if platform:
            out[p.id]["current"] = per.get(platform, {}).get("score")
        out[p.id]["not_ready"] = (
            platform not in per
            or (per.get(platform, {}).get("score") or 0) < ready_threshold)
    return out


# ---------- 序列化 ----------

def serialize_draft(db: Session, product: Product, draft: PlatformDraft) -> dict:
    base_images = {i.id: i for i in product.images}
    rows = {d.product_sku_id: d for d in draft.skus}
    threshold = get_settings_row(db).low_stock_threshold
    rules, esettings = resolve_rules(db, product.id)

    sku_list = []
    for sku in sorted(product.skus, key=lambda s: s.id):
        row = rows.get(sku.id)
        ctx = _draft_cost_context(db, product, draft, sku)
        base = serialize_sku(sku, rules, esettings, threshold, {},
                             product.source_shipping_fee_cents)
        from app.pricing.engine import suggest_min_list_price
        suggested = suggest_min_list_price(
            sku.source_unit_price_cents, rules, esettings,
            product.source_shipping_fee_cents, ctx)
        price = (row.price_cents if row and row.price_cents is not None
                 else draft.default_price_cents)
        sku_list.append({
            **base,
            "draft_sku_id": row.id if row else None,
            "is_listed": bool(row.is_listed) if row else False,
            "draft_price_cents": price,
            "draft_stock": (row.stock if row and row.stock is not None
                            else draft.default_stock),
            "spec_text_override": row.spec_text_override if row else None,
            "platform_sku_code": row.platform_sku_code if row else None,
            "draft_note": row.note if row else None,
            "localized_spec": localized_spec(sku, draft),
            "spec_image_url": (
                f"/files/{draft_image_for_sku(draft, sku, base_images)}"
                if draft_image_for_sku(draft, sku, base_images) else None),
            # 货源断货提醒（V2.1 §6 联动点 1）
            "source_out_of_stock": sku.source_stock == 0,
            "draft_suggested_cents": suggested,
            "draft_below_min": (price is not None and suggested is not None
                                and price < suggested),
        })

    tpl = template_map(db).get(draft.platform)
    return {
        "id": draft.id, "product_id": draft.product_id,
        "platform": draft.platform,
        "platform_label": tpl.label if tpl else draft.platform,
        "title": draft.title, "subtitle": draft.subtitle,
        "description": draft.description,
        "spec_text": spec_text_map(draft),
        "default_price_cents": draft.default_price_cents,
        "currency": draft.currency, "default_stock": draft.default_stock,
        "status": draft.status, "ready_score": draft.ready_score,
        "note": draft.note,
        "skus": sku_list,
        "images": serialize_draft_images(draft, base_images),
        "listed_count": sum(1 for s in draft.skus if s.is_listed),
        "total_count": len(draft.skus),
    }


def product_plans(db: Session, product: Product) -> dict:
    """商品的全部平台方案 + 平台定义 + 各规格维度取值（抽屉平台切换器用）。"""
    drafts = db.execute(select(PlatformDraft).where(
        PlatformDraft.product_id == product.id)
        .options(selectinload(PlatformDraft.skus),
                 selectinload(PlatformDraft.images))).scalars().all()
    order = {t.code: t.sort_order for t in list_templates(db)}
    drafts = sorted(drafts, key=lambda d: order.get(d.platform, 999))
    return {
        "templates": [serialize_template(t) for t in list_templates(db)],
        "drafts": [serialize_draft(db, product, d) for d in drafts],
        "spec_dims": unspec_value_options(product),
        "default_platform": getattr(get_settings_row(db), "default_platform", None)
                            or "xiaohongshu",
    }


# ---------- 货源断货 / 变更留痕联动 ----------

def log_source_change(db: Session, product_id: int, change_type: str,
                      before: Optional[str] = None, after: Optional[str] = None,
                      severity: str = "notice", note: Optional[str] = None) -> None:
    db.add(SourceChangeLog(product_id=product_id, change_type=change_type,
                           before_value=before, after_value=after,
                           severity=severity, note=note,
                           changed_at=datetime.now()))


def sources_for_product(db: Session, product_id: int) -> list[SupplierOffer]:
    return list(db.execute(select(SupplierOffer).where(
        SupplierOffer.product_id == product_id).order_by(
        SupplierOffer.is_primary.desc(), SupplierOffer.id)).scalars().all())

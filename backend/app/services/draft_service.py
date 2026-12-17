"""平台方案服务（V2.1：平台方案 / 规格行 / 图片组 / 就绪度评分）。

**核心口径（2026-09-18 用户明确）**：
基础素材（1688）是**底座**，平台方案是把整套数据**深拷贝**一份出来的**独立副本**——
之后在这个副本上想怎么改都行（改价、换图、改规格文案、删行），
编辑界面与基础素材**完全一致**（前端用的是同一张 SKU 表格，只是数据源与写接口不同）。
底座后来新增了规格，用 `sync_from_base` 把新增的补进方案（已有的不动）。

所以 `draft_skus` 是 `product_skus` 的完整镜像（字段一一对应），
唯一的方案专属字段是 `base_sku_id/base_source_sku_id`（同步匹配用）与 `platform_sku_code`（导出编号）。
"""
import json
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (ASSET_IMAGE_TYPES, DRAFT_STATUSES, DraftImage,
                        DraftSku, PlatformDraft, PlatformTemplate, Product,
                        ProductImage, ProductSku, SourceChangeLog, SupplierOffer)
from app.pricing.engine import CostContext, parse_weight_kg, suggest_min_list_price
from app.services.pricing_service import (drop_plan_rules_if_unused,
                                          ensure_plan_rules, get_settings_row,
                                          rules_for_platform,
                                          to_engine_settings)
from app.services.product_service import (parse_spec, serialize_sku,
                                          shipping_addon_cents, spec_display,
                                          stock_status)

# 就绪度检查项分值（V2.1 §10，合计 100）
READY_WEIGHTS = {
    "title": 15,          # 有标题且不超平台字数上限
    "description": 10,    # 有详情描述
    "spec_localized": 10,  # 规格文案已平台化
    "has_listed": 5,      # 至少有一个规格上架
    "spec_images": 10,    # 上架规格都有规格图
    "priced": 15,         # 有定价
    "price_ok": 10,       # 定价不低于建议价
    "main_images": 15,    # 主图数量达标且本地无破图
    "detail_replaced": 10,  # 详情图已替换（不含源站原图）
}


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


# ---------- 规格文案 ----------

def localized_spec(sku) -> list[dict]:
    """该行的规格（读编辑稿，没有回落采集稿；v0.2.12 起不再有映射表一层）。"""
    return parse_spec(sku.work_specification_json) or parse_spec(
        sku.source_specification_json)


BASE_PLATFORM = "base"   # 虚拟平台：基础素材（不落库，只作为前端视图标识）

# 自定义方案的平台编码前缀（用户口径 2026-09-18：方案全部由用户自己新建，
# 除了预设平台还可以自己起名）。落库 platform = "custom-<名称>"：
# 名称进编码后 (product_id, platform) 唯一约束天然按名称去重，列表筛选也按它精确匹配，
# 方案专属文件落在 platform/custom-<名称>/ 目录下。
CUSTOM_PREFIX = "custom-"


def is_custom_platform(platform: str) -> bool:
    return bool(platform) and platform.startswith(CUSTOM_PREFIX)


def custom_name(platform: str) -> str:
    return platform[len(CUSTOM_PREFIX):] if is_custom_platform(platform) else ""


def draft_label(draft: PlatformDraft, tpl: Optional[PlatformTemplate]) -> str:
    """方案显示名：自定义方案用起名时的名称，预设平台用平台定义的名称。"""
    if is_custom_platform(draft.platform):
        return custom_name(draft.platform) or "自定义"
    return tpl.label if tpl else draft.platform


def template_for_draft(db: Session,
                       draft: PlatformDraft) -> Optional[PlatformTemplate]:
    """方案生效的平台定义（自定义方案沿用「自定义」这份兜底规则）。"""
    templates = template_map(db)
    tpl = templates.get(draft.platform)
    if tpl is None and is_custom_platform(draft.platform):
        tpl = templates.get("custom")
    return tpl


def _next_sort(db: Session, draft_id: int, image_type: str) -> int:
    rows = db.execute(select(DraftImage.sort_order).where(
        DraftImage.draft_id == draft_id,
        DraftImage.image_type == image_type)).scalars().all()
    return (max(rows) + 10) if rows else 10


# ---------- 方案 CRUD ----------

def create_draft(db: Session, product: Product, platform: str,
                 name: Optional[str] = None) -> PlatformDraft:
    """新建平台方案：把基础素材**整套深拷贝**一份（文案 + 全部规格行 + 图片组）。

    深拷贝意味着方案里的行是独立的：改价、换图、改规格文案、删行都只影响本方案。
    name 用于自定义方案（platform="custom" 时必填）：落库编码为 custom-<名称>，
    编码即显示名，也天然参与 (product_id, platform) 唯一约束与列表筛选。
    """
    templates = template_map(db)
    name = (name or "").strip()
    if platform == "custom":
        from app.services.image_asset_service import sanitize_dir_name
        if not name:
            raise ValueError("请先填写自定义方案的名称")
        platform = CUSTOM_PREFIX + sanitize_dir_name(name)
    if platform not in templates and not is_custom_platform(platform):
        raise ValueError(f"不支持的平台：{platform}")
    if platform == BASE_PLATFORM:
        raise ValueError("基础素材不是平台方案")
    exists = db.execute(select(PlatformDraft).where(
        PlatformDraft.product_id == product.id,
        PlatformDraft.platform == platform)).scalars().first()
    if exists:
        raise ValueError(f"该商品已有「{draft_label(exists, templates.get(exists.platform))}」方案")

    tpl = templates.get(platform) or templates.get("custom")
    draft = PlatformDraft(
        product_id=product.id, platform=platform,
        title=product.work_title or product.source_title,
        subtitle=None,
        description=product.work_description or product.source_description,
        currency=tpl.currency if tpl else "CNY", status="draft")
    db.add(draft)
    db.flush()

    copy_skus_to_draft(db, product, draft, only_new=False)
    copy_images_to_draft(db, product, draft)
    # 该平台第一次出现时，从 base 深拷贝一整套规则（v0.2.9：规则按方案各存一套）
    ensure_plan_rules(db, platform)
    db.commit()
    db.refresh(draft)
    return draft


def _existing_sku_keys(db: Session, draft_id: int) -> tuple[set[str], set[str]]:
    """方案里已有的（编码集合，来源规格集合）—— 直接从库里查，不用对象上的关联缓存。"""
    rows = db.execute(select(DraftSku.internal_sku_code,
                             DraftSku.base_source_sku_id).where(
        DraftSku.draft_id == draft_id)).all()
    return ({c for c, _ in rows}, {b for _, b in rows if b})


def copy_skus_to_draft(db: Session, product: Product, draft: PlatformDraft,
                       only_new: bool = True) -> int:
    """把基础 SKU 行拷进方案。

    only_new=False：整套深拷贝（新建方案时用）
    only_new=True ：只补基础素材里**新增**的规格（同步用），方案里已有的行一个字都不动
    """
    codes, base_source_ids = _existing_sku_keys(db, draft.id)
    threshold = get_settings_row(db).low_stock_threshold
    added = 0
    for sku in sorted(product.skus, key=lambda s: s.id):
        if only_new and sku.source_sku_id in base_source_ids:
            continue
        code = sku.internal_sku_code
        while code in codes:            # 方案里手工加过同编码时让开
            added += 0
            code = f"{code}-副本"
        db.add(DraftSku(
            draft_id=draft.id,
            base_sku_id=sku.id,
            base_source_sku_id=sku.source_sku_id,
            internal_sku_code=code,
            source_sku_id=sku.source_sku_id,
            source_specification_json=sku.source_specification_json,
            work_specification_json=sku.work_specification_json,
            source_sku_image_url=sku.source_sku_image_url,
            local_sku_image_path=sku.local_sku_image_path,
            source_unit_price_cents=sku.source_unit_price_cents,
            source_stock=sku.source_stock,
            manual_sale_status=sku.manual_sale_status or "unlisted",
            stock_status=stock_status(sku.source_stock, threshold),
            tier_prices_json=sku.tier_prices_json,
            source_weight=sku.source_weight,
            list_price_cents=sku.list_price_cents,
            sort_order=(len(codes) + 1) * 10,
        ))
        codes.add(code)
        if sku.source_sku_id:
            base_source_ids.add(sku.source_sku_id)
        added += 1
    db.flush()
    db.expire(draft, ["skus"])
    return added


def copy_images_to_draft(db: Session, product: Product, draft: PlatformDraft,
                         only_type: Optional[str] = None) -> int:
    """图片组：主图/详情图复制「记录」（共享文件），规格图按规格值登记，视频带上。

    only_type 传某一种类型时只补那一类（「从基础素材补齐」按类型补）。
    判断「有没有」直接查库，不看对象上的关联缓存（改过之后缓存会是旧的）。
    """
    want = (lambda t: only_type is None or only_type == t)
    rows = db.execute(select(DraftImage.image_type, DraftImage.image_id,
                             DraftImage.spec_value).where(
        DraftImage.draft_id == draft.id)).all()
    have_image_ids = {r[1] for r in rows if r[1] is not None}
    have_spec_values = {r[2] or "" for r in rows if r[0] == "spec"}

    def next_sort(image_type: str) -> int:
        sorts = db.execute(select(DraftImage.sort_order).where(
            DraftImage.draft_id == draft.id,
            DraftImage.image_type == image_type)).scalars().all()
        return (max(sorts) + 10) if sorts else 10

    added = 0
    for img in sorted(product.images, key=lambda x: (x.image_type, x.sort_order, x.id)):
        if img.image_type not in ("main", "detail") or img.id in have_image_ids:
            continue
        if not want(img.image_type):
            continue
        db.add(DraftImage(draft_id=draft.id, image_type=img.image_type,
                          image_id=img.id,
                          sort_order=next_sort(img.image_type)))
        added += 1
    if want("spec"):
        for sku in sorted(product.skus, key=lambda s: s.id):
            if not sku.local_sku_image_path:
                continue
            value = _primary_spec_value(sku)
            if value and value in have_spec_values:
                continue
            db.add(DraftImage(draft_id=draft.id, image_type="spec",
                              local_path=sku.local_sku_image_path,
                              spec_value=value,
                              sort_order=next_sort("spec")))
            have_spec_values.add(value)
            added += 1
    if want("video") and product.local_video_path and not any(
            r[0] == "video" for r in rows):
        db.add(DraftImage(draft_id=draft.id, image_type="video",
                          local_path=product.local_video_path,
                          sort_order=next_sort("video")))
        added += 1
    db.flush()
    db.expire(draft, ["images"])
    return added


def sync_from_base(db: Session, product: Product, draft: PlatformDraft) -> dict:
    """「从基础素材同步」：把底座新增的规格补进方案，已有的行完全不动。

    同时把底座里换过的规格图补到方案里还没图的行上（不覆盖方案自己换过的图）。
    """
    added = copy_skus_to_draft(db, product, draft, only_new=True)
    # 方案里缺规格图的行，从底座补（方案自己换过的不动）
    base_by_source = {s.source_sku_id: s for s in product.skus}
    fixed_img = 0
    for row in draft.skus:
        if row.local_sku_image_path:
            continue
        src = base_by_source.get(row.base_source_sku_id or "")
        if src and src.local_sku_image_path:
            row.local_sku_image_path = src.local_sku_image_path
            fixed_img += 1
    db.commit()
    return {"added_skus": added, "filled_images": fixed_img,
            "total_skus": len(draft.skus)}


def delete_draft(db: Session, draft: PlatformDraft) -> None:
    """删方案：只删方案自己的行与图片记录（级联），基础素材与其他方案完全不受影响。

    v0.2.9：该平台已经没有别的方案时，把它那套规则集也一起删掉（不留幽灵）。
    """
    platform = draft.platform
    db.delete(draft)
    db.flush()
    drop_plan_rules_if_unused(db, platform)
    db.commit()


def delete_plans(db: Session, product_ids: list[int], platform: str) -> int:
    """批量删方案（商品库切在某个平台方案时点「删除」），返回实际删掉的方案数。

    2026-09-20 修：商品库在方案模式下点删除，走的原来是「删商品」接口——
    一删就把底座（1688 商品、图片、其他方案）全带走了。方案是独立副本，
    在方案视图里删除就只能删这个平台的方案。
    """
    drafts = db.execute(select(PlatformDraft).where(
        PlatformDraft.product_id.in_(product_ids),
        PlatformDraft.platform == platform)).scalars().all()
    for draft in drafts:
        db.delete(draft)
    db.flush()
    drop_plan_rules_if_unused(db, platform)
    db.commit()
    return len(drafts)


def update_draft(db: Session, draft: PlatformDraft, data: dict) -> PlatformDraft:
    """方案级字段编辑。v0.2.12 起 spec_text 映射与默认价/默认库存已下线
    （规格文案走 AI 一键重写或 SKU 逐行编辑；价格库存一律以规格行为准，不再有方案级兜底），
    字段仍保留在表里但不再读写。"""
    allowed = {"title", "subtitle", "description",
               "currency", "status", "note"}
    for k, v in data.items():
        if k not in allowed:
            continue
        if k == "status":
            if v not in DRAFT_STATUSES:
                raise ValueError(f"非法的方案状态：{v}")
            draft.status = v
        else:
            setattr(draft, k, v)
    db.commit()
    db.refresh(draft)
    return draft


# ---------- 规格行 CRUD（与基础 SKU 的接口一一对应） ----------

def get_draft_sku(db: Session, draft: PlatformDraft,
                  row_id: int) -> DraftSku:
    row = db.execute(select(DraftSku).where(
        DraftSku.id == row_id, DraftSku.draft_id == draft.id)).scalars().first()
    if row is None:
        raise ValueError("规格行不存在")
    return row


def update_draft_sku(db: Session, draft: PlatformDraft, row: DraftSku,
                     data: dict) -> DraftSku:
    """与 product_service.update_sku 同样的入参口径（前端共用一套保存逻辑）。"""
    threshold = get_settings_row(db).low_stock_threshold
    if "work_specification" in data:
        spec_in = data["work_specification"]
        if isinstance(spec_in, str):
            spec = ([{"name": p.split("：", 1)[0], "value": p.split("：", 1)[1]}
                     for p in spec_in.split(" / ") if "：" in p]
                    if spec_in.strip() else [])
        else:
            spec = spec_in or []
        row.work_specification_json = json.dumps(spec, ensure_ascii=False)
    if "list_price_cents" in data:
        v = data["list_price_cents"]
        row.list_price_cents = v if v is None else int(v)
    if "local_sku_image_path" in data:
        row.local_sku_image_path = data["local_sku_image_path"]
        # 顺手把方案图片组里的规格图指向也更新（导出/上架包按规格值取图）。
        # 已有规格图行（含「传回」生成的 own 行）也必须覆盖指向——只填空的话，
        # 抽屉/导出/上架包读图片组时永远是旧图（2026-09-23 用户实测）。
        value = _primary_spec_value(row)
        if value:
            spec_img = next((i for i in draft.images
                             if i.image_type == "spec" and (i.spec_value or "") == value),
                            None)
            if spec_img is None:
                db.add(DraftImage(draft_id=draft.id, image_type="spec",
                                  local_path=data["local_sku_image_path"],
                                  spec_value=value,
                                  sort_order=_next_sort(db, draft.id, "spec")))
            else:
                spec_img.local_path = data["local_sku_image_path"]
    if "source_stock" in data:
        v = data["source_stock"]
        row.source_stock = v if v is None else int(v)
        row.stock_status = stock_status(row.source_stock, threshold)
    if "source_unit_price_cents" in data:
        v = data["source_unit_price_cents"]
        row.source_unit_price_cents = v if v is None else int(v)
    if "manual_sale_status" in data:
        v = data["manual_sale_status"]
        if v not in ("unlisted", "listed", "delisted", "paused"):
            raise ValueError(f"非法上架状态：{v}")
        row.manual_sale_status = v
    if "note" in data:
        row.note = data["note"]
    db.commit()
    db.refresh(row)
    return row


def add_draft_sku(db: Session, draft: PlatformDraft, data: dict) -> DraftSku:
    """在方案里手工新增一条规格（只影响本方案）。"""
    spec_text = (data.get("spec") or "").strip()
    spec = ([{"name": p.split("：", 1)[0], "value": p.split("：", 1)[1]}
             for p in spec_text.split(" / ") if "：" in p] if spec_text else [])
    seq = len(draft.skus) + 1
    code = f"{draft.product.product_code}-{seq:03d}"
    while any(r.internal_sku_code == code for r in draft.skus):
        seq += 1
        code = f"{draft.product.product_code}-{seq:03d}"
    row = DraftSku(
        draft_id=draft.id,
        internal_sku_code=code,
        source_sku_id=None,
        source_specification_json=json.dumps(spec, ensure_ascii=False),
        work_specification_json=json.dumps(spec, ensure_ascii=False),
        source_unit_price_cents=data.get("source_price_cents"),
        source_stock=data.get("source_stock"),
        stock_status=stock_status(data.get("source_stock"),
                                  get_settings_row(db).low_stock_threshold),
        list_price_cents=data.get("list_price_cents"),
        manual_sale_status=data.get("manual_sale_status") or "unlisted",
        sort_order=(seq) * 10,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    db.expire(draft, ["skus"])
    return row


def delete_draft_sku(db: Session, draft: PlatformDraft, row: DraftSku) -> None:
    """删行的语义：这个平台不上这个规格。

    只删本方案的行，**基础 SKU 池永远是全量事实**（底座不动）。
    """
    db.delete(row)
    db.commit()
    db.expire(draft, ["skus"])


def bulk_draft_sku_status(db: Session, draft: PlatformDraft, status: str,
                          row_ids: Optional[list[int]] = None) -> int:
    if status not in ("unlisted", "listed", "delisted", "paused"):
        raise ValueError(f"非法上架状态：{status}")
    rows = [r for r in draft.skus if not row_ids or r.id in set(row_ids)]
    for r in rows:
        r.manual_sale_status = status
    db.commit()
    return len(rows)


def bulk_draft_sku_stock(db: Session, draft: PlatformDraft,
                         value: Optional[int]) -> int:
    threshold = get_settings_row(db).low_stock_threshold
    for r in draft.skus:
        r.source_stock = value
        r.stock_status = stock_status(value, threshold)
    db.commit()
    return len(draft.skus)


def bulk_delete_draft_skus(db: Session, draft: PlatformDraft,
                           row_ids: list[int]) -> int:
    id_set = set(row_ids)
    rows = [r for r in draft.skus if r.id in id_set]
    for r in rows:
        db.delete(r)
    db.commit()
    db.expire(draft, ["skus"])
    return len(rows)


def set_draft_sku_status_by_spec(db: Session, draft: PlatformDraft, dim: str,
                                 value: str, status: str) -> int:
    """按规格值批量设上下架（如「所有 XXL 全部不上架」）。"""
    if status not in ("unlisted", "listed", "delisted", "paused"):
        raise ValueError(f"非法上架状态：{status}")
    changed = 0
    for row in draft.skus:
        spec = parse_spec(row.work_specification_json) or parse_spec(
            row.source_specification_json)
        if any((i.get("name") == dim) and (i.get("value") or "") == value
               for i in spec):
            row.manual_sale_status = status
            changed += 1
    db.commit()
    return changed


# ---------- 图片组 ----------

def is_own_draft_path(path: Optional[str]) -> bool:
    """是不是方案专属图（落在 platform/{平台}/ 下）。共享基础素材的图不算。"""
    return bool(path and "/platform/" in path.replace("\\", "/"))


def draft_image_for_sku(draft: PlatformDraft, sku,
                        base_images: dict[int, ProductImage]) -> Optional[str]:
    """该规格在本方案里用哪张规格图：方案专属图优先，其次方案里登记的共享图。"""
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
        candidates.sort(key=lambda c: (not c[0],))
        return candidates[0][1]
    # 行自己带的规格图（行是完整镜像，图存在行上）
    return getattr(sku, "local_sku_image_path", None)


def sync_spec_image_values(draft: PlatformDraft, pairs) -> int:
    """规格值被改写（人工编辑 / 一键翻译 / AI 本地化）后，同步方案图片组里
    规格图行的归属值。

    图片行按 spec_value 与规格行匹配，值改了不同步的话，抽屉显示 / 素材包
    导出 / 上架包会全部找不到专属规格图（2026-09-23 用户实测教训）。
    pairs = [(旧值, 新值), …]；返回更新的行数。
    """
    changed = 0
    for old, new in pairs:
        if not old or not new or old == new:
            continue
        for img in draft.images:
            if img.image_type == "spec" and (img.spec_value or "") == old:
                img.spec_value = new
                changed += 1
    return changed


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
            "own": is_own_draft_path(img.local_path),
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
    """删图只删记录：不影响基础素材和其他平台，文件不动。"""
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
    """从基础素材补齐某一类图（只复制记录，共享文件）。返回本次新增条数。"""
    if draft is None or image_type not in ASSET_IMAGE_TYPES:
        return 0
    before = int(db.execute(select(func.count(DraftImage.id)).where(
        DraftImage.draft_id == draft.id,
        DraftImage.image_type == image_type)).scalar() or 0)
    copy_images_to_draft(db, product, draft, only_type=image_type)
    db.commit()
    after = int(db.execute(select(func.count(DraftImage.id)).where(
        DraftImage.draft_id == draft.id,
        DraftImage.image_type == image_type)).scalar() or 0)
    return max(0, after - before)


# ---------- 就绪度体检 ----------

def _draft_cost_context(db: Session, product: Product, draft: PlatformDraft,
                        sku=None) -> CostContext:
    tpl = template_for_draft(db, draft)
    raw_weight = (getattr(sku, "source_weight", None) if sku else None) \
        or product.source_weight
    return CostContext(weight_kg=parse_weight_kg(raw_weight),
                       market=tpl.market if tpl else None,
                       platform=draft.platform)


def _is_listed(row: DraftSku) -> bool:
    """方案行的「本平台上架」= 行自己的上架状态为 listed。"""
    return (row.manual_sale_status or "unlisted") == "listed"


def score_draft(db: Session, product: Product, draft: PlatformDraft) -> dict:
    """按 V2.1 §10 的 9 项打分（0~100）并落库缓存，返回分项明细。"""
    result = compute_ready_score(db, product, draft)
    draft.ready_score = result["score"]
    db.commit()
    return result


def compute_ready_score(db: Session, product: Product, draft: PlatformDraft,
                        suggest_cache: Optional[dict] = None,
                        rules=None, esettings=None) -> dict:
    """纯计算（不落库）。列表、概览条、筛选必须共用这一份，否则数字会对不上。

    v0.2.9：规则取**方案自己的那一套**；
    rules / esettings 支持调用方预载，批量时别在商品循环里查库。
    """
    tpl = template_for_draft(db, draft)
    base_images = {i.id: i for i in product.images}
    rows = list(draft.skus)
    if rules is None or esettings is None:
        rules, esettings = rules_for_platform(db, draft.platform)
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
    cjk_values: list[str] = []
    for row in rows:
        for item in localized_spec(row):
            if _has_cjk(item.get("value", "")):
                cjk_values.append(item.get("value", ""))
    if need_latin:
        add("spec_localized", bool(rows) and not cjk_values,
            f"仍含中文的规格值：{'、'.join(cjk_values[:5])}" if cjk_values else "")
    else:
        add("spec_localized", bool(rows), "方案里还没有规格")

    # 4) 有上架规格
    listed = [r for r in rows if _is_listed(r)]
    add("has_listed", bool(listed), f"已上架 {len(listed)} 个规格")

    # 5) 上架规格都有规格图
    missing_img = [r for r in listed
                   if not draft_image_for_sku(draft, r, base_images)]
    add("spec_images", bool(listed) and not missing_img,
        f"缺规格图：{len(missing_img)} 个规格" if missing_img else "")

    # 6) 有定价（v0.2.12 起不再有「方案默认售价」兜底：行没定价就如实报未定价）
    unpriced = [r for r in listed if r.list_price_cents is None]
    add("priced", bool(listed) and not unpriced,
        f"{len(unpriced)} 个上架规格还没定价" if unpriced else "")

    # 7) 定价不低于建议价（建议价按货源价缓存，同一货源价只算一次）
    below: list[str] = []
    for row in listed:
        price = row.list_price_cents
        if price is None:
            continue
        ctx = _draft_cost_context(db, product, draft, row)
        cache_key = (row.source_unit_price_cents,
                     product.source_shipping_fee_cents, ctx.market,
                     draft.platform, ctx.weight_kg)
        if cache_key not in suggest_cache:
            suggest_cache[cache_key] = suggest_min_list_price(
                row.source_unit_price_cents, rules, esettings,
                product.source_shipping_fee_cents, ctx)
        suggested = suggest_cache[cache_key]
        if suggested is not None and price < suggested:
            below.append(row.internal_sku_code)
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
            "listed_count": len(listed), "total_count": len(rows),
            "draft_id": draft.id, "platform": draft.platform,
            "platform_label": draft_label(draft, tpl)}


def ready_summary(db: Session, products: list[Product],
                  platform: Optional[str] = None,
                  ready_threshold: int = 80) -> dict[int, dict]:
    """列表页用：算出每个商品在各平台方案上的就绪度。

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
    # 现算的那个平台直接用**它自己那套规则**（v0.2.9：一个方案一套，与商品无关）
    rules = esettings = None
    if platform:
        rules, esettings = rules_for_platform(db, platform)
    for p in products:
        per: dict = {}
        for code, d in by_product.get(p.id, {}).items():
            if code == platform:
                fresh = compute_ready_score(db, p, d, suggest_cache,
                                            rules=rules, esettings=esettings)
                per[code] = {"score": fresh["score"], "status": d.status,
                             "listed": fresh["listed_count"],
                             "total": fresh["total_count"]}
            else:
                per[code] = {"score": d.ready_score, "status": d.status,
                             "listed": sum(1 for r in d.skus if _is_listed(r)),
                             "total": len(d.skus)}
        out[p.id] = per
        if platform:
            out[p.id]["current"] = per.get(platform, {}).get("score")
        out[p.id]["not_ready"] = (
            platform not in per
            or (per.get(platform, {}).get("score") or 0) < ready_threshold)
    return out


# ---------- 序列化 ----------

def _primary_spec_value(sku) -> str:
    """规格图的归属规格值：取第一个规格维度的值（与导出命名口径一致）。"""
    spec = parse_spec(sku.work_specification_json) or parse_spec(
        sku.source_specification_json)
    return (spec[0].get("value") if spec else "") or ""


def serialize_draft_sku(db: Session, product: Product, draft: PlatformDraft,
                        row: DraftSku, rules, esettings, threshold: int,
                        suggest_cache: dict, base_images: dict,
                        base_sku_by_source: Optional[dict] = None) -> dict:
    """方案行序列化成**与基础 SKU 完全相同的形状**（前端才能用同一张表格）。

    在此之上多带几个方案专属字段（base_sku_id / platform_sku_code / is_synced）。
    """
    ctx = _draft_cost_context(db, product, draft, row)
    # 生效价 = 行自己的定价（v0.2.12 起不再有「方案默认售价」兜底：
    # 没定价就如实显示未定价，就绪度/导出/表格同一口径）
    price = row.list_price_cents
    base = serialize_sku(row, rules, esettings, threshold, suggest_cache,
                         product.source_shipping_fee_cents, ctx,
                         list_price_override=price)
    image = draft_image_for_sku(draft, row, base_images)
    suggested = base["pricing"]["recommended_min_list_price_cents"]
    return {
        **base,
        # 方案专属
        "base_sku_id": row.base_sku_id,
        "platform_sku_code": row.platform_sku_code,
        "note": row.note,
        "is_synced": row.base_sku_id is not None,
        "in_base": row.base_source_sku_id is not None,
        "is_listed": _is_listed(row),          # 前端芯片/计数沿用
        "draft_price_cents": price,
        "draft_below_min": (price is not None and suggested is not None
                            and price < suggested),
        "spec_image_url": f"/files/{image}" if image else None,
        "localized_spec": localized_spec(row),
        # 相对底座的差异（改名/改价/换图/改库存/改了上架状态），界面上可以标出来
        "edited_fields": _edited_fields(row, (base_sku_by_source or {}).get(
            row.base_source_sku_id or "")),
    }


def _edited_fields(row: DraftSku, base_sku: Optional[ProductSku]) -> list[str]:
    """这一行相对底座改了哪些字段（方案里手工加的行返回 ['manual']）。"""
    if row.base_sku_id is None or base_sku is None:
        return ["manual"]
    out = []
    if row.list_price_cents != base_sku.list_price_cents:
        out.append("price")
    if row.source_stock != base_sku.source_stock:
        out.append("stock")
    if (row.work_specification_json or "") != (base_sku.work_specification_json or ""):
        out.append("spec")
    if (row.local_sku_image_path or "") != (base_sku.local_sku_image_path or ""):
        out.append("image")
    if (row.manual_sale_status or "unlisted") != (base_sku.manual_sale_status or "unlisted"):
        out.append("status")
    return out


def serialize_product_plan(db: Session, product: Product, draft: PlatformDraft,
                           rules, esettings, threshold: int) -> dict:
    """把「商品 + 某个平台方案」序列化成**与基础素材相同的形状**。

    这样商品库在「当前方案」下能直接用同一张表格渲染整表数据
    （用户口径 2026-09-18：顶部切方案 → 下面所有数据整体切过去）。
    """
    from app.services.product_service import _minmax, effective_status

    base_images = {i.id: i for i in product.images}
    base_sku_by_source = {s.source_sku_id: s for s in product.skus if s.source_sku_id}
    suggest_cache: dict = {}
    rows = sorted(draft.skus, key=lambda r: (r.sort_order, r.id))
    skus = [serialize_draft_sku(db, product, draft, r, rules, esettings,
                                threshold, suggest_cache, base_images,
                                base_sku_by_source)
            for r in rows]

    main_images = [i for i in product.images if i.image_type == "main"]
    detail_images = [i for i in product.images if i.image_type == "detail"]
    supplier = None
    if product.supplier:
        supplier = {"id": product.supplier.id,
                    "shop_name": product.supplier.shop_name,
                    "company_name": product.supplier.company_name}

    priced = any(s["list_price_cents"] is not None for s in skus)
    source_prices = [s["source_unit_price_cents"] for s in skus]
    suggested = [s["pricing"]["recommended_min_list_price_cents"] for s in skus]
    # 方案图片组优先（v0.2.12 用户口径：英文重做的图传回方案后，
    # 商品库列表缩略图要跟着换；方案里没图才回落底座）
    plan_main_rows = sorted([i for i in draft.images if i.image_type == "main"],
                            key=lambda x: (x.sort_order, x.id))
    plan_main_url = None
    for row in plan_main_rows:
        local = _resolve_image_path(row, base_images)
        if local:
            plan_main_url = f"/files/{local}"
            break
    plan_detail_rows = [i for i in draft.images if i.image_type == "detail"]
    quick_costs = []
    if skus:
        fixed_cost = sum(r.value for r in rules
                         if r.rule_group == "cost" and r.enabled
                         and r.calculation_type == "fixed_amount")
        quick_costs = [(p + fixed_cost) if p is not None else None
                       for p in source_prices]
    total_costs = [s["pricing"]["total_cost_cents"] for s in skus]
    cost_vals = [(t if t is not None else q) for t, q in zip(total_costs, quick_costs)]
    stocks = [s["source_stock"] for s in skus]
    listed = sum(1 for s in skus if s["manual_sale_status"] == "listed")
    tpl = template_for_draft(db, draft)

    return {
        "id": product.id,
        "product_code": product.product_code,
        "category": ({"id": product.category.id, "name": product.category.name}
                     if product.category else None),
        "supplier": supplier,
        # 商品级状态仍是商品自己的（方案管的是「本平台上架」，在 sku_status_summary 里）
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
        # 方案自己的「运费叠加」（按本方案平台的规则取，别再写死 0：
        # 写死会让方案视图的运费列永远显示 +0.00，而总成本里其实算了这一项）
        "shipping_addon_cents": shipping_addon_cents(rules),
        "source_currency": product.source_currency or "CNY",
        "source_video_url": product.source_video_url,
        "sales_text": product.sales_text,
        "sales_count": product.sales_count,
        "local_video_url": (f"/files/{product.local_video_path}"
                            if product.local_video_path else None),
        # 方案模式下「文案」看方案自己的（用户要的就是整表切过去）
        "work_title": draft.title or product.work_title or product.source_title,
        "work_description": draft.description or product.work_description,
        "notes": draft.note,
        "main_image_url": (plan_main_url
                           or (f"/files/{main_images[0].local_path}"
                               if main_images and main_images[0].local_path
                               else None)),
        "main_image_count": len(plan_main_rows) or len(main_images),
        "detail_image_count": len(plan_detail_rows) or len(detail_images),
        "is_priced": priced,
        "is_organized": True,
        "created_at": product.created_at.isoformat() if product.created_at else None,
        "updated_at": product.updated_at.isoformat() if product.updated_at else None,
        "stock_summary": {
            "total_skus": len(skus),
            "min_stock": min([s for s in stocks if s is not None], default=None),
            "unknown_count": sum(1 for s in stocks if s is None),
            "out_count": sum(1 for s in stocks if s == 0),
        },
        "sku_status_summary": {"listed": listed, "total": len(skus)},
        "price_range": {
            "source": _minmax(source_prices),
            "suggested": _minmax(suggested),
            "cost": _minmax(cost_vals),
        },
        "skus": skus,
        # 方案元信息（前端在行里标「本平台 x/y 上架」）
        "plan": {
            "exists": True, "id": draft.id, "platform": draft.platform,
            "label": draft_label(draft, tpl),
            "status": draft.status, "currency": draft.currency,
            "listed_count": listed, "total_count": len(skus),
            "ready_score": draft.ready_score,
            "title": draft.title, "description": draft.description,
        },
    }


def serialize_draft(db: Session, product: Product, draft: PlatformDraft,
                    rules=None, esettings=None) -> dict:
    """单个方案的完整序列化（抽屉里切到某个方案时用）。

    v0.2.9：定价用**本方案自己那套**规则；
    rules / esettings 支持预载，抽屉一次列全部方案时别重复查库。
    """
    base_images = {i.id: i for i in product.images}
    base_sku_by_source = {s.source_sku_id: s for s in product.skus if s.source_sku_id}
    threshold = get_settings_row(db).low_stock_threshold
    if rules is None or esettings is None:
        rules, esettings = rules_for_platform(db, draft.platform)
    suggest_cache: dict = {}
    rows = sorted(draft.skus, key=lambda r: (r.sort_order, r.id))
    skus = [serialize_draft_sku(db, product, draft, r, rules, esettings,
                                threshold, suggest_cache, base_images,
                                base_sku_by_source)
            for r in rows]
    tpl = template_for_draft(db, draft)
    listed_count = sum(1 for r in rows if _is_listed(r))
    return {
        "id": draft.id, "product_id": draft.product_id,
        "platform": draft.platform,
        "platform_label": draft_label(draft, tpl),
        "title": draft.title, "subtitle": draft.subtitle,
        "description": draft.description,
        # 方案级「商品属性 / 包装信息」本地化副本（AI 本地化写；null=未翻译，前端回落底座）
        "attr_table": (json.loads(draft.attr_table_json)
                       if draft.attr_table_json else None),
        "packaging": (json.loads(draft.packaging_json)
                      if draft.packaging_json else None),
        "currency": draft.currency,
        "status": draft.status, "ready_score": draft.ready_score,
        "note": draft.note,
        "skus": skus,
        "images": serialize_draft_images(draft, base_images),
        "listed_count": listed_count,
        "total_count": len(rows),
        # 本方案的「运费叠加」（抽屉里运费列显示第二段数字用；与上面的定价同源）
        "shipping_addon_cents": shipping_addon_cents(rules),
    }


def product_plans(db: Session, product: Product) -> dict:
    """商品的全部平台方案 + 平台定义 + 规格维度（抽屉平台切换器用）。"""
    drafts = db.execute(select(PlatformDraft).where(
        PlatformDraft.product_id == product.id)
        .options(selectinload(PlatformDraft.skus),
                 selectinload(PlatformDraft.images))).scalars().all()
    order = {t.code: t.sort_order for t in list_templates(db)}
    drafts = sorted(drafts, key=lambda d: order.get(d.platform, 999))
    # 每个方案各取自己那套规则（v0.2.9：一个方案一套，与商品无关）
    out_drafts = []
    for d in drafts:
        rules, esettings = rules_for_platform(db, d.platform)
        out_drafts.append(serialize_draft(db, product, d, rules, esettings))
    return {
        "templates": [serialize_template(t) for t in list_templates(db)],
        "drafts": out_drafts,
        "spec_dims": unspec_value_options(product),
        "default_platform": getattr(get_settings_row(db), "default_platform", None)
                            or "xiaohongshu",
        "base_sku_count": len(product.skus),
    }


def unspec_value_options(product: Product) -> list[dict]:
    """基础素材的规格维度与取值（规格文案映射 UI 用）。"""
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


# ---------- 断货联动 ----------

def out_of_stock_row_ids(db: Session, product_id: int) -> dict[int, list[int]]:
    """各方案里「底座该规格已断货」的行（货源监看与断货提示用）。

    注意：方案行的库存是**副本快照**，断货是**源站的事实**，
    所以按底座（ProductSku）当前库存判断，而不是方案行自己的库存。
    """
    base_dead = {s.source_sku_id for s in db.execute(select(ProductSku).where(
        ProductSku.product_id == product_id,
        ProductSku.source_stock == 0)).scalars().all() if s.source_sku_id}
    if not base_dead:
        return {}
    drafts = db.execute(select(PlatformDraft).where(
        PlatformDraft.product_id == product_id)
        .options(selectinload(PlatformDraft.skus))).scalars().all()
    return {d.id: [r.id for r in d.skus if r.base_source_sku_id in base_dead]
            for d in drafts}


def unlist_out_of_stock_all_drafts(db: Session, product_id: int) -> int:
    """一键把「货源断货」的规格在**全部平台方案**里设为不上架（省得每张表点一遍）。"""
    dead = out_of_stock_row_ids(db, product_id)
    dead_ids = {rid for ids in dead.values() for rid in ids}
    if not dead_ids:
        return 0
    rows = db.execute(select(DraftSku).where(DraftSku.id.in_(dead_ids))).scalars().all()
    changed = 0
    for row in rows:
        if (row.manual_sale_status or "unlisted") == "listed":
            row.manual_sale_status = "unlisted"
            changed += 1
    db.commit()
    return changed


def log_source_change(db: Session, product_id: int, change_type: str,
                      before: Optional[str] = None, after: Optional[str] = None,
                      severity: str = "notice", note: Optional[str] = None) -> None:
    from datetime import datetime
    db.add(SourceChangeLog(product_id=product_id, change_type=change_type,
                           before_value=before, after_value=after,
                           severity=severity, note=note,
                           changed_at=datetime.now()))


def sources_for_product(db: Session, product_id: int) -> list[SupplierOffer]:
    return list(db.execute(select(SupplierOffer).where(
        SupplierOffer.product_id == product_id).order_by(
        SupplierOffer.is_primary.desc(), SupplierOffer.id)).scalars().all())

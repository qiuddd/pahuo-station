"""体检与合规检查（V2.1 F16 图片体检 / F17 文案合规 / F18 同款重复 / F19 概览条）。

图片尺寸用纯 Python 读文件头（不引入 Pillow 依赖）；
「含中文」在无 OCR 的前提下按文件名/规格值/来源链接里的中文做**疑似**判定，
界面上会明确标注是疑似、需人工确认，不谎报成图像内容识别。
"""
import hashlib
import re
import struct
from pathlib import Path
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import DATA_DIR
from app.models import (Product, ProductImage, ProductSku, PlatformDraft,
                        SourcePriceHistory)
from app.models.pricing import BASE_PLATFORM
from app.services.product_service import parse_spec

# 广告法极限词 / 违禁词（V2.1 F17）：命中即提示，避免上架后被平台下架
EXTREME_WORDS = [
    "国家级", "世界级", "最高级", "最佳", "最好", "最优", "最强", "最大", "最小",
    "第一", "第一名", "顶级", "极致", "极品", "绝无仅有", "独一无二", "首个", "独家",
    "史上最", "全网最", "全国最", "绝对", "100%", "百分百", "永远", "永不", "永久",
    "最便宜", "最低价", "全网最低", "独家配方", "祖传", "特供", "专用", "包治",
    "疗效", "根治", "药到病除", "纯天然", "无毒无害", "零风险", "稳赚", "包过",
]
# 平台常见的敏感/受限词（提示性，非硬性）
SENSITIVE_WORDS = ["包邮", "秒杀", "清仓", "原单", "高仿", "复刻", "A货"]

_CJK = re.compile(r"[\u4e00-\u9fff]")
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")


def has_cjk(text: Optional[str]) -> bool:
    return bool(text and _CJK.search(text))


def _cjk_chars(text: Optional[str], limit: int = 40) -> str:
    if not text:
        return ""
    found = "".join(sorted(set(_CJK.findall(text))))
    return found[:limit]


# ---------- 图片尺寸（纯 Python 读文件头） ----------

def image_size(path: Path) -> Optional[tuple[int, int]]:
    """读 JPEG/PNG/GIF/WebP 的宽高（读不出返回 None）。"""
    try:
        with path.open("rb") as f:
            head = f.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                w, h = struct.unpack(">II", head[16:24])
                return int(w), int(h)
            if head[:6] in (b"GIF87a", b"GIF89a"):
                w, h = struct.unpack("<HH", head[6:10])
                return int(w), int(h)
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                if head[12:16] == b"VP8X":
                    w = int.from_bytes(head[24:27], "little") + 1
                    h = int.from_bytes(head[27:30], "little") + 1
                    return w, h
                return None
            if head[:2] == b"\xff\xd8":     # JPEG：遍历段找 SOF
                f.seek(2)
                while True:
                    marker = f.read(2)
                    if len(marker) < 2 or marker[0] != 0xFF:
                        return None
                    code = marker[1]
                    if code in (0xD8, 0xD9) or 0xD0 <= code <= 0xD7:
                        continue
                    length_raw = f.read(2)
                    if len(length_raw) < 2:
                        return None
                    seg_len = struct.unpack(">H", length_raw)[0]
                    if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):
                        body = f.read(5)
                        if len(body) < 5:
                            return None
                        h, w = struct.unpack(">HH", body[1:5])
                        return int(w), int(h)
                    f.seek(seg_len - 2, 1)
    except (OSError, struct.error):
        return None
    return None


def file_hash(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


# ---------- F16 图片体检 ----------

MIN_SIDE = 750      # 图片最小边长提示线：低于才算"尺寸不足"（1688 详情图常见 799px 属正常）


def _collect_asset_images(product: Product) -> list[dict]:
    """商品的全部本地图（主图/详情图/规格图），供体检用。"""
    out: list[dict] = []
    for img in sorted(product.images, key=lambda i: (i.image_type, i.sort_order)):
        out.append({"image_type": img.image_type, "local_path": img.local_path,
                    "source_url": img.source_url, "label": img.image_type,
                    "ref": img.id})
    for sku in sorted(product.skus, key=lambda s: s.id):
        spec = parse_spec(sku.work_specification_json) or parse_spec(
            sku.source_specification_json)
        value = spec[0].get("value") if spec else ""
        out.append({"image_type": "spec", "local_path": sku.local_sku_image_path,
                    "source_url": sku.source_sku_image_url,
                    "label": f"规格图（{value}）" if value else "规格图",
                    "spec_value": value, "ref": sku.id,
                    "sku_code": sku.internal_sku_code})
    return out


def image_audit(db: Session, product: Product,
                draft: Optional[PlatformDraft] = None) -> dict:
    """F16：筛出含中文（疑似）/尺寸不足/重复/缺失，海外方案自动标注。"""
    from app.services import draft_service as ds
    tpl = ds.template_for_draft(db, draft) if draft is not None else None
    overseas = bool(tpl and tpl.require_latin_spec)

    items = _collect_asset_images(product)
    issues: list[dict] = []
    seen_hashes: dict[str, dict] = {}
    missing = under = dup = chinese = 0

    for item in items:
        local = item.get("local_path")
        path = (DATA_DIR / local) if local else None
        if path is None or not path.is_file():
            missing += 1
            issues.append({"kind": "missing", "level": "red",
                           "label": item["label"],
                           "detail": "本地文件不存在" if local else "还没有图"})
            continue
        # 重复：内容 hash 相同
        h = file_hash(path)
        if h:
            if h in seen_hashes:
                dup += 1
                issues.append({"kind": "duplicate", "level": "note",
                               "label": item["label"],
                               "detail": f"与「{seen_hashes[h]['label']}」内容完全相同"})
            else:
                seen_hashes[h] = item
        # 尺寸
        size = image_size(path)
        if size is not None:
            w, hgt = size
            if min(w, hgt) < MIN_SIDE:
                under += 1
                issues.append({"kind": "small", "level": "note",
                               "label": item["label"],
                               "detail": f"{w}×{hgt}，建议至少 {MIN_SIDE}px"})
        # 含中文（疑似）：按文件名/规格值/来源链接判定，非图像内容识别。
        # 只在海外方案下提示——国内方案的规格值本来就是中文，查了只是噪音。
        if overseas:
            hint_text = " ".join(filter(None, [
                Path(local).name, item.get("spec_value"), item.get("source_url")]))
            if has_cjk(hint_text):
                chinese += 1
                issues.append({"kind": "chinese_suspect", "level": "note",
                               "label": item["label"],
                               "detail": f"文件名/规格值/链接含中文（{_cjk_chars(hint_text)}）"
                                         "，海外方案请人工确认图上没有中文"})

    return {
        "product_id": product.id, "product_code": product.product_code,
        "overseas": overseas,
        "platform": draft.platform if draft else None,
        "total_images": len(items),
        "counts": {"missing": missing, "small": under,
                   "duplicate": dup, "chinese_suspect": chinese},
        "problems": missing + under + dup + chinese,
        "issues": issues[:200],
        "note": ("「含中文」按文件名/规格值/来源链接中的中文判定为疑似，"
                 "不是图像内容识别，请人工过一眼海外图。"),
    }


# ---------- F17 标题与文案合规检查 ----------

def _scan_words(text: str) -> list[dict]:
    hits = []
    for w in EXTREME_WORDS:
        if w in text:
            hits.append({"word": w, "level": "red", "kind": "extreme"})
    for w in SENSITIVE_WORDS:
        if w in text:
            hits.append({"word": w, "level": "note", "kind": "sensitive"})
    return hits


def text_audit(db: Session, product: Product,
               draft: Optional[PlatformDraft] = None) -> dict:
    """F17：极限词/违禁词检测；海外方案额外检测残留中文。"""
    from app.services import draft_service as ds
    tpl = ds.template_for_draft(db, draft) if draft is not None else None
    overseas = bool(tpl and tpl.require_latin_spec)

    fields: list[tuple[str, Optional[str]]] = []
    if draft is not None:
        fields = [("标题", draft.title), ("副标题/卖点", draft.subtitle),
                  ("详情描述", draft.description)]
        # v0.2.12：规格文案映射已下线，规格值不再进文案体检
        #（AI 重写在 localization_service 有自己的禁用词/规格校验）
    else:
        fields = [("标题", product.work_title or product.source_title),
                  ("描述", product.work_description or product.source_description),
                  ("备注", product.notes)]

    title_max = tpl.title_max if tpl else None
    issues: list[dict] = []
    for name, text in fields:
        if not text:
            continue
        for hit in _scan_words(text):
            issues.append({**hit, "field": name,
                           "detail": f"{name}含「{hit['word']}」"})
        if overseas and has_cjk(text) and name.startswith(("标题", "副标题",
                                                          "详情描述", "规格文案")):
            issues.append({"kind": "cjk_left", "level": "red", "field": name,
                           "detail": f"{name}仍有中文：{_cjk_chars(text)}"})

    title = (draft.title if draft is not None
             else (product.work_title or product.source_title)) or ""
    title_len = len(title)
    too_long = bool(title_max and title_len > title_max)
    if too_long:
        issues.append({"kind": "title_too_long", "level": "red", "field": "标题",
                       "detail": f"标题 {title_len} 字，超出上限 {title_max} 字"})

    return {
        "product_id": product.id, "product_code": product.product_code,
        "overseas": overseas, "platform": draft.platform if draft else None,
        "title_length": title_len, "title_max": title_max,
        "extreme_count": sum(1 for i in issues if i["kind"] == "extreme"),
        "sensitive_count": sum(1 for i in issues if i["kind"] == "sensitive"),
        "cjk_count": sum(1 for i in issues if i["kind"] == "cjk_left"),
        "issues": issues,
        "ok": not issues,
    }


def audit_summary(db: Session, product: Product,
                  drafts: list[PlatformDraft]) -> dict:
    """商品级体检汇总：基础素材 + 每个平台方案（供商品库「缺图」等筛选用）。"""
    base_img = image_audit(db, product, None)
    per_draft = []
    for d in drafts:
        per_draft.append({
            "draft_id": d.id, "platform": d.platform,
            "image": image_audit(db, product, d),
            "text": text_audit(db, product, d),
        })
    return {"image": base_img, "drafts": per_draft,
            "problem_count": base_img["problems"]}


# ---------- F18 同款重复检测 ----------

def _normalize_title(text: Optional[str]) -> str:
    if not text:
        return ""
    t = re.sub(r"[\s\-—_/\\|,，.。!！?？:：;；'\"“”‘’()（）\[\]【】]+", "", text.lower())
    return t


def _title_tokens(text: Optional[str]) -> set[str]:
    """中英混排的粗粒度分词：英文按词、中文按 2-gram（够用且不引依赖）。"""
    norm = _normalize_title(text)
    tokens = set(_LATIN_WORD.findall(norm))
    cjk = "".join(_CJK.findall(norm))
    tokens |= {cjk[i:i + 2] for i in range(max(0, len(cjk) - 1))}
    return tokens


def similar_titles(a: Optional[str], b: Optional[str],
                   threshold: float = 0.72) -> bool:
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb:
        return False
    inter = len(ta & tb)
    return inter / max(1, min(len(ta), len(tb))) >= threshold


def find_duplicate_groups(db: Session, library: Optional[str] = None) -> list[dict]:
    """F18：找出疑似同款（主图内容相同 或 标题高度相似）。"""
    stmt = select(Product).order_by(Product.id)
    if library == "domestic":
        stmt = stmt.where(Product.source_platform == "1688")
    elif library == "overseas":
        stmt = stmt.where(Product.source_platform != "1688")
    products = db.execute(stmt).scalars().all()

    # 主图 hash 分组（内容相同 = 强信号）
    hash_owner: dict[str, list[Product]] = {}
    for p in products:
        mains = [i for i in p.images if i.image_type == "main" and i.local_path]
        if not mains:
            continue
        h = file_hash(DATA_DIR / mains[0].local_path)
        if h:
            hash_owner.setdefault(h, []).append(p)

    groups: list[dict] = []
    seen: set[tuple[int, ...]] = set()
    for h, owners in hash_owner.items():
        if len(owners) < 2:
            continue
        key = tuple(sorted(p.id for p in owners))
        if key in seen:
            continue
        seen.add(key)
        groups.append({
            "reason": "main_image", "reason_label": "主图完全相同",
            "products": [_brief(p) for p in owners],
        })

    # 标题相似（两两比较，商品量级约 100，可接受）
    for i, a in enumerate(products):
        for b in products[i + 1:]:
            key = (a.id, b.id)
            if any(key == tuple(sorted(p["id"] for p in g["products"]))
                   for g in groups):
                continue
            ta = a.work_title or a.source_title
            tb = b.work_title or b.source_title
            if similar_titles(ta, tb):
                if tuple(sorted((a.id, b.id))) in seen:
                    continue
                seen.add(tuple(sorted((a.id, b.id))))
                groups.append({
                    "reason": "title", "reason_label": "标题高度相似",
                    "products": [_brief(a), _brief(b)],
                })
    return groups


def _brief(p: Product) -> dict:
    main = next((i for i in p.images if i.image_type == "main" and i.local_path),
                None)
    return {"id": p.id, "product_code": p.product_code,
            "title": p.work_title or p.source_title,
            "library": "domestic" if p.source_platform == "1688" else "overseas",
            "main_image_url": f"/files/{main.local_path}" if main else None,
            "sku_count": len(p.skus)}


def duplicate_hints(db: Session, urls: list[str]) -> dict[str, str]:
    """导入时提示「疑似已导入」：按来源 ID / 标题相似度给提示（不阻断导入）。"""
    from app.services.import_service import detect_platform, _platform_product_id
    existing = db.execute(select(Product)).scalars().all()
    out: dict[str, str] = {}
    for url in urls:
        platform = detect_platform(url)
        pid = _platform_product_id(platform, url)
        for p in existing:
            if p.source_platform == platform and pid and p.source_product_id == pid:
                out[url] = f"已导入过（{p.product_code}）"
                break
    return out


def duplicate_product_ids(db: Session, library: Optional[str] = None) -> set[int]:
    ids: set[int] = set()
    for g in find_duplicate_groups(db, library):
        ids.update(p["id"] for p in g["products"])
    return ids


# ---------- F19 商品库顶部概览条 ----------

def overview_counts(db: Session, library: Optional[str] = None,
                    platform: Optional[str] = None,
                    ready_threshold: int = 80) -> dict:
    """未就绪数 / 数据陈旧数 / 亏损数 / 缺图数（点击前端跳筛选）。

    口径与商品库筛选保持一致（同一份计算，避免"数字点进去对不上"）。
    """
    from app.services import draft_service as ds
    from app.services.pricing_service import (get_settings_row,
                                              rules_for_platform)
    from app.services.product_service import serialize_for_view

    stmt = select(Product).order_by(Product.id)
    if library == "domestic":
        stmt = stmt.where(Product.source_platform == "1688")
    elif library == "overseas":
        stmt = stmt.where(Product.source_platform != "1688")
    products = db.execute(stmt).scalars().all()
    ids = [p.id for p in products]

    # 顶部「当前方案」切换器的数据源：本库**实际建过**方案的平台
    # （用户口径 2026-09-18：方案全部由用户自己新建，一个都没建时不显示切换按钮）
    tmap = ds.template_map(db)
    order = {code: t.sort_order for code, t in tmap.items()}
    plan_platforms = []
    if ids:
        for code, cnt in db.execute(
                select(PlatformDraft.platform, func.count(PlatformDraft.id))
                .where(PlatformDraft.product_id.in_(ids))
                .group_by(PlatformDraft.platform)).all():
            tpl = tmap.get(code)
            if tpl is None and ds.is_custom_platform(code):
                tpl = tmap.get("custom")
            label = ((ds.custom_name(code) or "自定义")
                     if ds.is_custom_platform(code)
                     else (tpl.label if tpl else code))
            plan_platforms.append({"platform": code, "label": label,
                                   "count": cnt})
        plan_platforms.sort(key=lambda x: (order.get(x["platform"], 999),
                                           x["platform"]))

    if not products:
        return {"total": 0, "not_ready": 0, "stale": 0, "loss": 0,
                "missing_images": 0, "platform": platform,
                "plan_platforms": plan_platforms}

    settings_row = get_settings_row(db)
    # 视图平台（参数覆盖按方案各存一套）：空 = 基础素材视图；就绪度用的平台另外兜底
    view_platform = platform or BASE_PLATFORM
    if not platform:
        platform = getattr(settings_row, "default_platform", None) or "xiaohongshu"
    stale_days = getattr(settings_row, "stale_source_days", 15) or 15
    threshold = settings_row.low_stock_threshold

    # 亏损计数必须与商品库当屏的序列化同源（v0.2.9）：按当前视图平台取那一套规则、
    # 有方案的行按方案数据算，否则会出现「概览说亏 3 个、点进去只有 1 个」
    plan_mode = view_platform != BASE_PLATFORM
    view_rules, esettings = rules_for_platform(db, view_platform)
    plan_map: dict[int, PlatformDraft] = {}
    if plan_mode:
        plan_map = {d.product_id: d for d in db.execute(
            select(PlatformDraft).where(
                PlatformDraft.product_id.in_(ids),
                PlatformDraft.platform == view_platform)
            .options(selectinload(PlatformDraft.skus))).scalars().all()}
        # 2026-09-21 用户口径：方案视图只统计已建该方案的商品（与商品库列表同一口径，
        # 概览条数字=点进去看到的条数；没建方案的商品属于底座，不进本方案的账）
        products = [p for p in products if p.id in plan_map]

    # 各商品的货源刷新时间（ids 已在上面取过）
    hist = db.execute(select(SourcePriceHistory.product_id,
                             SourcePriceHistory.captured_at).where(
        SourcePriceHistory.product_id.in_(ids))).all()
    last_seen: dict[int, object] = {}
    for pid, ts in hist:
        if ts and (pid not in last_seen or ts > last_seen[pid]):
            last_seen[pid] = ts
    from datetime import datetime, timedelta
    cutoff = datetime.now() - timedelta(days=stale_days)

    ready_map = ds.ready_summary(db, products, platform,
                                 ready_threshold=ready_threshold)

    not_ready = stale = loss = missing_images = 0
    for p in products:
        row = ready_map.get(p.id, {})
        # 与商品库「未就绪」筛选（ready_summary.not_ready）完全同一口径
        if row.get("not_ready"):
            not_ready += 1
        ts = last_seen.get(p.id)
        if ts is None or ts < cutoff:
            stale += 1
        # 缺图：主图 / 详情图 / 规格图任一类有缺
        no_main = not any(i.image_type == "main" and i.local_path for i in p.images)
        no_spec = any(not s.local_sku_image_path for s in p.skus)
        if no_main or no_spec or not p.images:
            missing_images += 1
        # 亏损：任一已定价 SKU 利润 < 0（与商品库「亏损」筛选同一份序列化）
        if p.skus:
            serialized = serialize_for_view(
                db, p, plan_mode=plan_mode, plan=plan_map.get(p.id),
                platform=view_platform,
                plan_rules=view_rules,
                esettings=esettings, threshold=threshold)
            if any(s["pricing"]["profit_cents"] is not None
                   and s["pricing"]["profit_cents"] < 0
                   for s in serialized["skus"]):
                loss += 1

    return {"total": len(products), "not_ready": not_ready, "stale": stale,
            "loss": loss, "missing_images": missing_images,
            "platform": platform, "stale_days": stale_days,
            "ready_threshold": ready_threshold,
            "plan_platforms": plan_platforms}

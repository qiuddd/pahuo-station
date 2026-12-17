"""素材包导出 / 批量传回 / 清空上传服务（V2.1 §7：F4 导出 / F5 传回 / F6 清空上传 / F14 上架包）。

归位规则按类型区分（V2.1 §7 修正的核心）：
  主图    main-NN.jpg          自由增减，按文件名自然排序重建顺序，少了不提示
  详情图  detail-NN.jpg        自由增减，同上
  规格图  spec-{规格值}.jpg     按规格值一一对应、必须齐；缺哪个警告并列出规格名（不阻断）
  视频    video-NN.mp4         0~1 个，直接替换

**净化规则导出与传回必须用同一套**（V2.1 红线）：都走 sanitize_spec_value()，
否则「黑色/带帽」导出成 spec-黑色_带帽.jpg 后传回会匹配不上。
"""
import io
import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import DATA_DIR, PRODUCTS_DIR, TRASH_DIR
from app.logging_setup import init_logging
from app.models import (AppSettings, AssetBackup, AssetImportBatch, DraftImage,
                        PlatformDraft, Product, ProductImage, ProductSku)
from app.services.draft_service import draft_image_for_sku, localized_spec
from app.services.product_service import parse_spec

logger = init_logging()

SPEC_NAME_MAX = 50           # 规格值截断上限（V2.1 §7）
ASSET_TRASH_DIR = TRASH_DIR / "assets"
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")
VIDEO_EXTS = (".mp4", ".mov", ".webm", ".avi", ".mkv")

_ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


# ---------- 命名规则（导出与传回共用） ----------

def sanitize_spec_value(value: str) -> str:
    """规格值 → 文件名安全片段。

    例：「黑色/带帽」→「黑色_带帽」。Windows 非法字符替换为下划线，
    首尾的点和空格去掉（Windows 不允许文件名以点/空格结尾），
    超长按 SPEC_NAME_MAX 截断。**导出与传回必须都调用本函数**。
    """
    s = (value or "").strip()
    s = _ILLEGAL.sub("_", s)
    s = s.strip(". ")
    if len(s) > SPEC_NAME_MAX:
        s = s[:SPEC_NAME_MAX]
    return s or "未命名"


def sanitize_dir_name(name: str) -> str:
    s = _ILLEGAL.sub("_", (name or "").strip()).strip(". ")
    return (s[:60] or "未命名")


def spec_image_name(value: str, ext: str = ".jpg") -> str:
    return f"spec-{sanitize_spec_value(value)}{ext}"


def main_image_name(seq: int, ext: str = ".jpg") -> str:
    return f"main-{seq:02d}{ext}"


def detail_image_name(seq: int, ext: str = ".jpg") -> str:
    return f"detail-{seq:02d}{ext}"


def _kind_of_file(name: str) -> Optional[str]:
    low = name.lower()
    if low.startswith("main-"):
        return "main"
    if low.startswith("detail-"):
        return "detail"
    if low.startswith("spec-"):
        return "spec"
    if low.startswith("video-"):
        return "video"
    return None


def _natural_key(name: str):
    """按文件名里的数字自然排序（main-2 排在 main-10 前面）。"""
    return [int(t) if t.isdigit() else t.lower()
            for t in re.split(r"(\d+)", name)]


def _product_lib(product: Product) -> str:
    return "domestic" if product.source_platform == "1688" else "overseas"


def product_dir(product: Product) -> Path:
    return PRODUCTS_DIR / _product_lib(product) / product.product_code


def platform_dir(product: Product, draft: PlatformDraft) -> Path:
    """方案专属图的落盘目录：data/products/{库}/{货号}/platform/{平台}/（V2.1 §5）。"""
    return product_dir(product) / "platform" / draft.platform


def _spec_value_of(row) -> str:
    """规格行的第一个规格值（基础 SKU 行与方案行通用）。"""
    spec = parse_spec(row.work_specification_json) or parse_spec(
        row.source_specification_json)
    return (spec[0].get("value") if spec else "") or ""


def _spec_value_of_source(row) -> str:
    """规格行的**源采集**规格值（不取工作稿——翻译后工作稿是外文，
    而规格图行 / 底座 SKU 挂的还是源值）。"""
    spec = parse_spec(row.source_specification_json)
    return (spec[0].get("value") if spec else "") or ""


def _draft_value_map(draft) -> dict[str, str]:
    """规格值归一表：{行出现过的任意值（源值/现值）→ 方案当前值}。

    翻译把方案行的规格值改成了外文，而规格图行 / 底座 SKU 还挂着中文源值；
    导出/传回按方案当前值匹配，历史值必须归一回来，否则规格图会被当成
    孤儿过滤掉（2026-09-23 用户实测：翻译后规格图导出 0 张）。
    """
    m: dict[str, str] = {}
    for r in draft.skus:
        src = _spec_value_of_source(r)
        work = _spec_value_of(r)
        cur = work or src
        if src:
            m.setdefault(src, cur)
        if work:
            m.setdefault(work, cur)
    return m


def _norm_spec_value(vmap: dict[str, str], value: str) -> str:
    """历史规格值 → 方案当前值（表里没有就原样返回）。"""
    return vmap.get(value or "", value or "")


def _spec_value_of_sku(sku: ProductSku) -> str:
    return _spec_value_of(sku)


def _rel(path: Path) -> str:
    return str(path.relative_to(DATA_DIR)).replace("\\", "/")


# ---------- 素材来源（基础素材 / 某个平台方案） ----------

def asset_items(db: Session, product: Product,
                draft: Optional[PlatformDraft]) -> dict:
    """收集某目标的素材清单：{main: [...], detail: [...], spec: [...], video: [...]}。

    每项含 name（导出文件名）、abs（绝对路径）、spec_value（规格图用）、
    ref（基础素材：ProductImage id / sku id；方案：DraftImage id）。
    """
    out: dict[str, list[dict]] = {"main": [], "detail": [], "spec": [], "video": []}
    if draft is None:
        imgs = db.execute(select(ProductImage).where(
            ProductImage.product_id == product.id).order_by(
            ProductImage.image_type, ProductImage.sort_order, ProductImage.id)
        ).scalars().all()
        counters = {"main": 0, "detail": 0}
        for img in imgs:
            if img.image_type not in ("main", "detail") or not img.local_path:
                continue
            counters[img.image_type] += 1
            abs_path = DATA_DIR / img.local_path
            ext = abs_path.suffix or ".jpg"
            name = (main_image_name if img.image_type == "main"
                    else detail_image_name)(counters[img.image_type], ext)
            out[img.image_type].append({
                "name": name, "abs": abs_path, "ref": ("image", img.id),
                "local_path": img.local_path})
        # 规格图：以 SKU 的规格图为准，文件名按规格值（导出与传回同一套净化）
        seen_values: dict[str, int] = {}
        for sku in sorted(product.skus, key=lambda s: s.id):
            if not sku.local_sku_image_path:
                continue
            value = _spec_value_of_sku(sku)
            key = sanitize_spec_value(value)
            seen_values[key] = seen_values.get(key, 0) + 1
            suffix = f"-{seen_values[key]}" if seen_values[key] > 1 else ""
            path = DATA_DIR / sku.local_sku_image_path
            out["spec"].append({
                "name": f"spec-{key}{suffix}{path.suffix or '.jpg'}",
                "abs": path, "spec_value": value, "ref": ("sku", sku.id),
                "local_path": sku.local_sku_image_path})
        if product.local_video_path:
            path = DATA_DIR / product.local_video_path
            out["video"].append({
                "name": f"video-01{path.suffix or '.mp4'}", "abs": path,
                "ref": ("product_video", product.id),
                "local_path": product.local_video_path})
    else:
        base_images = {i.id: i for i in product.images}
        # 方案现存行的规格值集合（v0.2.12 用户口径：方案里删掉的规格，
        # 它的规格图不该再出现在素材包里——图片组里遗留的孤儿记录直接跳过）
        plan_values = {v for v in (_spec_value_of(r) for r in draft.skus) if v}
        vmap = _draft_value_map(draft)
        counters = {"main": 0, "detail": 0, "video": 0}
        for row in sorted(draft.images,
                          key=lambda x: (x.image_type, x.sort_order, x.id)):
            if row.image_type == "video":
                path = DATA_DIR / row.local_path if row.local_path else None
                counters["video"] += 1
                if path:
                    out["video"].append({
                        "name": f"video-{counters['video']:02d}{path.suffix or '.mp4'}",
                        "abs": path, "ref": ("draft_image", row.id),
                        "local_path": row.local_path})
                continue
            local = row.local_path
            if not local and row.image_id and row.image_id in base_images:
                local = base_images[row.image_id].local_path
            if not local:
                continue
            path = DATA_DIR / local
            if row.image_type == "spec":
                # 图片行挂的可能是翻译前的旧值（如中文源值），先归一到方案当前值
                value = _norm_spec_value(vmap, row.spec_value or "")
                if value not in plan_values:
                    continue          # 规格行已删，孤儿规格图不出包
                out["spec"].append({
                    "name": spec_image_name(value,
                                            path.suffix or ".jpg"),
                    "abs": path, "spec_value": value,
                    "ref": ("draft_image", row.id), "local_path": local,
                    "own": bool(row.local_path)})
            elif row.image_type in ("main", "detail"):
                counters[row.image_type] += 1
                name = (main_image_name if row.image_type == "main"
                        else detail_image_name)(counters[row.image_type],
                                                path.suffix or ".jpg")
                out[row.image_type].append({
                    "name": name, "abs": path, "ref": ("draft_image", row.id),
                    "local_path": local, "own": bool(row.local_path)})
        # 方案里没有规格图记录的现存规格 → 回落底座对应 SKU 的规格图
        #（「从基础素材同步」新增的行也能导出；与主图/详情图的回落同一思路）
        have = {i.get("spec_value") for i in out["spec"]}
        for sku in sorted(product.skus, key=lambda s: s.id):
            # 底座 SKU 是中文源值，翻译过的方案要归一到方案当前值再匹配
            value = _norm_spec_value(vmap, _spec_value_of_sku(sku))
            if not value or value not in plan_values or value in have:
                continue
            if not sku.local_sku_image_path:
                continue
            path = DATA_DIR / sku.local_sku_image_path
            if not path.is_file():
                continue
            out["spec"].append({
                "name": spec_image_name(value, path.suffix or ".jpg"),
                "abs": path, "spec_value": value,
                "ref": ("sku", sku.id), "local_path": sku.local_sku_image_path,
                "own": False})
    return out


# ---------- F4 导出素材包 ----------

def _info_txt(db: Session, product: Product, items: dict,
              draft: Optional[PlatformDraft]) -> str:
    lines: list[str] = []
    lines.append(f"货号：{product.product_code}")
    title = (draft.title if draft else None) or product.work_title or product.source_title or ""
    lines.append(f"标题：{title}")
    if draft is not None:
        lines.append(f"平台方案：{draft.platform}")
        if draft.subtitle:
            lines.append(f"副标题/卖点：{draft.subtitle}")
    lines.append(f"来源链接：{product.source_url or '—'}")
    if product.source_shipping_fee_cents is not None:
        lines.append(f"运费：¥{product.source_shipping_fee_cents / 100:.2f}")
    lines.append("")
    lines.append("规格清单（SKU）：")
    for sku in sorted(product.skus, key=lambda s: s.id):
        spec = parse_spec(sku.work_specification_json) or parse_spec(
            sku.source_specification_json)
        spec_txt = " / ".join(f"{i['name']}：{i['value']}" for i in spec) or "—"
        price = sku.source_unit_price_cents
        price_txt = f"¥{price / 100:.2f}" if price is not None else "待确认"
        lines.append(f"  {sku.internal_sku_code}  {spec_txt}  货源价 {price_txt}")
    lines.append("")
    lines.append("规格图对照表（改图时请保持左侧文件名不变，否则传回无法自动归位）：")
    for item in items["spec"]:
        value = item.get("spec_value") or ""
        lines.append(f"  {item['name']}  ←  规格值：{value}")
    lines.append("")
    lines.append("命名规则：")
    lines.append("  主图   main-01.jpg main-02.jpg …   数量自由增减，按文件名排序")
    lines.append("  详情图 detail-01.jpg …            数量自由增减")
    lines.append("  规格图 spec-规格值.jpg            数量必须齐（缺哪个会提示）")
    lines.append("  视频   video-01.mp4               0~1 个")
    lines.append("")
    lines.append("改图建议：只改图片内容，别改文件名（除非删除）。要调顺序就改文件名前面的数字。")
    return "\n".join(lines) + "\n"


def _package_zip(items: dict, info_txt: str,
                 root_name: str, extra: Optional[dict[str, str]] = None) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        folders = [("01-主图", "main"), ("02-详情图", "detail"),
                   ("03-规格图", "spec"), ("04-视频", "video")]
        for folder, kind in folders:
            for item in items[kind]:
                abs_path: Path = item["abs"]
                if not abs_path.is_file():
                    continue
                arc = f"{root_name}/{folder}/{item['name']}"
                zf.write(abs_path, arcname=arc)
        zf.writestr(f"{root_name}/商品信息.txt", info_txt)
        for name, content in (extra or {}).items():
            zf.writestr(f"{root_name}/{name}", content)
    buf.seek(0)
    return buf


def build_asset_package(db: Session, product: Product,
                        draft: Optional[PlatformDraft] = None
                        ) -> tuple[io.BytesIO, str]:
    """F4：按「序号-类型」目录结构导出素材包，含商品信息.txt。"""
    items = asset_items(db, product, draft)
    title = (draft.title if draft else None) or product.work_title \
        or product.source_title or ""
    root = f"{product.product_code}-{sanitize_dir_name(title)}"
    if draft is not None:
        root = f"{root}-{draft.platform}"
    info = _info_txt(db, product, items, draft)
    buf = _package_zip(items, info, root)
    return buf, f"{root}-素材包.zip"


def build_asset_package_batch(db: Session, products: list[Product],
                              draft_platform: Optional[str] = None
                              ) -> tuple[io.BytesIO, str]:
    """F4：批量导出多个商品的素材包（打成一个 zip）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for product in products:
            draft = None
            if draft_platform:
                draft = db.execute(select(PlatformDraft).where(
                    PlatformDraft.product_id == product.id,
                    PlatformDraft.platform == draft_platform)).scalars().first()
            items = asset_items(db, product, draft)
            title = (draft.title if draft else None) or product.work_title \
                or product.source_title or ""
            root = f"{product.product_code}-{sanitize_dir_name(title)}"
            if draft is not None:
                root = f"{root}-{draft.platform}"
            info = _info_txt(db, product, items, draft)
            folders = [("01-主图", "main"), ("02-详情图", "detail"),
                       ("03-规格图", "spec"), ("04-视频", "video")]
            for folder, kind in folders:
                for item in items[kind]:
                    if item["abs"].is_file():
                        zf.write(item["abs"], arcname=f"{root}/{folder}/{item['name']}")
            zf.writestr(f"{root}/商品信息.txt", info)
    buf.seek(0)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    return buf, f"素材包-{len(products)}个商品-{stamp}.zip"


def copy_asset_package(db: Session, product: Product,
                       draft: Optional[PlatformDraft], dest: Path,
                       include_video: bool = True) -> dict:
    """把素材**直接复制**到本地目录（v0.2.12 用户口径：文件本来就在本机磁盘上，
    没必要打包成 zip 再让浏览器下载一遍）。

    目录结构与旧 zip 一致（01-主图 / 02-详情图 / 03-规格图 / 04-视频），
    不带商品信息.txt；目标目录里这四个受管子目录先清后拷（防止上次导出的
    旧文件混进下一次传回），目录里的其他用户文件一律不动。
    """
    items = asset_items(db, product, draft)
    groups = [("01-主图", "main"), ("02-详情图", "detail"), ("03-规格图", "spec")]
    if include_video:
        groups.append(("04-视频", "video"))
    copied = 0
    for folder, kind in groups:
        target = dest / folder
        if target.is_dir():
            for leftover in target.iterdir():
                if leftover.is_file():
                    leftover.unlink()
        target.mkdir(parents=True, exist_ok=True)
        for item in items[kind]:
            if item["abs"].is_file():
                shutil.copy2(item["abs"], target / item["name"])
                copied += 1
    return {"copied": copied, "dest": str(dest)}


def copy_asset_package_batch(db: Session, products: list[Product],
                             draft_platform: Optional[str], root: Path,
                             include_video: bool = False) -> dict:
    """批量复制：root 下每个商品一个子目录「货号-平台」，与批量传回的
    货号匹配规则一致。指定了方案平台但没建方案的商品跳过（不导底座冒充）。"""
    total = 0
    done: list[dict] = []
    skipped: list[str] = []
    for product in products:
        draft = None
        if draft_platform:
            draft = db.execute(select(PlatformDraft).where(
                PlatformDraft.product_id == product.id,
                PlatformDraft.platform == draft_platform)).scalars().first()
            if draft is None:
                skipped.append(product.product_code)
                continue
        sub = root / f"{product.product_code}-{draft.platform if draft else 'base'}"
        r = copy_asset_package(db, product, draft, sub, include_video)
        total += r["copied"]
        done.append({"product_code": product.product_code,
                     "copied": r["copied"], "folder": sub.name})
    return {"copied": total, "products": done, "skipped": skipped}


# ---------- F5 批量传回 ----------

def _scan_folder(folder: Path) -> dict:
    """扫描素材包目录，按文件名归类（支持多一层子目录）。"""
    found: dict[str, list[Path]] = {"main": [], "detail": [], "spec": [], "video": []}
    if not folder.is_dir():
        raise ValueError(f"目录不存在：{folder}")
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        kind = _kind_of_file(path.name)
        if kind:
            found[kind].append(path)
    for kind in found:
        found[kind].sort(key=lambda p: _natural_key(p.name))
    return found


def _match_spec_files(product: Product, spec_files: list[Path],
                      values: Optional[list[str]] = None,
                      alias: Optional[dict[str, str]] = None
                      ) -> tuple[dict, list[str]]:
    """规格图按规格值匹配：返回（{规格值: 文件}，缺失的规格值列表）。

    values=None 以基础素材全部 SKU 的规格值为准；传入方案现存行的值列表时
    只认这些值——方案里删掉的规格，包里多出的规格图文件会被忽略，
    而不是写回孤儿记录（v0.2.12 用户口径）。
    alias = {净化后的旧文件名片段: 净化后的当前片段}，容忍翻译改值后
    目录里还留着旧命名文件（如 spec-红色六爪球.jpg ↔ spec-Red Six-Claw Ball.jpg）。
    """
    by_key: dict[str, Path] = {}
    for path in spec_files:
        stem = path.stem[len("spec-"):]
        by_key[stem] = path
    if values is None:
        values = [_spec_value_of_sku(s) for s in sorted(product.skus,
                                                        key=lambda s: s.id)]
    seen: set[str] = set()
    uniq: list[str] = []
    for v in values:
        if v and v not in seen:
            seen.add(v)
            uniq.append(v)
    matched: dict[str, Path] = {}
    missing: list[str] = []
    used: set[str] = set()
    for value in uniq:
        key = sanitize_spec_value(value)
        hit = by_key.get(key)
        if hit is None and alias:
            hit = by_key.get(alias.get(key, ""))
        if hit is None:
            # 容忍带序号后缀的重复规格值（spec-黑色-2.jpg）
            for k, v in by_key.items():
                if k.startswith(key) and k not in used:
                    hit = v
                    break
        if hit is None:
            if value not in missing:
                missing.append(value)
            continue
        used.add(hit.stem[len("spec-"):])
        matched[value] = hit
    return matched, missing


def _draft_spec_match_ctx(draft) -> tuple[Optional[list[str]],
                                          Optional[dict[str, str]]]:
    """方案目标的规格图匹配上下文：(现值列表, 旧命名别名表)。

    base 目标返回 (None, None)，_match_spec_files 以底座全部规格值为准。
    """
    if draft is None:
        return None, None
    values = [v for v in (_spec_value_of(r) for r in draft.skus) if v]
    vmap = _draft_value_map(draft)
    # 查找方向：拿**当前值**的净化名找**旧值**命名的文件（目录里可能是旧导出的包）
    alias = {sanitize_spec_value(cur): sanitize_spec_value(src)
             for src, cur in vmap.items() if cur and src != cur}
    return values, (alias or None)


def preview_import(db: Session, product: Product, folder: str, target: str,
                   draft: Optional[PlatformDraft]) -> dict:
    """传回前预览：影响 N 个商品 / 各类图 M 张 / 规格图缺失项（V2.1 §7 安全机制）。"""
    found = _scan_folder(Path(folder))
    # 方案目标只认方案现存行的规格值（删过的规格，包里多出的文件直接忽略）
    spec_values, spec_alias = _draft_spec_match_ctx(draft)
    _, missing = _match_spec_files(product, found["spec"], spec_values,
                                   spec_alias)
    main_count = len([p for p in found["main"] if p.suffix.lower() in IMAGE_EXTS])
    detail_count = len([p for p in found["detail"] if p.suffix.lower() in IMAGE_EXTS])
    spec_count = len(found["spec"])
    video_count = len([p for p in found["video"] if p.suffix.lower() in VIDEO_EXTS])
    return {
        "product_code": product.product_code,
        "target": target,
        "main": main_count, "detail": detail_count,
        "spec": spec_count, "video": video_count,
        "total": main_count + detail_count + spec_count + video_count,
        "missing_spec_values": missing,
        "warnings": ([f"规格图缺失 {len(missing)} 个规格："
                      + "、".join(missing[:8])] if missing else []),
        "ok": main_count + detail_count + spec_count + video_count > 0,
    }


def _snapshot_before_import(db: Session, product: Product,
                            draft: Optional[PlatformDraft]) -> str:
    """记录传回前的原图清单（供「撤销本次导入」精确还原）。"""
    if draft is None:
        images = [{"image_type": i.image_type, "source_url": i.source_url,
                   "local_path": i.local_path, "sort_order": i.sort_order,
                   "file_hash": i.file_hash}
                  for i in db.execute(select(ProductImage).where(
                      ProductImage.product_id == product.id)).scalars().all()]
        skus = {str(s.id): s.local_sku_image_path for s in product.skus}
        return json.dumps({"kind": "base", "images": images, "skus": skus,
                           "video": product.local_video_path},
                          ensure_ascii=False)
    rows = [{"image_type": r.image_type, "image_id": r.image_id,
             "local_path": r.local_path, "spec_value": r.spec_value,
             "sort_order": r.sort_order} for r in draft.images]
    return json.dumps({"kind": "draft", "images": rows}, ensure_ascii=False)


def _trash_file(path: Path, batch_id: str) -> Optional[str]:
    """原图不物理删除，移到 data/trash/assets/{批次}/，返回记录用的相对路径。"""
    if not path.is_file():
        return None
    target_dir = ASSET_TRASH_DIR / batch_id
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / path.name
    i = 1
    while target.exists():
        target = target_dir / f"{path.stem}-{i}{path.suffix}"
        i += 1
    shutil.move(str(path), str(target))
    return _rel(target)


def import_asset_folder(db: Session, product: Product, folder: str, target: str,
                        draft: Optional[PlatformDraft] = None) -> dict:
    """F5：把素材包目录传回并在本地归位。

    主图/详情图：按文件名自然排序重建顺序（数量自由增减，少了不提示）；
    规格图：按规格值匹配（缺失只警告不阻断）；视频：0~1 个直接替换。
    """
    src_dir = Path(folder)
    found = _scan_folder(src_dir)
    # 方案目标只认方案现存行的规格值（v0.2.12：删过的规格，包里多出的
    # spec-xxx 文件会被忽略，而不是写回孤儿记录）
    spec_values, spec_alias = _draft_spec_match_ctx(draft)
    matched_spec, missing = _match_spec_files(product, found["spec"],
                                              spec_values, spec_alias)
    vmap = _draft_value_map(draft) if draft is not None else {}
    # uuid 后缀：秒级时间戳在「同一秒传回同一商品两次」时会撞唯一约束
    batch_id = (f"{datetime.now():%Y%m%d%H%M%S}-"
                f"{product.product_code}-{uuid4().hex[:6]}")
    snapshot = _snapshot_before_import(db, product, draft)
    batch = AssetImportBatch(batch_id=batch_id, product_id=product.id,
                             draft_id=draft.id if draft else None,
                             target=target, snapshot_json=snapshot)
    db.add(batch)
    moved = 0

    if target == "base":
        # 主图 / 详情图：只保留「传回来的那些」，其余原图进回收站
        for image_type, files in (("main", found["main"]), ("detail", found["detail"])):
            files = [f for f in files if f.suffix.lower() in IMAGE_EXTS]
            if not files:
                continue          # 该类没传 → 保持原样（不误删）
            old = db.execute(select(ProductImage).where(
                ProductImage.product_id == product.id,
                ProductImage.image_type == image_type)).scalars().all()
            for img in old:
                if img.local_path:
                    trashed = _trash_file(DATA_DIR / img.local_path, batch_id)
                    if trashed:
                        db.add(AssetBackup(
                            batch_id=batch_id, product_id=product.id,
                            draft_id=None, image_type=image_type,
                            original_local_path=img.local_path))
                        moved += 1
                db.delete(img)
            directory = product_dir(product) / image_type
            directory.mkdir(parents=True, exist_ok=True)
            # 目录里旧文件也清掉，避免残留与序号重复
            for leftover in directory.iterdir():
                if leftover.is_file():
                    _trash_file(leftover, batch_id)
            for seq, src in enumerate(files, start=1):
                ext = src.suffix or ".jpg"
                dest = directory / f"{seq:03d}{ext}"
                shutil.copy2(src, dest)
                db.add(ProductImage(
                    product_id=product.id, image_type=image_type,
                    source_url=None, local_path=_rel(dest), sort_order=seq))
        # 视频
        videos = [f for f in found["video"] if f.suffix.lower() in VIDEO_EXTS]
        if videos:
            directory = product_dir(product) / "video"
            directory.mkdir(parents=True, exist_ok=True)
            for leftover in directory.iterdir():
                if leftover.is_file():
                    _trash_file(leftover, batch_id)
            dest = directory / f"video{videos[0].suffix}"
            shutil.copy2(videos[0], dest)
            if product.local_video_path and product.local_video_path != _rel(dest):
                moved += 1
            product.local_video_path = _rel(dest)
        # 规格图：按规格值写回 SKU
        sku_by_value = {}
        for sku in product.skus:
            value = _spec_value_of_sku(sku)
            if value:
                sku_by_value.setdefault(value, []).append(sku)
        for value, src in matched_spec.items():
            for sku in sku_by_value.get(value, []):
                directory = product_dir(product) / "sku"
                directory.mkdir(parents=True, exist_ok=True)
                dest = directory / f"{sku.internal_sku_code}{src.suffix or '.jpg'}"
                if sku.local_sku_image_path:
                    old_path = DATA_DIR / sku.local_sku_image_path
                    # 规格图是**原地覆盖**（目标路径就是原来那张图）：即使路径相同也要先把
                    # 原图移进回收站并登记，否则「撤销本次导入」还原不了规格图（2026-09-20 修）
                    trashed = _trash_file(old_path, batch_id)
                    if trashed:
                        db.add(AssetBackup(
                            batch_id=batch_id, product_id=product.id,
                            draft_id=None, image_type="spec",
                            original_local_path=sku.local_sku_image_path))
                        moved += 1
                shutil.copy2(src, dest)
                sku.local_sku_image_path = _rel(dest)
    else:
        if draft is None:
            raise ValueError("传回到平台方案时必须指定 draft_id")
        # 方案图片组：只改本方案记录，基础素材与其他平台完全不动（V2.1 红线）
        own_dir = platform_dir(product, draft)
        own_dir.mkdir(parents=True, exist_ok=True)
        for image_type, files in (("main", found["main"]), ("detail", found["detail"])):
            files = [f for f in files if f.suffix.lower() in IMAGE_EXTS]
            if not files:
                continue
            old = [r for r in draft.images if r.image_type == image_type]
            for row in old:
                if row.local_path:
                    db.add(AssetBackup(
                        batch_id=batch_id, product_id=product.id,
                        draft_id=draft.id, image_type=image_type,
                        original_local_path=row.local_path))
                db.delete(row)
            db.flush()
            for seq, src in enumerate(files, start=1):
                ext = src.suffix or ".jpg"
                dest = own_dir / f"{image_type}-{seq:03d}{ext}"
                shutil.copy2(src, dest)
                db.add(DraftImage(draft_id=draft.id, image_type=image_type,
                                  local_path=_rel(dest), sort_order=seq * 10))
        videos = [f for f in found["video"] if f.suffix.lower() in VIDEO_EXTS]
        if videos:
            for row in [r for r in draft.images if r.image_type == "video"]:
                db.delete(row)
            db.flush()
            dest = own_dir / f"video{videos[0].suffix}"
            shutil.copy2(videos[0], dest)
            db.add(DraftImage(draft_id=draft.id, image_type="video",
                              local_path=_rel(dest), sort_order=10))
        for value, src in matched_spec.items():
            # 旧行按**归一后**的值比对：翻译改值前登记的中文旧值行也要删掉，
            # 否则与新建的现值行并存（导出/显示都出重复）
            old = [r for r in draft.images
                   if r.image_type == "spec"
                   and _norm_spec_value(vmap, r.spec_value or "") == value]
            for row in old:
                if row.local_path:
                    db.add(AssetBackup(
                        batch_id=batch_id, product_id=product.id,
                        draft_id=draft.id, image_type="spec",
                        original_local_path=row.local_path))
                db.delete(row)
            db.flush()
            dest = own_dir / f"spec-{sanitize_spec_value(value)}{src.suffix or '.jpg'}"
            shutil.copy2(src, dest)
            db.add(DraftImage(draft_id=draft.id, image_type="spec",
                              spec_value=value, local_path=_rel(dest),
                              sort_order=10))
        # 孤儿清理（v0.2.12）：方案里已删规格遗留的规格图记录一并移除，
        # 让图片组与方案现存行保持一致（own 图先登记备份，可撤销）
        plan_values_set = set(spec_values or [])
        for row in [r for r in draft.images
                    if r.image_type == "spec"
                    and _norm_spec_value(vmap, r.spec_value or "")
                    not in plan_values_set]:
            if row.local_path:
                db.add(AssetBackup(
                    batch_id=batch_id, product_id=product.id,
                    draft_id=draft.id, image_type="spec",
                    original_local_path=row.local_path))
            db.delete(row)

    db.commit()
    return {
        "batch_id": batch_id,
        "target": target,
        "imported": {"main": len(found["main"]), "detail": len(found["detail"]),
                     "spec": len(matched_spec), "video": len(found["video"])},
        "missing_spec_values": missing,
        "trashed": moved,
        "messages": ([f"规格图缺失 {len(missing)} 个规格："
                      + "、".join(missing[:8]) + "（其他图已传回）"]
                     if missing else []),
    }


def import_asset_batch(db: Session, root: str, target: str,
                       draft: Optional[PlatformDraft] = None,
                       platform: Optional[str] = None,
                       library: Optional[str] = None) -> dict:
    """F5：选总目录、扫描子目录、按货号匹配商品，一次性全部归位。

    platform 给定时（库页工具栏「传回素材」，v0.2.12）：每个匹配商品用**它自己的**
    该平台方案归位，没建方案的商品跳过（绝不落底座冒充）；library 用于把
    非本库的货号也跳过（如国内库视图里混进的海外商品目录）。
    """
    root_dir = Path(root)
    if not root_dir.is_dir():
        raise ValueError(f"目录不存在：{root}")
    results = []
    skipped: list[str] = []
    matched_products = 0
    for sub in sorted(root_dir.iterdir()):
        if not sub.is_dir():
            continue
        code = sub.name.split("-", 1)[0].strip()
        if not code:
            continue
        product = db.execute(select(Product).where(
            Product.product_code == code)).scalars().first()
        if product is None:
            results.append({"folder": sub.name, "product_code": code,
                            "matched": False, "message": "没有匹配的货号"})
            continue
        if library == "domestic" and product.source_platform != "1688":
            skipped.append(code)
            continue
        if library == "overseas" and product.source_platform == "1688":
            skipped.append(code)
            continue
        sub_draft = draft
        single_target = target
        if platform is not None:
            sub_draft = db.execute(select(PlatformDraft).where(
                PlatformDraft.product_id == product.id,
                PlatformDraft.platform == platform)).scalars().first()
            if sub_draft is None:
                skipped.append(code)
                results.append({"folder": sub.name, "product_code": code,
                                "matched": True, "skipped": True,
                                "message": f"该商品没有 {platform} 方案，已跳过"})
                continue
            single_target = "draft"
        elif draft is not None and draft.product_id != product.id:
            sub_draft = db.execute(select(PlatformDraft).where(
                PlatformDraft.product_id == product.id,
                PlatformDraft.platform == draft.platform)).scalars().first()
            single_target = "draft" if sub_draft is not None else "base"
        try:
            res = import_asset_folder(db, product, str(sub), single_target, sub_draft)
            matched_products += 1
            results.append({"folder": sub.name, "product_code": code,
                            "matched": True, "imported": res["imported"],
                            "missing_spec_values": res["missing_spec_values"],
                            "messages": res["messages"]})
        except Exception as e:  # noqa: BLE001 — 单个商品失败不影响其他商品
            logger.exception("批量传回失败：%s", sub)
            results.append({"folder": sub.name, "product_code": code,
                            "matched": True, "error": str(e)})
    return {"matched_products": matched_products, "skipped": skipped,
            "total_folders": len(results), "results": results}


def undo_import(db: Session, batch_id: str) -> dict:
    """F5：撤销本次导入（保留最近一次）。按快照还原图片清单与规格图指向。"""
    batch = db.execute(select(AssetImportBatch).where(
        AssetImportBatch.batch_id == batch_id)).scalars().first()
    if batch is None:
        raise ValueError("找不到这次导入的记录")
    if batch.undone_at is not None:
        raise ValueError("这次导入已经撤销过了")
    snapshot = json.loads(batch.snapshot_json or "{}")
    product = db.get(Product, batch.product_id)
    if product is None:
        raise ValueError("商品已不存在")
    draft = db.get(PlatformDraft, batch.draft_id) if batch.draft_id else None

    if snapshot.get("kind") == "base":
        for img in db.execute(select(ProductImage).where(
                ProductImage.product_id == product.id)).scalars().all():
            db.delete(img)
        db.flush()
        for row in snapshot.get("images") or []:
            db.add(ProductImage(
                product_id=product.id, image_type=row["image_type"],
                source_url=row.get("source_url"), local_path=row.get("local_path"),
                sort_order=row.get("sort_order", 0), file_hash=row.get("file_hash")))
        sku_paths = snapshot.get("skus") or {}
        for sku in product.skus:
            if str(sku.id) in sku_paths:
                sku.local_sku_image_path = sku_paths[str(sku.id)]
        product.local_video_path = snapshot.get("video")
    else:
        if draft is None:
            raise ValueError("方案已删除，无法撤销")
        for row in db.execute(select(DraftImage).where(
                DraftImage.draft_id == draft.id)).scalars().all():
            db.delete(row)
        db.flush()
        for row in snapshot.get("images") or []:
            db.add(DraftImage(
                draft_id=draft.id, image_type=row["image_type"],
                image_id=row.get("image_id"), local_path=row.get("local_path"),
                spec_value=row.get("spec_value"), sort_order=row.get("sort_order", 0)))

    # 被移入回收站的原文件尽量搬回原位
    restored = 0
    trash_dir = ASSET_TRASH_DIR / batch_id
    if trash_dir.is_dir():
        for f in trash_dir.iterdir():
            if not f.is_file():
                continue
            for row in db.execute(select(AssetBackup).where(
                    AssetBackup.batch_id == batch_id)).scalars().all():
                if row.original_local_path and \
                        Path(row.original_local_path).name == f.name:
                    dest = DATA_DIR / row.original_local_path
                    # 规格图是原地覆盖（路径没变），必须盖回去才算真的还原；
                    # 主图/详情图只在目标位置空缺时搬回，避免覆盖用户之后换的图
                    if not dest.exists() or row.image_type == "spec":
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(f), str(dest))
                        restored += 1
                    break
    batch.undone_at = datetime.now()
    db.commit()
    return {"ok": True, "batch_id": batch_id, "restored_files": restored}


def latest_undoable_batch(db: Session) -> dict:
    row = db.execute(select(AssetImportBatch).where(
        AssetImportBatch.undone_at.is_(None)).order_by(
        AssetImportBatch.id.desc())).scalars().first()
    if row is None:
        return {"batch_id": None}
    product = db.get(Product, row.product_id)
    return {"batch_id": row.batch_id,
            "product_code": product.product_code if product else None,
            "product_id": row.product_id,
            "target": row.target,
            "created_at": row.created_at.isoformat() if row.created_at else None}


# ---------- F6 全部清空 + 批量上传 ----------

def clear_assets(db: Session, product: Product, target: str,
                 draft: Optional[PlatformDraft],
                 image_types: list[str]) -> dict:
    """全部清空（先自动备份 + 可撤销；原图移回收站，不物理删除）。"""
    kinds = [k for k in (image_types or ["main", "detail", "spec", "video"])
             if k in ("main", "detail", "spec", "video")]
    if not kinds:
        raise ValueError("请选择要清空的图片类型")
    batch_id = f"{datetime.now():%Y%m%d%H%M%S}-{product.product_code}-clear"
    snapshot = _snapshot_before_import(db, product, draft)
    db.add(AssetImportBatch(batch_id=batch_id, product_id=product.id,
                            draft_id=draft.id if draft else None,
                            target=target, snapshot_json=snapshot))
    trashed = 0
    if target == "base":
        for kind in kinds:
            if kind in ("main", "detail"):
                for img in db.execute(select(ProductImage).where(
                        ProductImage.product_id == product.id,
                        ProductImage.image_type == kind)).scalars().all():
                    if img.local_path:
                        trashed += 1 if _trash_file(DATA_DIR / img.local_path,
                                                    batch_id) else 0
                    db.delete(img)
            elif kind == "spec":
                for sku in product.skus:
                    if sku.local_sku_image_path:
                        trashed += 1 if _trash_file(
                            DATA_DIR / sku.local_sku_image_path, batch_id) else 0
                        sku.local_sku_image_path = None
            elif kind == "video":
                if product.local_video_path:
                    trashed += 1 if _trash_file(
                        DATA_DIR / product.local_video_path, batch_id) else 0
                    product.local_video_path = None
    else:
        if draft is None:
            raise ValueError("清空平台方案时必须指定 draft_id")
        for kind in kinds:
            for row in [r for r in draft.images if r.image_type == kind]:
                db.delete(row)
    db.commit()
    return {"batch_id": batch_id, "cleared": kinds, "trashed": trashed}


def save_uploaded_files(db: Session, product: Product, target: str,
                        draft: Optional[PlatformDraft], image_type: str,
                        files: list[tuple[str, bytes]],
                        spec_value: str = "") -> int:
    """F6：按类型批量上传（基础素材或某个平台方案）。"""
    if image_type not in ("main", "detail", "spec", "video"):
        raise ValueError("不支持的图片类型")
    if not files:
        raise ValueError("没有选择文件")
    saved = 0
    if target == "base":
        if image_type == "video":
            directory = product_dir(product) / "video"
            directory.mkdir(parents=True, exist_ok=True)
            name, content = files[0]
            ext = Path(name).suffix or ".mp4"
            dest = directory / f"video{ext}"
            dest.write_bytes(content)
            product.local_video_path = _rel(dest)
            saved = 1
        elif image_type == "spec":
            if not spec_value:
                raise ValueError("上传规格图时必须选择对应的规格值")
            value = _spec_value_of_sku_target(product, spec_value)
            directory = product_dir(product) / "sku"
            directory.mkdir(parents=True, exist_ok=True)
            targets = [s for s in product.skus if _spec_value_of_sku(s) == value]
            if not targets:
                raise ValueError(f"没有找到规格值为「{value}」的规格")
            for name, content in files:
                ext = Path(name).suffix or ".jpg"
                for sku in targets:
                    dest = directory / f"{sku.internal_sku_code}{ext}"
                    dest.write_bytes(content)
                    sku.local_sku_image_path = _rel(dest)
                    saved += 1
        else:
            directory = product_dir(product) / image_type
            directory.mkdir(parents=True, exist_ok=True)
            existing = db.execute(select(ProductImage).where(
                ProductImage.product_id == product.id,
                ProductImage.image_type == image_type)).scalars().all()
            seq = max([i.sort_order for i in existing] or [0])
            for name, content in files:
                seq += 1
                ext = Path(name).suffix or ".jpg"
                dest = directory / f"{seq:03d}{ext}"
                dest.write_bytes(content)
                db.add(ProductImage(product_id=product.id, image_type=image_type,
                                    local_path=_rel(dest), sort_order=seq))
                saved += 1
    else:
        if draft is None:
            raise ValueError("上传到平台方案时必须指定 draft_id")
        directory = platform_dir(product, draft)
        directory.mkdir(parents=True, exist_ok=True)
        seq = max([r.sort_order for r in draft.images
                   if r.image_type == image_type] or [0])
        for name, content in files:
            seq += 10
            ext = Path(name).suffix or (".mp4" if image_type == "video" else ".jpg")
            dest = directory / f"{image_type}-{seq:03d}{ext}"
            dest.write_bytes(content)
            db.add(DraftImage(draft_id=draft.id, image_type=image_type,
                              local_path=_rel(dest),
                              spec_value=spec_value or None,
                              sort_order=seq))
            saved += 1
    db.commit()
    return saved


def _spec_value_of_sku_target(product: Product, value: str) -> str:
    """上传规格图时允许传「维度名：值」或直接传值。"""
    if "：" in value:
        return value.split("：", 1)[1]
    if ":" in value:
        return value.split(":", 1)[1]
    return value


# ---------- F14 导出上架素材包 ----------

def build_listing_package(db: Session, draft: PlatformDraft
                          ) -> tuple[io.BytesIO, str]:
    """导出某平台方案的完整发布素材：文案 + 已上架规格的图 + 定价，SKU 重新连续编号。

    只包含本平台上架的规格（= 行自己的上架状态为 listed），
    并按顺序重新编号（A0001-001、A0001-002…），避免出现 001、003、007 这种断号；
    括号里保留原 SKU 编码做追溯。
    """
    product = db.get(Product, draft.product_id)
    if product is None:
        raise ValueError("商品不存在")
    base_images = {i.id: i for i in product.images}
    listed = [r for r in sorted(draft.skus, key=lambda x: (x.sort_order, x.id))
              if (r.manual_sale_status or "unlisted") == "listed"]

    # 重新连续编号（F14）
    code_map: list[dict] = []
    for idx, row in enumerate(listed, start=1):
        row.platform_sku_code = f"{product.product_code}-{idx:03d}"
        code_map.append({"platform_code": row.platform_sku_code,
                         "internal_code": row.internal_sku_code,
                         "spec": " / ".join(
                             f"{i['name']}：{i['value']}"
                             for i in localized_spec(row)) or "—",
                         # v0.2.12 起不再有方案级默认价/默认库存兜底：
                         # 行没定价/没库存就如实输出（上架信息.txt 里显示「未定价 / —」）
                         "price_cents": row.list_price_cents,
                         "stock": row.source_stock,
                         "spec_value": _spec_value_of(row)})
    db.commit()

    from app.services import draft_service as ds
    tpl = ds.template_for_draft(db, draft)

    buf = io.BytesIO()
    root = f"{product.product_code}-{sanitize_dir_name(draft.title or product.product_code)}-{draft.platform}"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        lines = [f"货号：{product.product_code}",
                 f"平台：{ds.draft_label(draft, tpl)}",
                 f"方案状态：{draft.status}",
                 f"币种：{draft.currency or 'CNY'}（金额为人民币分，展示按方案币种换算）",
                 "", "标题：" + (draft.title or ""),
                 "副标题/卖点：" + (draft.subtitle or ""),
                 "", "详情描述：", draft.description or "",
                 "", "上架规格（已重新连续编号）："]
        for row in code_map:
            price = row["price_cents"]
            price_txt = f"¥{price / 100:.2f}" if price is not None else "未定价"
            lines.append(f"  {row['platform_code']}  {row['spec']}  "
                         f"{price_txt}  库存 {row['stock'] if row['stock'] is not None else '—'}"
                         f"   （原编码 {row['internal_code']}）")
        lines.append("")
        zf.writestr(f"{root}/上架信息.txt", "\n".join(lines) + "\n")

        # 已上架规格的规格图（沿用方案自己的选图规则：专属图优先）
        for row in listed:
            local = draft_image_for_sku(draft, row, base_images)
            if not local:
                continue
            path = DATA_DIR / local
            if path.is_file():
                zf.write(path, arcname=(f"{root}/规格图/"
                                        f"{row.platform_sku_code}-"
                                        f"{sanitize_spec_value(_spec_value_of(row))}"
                                        f"{path.suffix or '.jpg'}"))
        # 方案图片组里的主图与详情图（按方案自己的顺序）
        counters = {"main": 0, "detail": 0}
        for img in sorted(draft.images, key=lambda x: (x.sort_order, x.id)):
            if img.image_type not in ("main", "detail"):
                continue
            local = img.local_path or (
                base_images[img.image_id].local_path
                if img.image_id in base_images else None)
            if not local:
                continue
            path = DATA_DIR / local
            if not path.is_file():
                continue
            counters[img.image_type] += 1
            folder = "主图" if img.image_type == "main" else "详情图"
            zf.write(path, arcname=(f"{root}/{folder}/"
                                    f"{img.image_type}-{counters[img.image_type]:02d}"
                                    f"{path.suffix or '.jpg'}"))
        video_local = next((i.local_path for i in draft.images
                            if i.image_type == "video" and i.local_path), None)
        if video_local and (DATA_DIR / video_local).is_file():
            path = DATA_DIR / video_local
            zf.write(path, arcname=f"{root}/视频/video-01{path.suffix or '.mp4'}")
    buf.seek(0)
    return buf, f"{root}-上架包.zip"

"""图片 API：新增 / 删除 / 替换 / 拖动排序（PRD #20/#21/#127）。"""
import hashlib
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import TRASH_DIR
from app.db import get_db
from app.images.downloader import _ext_from_url
from app.models import Product, ProductImage, ProductSku

router = APIRouter(tags=["images"])


class ReorderIn(BaseModel):
    image_type: str  # main | detail
    ordered_ids: list[int]


def _get_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(404, "商品不存在")
    return product


def _get_image(db: Session, image_id: int) -> ProductImage:
    img = db.get(ProductImage, image_id)
    if not img:
        raise HTTPException(404, "图片不存在")
    return img


def _save_upload(content: bytes, product: Product, image_type: str,
                 seq: int, ext: str) -> tuple[str, str]:
    from app.config import PRODUCTS_DIR
    lib = "domestic" if product.source_platform == "1688" else "overseas"
    directory = PRODUCTS_DIR / lib / product.product_code / image_type
    directory.mkdir(parents=True, exist_ok=True)
    file_name = f"{seq:03d}{ext}"
    (directory / file_name).write_bytes(content)
    rel = f"products/{lib}/{product.product_code}/{image_type}/{file_name}"
    return rel.replace("\\", "/"), hashlib.sha256(content).hexdigest()


@router.post("/api/products/{product_id}/images", status_code=201)
async def add_image(product_id: int, file: UploadFile,
                    image_type: str = Form("main"),
                    db: Session = Depends(get_db)):
    if image_type not in ("main", "detail"):
        raise HTTPException(400, "图片类型只能是 main 或 detail")
    product = _get_product(db, product_id)
    content = await file.read()
    if not content:
        raise HTTPException(400, "上传文件为空")
    ext = _ext_from_url(file.filename or "x.jpg")
    next_seq = 1 + (db.execute(
        select(func.max(ProductImage.sort_order)).where(
            ProductImage.product_id == product_id,
            ProductImage.image_type == image_type)
    ).scalar() or 0)
    rel, file_hash = _save_upload(content, product, image_type, next_seq, ext)
    img = ProductImage(product_id=product_id, image_type=image_type,
                       source_url=None, local_path=rel,
                       sort_order=next_seq, file_hash=file_hash)
    db.add(img)
    db.commit()
    return {"id": img.id, "url": f"/files/{rel}", "sort_order": next_seq}


@router.patch("/api/products/{product_id}/images/reorder")
def reorder_images(product_id: int, payload: ReorderIn,
                   db: Session = Depends(get_db)):
    """拖动排序结束自动保存（PRD #21/#134）。"""
    _get_product(db, product_id)
    for order, image_id in enumerate(payload.ordered_ids, start=1):
        img = _get_image(db, image_id)
        if img.product_id != product_id:
            raise HTTPException(400, "图片不属于该商品")
        if img.image_type != payload.image_type:
            raise HTTPException(400, "图片类型不匹配")
        img.sort_order = order
    db.commit()
    return {"ok": True}


@router.put("/api/images/{image_id}/replace")
async def replace_image(image_id: int, file: UploadFile,
                        db: Session = Depends(get_db)):
    img = _get_image(db, image_id)
    product = _get_product(db, img.product_id)
    content = await file.read()
    if not content:
        raise HTTPException(400, "上传文件为空")
    ext = _ext_from_url(file.filename or "x.jpg")
    rel, file_hash = _save_upload(content, product, img.image_type,
                                  img.sort_order, ext)
    img.local_path = rel
    img.file_hash = file_hash
    db.commit()
    return {"id": img.id, "url": f"/files/{rel}"}


@router.delete("/api/images/{image_id}")
def delete_image(image_id: int, db: Session = Depends(get_db)):
    img = _get_image(db, image_id)
    # 文件移入 trash，不静默永久删除
    if img.local_path:
        from app.config import DATA_DIR
        src = DATA_DIR / img.local_path
        if src.exists():
            TRASH_DIR.mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.move(str(src), str(TRASH_DIR / src.name))
    db.delete(img)
    db.commit()
    return {"ok": True}


@router.get("/api/products/{product_id}/images/export")
def export_images(product_id: int, db: Session = Depends(get_db)):
    """全部图片（主图/详情图/规格图）打包 zip 下载到本地。"""
    import io
    import zipfile
    from fastapi.responses import StreamingResponse
    from app.config import DATA_DIR

    product = _get_product(db, product_id)
    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        imgs = db.execute(select(ProductImage).where(
            ProductImage.product_id == product_id).order_by(
            ProductImage.image_type, ProductImage.sort_order)
        ).scalars().all()
        for img in imgs:
            if not img.local_path:
                continue
            src = DATA_DIR / img.local_path
            if src.exists():
                zf.write(src, arcname=img.local_path.replace("\\", "/"))
                count += 1
        from app.models import ProductSku as _PSku
        for sku in db.execute(select(_PSku).where(
                _PSku.product_id == product_id)).scalars().all():
            if sku.local_sku_image_path:
                src = DATA_DIR / sku.local_sku_image_path
                if src.exists():
                    zf.write(src, arcname=sku.local_sku_image_path.replace("\\", "/"))
                    count += 1
    if count == 0:
        raise HTTPException(400, "该商品没有可导出的本地图片")
    buf.seek(0)
    filename = f"{product.product_code}-images.zip"
    from urllib.parse import quote
    return StreamingResponse(
        buf, media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename*=UTF-8''{quote(filename)}"})


@router.post("/api/products/{product_id}/video")
async def replace_video(product_id: int, file: UploadFile,
                        db: Session = Depends(get_db)):
    """上传本地视频替换商品视频（保存到本地 products/{lib}/{code}/video/）。"""
    import hashlib
    from app.config import PRODUCTS_DIR

    product = _get_product(db, product_id)
    content = await file.read()
    if not content:
        raise HTTPException(400, "上传文件为空")
    ext = _ext_from_url(file.filename or "v.mp4") or ".mp4"
    lib = "domestic" if product.source_platform == "1688" else "overseas"
    directory = PRODUCTS_DIR / lib / product.product_code / "video"
    directory.mkdir(parents=True, exist_ok=True)
    file_name = f"video{ext}"
    (directory / file_name).write_bytes(content)
    rel = f"products/{lib}/{product.product_code}/video/{file_name}"
    product.local_video_path = rel.replace("\\", "/")
    db.commit()
    return {"local_video_path": product.local_video_path,
            "url": f"/files/{product.local_video_path}"}


@router.post("/api/products/{product_id}/download-sku-images")
async def download_sku_images_api(product_id: int,
                                  db: Session = Depends(get_db)):
    """补下载 SKU 规格图到本地（历史数据 / 下载失败的补救）。"""
    product = _get_product(db, product_id)
    from app.images.downloader import download_sku_images
    lib = "domestic" if product.source_platform == "1688" else "overseas"
    skus = db.execute(select(ProductSku).where(
        ProductSku.product_id == product_id)).scalars().all()
    saved = await download_sku_images(skus, product.product_code, lib=lib)
    db.commit()
    return {"downloaded": len(saved)}


@router.post("/api/products/{product_id}/download-source-images")
async def download_source_images_api(product_id: int,
                                     db: Session = Depends(get_db)):
    """按 source_url 补下载缺失的本地图片（主图/详情图）。"""
    import httpx
    from app.config import DATA_DIR, PRODUCTS_DIR
    from app.images.downloader import HEADERS, _ext_from_url, normalize_img_url

    product = _get_product(db, product_id)
    imgs = db.execute(select(ProductImage).where(
        ProductImage.product_id == product_id,
        ProductImage.local_path.is_(None),
        ProductImage.source_url.isnot(None)
    ).order_by(ProductImage.sort_order)).scalars().all()
    counters = {"main": 0, "detail": 0}
    for i in db.execute(select(ProductImage).where(
            ProductImage.product_id == product_id)).scalars().all():
        if i.local_path and i.image_type in counters:
            counters[i.image_type] = max(counters[i.image_type], i.sort_order)
    lib = "domestic" if product.source_platform == "1688" else "overseas"
    saved = 0
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 headers=HEADERS) as client:
        for img in imgs:
            url = normalize_img_url(img.source_url)
            try:
                resp = await client.get(url)
                resp.raise_for_status()
            except Exception:
                continue
            counters[img.image_type] = counters.get(img.image_type, 0) + 1
            seq = counters[img.image_type]
            directory = PRODUCTS_DIR / lib / product.product_code / img.image_type
            directory.mkdir(parents=True, exist_ok=True)
            file_name = f"{seq:03d}{_ext_from_url(url)}"
            (directory / file_name).write_bytes(resp.content)
            img.local_path = f"products/{lib}/{product.product_code}/{img.image_type}/{file_name}"
            img.file_hash = hashlib.sha256(resp.content).hexdigest()
            saved += 1
    db.commit()
    return {"downloaded": saved}

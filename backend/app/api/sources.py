"""货源监看 / 变更留痕 / 重新采集 / 备选货源 / 供应商 API（V2.1 F7~F9、F12、F13）。"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Product
from app.services import source_service as ss

router = APIRouter(prefix="/api", tags=["sources"])


def _get_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(404, "商品不存在")
    return product


# ---------- F7 货源监看 ----------

@router.get("/sources/monitor")
def monitor(library: Optional[str] = None, q: Optional[str] = None,
            product_ids: Optional[str] = None, db: Session = Depends(get_db)):
    ids = ([int(x) for x in product_ids.split(",") if x.strip().isdigit()]
           if product_ids else None)
    return ss.monitor_rows(db, library=library, product_ids=ids, q=q)


@router.get("/sources/specs/{product_id}")
def source_specs(product_id: int, db: Session = Depends(get_db)):
    """下钻：这个商品**每条规格**的当前价/涨跌/库存/是否断货。

    断货常常只有某几个规格，只看商品级看不出是哪个——货源监看展开行用这个。
    """
    _get_product(db, product_id)
    return {"product_id": product_id, "specs": ss.spec_rows(db, product_id),
            "summary": ss.product_spec_summary(db, product_id)}


# ---------- F8 变更记录 ----------

@router.get("/sources/changes")
def changes(library: Optional[str] = None, limit: int = 200,
            db: Session = Depends(get_db)):
    return {"items": ss.change_log_rows(db, library=library, limit=limit)}


# ---------- F9 重新采集 ----------

class RefreshIn(BaseModel):
    product_ids: list[int]


@router.post("/sources/refresh/estimate")
def refresh_estimate(payload: RefreshIn, db: Session = Depends(get_db)):
    """刷新前提示：将刷新 N 条 / 预计 X 分钟 / 可能消耗 Firecrawl 额度 M 次。"""
    if not payload.product_ids:
        raise HTTPException(400, "请先选择商品")
    runner = ss.get_runner()
    est = runner.estimates(len(payload.product_ids))
    est["default_interval_seconds"] = 10
    return est


@router.post("/sources/refresh")
async def start_refresh(payload: RefreshIn, db: Session = Depends(get_db)):
    """启动批量重新采集（后台串行跑，每条间隔 10 秒）。

    必须是 async 端点：同步 def 会被 FastAPI 丢到线程池执行，那里没有事件循环，
    `asyncio.create_task` 直接报 no running event loop（2026-09-20 修）。
    """
    if not payload.product_ids:
        raise HTTPException(400, "请先选择商品")
    try:
        return ss.start_refresh(payload.product_ids)
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.get("/sources/refresh/status")
def refresh_status():
    return ss.get_runner().snapshot()


@router.post("/sources/refresh/cancel")
def refresh_cancel():
    return ss.cancel_refresh()


@router.post("/sources/refresh/{product_id}")
async def refresh_single(product_id: int, db: Session = Depends(get_db)):
    """单个「重新采集」（同步执行，前端按钮上转圈）。"""
    product = _get_product(db, product_id)
    try:
        return await ss.refresh_one(db, product)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001 — 采集失败统一给人话
        # 三个平台的抓取失败异常各自独立（亚马逊/eBay 的不是 1688 那个 ScrapeError），
        # 只认 1688 的话另两个平台会退化成 500 系统错误（2026-09-20 修）
        from app.scrapers.amazon.scraper import ScrapeError as AmazonScrapeError
        from app.scrapers.ebay.scraper import ScrapeError as EbayScrapeError
        from app.services.import_service import ScrapeError
        if isinstance(e, (ScrapeError, AmazonScrapeError, EbayScrapeError)):
            raise HTTPException(400, getattr(e, "message", str(e)))
        raise HTTPException(500, f"重新采集失败：{e}")


@router.get("/sources/history/{product_id}")
def source_history(product_id: int, limit: int = 50,
                   db: Session = Depends(get_db)):
    from sqlalchemy import select

    from app.models import SourcePriceHistory
    _get_product(db, product_id)
    rows = db.execute(select(SourcePriceHistory).where(
        SourcePriceHistory.product_id == product_id).order_by(
        SourcePriceHistory.id.desc()).limit(limit)).scalars().all()
    return [{"id": r.id, "captured_at": r.captured_at.isoformat()
             if r.captured_at else None,
             "source_price_cents": r.source_price_cents,
             "shipping_fee_cents": r.shipping_fee_cents,
             "stock": r.stock, "upstream_status": r.upstream_status}
            for r in rows]


# ---------- F12 备选货源 ----------

class OfferIn(BaseModel):
    source_url: str
    supplier_id: Optional[int] = None
    source_price_cents: Optional[int] = None
    shipping_fee_cents: Optional[int] = None
    stock: Optional[int] = None
    note: Optional[str] = None


@router.get("/products/{product_id}/offers")
def list_offers(product_id: int, db: Session = Depends(get_db)):
    return ss.offers_for_product(db, _get_product(db, product_id))


@router.post("/products/{product_id}/offers", status_code=201)
def create_offer(product_id: int, payload: OfferIn, db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    try:
        offer = ss.add_offer(db, product, payload.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ss.offers_for_product(db, product)


@router.patch("/products/{product_id}/offers/{offer_id}")
def patch_offer(product_id: int, offer_id: int, payload: dict,
                db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    try:
        ss.update_offer(db, product, offer_id, payload or {})
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ss.offers_for_product(db, product)


@router.delete("/products/{product_id}/offers/{offer_id}")
def remove_offer(product_id: int, offer_id: int, db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    try:
        ss.delete_offer(db, product, offer_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ss.offers_for_product(db, product)


class PrimaryIn(BaseModel):
    offer_id: int


@router.post("/products/{product_id}/offers/primary")
def set_primary(product_id: int, payload: PrimaryIn, db: Session = Depends(get_db)):
    """切换主货源 —— 切换后提示「成本变了，建议重算定价」。"""
    product = _get_product(db, product_id)
    try:
        return ss.set_primary_offer(db, product, payload.offer_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/products/{product_id}/offers/{offer_id}/scrape")
async def scrape_offer(product_id: int, offer_id: int, db: Session = Depends(get_db)):
    """重新采集**指定货源**（换货源配套，2026-09-23 用户口径）。

    只采集数据（价格/运费/库存/属性/参数/包装），**素材一张不动**；
    非主货源采集时顺带切换主货源。必须 async def（await 采集协程，红线 17）。
    """
    product = _get_product(db, product_id)
    try:
        return await ss.scrape_offer_to_product(db, product, offer_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001 — 采集失败统一给人话（同 refresh_single）
        from app.scrapers.amazon.scraper import ScrapeError as AmazonScrapeError
        from app.scrapers.ebay.scraper import ScrapeError as EbayScrapeError
        from app.services.import_service import ScrapeError
        if isinstance(e, (ScrapeError, AmazonScrapeError, EbayScrapeError)):
            raise HTTPException(400, getattr(e, "message", str(e)))
        raise HTTPException(500, f"重新采集失败：{e}")


# ---------- F13 供应商管理 ----------

class SupplierNotesIn(BaseModel):
    notes: str = ""


@router.get("/suppliers")
def list_suppliers(db: Session = Depends(get_db)):
    return ss.supplier_rows(db)


@router.get("/suppliers/{supplier_id}/products")
def supplier_products(supplier_id: int, db: Session = Depends(get_db)):
    return ss.supplier_products(db, supplier_id)


@router.put("/suppliers/{supplier_id}/notes")
def update_notes(supplier_id: int, payload: SupplierNotesIn,
                 db: Session = Depends(get_db)):
    try:
        s = ss.update_supplier_notes(db, supplier_id, payload.notes)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "notes": s.notes}

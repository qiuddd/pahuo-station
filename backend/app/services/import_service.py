"""导入任务：批量链接 → 后台串行采集 → 商品/SKU/图片入库（PRD #39~#49）。"""
import asyncio
import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import RAW_DIR
from app.images.downloader import download_images, download_video
from app.logging_setup import init_logging
from app.models import (ImportJob, ImportJobItem, Product, ProductImage,
                        ProductSku, SourceSnapshot, Supplier)
from app.scrapers.alibaba1688.parsers import extract_offer_id
from app.scrapers.alibaba1688 import reliable as s1688_reliable
from app.scrapers.alibaba1688 import scraper as s1688
from app.scrapers import amazon as samazon
from app.scrapers import ebay as sebays
from app.scrapers.alibaba1688.parsers import ScrapeError
from app.scrapers.amazon.scraper import ScrapeError as AmazonScrapeError
from app.scrapers.ebay.scraper import ScrapeError as EbayScrapeError
from app.scrapers.alibaba1688.browser import BrowserLaunchError as BrowserError1688
from app.scrapers.amazon.browser import BrowserLaunchError as BrowserErrorAmazon
from app.scrapers.ebay.browser import BrowserLaunchError as BrowserErrorEbay
from app.services import code_service
from app.services.product_service import DuplicateProductError, stock_status

logger = init_logging()


# ---------- 链接解析 / 平台识别 ----------

def parse_urls(text: str) -> list[str]:
    """一行一个，去空行 / trim / 去完全重复（PRD #39）。"""
    urls: list[str] = []
    for line in (text or "").splitlines():
        u = line.strip()
        if u and u not in urls:
            urls.append(u)
    return urls


def detect_platform(url: str) -> str:
    """识别链接所属平台：1688 | amazon | ebay | unknown。"""
    u = (url or "").lower()
    if "1688.com" in u:
        return "1688"
    if "amazon." in u:
        return "amazon"
    if "ebay." in u:
        return "ebay"
    return "unknown"


def _platform_product_id(platform: str, url: str) -> str | None:
    if platform == "1688":
        return extract_offer_id(url)
    if platform == "amazon":
        return samazon.extract_asin(url)
    if platform == "ebay":
        return sebays.extract_item_id(url)
    return None


SUPPORTED_PLATFORMS_TEXT = "1688 / 亚马逊 / eBay"


def _allow_firecrawl_fallback(db: Session) -> bool:
    """1688 本地采集失败后的 Firecrawl 兜底开关（设置页可关，默认开）。"""
    try:
        from app.services.pricing_service import get_settings_row
        return bool(getattr(get_settings_row(db), "firecrawl_fallback_1688", True))
    except Exception:  # noqa: BLE001
        return True


def _skip_human_popup(db: Session) -> bool:
    """是否跳过人工验证弹窗直接走云端（风控拉黑浏览器时由系统置真，设置页可改）。"""
    try:
        from app.services.pricing_service import get_settings_row
        return bool(getattr(get_settings_row(db),
                            "skip_1688_human_verification", False))
    except Exception:  # noqa: BLE001
        return False


def _mark_human_blacklisted(db: Session) -> None:
    """人工验证反复失败 → 记住该状态，后续商品不再弹窗等验证。"""
    try:
        from app.services.pricing_service import get_settings_row
        row = get_settings_row(db)
        if row is not None and not getattr(row, "skip_1688_human_verification", False):
            row.skip_1688_human_verification = True
            db.commit()
            logger.warning("1688 人工验证反复失败，已自动切换为云端采集（可在设置页改回）")
    except Exception:  # noqa: BLE001
        logger.warning("记录人工验证失败状态失败", exc_info=True)


async def scrape_by_url(url: str, allow_firecrawl_fallback: bool = True,
                        allow_human_popup: bool = True):
    """按平台分流到对应爬虫，统一返回 (商品, 快照, 缺失项清单)。

    1688 走可靠采集（重试 + Firecrawl 兜底）；亚马逊/eBay 采集后
    同样做完整性检查（缺什么标记什么，不静默标成功）。
    """
    platform = detect_platform(url)
    if platform == "1688":
        return await s1688_reliable.scrape_product_reliable(
            url, allow_firecrawl=allow_firecrawl_fallback,
            allow_human_popup=allow_human_popup)
    if platform == "amazon":
        product, raw = await samazon.scrape_product(url)
        return product, raw, s1688_reliable.check_completeness(product, platform)
    if platform == "ebay":
        product, raw = await sebays.scrape_product(url)
        return product, raw, s1688_reliable.check_completeness(product, platform)
    raise ScrapeError("invalid_url",
                      f"无法识别链接平台（目前支持 {SUPPORTED_PLATFORMS_TEXT}）")


def create_job(db: Session, urls_text: str) -> ImportJob:
    urls = parse_urls(urls_text)
    if not urls:
        raise ValueError(f"请至少输入一个商品链接（支持 {SUPPORTED_PLATFORMS_TEXT}）")

    unknown = [u for u in urls if detect_platform(u) == "unknown"]
    if unknown:
        raise ValueError(f"存在无法识别的链接（支持 {SUPPORTED_PLATFORMS_TEXT}）："
                         + unknown[0])

    job = ImportJob(status="pending", total_count=len(urls))
    db.add(job)
    db.flush()

    # 按平台分组查重
    existing_map: dict[tuple[str, str], Product] = {}
    for platform in ("1688", "amazon", "ebay"):
        ids = [pid for pid in (_platform_product_id(platform, u) for u in urls
                               if detect_platform(u) == platform) if pid]
        if ids:
            rows = db.execute(select(Product).where(
                Product.source_platform == platform,
                Product.source_product_id.in_(ids))).scalars().all()
            for p in rows:
                existing_map[(platform, p.source_product_id)] = p

    for u in urls:
        platform = detect_platform(u)
        pid = _platform_product_id(platform, u)
        found = existing_map.get((platform, pid)) if pid else None
        item = ImportJobItem(import_job_id=job.id, source_url=u)
        if found:
            item.status = "duplicate"
            item.product_id = found.id
            item.error_message = f"该 {platform} 商品已经存在于商品库"
        db.add(item)
    db.commit()
    db.refresh(job)
    return job


# ---------- 供应商 upsert（PRD #34~#36） ----------

def upsert_supplier(db: Session, shop) -> Supplier | None:
    if shop is None or not any([shop.supplier_id, shop.shop_id, shop.company_name]):
        return None
    q = None
    if shop.supplier_id:
        q = db.execute(select(Supplier).where(
            Supplier.source_supplier_id == shop.supplier_id)).scalars().first()
    if q is None and shop.shop_id:
        q = db.execute(select(Supplier).where(
            Supplier.shop_id == shop.shop_id)).scalars().first()
    if q is None and shop.company_name:
        q = db.execute(select(Supplier).where(
            Supplier.company_name == shop.company_name)).scalars().first()
    if q is not None:
        if shop.shop_name and not q.shop_name:
            q.shop_name = shop.shop_name
        db.commit()
        return q
    supplier = Supplier(source_supplier_id=shop.supplier_id,
                        company_name=shop.company_name,
                        shop_id=shop.shop_id, shop_name=shop.shop_name,
                        shop_url=shop.shop_url)
    db.add(supplier)
    db.commit()
    return supplier


# ---------- 采集结果入库（source/work 分离，PRD #14） ----------

def save_product_from_scrape(db: Session, scraped, source_url: str) -> Product:
    platform = detect_platform(source_url)
    existing = db.execute(select(Product).where(
        Product.source_platform == platform,
        Product.source_product_id == scraped.source_product_id)
    ).scalars().first()
    if existing:
        raise DuplicateProductError(existing)

    # 海外平台：原始价格按当前汇率换算为 CNY 分入库（amazon/eBay 站点默认 USD）
    source_currency = "CNY"
    rate = None
    if platform in ("amazon", "ebay"):
        source_currency = getattr(scraped, "source_currency", None) or "USD"
        if source_currency != "CNY":
            from app.services.exchange_rate_service import get_usd_rate
            rate = get_usd_rate(db)
            if not rate or rate <= 0:
                raise ValueError("USD 汇率未配置，请先在设置页配置汇率后重试")

            def to_cny_cents(fx_cents):
                if fx_cents is None:
                    return None
                return round(fx_cents / rate)
        else:
            def to_cny_cents(cents):
                return cents
    else:
        def to_cny_cents(cents):
            return cents

    supplier = upsert_supplier(db, scraped.shop)
    product = Product(
        product_code=code_service.next_product_code(db, platform),
        manual_sale_status="unlisted",
        source_platform=platform,
        source_product_id=scraped.source_product_id,
        source_url=source_url,
        source_title=scraped.title,
        source_description=scraped.description,
        source_attributes_json=(json.dumps(scraped.attributes, ensure_ascii=False)
                                if scraped.attributes else None),
        # 商品属性 / 包装信息模块（v0.2.5）
        source_attr_table_json=(json.dumps(scraped.attr_table, ensure_ascii=False)
                                if getattr(scraped, "attr_table", None) else None),
        source_packaging_json=(json.dumps(scraped.packaging, ensure_ascii=False)
                               if getattr(scraped, "packaging", None) else None),
        source_weight=scraped.weight,
        source_min_order_quantity=scraped.moq,
        source_product_status=scraped.product_status,
        source_shipping_fee_cents=scraped.shipping_fee_cents,
        source_currency=source_currency,
        source_video_url=scraped.video_url,
        sales_text=getattr(scraped, "sales_text", None),
        sales_count=getattr(scraped, "sales_count", None),
        work_title=scraped.title,      # 初始化 work = source（PRD #14）
        work_description=scraped.description,
        supplier_id=supplier.id if supplier else None,
    )
    db.add(product)
    db.flush()

    threshold = 50
    from app.services.pricing_service import get_settings_row
    threshold = get_settings_row(db).low_stock_threshold

    for i, s in enumerate(scraped.skus, start=1):
        db.add(ProductSku(
            product_id=product.id,
            internal_sku_code=f"{product.product_code}-{i:03d}",
            source_sku_id=s.source_sku_id,
            source_specification_json=json.dumps(s.spec, ensure_ascii=False),
            work_specification_json=json.dumps(s.spec, ensure_ascii=False),
            source_sku_image_url=s.image_url,
            source_unit_price_cents=(to_cny_cents(s.price_cents)
                                     if s.price_certain else None),
            source_stock=s.stock,
            stock_status=stock_status(s.stock, threshold),
            tier_prices_json=(json.dumps(s.tier_prices, ensure_ascii=False)
                              if s.tier_prices else None),
        ))
    db.commit()
    return product


def save_snapshot(db: Session, product: Product, raw: dict) -> None:
    """首次采集快照（PRD #38）：data/raw/{lib}/{code}/initial-{ts}.json。"""
    code = product.product_code
    lib = "domestic" if product.source_platform == "1688" else "overseas"
    directory = RAW_DIR / lib / code
    directory.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    file_path = directory / f"initial-{ts}.json"
    file_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    db.add(SourceSnapshot(product_id=product.id, snapshot_type="initial_import",
                          file_path=str(file_path.relative_to(RAW_DIR.parent))
                          .replace("\\", "/")))
    db.commit()


# ---------- 后台任务运行器 ----------

class ImportRunner:
    def __init__(self, job_id: int):
        self.job_id = job_id
        self.resume_event = asyncio.Event()
        self.task: asyncio.Task | None = None

    def spawn(self):
        if self.task and not self.task.done():
            return
        self.task = asyncio.create_task(self.run())

    async def run(self):
        from app.db import SessionLocal
        with SessionLocal() as db:
            job = db.get(ImportJob, self.job_id)
            if job is None:
                return
            job.status = "running"
            if job.started_at is None:
                job.started_at = datetime.now()
            db.commit()

            try:
                await self._process_items(db, job)
            except (BrowserError1688, BrowserErrorAmazon, BrowserErrorEbay) as e:
                job.status = "failed"
                job.current_stage = str(e)
                for it in job.items:
                    if it.status in ("pending", "scraping", "human_required"):
                        it.status = "failed"
                        it.error_code = "browser_error"
                        it.error_message = str(e)
            except Exception as e:  # noqa: BLE001
                logger.exception("导入任务异常终止 job=%s", self.job_id)
                job.status = "failed"
                job.current_stage = f"任务异常：{e}"
            finally:
                if job.status == "running":
                    job.status = ("completed" if job.failed_count == 0
                                  else "completed_with_errors")
                job.completed_at = datetime.now()
                job.current_stage = None
                db.commit()

    async def _process_items(self, db: Session, job: ImportJob):
        items = sorted(job.items, key=lambda i: i.id)
        processed = 0  # 已处理条数（用于多条之间的限速延时）
        for idx, item in enumerate(items, start=1):
            if item.status not in ("pending", "human_required"):
                continue
            # 多条链接限速：每条间隔 10s，防止秒抓触发平台风控 / 打爆 Firecrawl 配额
            if processed > 0:
                job.current_stage = f"限速等待（{processed} 条已处理）"
                db.commit()
                await asyncio.sleep(10)
            processed += 1
            job.current_index = idx
            job.current_url = item.source_url
            job.current_stage = "正在采集"
            db.commit()

            scraped = None
            raw = None
            missing_fields: list[str] = []
            human_fails = 0
            job.current_title = None
            db.commit()
            attempts = 0
            while attempts < 4:
                attempts += 1
                try:
                    item.status = "scraping"
                    db.commit()
                    allow_fb = _allow_firecrawl_fallback(db)
                    # 已判定浏览器被风控拉黑 → 不再弹窗等验证，直接走云端通道
                    allow_popup = (not _skip_human_popup(db)) and human_fails < 2
                    scraped, raw, missing_fields = await scrape_by_url(
                        item.source_url, allow_firecrawl_fallback=allow_fb,
                        allow_human_popup=allow_popup)
                    job.current_title = scraped.title
                    db.commit()
                    break
                except (s1688.HumanVerificationRequired,
                        samazon.HumanVerificationRequired,
                        sebays.HumanVerificationRequired):
                    human_fails += 1
                    platform = detect_platform(item.source_url)
                    if human_fails < 2:
                        item.status = "human_required"
                        item.error_code = "human_verification"
                        item.error_message = (
                            f"{platform} 需要人工验证，请在打开的浏览器中完成验证后点击“继续”")
                        job.status = "paused_for_human"
                        job.current_stage = "等待人工验证"
                        db.commit()
                        self.resume_event.clear()
                        await self.resume_event.wait()
                        job.status = "running"
                        db.commit()
                        continue
                    # 第二次验证仍失败：判定浏览器被风控拉黑（持久化），转云端兜底
                    _mark_human_blacklisted(db)
                    item.error_code = "human_verification"
                    item.error_message = "人工验证未通过，改用云端采集"
                    db.commit()
                    continue
                except (BrowserError1688, BrowserErrorAmazon, BrowserErrorEbay):
                    raise  # 浏览器不可用，中止整批任务
                except (ScrapeError, AmazonScrapeError, EbayScrapeError) as e:
                    # 单个商品失败不能中止整批任务（PRD #48）
                    item.status = "failed"
                    item.error_code = e.code
                    item.error_message = e.message
                    job.failed_count += 1
                    db.commit()
                    scraped = None
                    break
                except Exception:  # noqa: BLE001
                    logger.exception("采集失败：%s", item.source_url)
                    item.status = "failed"
                    item.error_code = "scrape_error"
                    item.error_message = "商品采集失败，请稍后重试"
                    job.failed_count += 1
                    db.commit()
                    scraped = None
                    break

            if scraped is None:
                if item.status == "human_required":
                    # 多次验证仍未通过
                    item.status = "failed"
                    item.error_message = "多次人工验证未通过，请重试"
                    job.failed_count += 1
                    db.commit()
                continue

            try:
                job.current_stage = "保存商品数据"
                db.commit()
                # V2.1 F18：入库前先提示「疑似已导入」（标题高度相似的同款），
                # 只做提示不阻断——用户自己判断是不是同一个货
                try:
                    from app.models import Product as _P
                    from app.services.audit_service import similar_titles
                    new_title = scraped.title
                    if new_title:
                        others = db.execute(select(_P)).scalars().all()
                        for other in others:
                            if other.source_product_id == scraped.source_product_id \
                                    and other.source_platform == detect_platform(item.source_url):
                                continue
                            if similar_titles(new_title,
                                              other.work_title or other.source_title):
                                item.duplicate_hint = (
                                    f"疑似已导入过：与 {other.product_code}"
                                    f"（{other.work_title or other.source_title}）标题高度相似")
                                db.commit()
                                break
                except Exception:  # noqa: BLE001 — 提示失败不影响导入本身
                    logger.exception("疑似同款检测失败")
                product = save_product_from_scrape(db, scraped, item.source_url)
                job.current_stage = "下载图片"
                db.commit()
                images = [{"source_url": u, "image_type": "main"}
                          for u in scraped.main_images] + \
                         [{"source_url": u, "image_type": "detail"}
                          for u in scraped.detail_images]
                saved = await download_images(
                    images, product.product_code,
                    lib=("domestic" if detect_platform(item.source_url) == "1688"
                         else "overseas"))
                for rec in saved:
                    db.add(ProductImage(product_id=product.id,
                                        image_type=rec["image_type"],
                                        source_url=rec["source_url"],
                                        local_path=rec["local_path"],
                                        sort_order=rec["sort_order"],
                                        file_hash=rec["file_hash"]))
                # SKU 规格图下载到本地（防盗链/协议相对 URL 导致前端破图）
                job.current_stage = "下载规格图"
                db.commit()
                from app.images.downloader import download_sku_images
                fresh_skus = db.execute(select(ProductSku).where(
                    ProductSku.product_id == product.id)).scalars().all()
                await download_sku_images(
                    fresh_skus, product.product_code,
                    lib=("domestic" if detect_platform(item.source_url) == "1688"
                         else "overseas"))
                db.commit()
                # 商品视频（有则下载，无则跳过）
                if scraped.video_url:
                    job.current_stage = "下载视频"
                    db.commit()
                    local_video = await download_video(
                        scraped.video_url, product.product_code,
                        lib=("domestic" if detect_platform(item.source_url) == "1688"
                             else "overseas"))
                    if local_video:
                        product.local_video_path = local_video
                        db.commit()
                save_snapshot(db, product, raw)
                item.product_id = product.id
                item.error_code = None
                if missing_fields:
                    # 数据不完整：商品照常入库，但任务明细明确标注缺什么
                    item.status = "partial"
                    item.error_code = "incomplete_data"
                    item.error_message = f"数据不完整，缺失：{'、'.join(missing_fields)}"
                else:
                    item.status = "success"
                    item.error_message = None
                job.success_count += 1
            except DuplicateProductError as dup:
                item.status = "duplicate"
                item.product_id = dup.product.id
                item.error_message = "该商品已经存在于商品库"
            except Exception as e:  # noqa: BLE001
                logger.exception("商品入库失败：%s", item.source_url)
                item.status = "failed"
                item.error_code = "save_error"
                item.error_message = f"商品数据保存失败：{e}"
                job.failed_count += 1
            db.commit()


RUNNERS: dict[int, ImportRunner] = {}


def get_runner(job_id: int) -> ImportRunner:
    if job_id not in RUNNERS:
        RUNNERS[job_id] = ImportRunner(job_id)
    return RUNNERS[job_id]


def start_job(job_id: int) -> None:
    get_runner(job_id).spawn()


def resume_job(db: Session, job: ImportJob) -> None:
    if job.status != "paused_for_human":
        raise ValueError("当前任务不在等待人工验证状态")
    job.status = "running"
    job.current_stage = "继续采集中"
    db.commit()
    runner = get_runner(job.id)
    runner.resume_event.set()
    if runner.task is None or runner.task.done():
        runner.spawn()


def retry_item(db: Session, job: ImportJob, item: ImportJobItem) -> None:
    # 重试前先把这条从原状态对应的计数里减掉，否则重试成功后成功数与失败数会各记一次
    # （任务显示「成功 1 / 失败 1」，进度条按 (成功+失败)/总数 能到 200%）
    if item.status == "failed" and job.failed_count:
        job.failed_count -= 1
    elif item.status == "duplicate" and job.duplicate_count:
        job.duplicate_count -= 1
    elif item.status == "success" and job.success_count:
        job.success_count -= 1
    item.status = "pending"
    item.error_code = None
    item.error_message = None
    if job.status in ("completed", "completed_with_errors", "failed"):
        job.status = "running"
        job.completed_at = None
    db.commit()
    runner = get_runner(job.id)
    if runner.task is None or runner.task.done():
        runner.spawn()


def serialize_job(job: ImportJob) -> dict:
    return {
        "id": job.id,
        "status": job.status,
        "total_count": job.total_count,
        "success_count": job.success_count,
        "failed_count": job.failed_count,
        "duplicate_count": sum(1 for i in job.items if i.status == "duplicate"),
        "current_index": job.current_index,
        "current_url": job.current_url,
        "current_title": job.current_title,
        "current_stage": job.current_stage,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "items": [{
            "id": i.id,
            "source_url": i.source_url,
            "status": i.status,
            "product_id": i.product_id,
            "product_code": (i.product.product_code if i.product else None),
            "error_code": i.error_code,
            "error_message": i.error_message,
            "duplicate_hint": getattr(i, "duplicate_hint", None),
        } for i in sorted(job.items, key=lambda x: x.id)],
    }

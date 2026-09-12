"""新功能回归：平台识别（eBay）、销量入库、导出 Excel、备份目录设置。"""
import io

from fastapi.testclient import TestClient

from app.main import app
from app.services.import_service import detect_platform

client = TestClient(app)


def test_detect_platform():
    assert detect_platform("https://detail.1688.com/offer/123.html") == "1688"
    assert detect_platform("https://www.amazon.com/dp/B0D4VDT8TH") == "amazon"
    assert detect_platform("https://www.ebay.com/itm/389463808242") == "ebay"
    assert detect_platform("https://ebay.de/itm/123456") == "ebay"
    assert detect_platform("https://example.com/x") == "unknown"


def test_ebay_extract_item_id():
    from app.scrapers.ebay.scraper import extract_item_id
    assert extract_item_id("https://www.ebay.com/itm/389463808242?x=1") == "389463808242"
    assert extract_item_id("https://www.ebay.com/other") is None


def test_export_products_xlsx(tmp_path):
    from app.db import SessionLocal
    from app.services.export_service import build_workbook

    with SessionLocal() as db:
        buf, filename = build_workbook(db, "domestic")
    assert "国内商品库" in filename
    content = buf.getvalue()
    assert len(content) > 1000
    # xlsx 本质是 zip（PK 头）
    assert content[:2] == b"PK"

    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(content))
    ws = wb.active
    headers = [c.value for c in ws[1]]
    assert "销量" in headers and "编码" in headers


def test_settings_backup_dir_roundtrip():
    # GET 返回包含新字段
    data = client.get("/api/settings").json()
    assert "backup_dir" in data
    assert "firecrawl_fallback_1688" in data
    # PUT 空字符串可清空（恢复默认目录）
    r = client.put("/api/settings", json={"backup_dir": ""})
    assert r.status_code == 200

"""V2.1 平台方案 / 规格行 / 素材包往返 回归测试。

口径（2026-09-18 用户明确）：**基础素材是底座，平台方案是整套深拷贝出来的独立副本**，
在方案里改价/换图/改规格/删行都只影响本方案。所以这个文件重点保护三条：
  1. 方案行的任何改动**都不回写基础素材**（底座是全量事实）；
  2. 删方案行 = 这个平台不上这个规格，**基础 SKU 池数量不变**；
  3. 素材包文件名的净化规则「导出与传回必须是同一套」，否则归位全对不上。

用内存 SQLite + 临时图片目录，绝不碰真实 data/（与 test_stock_edit 同一套隔离方式）。
"""
import json
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (DraftImage, DraftSku, PlatformDraft, Product,
                        ProductImage, ProductSku, SourceChangeLog,
                        SupplierOffer)
from app.services import draft_service as ds
from app.services import image_asset_service as ias
from app.services.settings_service import ensure_defaults


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    data_dir = tmp_path / "data"
    products = data_dir / "products"
    trash = data_dir / "trash"
    for p in (data_dir, products, trash, trash / "assets"):
        p.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ias, "DATA_DIR", data_dir)
    monkeypatch.setattr(ias, "PRODUCTS_DIR", products)
    monkeypatch.setattr(ias, "TRASH_DIR", trash)
    monkeypatch.setattr(ias, "ASSET_TRASH_DIR", trash / "assets")
    import app.config as config
    monkeypatch.setattr(config, "DATA_DIR", data_dir, raising=False)
    ensure_defaults(session)
    try:
        yield session
    finally:
        session.close()


def _write(path: Path, content: bytes = b"\xff\xd8\xff\xe0fake-jpeg") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


@pytest.fixture
def product(db):
    """一个两规格、带主图/详情图/规格图的商品（规格值含 Windows 非法字符）。"""
    p = Product(product_code="T100", source_platform="1688",
                source_product_id="100", source_title="宠物毛绒玩具",
                source_url="https://detail.1688.com/offer/100.html",
                source_shipping_fee_cents=500, source_weight="0.5kg",
                manual_sale_status="unlisted")
    db.add(p)
    db.flush()
    for i, value in enumerate(["黑色/带帽", "白色"], start=1):
        sku = ProductSku(
            product_id=p.id, internal_sku_code=f"T100-{i:03d}",
            source_sku_id=f"s{i}", source_stock=100,
            source_unit_price_cents=1000 + i,
            list_price_cents=2000 + i,
            manual_sale_status="listed",
            source_specification_json=json.dumps([{"name": "颜色", "value": value}],
                                                 ensure_ascii=False),
            work_specification_json=json.dumps([{"name": "颜色", "value": value}],
                                               ensure_ascii=False))
        db.add(sku)
        db.flush()
        rel = f"products/domestic/T100/sku/{sku.internal_sku_code}.jpg"
        _write(ias.DATA_DIR / rel)
        sku.local_sku_image_path = rel
    for i in (1, 2):
        rel = f"products/domestic/T100/main/{i:03d}.jpg"
        _write(ias.DATA_DIR / rel)
        db.add(ProductImage(product_id=p.id, image_type="main",
                            source_url=f"https://img/{i}.jpg",
                            local_path=rel, sort_order=i))
    for i in (1, 2, 3):
        rel = f"products/domestic/T100/detail/{i:03d}.jpg"
        _write(ias.DATA_DIR / rel)
        db.add(ProductImage(product_id=p.id, image_type="detail",
                            source_url=f"https://img/d{i}.jpg",
                            local_path=rel, sort_order=i))
    rel = "products/domestic/T100/video.mp4"
    _write(ias.DATA_DIR / rel, b"fake-mp4")
    p.local_video_path = rel
    db.commit()
    db.refresh(p)
    return p


def _rows(draft):
    return sorted(draft.skus, key=lambda r: (r.sort_order, r.id))


def _listed(row) -> bool:
    return (row.manual_sale_status or "unlisted") == "listed"


# ---------- 平台定义 ----------

def test_platform_templates_seeded(db):
    codes = [t.code for t in ds.list_templates(db)]
    assert codes == ["xiaohongshu", "xianyu", "ebay", "custom"]
    ebay = ds.template_map(db)["ebay"]
    assert ebay.require_latin_spec is True and ebay.market == "AU"
    # 自定义只是规则的兜底定义，不作为预设平台出现
    assert ds.template_map(db)["custom"].enabled is False


# ---------- 新建方案 = 整套深拷贝 ----------

def test_create_draft_deep_copies_base(db, product):
    """新建方案把底座整套拷过来：文案 + 全部规格行（含价/库存/规格/图）+ 图片组。"""
    draft = ds.create_draft(db, product, "ebay")
    assert draft.title == product.source_title
    rows = _rows(draft)
    assert len(rows) == 2
    # 行的字段与基础逐项一致
    for row, base in zip(rows, sorted(product.skus, key=lambda s: s.id)):
        assert row.internal_sku_code == base.internal_sku_code
        assert row.source_unit_price_cents == base.source_unit_price_cents
        assert row.list_price_cents == base.list_price_cents
        assert row.source_stock == base.source_stock
        assert row.work_specification_json == base.work_specification_json
        assert row.local_sku_image_path == base.local_sku_image_path
        assert row.manual_sale_status == base.manual_sale_status
        assert row.base_source_sku_id == base.source_sku_id
    kinds = [i.image_type for i in draft.images]
    assert kinds.count("main") == 2
    assert kinds.count("detail") == 3
    assert kinds.count("spec") == 2
    assert kinds.count("video") == 1
    # 主图/详情图复制的是「记录」（共享文件，不占额外磁盘）
    assert all(r.image_id is not None
               for r in draft.images if r.image_type in ("main", "detail"))


def test_create_duplicate_platform_draft_rejected(db, product):
    ds.create_draft(db, product, "ebay")
    with pytest.raises(ValueError, match="已有"):
        ds.create_draft(db, product, "ebay")


def test_four_plans_start_identical(db, product):
    """四个方案一开始数据完全一样（用户口径：四套一模一样的页面）。"""
    plans = [ds.create_draft(db, product, code)
             for code in ("xiaohongshu", "xianyu", "ebay")]
    snapshots = []
    for d in plans:
        snapshots.append([(r.internal_sku_code, r.list_price_cents,
                           r.source_stock, r.work_specification_json,
                           r.manual_sale_status) for r in _rows(d)])
    assert snapshots[0] == snapshots[1] == snapshots[2]


# ---------- 红线：方案改动不回写底座 ----------

def test_editing_plan_row_does_not_touch_base(db, product):
    draft = ds.create_draft(db, product, "xiaohongshu")
    row = _rows(draft)[0]
    base_before = {
        s.internal_sku_code: (s.list_price_cents, s.source_stock,
                              s.work_specification_json, s.manual_sale_status,
                              s.local_sku_image_path)
        for s in product.skus
    }
    ds.update_draft_sku(db, draft, row, {
        "list_price_cents": 9999,
        "source_stock": 7,
        "manual_sale_status": "unlisted",
        "work_specification_json": json.dumps(
            [{"name": "颜色", "value": "Black Hooded"}], ensure_ascii=False),
    })
    db.refresh(product)
    after = {
        s.internal_sku_code: (s.list_price_cents, s.source_stock,
                              s.work_specification_json, s.manual_sale_status,
                              s.local_sku_image_path)
        for s in product.skus
    }
    assert after == base_before
    # 方案行确实改了
    db.refresh(row)
    assert row.list_price_cents == 9999 and row.source_stock == 7
    assert row.manual_sale_status == "unlisted"


def test_deleting_plan_row_keeps_base_pool(db, product):
    """删行的语义 = 这个平台不上这个规格；基础 SKU 池永远是全量事实。"""
    draft = ds.create_draft(db, product, "xianyu")
    row = _rows(draft)[0]
    ds.delete_draft_sku(db, draft, row)
    db.refresh(product)
    assert len(product.skus) == 2                    # 底座没少
    assert len(_rows(draft)) == 1
    assert db.query(DraftSku).filter(DraftSku.draft_id == draft.id).count() == 1


def test_plans_are_independent_of_each_other(db, product):
    """同一货不同平台各自改各自的（这是「四个页面」的核心诉求）。"""
    xhs = ds.create_draft(db, product, "xiaohongshu")
    ebay = ds.create_draft(db, product, "ebay")
    ds.update_draft_sku(db, xhs, _rows(xhs)[0], {"manual_sale_status": "unlisted",
                                                "list_price_cents": 8888})
    ds.update_draft_sku(db, ebay, _rows(ebay)[1], {"manual_sale_status": "unlisted"})
    db.refresh(xhs)
    db.refresh(ebay)
    x_rows = {r.internal_sku_code: r for r in _rows(xhs)}
    e_rows = {r.internal_sku_code: r for r in _rows(ebay)}
    assert x_rows["T100-001"].manual_sale_status == "unlisted"
    assert x_rows["T100-001"].list_price_cents == 8888
    assert e_rows["T100-001"].manual_sale_status == "listed"     # 不受 xhs 影响
    assert e_rows["T100-001"].list_price_cents == 2001
    assert e_rows["T100-002"].manual_sale_status == "unlisted"
    assert x_rows["T100-002"].manual_sale_status == "listed"


def test_delete_draft_keeps_base_and_other_drafts(db, product):
    a = ds.create_draft(db, product, "xiaohongshu")
    b = ds.create_draft(db, product, "ebay")
    ds.delete_draft(db, a)
    assert db.query(PlatformDraft).count() == 1
    assert db.query(DraftSku).filter(DraftSku.draft_id == b.id).count() == 2
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id).count() == 5


# ---------- 从底座同步 ----------

def test_sync_adds_only_new_specs(db, product):
    """底座新增规格后同步：只补新增的，方案里改过的行一个字不动。"""
    draft = ds.create_draft(db, product, "ebay")
    ds.update_draft_sku(db, draft, _rows(draft)[0], {"list_price_cents": 7777})

    # 底座新增一个规格 + 换掉现有规格的图
    new_sku = ProductSku(
        product_id=product.id, internal_sku_code="T100-003",
        source_sku_id="s3", source_stock=50, source_unit_price_cents=1200,
        source_specification_json=json.dumps([{"name": "颜色", "value": "蓝色"}],
                                             ensure_ascii=False))
    db.add(new_sku)
    db.commit()
    db.refresh(product)

    result = ds.sync_from_base(db, product, draft)
    assert result["added_skus"] == 1
    db.refresh(draft)
    rows = _rows(draft)
    assert len(rows) == 3
    codes = [r.internal_sku_code for r in rows]
    assert "T100-003" in codes
    # 方案里改过的价没被同步覆盖
    first = next(r for r in rows if r.internal_sku_code == "T100-001")
    assert first.list_price_cents == 7777


def test_sync_is_idempotent(db, product):
    draft = ds.create_draft(db, product, "xianyu")
    assert ds.sync_from_base(db, product, draft)["added_skus"] == 0
    assert len(_rows(draft)) == 2


def test_sync_fills_missing_spec_images(db, product):
    """方案行缺规格图时，同步从底座补上（方案自己换过的不动）。"""
    draft = ds.create_draft(db, product, "ebay")
    row = _rows(draft)[0]
    ds.update_draft_sku(db, draft, row, {"local_sku_image_path": None})
    db.refresh(row)
    assert row.local_sku_image_path is None
    result = ds.sync_from_base(db, product, draft)
    assert result["filled_images"] >= 1
    db.refresh(row)
    assert row.local_sku_image_path


# ---------- 规格文案映射 ----------

def test_spec_mapping_applies_to_rows(db, product):
    draft = ds.create_draft(db, product, "ebay")
    ds.update_draft(db, draft, {"spec_text": {"黑色/带帽": "Black Hooded",
                                              "白色": "White"}})
    db.refresh(draft)
    values = []
    for row in _rows(draft):
        values += [i["value"] for i in ds.localized_spec(row, draft)]
    assert "Black Hooded" in values and "White" in values
    # 底座规格没被改
    base_values = [i["value"] for s in product.skus
                   for i in json.loads(s.work_specification_json)]
    assert "黑色/带帽" in base_values


# ---------- 按规格值批量设上下架 ----------

def test_status_by_spec(db, product):
    draft = ds.create_draft(db, product, "ebay")
    changed = ds.set_draft_sku_status_by_spec(db, draft, "颜色", "白色", "unlisted")
    assert changed == 1
    rows = {r.internal_sku_code: r.manual_sale_status for r in _rows(draft)}
    assert rows["T100-001"] == "listed"      # 黑色/带帽 不动
    assert rows["T100-002"] == "unlisted"


def test_bulk_status_and_delete(db, product):
    draft = ds.create_draft(db, product, "ebay")
    assert ds.bulk_draft_sku_status(db, draft, "unlisted") == 2
    assert all(not _listed(r) for r in _rows(draft))
    assert ds.bulk_draft_sku_status(db, draft, "listed") == 2
    assert all(_listed(r) for r in _rows(draft))
    ids = [r.id for r in _rows(draft)]
    assert ds.bulk_delete_draft_skus(db, draft, ids[:1]) == 1
    db.refresh(draft)
    assert len(_rows(draft)) == 1


def test_bulk_stock(db, product):
    draft = ds.create_draft(db, product, "ebay")
    assert ds.bulk_draft_sku_stock(db, draft, 42) == 2
    assert all(r.source_stock == 42 for r in _rows(draft))


def test_add_manual_row(db, product):
    draft = ds.create_draft(db, product, "xianyu")
    row = ds.add_draft_sku(db, draft, {"spec": "颜色：蓝色", "source_stock": 5})
    assert row.base_sku_id is None
    assert row.internal_sku_code not in [s.internal_sku_code for s in product.skus]
    assert len(_rows(draft)) == 3
    assert len(product.skus) == 2            # 底座不动


def test_unlist_out_of_stock_all_drafts(db, product):
    ds.create_draft(db, product, "xiaohongshu")
    ds.create_draft(db, product, "ebay")
    product.skus[0].source_stock = 0
    db.commit()
    ds.unlist_out_of_stock_all_drafts(db, product.id)
    for draft in db.query(PlatformDraft).all():
        rows = {r.internal_sku_code: r.manual_sale_status for r in _rows(draft)}
        assert rows["T100-001"] == "unlisted"


def test_spec_dims_listing(db, product):
    dims = ds.unspec_value_options(product)
    assert dims == [{"name": "颜色", "values": ["黑色/带帽", "白色"]}]


# ---------- 图片组 ----------

def test_draft_image_delete_only_removes_record(db, product):
    draft = ds.create_draft(db, product, "ebay")
    row = next(r for r in draft.images if r.image_type == "main")
    before_files = len(list((ias.PRODUCTS_DIR / "domestic" / "T100").rglob("*.jpg")))
    ds.remove_draft_image(db, draft, row.id)
    after_files = len(list((ias.PRODUCTS_DIR / "domestic" / "T100").rglob("*.jpg")))
    assert after_files == before_files
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id).count() == 5


def test_draft_spec_image_override_only_affects_own_draft(db, product):
    xhs = ds.create_draft(db, product, "xiaohongshu")
    ebay = ds.create_draft(db, product, "ebay")
    own_rel = "products/domestic/T100/platform/xiaohongshu/spec-黑色_带帽.jpg"
    _write(ias.DATA_DIR / own_rel, b"draft-specific")
    ds.add_draft_image(db, xhs, "spec", None, own_rel, "黑色/带帽")

    base_images = {i.id: i for i in product.images}
    xhs_path = ds.draft_image_for_sku(xhs, _rows(xhs)[0], base_images)
    ebay_path = ds.draft_image_for_sku(ebay, _rows(ebay)[0], base_images)
    assert xhs_path == own_rel                                 # 本方案换了
    assert ebay_path == _rows(ebay)[0].local_sku_image_path      # 其他方案不变
    assert product.skus[0].local_sku_image_path not in (xhs_path,)  # 底座不变


def test_copy_images_from_base_adds_missing(db, product):
    draft = ds.create_draft(db, product, "ebay")
    for row in [r for r in draft.images if r.image_type == "detail"]:
        ds.remove_draft_image(db, draft, row.id)
    added = ds.copy_draft_images_from_base(db, product, draft, "detail")
    assert added == 3
    db.refresh(draft)
    assert len([r for r in draft.images if r.image_type == "detail"]) == 3
    # 幂等
    assert ds.copy_draft_images_from_base(db, product, draft, "detail") == 0


# ---------- 就绪度 ----------

def test_readiness_counts_only_listed_rows(db, product):
    """方案行默认继承底座的「已上架」，把行设成不上架后「有上架规格」才算通过。"""
    draft = ds.create_draft(db, product, "ebay")
    result = ds.score_draft(db, product, draft)
    listed_item = next(i for i in result["items"] if i["key"] == "has_listed")
    assert listed_item["passed"] is True

    ds.bulk_draft_sku_status(db, draft, "unlisted")
    result = ds.score_draft(db, product, draft)
    listed_item = next(i for i in result["items"] if i["key"] == "has_listed")
    assert listed_item["passed"] is False


def test_readiness_spec_localized_after_mapping(db, product):
    draft = ds.create_draft(db, product, "ebay")
    ds.update_draft(db, draft, {
        "title": "Pet Plush Toy", "description": "Cute plush toy",
        "spec_text": {"黑色/带帽": "Black Hooded", "白色": "White"}})
    db.refresh(draft)
    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "spec_localized")
    assert item["passed"] is True


def test_readiness_flags_chinese_spec_on_overseas(db, product):
    draft = ds.create_draft(db, product, "ebay")
    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "spec_localized")
    assert item["passed"] is False
    assert "黑色/带帽" in item["detail"]


def test_readiness_reports_missing_spec_image(db, product):
    draft = ds.create_draft(db, product, "xiaohongshu")
    for row in [r for r in draft.images if r.image_type == "spec"]:
        ds.remove_draft_image(db, draft, row.id)
    ds.update_draft_sku(db, draft, _rows(draft)[0], {"local_sku_image_path": None})
    db.refresh(draft)
    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "spec_images")
    assert item["passed"] is False


def test_readiness_below_suggested_price(db, product):
    draft = ds.create_draft(db, product, "xiaohongshu")
    ds.bulk_draft_sku_status(db, draft, "listed")
    ds.bulk_draft_sku_stock(db, draft, 100)
    for row in _rows(draft):
        ds.update_draft_sku(db, draft, row, {"list_price_cents": 100})
    db.refresh(draft)
    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "price_ok")
    assert item["passed"] is False


def test_readiness_weights_sum_to_100(db, product):
    draft = ds.create_draft(db, product, "xiaohongshu")
    result = ds.score_draft(db, product, draft)
    assert sum(i["weight"] for i in result["items"]) == 100
    assert 0 <= result["score"] <= 100


def test_serialize_draft_sku_has_base_sku_shape(db, product):
    """方案行必须与基础 SKU 行同形状，前端才能用同一张表格。"""
    draft = ds.create_draft(db, product, "ebay")
    payload = ds.serialize_draft(db, product, draft)
    base_shape = set(ds.serialize_sku.__code__.co_varnames)   # 仅为可读性占位
    assert base_shape  # noqa: B015
    row = payload["skus"][0]
    for key in ("id", "internal_sku_code", "source_spec", "work_spec",
                "spec_display", "manual_sale_status", "local_sku_image_path",
                "source_unit_price_cents", "source_stock", "stock_status",
                "tier_prices", "list_price_cents", "pricing"):
        assert key in row, key
    # 方案专属字段
    for key in ("base_sku_id", "platform_sku_code", "is_listed",
                "spec_image_url", "localized_spec", "edited_fields"):
        assert key in row, key


def test_serialize_marks_edited_fields(db, product):
    draft = ds.create_draft(db, product, "ebay")
    row = _rows(draft)[0]
    ds.update_draft_sku(db, draft, row, {"list_price_cents": 5000})
    db.refresh(draft)
    payload = ds.serialize_draft(db, product, draft)
    edited = next(s for s in payload["skus"]
                  if s["internal_sku_code"] == row.internal_sku_code)
    assert "price" in edited["edited_fields"]
    untouched = next(s for s in payload["skus"]
                     if s["internal_sku_code"] != row.internal_sku_code)
    assert untouched["edited_fields"] == []


def test_product_plans_payload(db, product):
    ds.create_draft(db, product, "ebay")
    plans = ds.product_plans(db, product)
    assert [t["code"] for t in plans["templates"]] == [
        "xiaohongshu", "xianyu", "ebay", "custom"]
    assert len(plans["drafts"]) == 1
    assert plans["base_sku_count"] == 2
    assert plans["spec_dims"][0]["name"] == "颜色"


# ---------- 自定义名称方案（v0.2.3 用户口径：方案全部由用户自己新建） ----------

def test_custom_draft_requires_name(db, product):
    with pytest.raises(ValueError, match="名称"):
        ds.create_draft(db, product, "custom", "")


def test_custom_draft_encoded_by_name(db, product):
    """自定义方案按名称编码（custom-<名称>）：同名去重、不同名可共存、显示名即名称。"""
    draft = ds.create_draft(db, product, "custom", "淘宝")
    assert draft.platform == "custom-淘宝"
    assert ds.serialize_draft(db, product, draft)["platform_label"] == "淘宝"
    with pytest.raises(ValueError, match="已有"):
        ds.create_draft(db, product, "custom", "淘宝")
    other = ds.create_draft(db, product, "custom", "拼多多")
    assert other.platform == "custom-拼多多"
    # 名称里的 Windows 非法字符要被净化（platform 值会落进目录名）
    bad = ds.create_draft(db, product, "custom", "a/b:c")
    assert "/" not in bad.platform and ":" not in bad.platform


def test_custom_draft_uses_custom_template_rules(db, product):
    """自定义方案的规则沿用「自定义」平台定义（标题上限 60，而不是退化成 0）。"""
    draft = ds.create_draft(db, product, "custom", "测试渠道")
    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "title")
    assert item["passed"] is True
    assert result["platform_label"] == "测试渠道"


def test_overview_lists_only_existing_plan_platforms(db, product):
    """概览条只返回**实际建过**方案的平台（一个没建 → 空列表 → 前端不显示切换按钮）。"""
    from app.services.audit_service import overview_counts
    assert overview_counts(db, library="domestic")["plan_platforms"] == []
    ds.create_draft(db, product, "ebay")
    ds.create_draft(db, product, "custom", "淘宝")
    plans = overview_counts(db, library="domestic")["plan_platforms"]
    assert [(p["platform"], p["label"]) for p in plans] == [
        ("ebay", "eBay"), ("custom-淘宝", "淘宝")]


# ---------- F4 导出素材包 ----------

def test_asset_package_structure_and_naming(db, product):
    buf, filename = ias.build_asset_package(db, product, None)
    assert filename.startswith("T100-") and filename.endswith("素材包.zip")
    with zipfile.ZipFile(buf) as zf:
        names = zf.namelist()
    root = names[0].split("/")[0]
    assert f"{root}/01-主图/main-01.jpg" in names
    assert f"{root}/02-详情图/detail-01.jpg" in names
    assert f"{root}/04-视频/video-01.mp4" in names
    assert f"{root}/商品信息.txt" in names
    spec_names = [n for n in names if "/03-规格图/" in n]
    assert any("spec-黑色_带帽.jpg" in n for n in spec_names)
    assert any("spec-白色.jpg" in n for n in spec_names)


def test_asset_package_info_txt_has_mapping(db, product):
    buf, _ = ias.build_asset_package(db, product, None)
    with zipfile.ZipFile(buf) as zf:
        info = zf.read(f"{zf.namelist()[0].split('/')[0]}/商品信息.txt").decode("utf-8")
    assert "T100-001" in info
    assert "spec-黑色_带帽.jpg" in info
    assert "黑色/带帽" in info


# ---------- F5 批量传回 ----------

def _make_package_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "A0001-宠物毛绒玩具"
    (folder / "01-主图").mkdir(parents=True)
    (folder / "02-详情图").mkdir(parents=True)
    (folder / "03-规格图").mkdir(parents=True)
    (folder / "01-主图" / "main-01.jpg").write_bytes(b"new-main-1")
    (folder / "02-详情图" / "detail-01.jpg").write_bytes(b"new-detail-1")
    (folder / "02-详情图" / "detail-02.jpg").write_bytes(b"new-detail-2")
    (folder / "03-规格图" / "spec-黑色_带帽.jpg").write_bytes(b"new-spec-black")
    return folder


def test_preview_import_reports_counts_and_missing(db, product, tmp_path):
    folder = _make_package_folder(tmp_path)
    result = ias.preview_import(db, product, str(folder), "base", None)
    assert result["main"] == 1 and result["detail"] == 2 and result["spec"] == 1
    assert result["missing_spec_values"] == ["白色"]
    assert any("规格图缺失" in w for w in result["warnings"])


def test_import_asset_folder_rebuilds_order_and_matches_spec(db, product, tmp_path):
    folder = _make_package_folder(tmp_path)
    res = ias.import_asset_folder(db, product, str(folder), "base", None)
    assert res["imported"]["main"] == 1
    assert res["imported"]["detail"] == 2
    assert res["imported"]["spec"] == 1
    assert res["missing_spec_values"] == ["白色"]
    mains = db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").order_by(ProductImage.sort_order).all()
    assert len(mains) == 1 and mains[0].sort_order == 1
    db.refresh(product.skus[0])
    assert Path(ias.DATA_DIR / product.skus[0].local_sku_image_path
                ).read_bytes() == b"new-spec-black"
    assert product.skus[1].local_sku_image_path.endswith("T100-002.jpg")
    assert any((ias.ASSET_TRASH_DIR / res["batch_id"]).iterdir())


def test_import_then_undo_restores_previous_state(db, product, tmp_path):
    folder = _make_package_folder(tmp_path)
    before = sorted((i.image_type, i.sort_order, i.local_path) for i in
                    db.query(ProductImage).filter(
                        ProductImage.product_id == product.id).all())
    before_sku = product.skus[0].local_sku_image_path
    res = ias.import_asset_folder(db, product, str(folder), "base", None)
    assert ias.latest_undoable_batch(db)["batch_id"] == res["batch_id"]
    ias.undo_import(db, res["batch_id"])
    after = sorted((i.image_type, i.sort_order, i.local_path) for i in
                   db.query(ProductImage).filter(
                       ProductImage.product_id == product.id).all())
    assert after == before
    db.refresh(product.skus[0])
    assert product.skus[0].local_sku_image_path == before_sku
    assert ias.latest_undoable_batch(db)["batch_id"] is None
    with pytest.raises(ValueError, match="已经撤销过"):
        ias.undo_import(db, res["batch_id"])


def test_import_to_draft_does_not_touch_base(db, product, tmp_path):
    xhs = ds.create_draft(db, product, "xiaohongshu")
    ebay = ds.create_draft(db, product, "ebay")
    folder = _make_package_folder(tmp_path)
    base_before = db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").count()
    ebay_main_before = len([r for r in ebay.images if r.image_type == "main"])
    ias.import_asset_folder(db, product, str(folder), "draft", xhs)
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").count() == base_before
    db.refresh(ebay)
    assert len([r for r in ebay.images if r.image_type == "main"]) == ebay_main_before
    db.refresh(xhs)
    own = [r for r in xhs.images if r.image_type == "main" and r.local_path]
    assert len(own) == 1
    assert "/platform/xiaohongshu/" in own[0].local_path


def test_import_batch_matches_by_product_code(db, product, tmp_path):
    root = tmp_path / "我的素材包"
    for sub in ("T100-宠物毛绒玩具", "A999-不存在的商品"):
        d = root / sub / "01-主图"
        d.mkdir(parents=True)
        (d / "main-01.jpg").write_bytes(b"x")
    res = ias.import_asset_batch(db, str(root), "base", None)
    assert res["matched_products"] == 1
    unmatched = [r for r in res["results"] if not r.get("matched")]
    assert len(unmatched) == 1 and "A999" in unmatched[0]["folder"]


def test_import_empty_folder_keeps_everything(db, product, tmp_path):
    folder = tmp_path / "空包"
    folder.mkdir()
    res = ias.import_asset_folder(db, product, str(folder), "base", None)
    assert res["imported"]["main"] == 0
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id).count() == 5


# ---------- F6 清空 + 上传 ----------

def test_clear_assets_moves_to_trash_and_is_undoable(db, product):
    res = ias.clear_assets(db, product, "base", None, ["main"])
    assert res["cleared"] == ["main"]
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").count() == 0
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "detail").count() == 3
    ias.undo_import(db, res["batch_id"])
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").count() == 2


def test_upload_assets_to_base_and_draft(db, product):
    saved = ias.save_uploaded_files(db, product, "base", None, "main",
                                   [("a.jpg", b"aaa"), ("b.jpg", b"bbb")])
    assert saved == 2
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").count() == 4
    draft = ds.create_draft(db, product, "ebay")
    saved = ias.save_uploaded_files(db, product, "draft", draft, "main",
                                    [("c.jpg", b"ccc")])
    assert saved == 1
    db.refresh(draft)
    own = [r for r in draft.images if r.image_type == "main" and r.local_path]
    assert len(own) == 1 and "platform/ebay" in own[0].local_path


def test_upload_spec_image_requires_value(db, product):
    with pytest.raises(ValueError, match="规格值"):
        ias.save_uploaded_files(db, product, "base", None, "spec",
                                [("s.jpg", b"x")], "")
    saved = ias.save_uploaded_files(db, product, "base", None, "spec",
                                    [("s.jpg", b"newblack")], "黑色/带帽")
    assert saved == 1
    db.refresh(product.skus[0])
    assert Path(ias.DATA_DIR / product.skus[0].local_sku_image_path
                ).read_bytes() == b"newblack"


# ---------- F14 上架素材包 ----------

def test_listing_package_continuous_renumbering(db, product):
    """只含本平台上架的规格，并重新连续编号（避免 001、003、007 断号）。"""
    draft = ds.create_draft(db, product, "ebay")
    ds.update_draft_sku(db, draft, _rows(draft)[0], {"manual_sale_status": "unlisted"})
    db.refresh(draft)
    buf, filename = ias.build_listing_package(db, draft)
    with zipfile.ZipFile(buf) as zf:
        names = zf.namelist()
        root = names[0].split("/")[0]
        txt = zf.read(f"{root}/上架信息.txt").decode("utf-8")
    listed_lines = [ln for ln in txt.splitlines() if ln.startswith("  T100-")]
    assert len(listed_lines) == 1
    assert listed_lines[0].startswith("  T100-001")
    assert "原编码 T100-002" in txt
    assert any("规格图/T100-001-" in n for n in names)
    db.refresh(draft)
    assert _rows(draft)[1].platform_sku_code == "T100-001"


# ---------- 净化规则（红线） ----------

def test_spec_name_sanitization_is_symmetric():
    """导出与传回必须用同一套净化规则（V2.1 红线）。"""
    cases = {
        "黑色/带帽": "黑色_带帽",
        'a<b>c:d"e': "a_b_c_d_e",
        "x\\y|z?w*": "x_y_z_w_",
        "  空格  ": "空格",
        "尾点. ": "尾点",
        "a" * 80: "a" * 50,
        "": "未命名",
    }
    for raw, expected in cases.items():
        assert ias.sanitize_spec_value(raw) == expected, raw
        assert ias.sanitize_spec_value(ias.sanitize_spec_value(raw)) == expected


def test_kind_of_file_recognition():
    assert ias._kind_of_file("main-01.jpg") == "main"
    assert ias._kind_of_file("detail-12.PNG") == "detail"
    assert ias._kind_of_file("spec-黑色.jpg") == "spec"
    assert ias._kind_of_file("video-01.mp4") == "video"
    assert ias._kind_of_file("随便.jpg") is None


# ---------- 备选货源模型层 ----------

def test_supplier_offer_primary_flag(db, product):
    from app.models import Supplier
    sup = Supplier(shop_name="某店铺")
    db.add(sup)
    db.flush()
    db.add(SupplierOffer(product_id=product.id, supplier_id=sup.id,
                         source_url="https://a", source_price_cents=1000,
                         is_primary=True))
    db.add(SupplierOffer(product_id=product.id, supplier_id=None,
                         source_url="https://b", source_price_cents=900,
                         is_primary=False))
    db.commit()
    rows = ds.sources_for_product(db, product.id)
    assert len(rows) == 2
    assert rows[0].is_primary is True


def test_source_change_log_written(db):
    ds.log_source_change(db, 1, "price_up", "12.80", "15.60",
                         severity="important")
    db.commit()
    row = db.query(SourceChangeLog).first()
    assert row.change_type == "price_up"
    assert row.before_value == "12.80" and row.after_value == "15.60"

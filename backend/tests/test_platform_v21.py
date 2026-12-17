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


def test_delete_plans_only_removes_that_platform(db, product):
    """商品库切在方案视图点「删除」= 删方案：底座与其他方案都不动（2026-09-20 修）。

    以前这个按钮走的是删商品接口，在 eBay 方案视图里一删，1688 底座连同图片
    和其他方案全被删掉了。
    """
    ebay = ds.create_draft(db, product, "ebay")
    ds.create_draft(db, product, "xiaohongshu")
    base_sku_ids = sorted(s.id for s in product.skus)
    base_image_ids = sorted(i.id for i in product.images)

    assert ds.delete_plans(db, [product.id], "ebay") == 1

    assert db.get(Product, product.id) is not None            # 商品还在
    assert sorted(s.id for s in product.skus) == base_sku_ids  # 基础规格一行没少
    assert sorted(i.id for i in product.images) == base_image_ids
    assert db.get(PlatformDraft, ebay.id) is None             # 该方案没了
    left = {d["platform"] for d in ds.product_plans(db, product)["drafts"]}
    assert left == {"xiaohongshu"}


def test_delete_plans_endpoint_skips_products_without_plan(db, product):
    """接口层：只删指定平台的方案；没建过该方案的商品自动跳过，空选择直接报错。"""
    from fastapi import HTTPException

    from app.api.drafts import BatchDeletePlansIn, delete_plans_batch

    ds.create_draft(db, product, "ebay")
    other = Product(product_code="T200", source_platform="1688",
                    source_title="没建过方案的商品")
    db.add(other)
    db.commit()

    res = delete_plans_batch(BatchDeletePlansIn(
        product_ids=[product.id, other.id], platform="ebay"), db)
    assert res == {"deleted": 1}
    assert db.get(Product, product.id) is not None
    assert db.get(Product, other.id) is not None

    with pytest.raises(HTTPException):
        delete_plans_batch(BatchDeletePlansIn(product_ids=[], platform="ebay"), db)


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


# ---------- 规格文案映射（v0.2.12 已下线，守门：传了也不能有副作用） ----------

def test_spec_text_mapping_removed(db, product):
    draft = ds.create_draft(db, product, "ebay")
    before = [json.loads(r.work_specification_json) for r in _rows(draft)]
    ds.update_draft(db, draft, {"spec_text": {"黑色/带帽": "Black Hooded"},
                                "default_price_cents": 9900,
                                "default_stock": 5})
    db.refresh(draft)
    assert draft.default_price_cents is None
    assert draft.default_stock is None
    assert [json.loads(r.work_specification_json) for r in _rows(draft)] == before
    # localized_spec 不再吃 draft 参数（映射层已删）
    assert ds.localized_spec(_rows(draft)[0])[0]["value"] == "黑色/带帽"


def test_no_default_price_fallback(db, product):
    """v0.2.12：行没定价就如实报未定价，不再拿方案默认售价兜底。"""
    draft = ds.create_draft(db, product, "ebay")
    row = _rows(draft)[0]
    row.list_price_cents = None
    db.commit()

    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "priced")
    assert item["passed"] is False and "1 个" in item["detail"]

    payload = ds.serialize_draft(db, product, draft)
    unpriced = next(s for s in payload["skus"]
                    if s["internal_sku_code"] == row.internal_sku_code)
    assert unpriced["draft_price_cents"] is None


def test_bulk_set_shipping_fee(db, product):
    """批量修改原运费（v0.2.12）：0 = 起批免运费，空 = 清除，负数拒绝。"""
    from app.services import product_service as ps
    assert product.source_shipping_fee_cents == 500
    ps.bulk_update(db, "set_shipping_fee", [product.id], {"shipping_fee_cents": 0})
    db.refresh(product)
    assert product.source_shipping_fee_cents == 0
    ps.bulk_update(db, "set_shipping_fee", [product.id], {"shipping_fee_cents": None})
    db.refresh(product)
    assert product.source_shipping_fee_cents is None
    with pytest.raises(ValueError):
        ps.bulk_update(db, "set_shipping_fee", [product.id],
                       {"shipping_fee_cents": -1})


# ---------- 素材包导出/传回（v0.2.12：方案删掉的规格不再出包 + 直接复制） ----------

def test_asset_items_spec_filtered_by_plan_rows(db, product):
    """方案里删掉的规格，其规格图不再出现在素材包（A0022 用户口径）。"""
    from app.services import image_asset_service as ias
    draft = ds.create_draft(db, product, "ebay")
    items = ias.asset_items(db, product, draft)
    assert {i["spec_value"] for i in items["spec"]} == {"黑色/带帽", "白色"}

    row = next(r for r in draft.skus
               if json.loads(r.work_specification_json)[0]["value"] == "白色")
    ds.delete_draft_sku(db, draft, row)
    db.expire(draft, ["skus"])
    items = ias.asset_items(db, product, draft)
    assert {i["spec_value"] for i in items["spec"]} == {"黑色/带帽"}, \
        "删掉的规格（含图片组遗留的孤儿规格图）不该再出包"


def test_copy_asset_package_to_folder(db, product, tmp_path):
    """导出 = 直接复制到本地目录：无 商品信息.txt，四类目录齐全，
    重复导出受管子目录先清后拷（文件数不翻倍）。"""
    from app.services import image_asset_service as ias
    draft = ds.create_draft(db, product, "ebay")
    dest = tmp_path / "out"
    r = ias.copy_asset_package(db, product, draft, dest, include_video=True)
    assert r["copied"] >= 1
    assert (dest / "01-主图").is_dir() and (dest / "03-规格图").is_dir()
    assert (dest / "04-视频").is_dir()
    assert not (dest / "商品信息.txt").exists(), "商品信息不该进素材包"
    n_first = sum(1 for p in dest.rglob("*") if p.is_file())
    ias.copy_asset_package(db, product, draft, dest, include_video=True)
    n_second = sum(1 for p in dest.rglob("*") if p.is_file())
    assert n_second == n_first, "重复导出不该堆积旧文件"


def test_import_draft_ignores_deleted_spec_files(db, product, tmp_path):
    """传回方案：方案里删掉的规格，包里多出的 spec-xxx 文件被忽略不写回。"""
    from app.services import image_asset_service as ias
    draft = ds.create_draft(db, product, "ebay")
    row = next(r for r in draft.skus
               if json.loads(r.work_specification_json)[0]["value"] == "白色")
    ds.delete_draft_sku(db, draft, row)
    db.expire(draft, ["skus"])

    folder = tmp_path / "pack"
    (folder / "01-主图").mkdir(parents=True)
    (folder / "03-规格图").mkdir()
    (folder / "01-主图" / "main-01.jpg").write_bytes(b"new-main")
    (folder / "03-规格图" / "spec-黑色_带帽.jpg").write_bytes(b"new-black")
    (folder / "03-规格图" / "spec-白色.jpg").write_bytes(b"orphan")

    r = ias.import_asset_folder(db, product, str(folder), "draft", draft)
    assert r["imported"]["spec"] == 1, "只有方案现存规格的规格图被归位"
    db.expire(draft, ["images"])          # expire_on_commit=False，集合是提交前的旧引用
    values = {img.spec_value for img in draft.images if img.image_type == "spec"}
    assert values == {"黑色/带帽"}, "孤儿规格不应被写回"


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


def test_readiness_spec_localized_after_edit(db, product):
    """海外方案规格值改成英文后就绪度得分（映射已删，直接改行编辑稿）。"""
    draft = ds.create_draft(db, product, "ebay")
    ds.update_draft(db, draft, {
        "title": "Pet Plush Toy", "description": "Cute plush toy"})
    for r in _rows(draft):
        spec = json.loads(r.work_specification_json)
        for item in spec:
            item["value"] = {"黑色/带帽": "Black Hooded", "白色": "White"}.get(
                item["value"], item["value"])
        r.work_specification_json = json.dumps(spec, ensure_ascii=False)
    db.commit()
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


def test_import_draft_twice_is_idempotent(db, product, tmp_path):
    """同包传回两次（压图重传场景）：整类重建，绝不追加重复行。

    2026-09-23 用户实测「同名图重传后每类多一张一模一样的」——事后查明是
    后端旧进程内存里的追加式实现，磁盘代码本就是重建语义。本用例锁死
    「同名重传 = 覆盖」，防止再退化。
    """
    ebay = ds.create_draft(db, product, "ebay")
    folder = _make_package_folder(tmp_path)
    ias.import_asset_folder(db, product, str(folder), "draft", ebay)

    def snapshot():
        db.expire(ebay, ["images"])
        rows = list(ebay.images)
        pick = lambda t: sorted(r.local_path for r in rows if r.image_type == t)
        return {t: pick(t) for t in ("main", "detail", "spec")}

    first = snapshot()
    assert len(first["main"]) == 1 and len(first["detail"]) == 2

    # 第二次传回：命名数量不变，只换内容（模拟压缩后重传）
    (folder / "01-主图" / "main-01.jpg").write_bytes(b"compressed-main-1")
    ias.import_asset_folder(db, product, str(folder), "draft", ebay)

    second = snapshot()
    assert second == first, "同包重传必须整类重建，不能多出重复行"
    db.expire(ebay, ["images"])
    main_row = next(r for r in ebay.images if r.image_type == "main")
    assert (ias.DATA_DIR / main_row.local_path).read_bytes() == b"compressed-main-1"


def test_translated_spec_values_bridge_export_and_import(db, product, tmp_path):
    """翻译把方案规格值改成外文后，规格图链路必须仍然通畅（2026-09-23 用户实测）。

    方案行 work=英文、图片行/底座还挂中文源值（旧数据未同步的状态）：
    导出按英文现值命名出包；传回英文命名与旧中文命名的文件都能归位。
    """
    ebay = ds.create_draft(db, product, "ebay")
    mapping = {"黑色/带帽": "Black w/ Hood", "白色": "White"}
    for r in _rows(ebay):
        spec = json.loads(r.work_specification_json)
        spec[0]["value"] = mapping[spec[0]["value"]]
        r.work_specification_json = json.dumps(spec, ensure_ascii=False)
    db.commit()

    # 导出：规格图按方案现值（英文）命名，内容取底座/图片行里的旧文件
    items = ias.asset_items(db, product, ebay)
    names = [i["name"] for i in items["spec"]]
    assert any("Black w_ Hood" in n for n in names), names
    assert any("White" in n for n in names), names
    assert not any("黑色" in n or "白色" in n for n in names), names

    # 传回：英文命名的包能归位
    folder = tmp_path / "pack-en"
    (folder / "03-规格图").mkdir(parents=True)
    (folder / "03-规格图" / "spec-Black w_ Hood.jpg").write_bytes(b"img-black-en")
    res = ias.import_asset_folder(db, product, str(folder), "draft", ebay)
    assert res["imported"]["spec"] == 1
    assert res["missing_spec_values"] == ["White"]
    db.expire(ebay, ["images"])
    own = [r for r in ebay.images if r.image_type == "spec" and r.local_path
           and "/platform/ebay/" in r.local_path]
    assert len(own) == 1 and own[0].spec_value == "Black w/ Hood"

    # 传回：旧中文命名的包（翻译前的导出）也能按别名归位；包里没有的规格照常报缺失
    folder2 = tmp_path / "pack-legacy"
    (folder2 / "03-规格图").mkdir(parents=True)
    (folder2 / "03-规格图" / "spec-白色.jpg").write_bytes(b"img-white-legacy")
    res2 = ias.import_asset_folder(db, product, str(folder2), "draft", ebay)
    assert res2["imported"]["spec"] == 1
    assert res2["missing_spec_values"] == ["Black w/ Hood"]


def test_copy_batch_respects_product_ids(db, product, tmp_path):
    """导出素材勾几个导几个：product_ids 过滤（2026-09-24 用户实测「选一个也全导」）。"""
    from app.api.drafts import CopyAssetBatchIn, copy_asset_package_batch

    p2 = Product(product_code="T101", source_platform="1688",
                 source_product_id="101", source_title="第二件",
                 source_url="https://detail.1688.com/offer/101.html",
                 source_shipping_fee_cents=500, manual_sale_status="unlisted")
    db.add(p2)
    db.commit()

    payload = CopyAssetBatchIn(root=str(tmp_path / "out"), library="domestic",
                               product_ids=[product.id])
    res = copy_asset_package_batch(payload, db)
    assert [x["product_code"] for x in res["products"]] == ["T100"], "勾了谁就只导谁"

    payload_all = CopyAssetBatchIn(root=str(tmp_path / "out2"), library="domestic")
    res2 = copy_asset_package_batch(payload_all, db)
    assert sorted(x["product_code"] for x in res2["products"]) == ["T100", "T101"]


def test_update_draft_sku_overwrites_existing_spec_image(db, product):
    """抽屉单独换规格图：图片组里已有规格图行（own/共享）时必须覆盖指向，
    否则上传成功但抽屉/导出/上架包永远显示旧图（2026-09-23 用户实测）。"""
    ebay = ds.create_draft(db, product, "ebay")
    row = _rows(ebay)[0]
    db.expire(ebay, ["images"])
    before = next(i for i in ebay.images
                  if i.image_type == "spec" and (i.spec_value or "") == "黑色/带帽")
    assert before.local_path, "create_draft 出的规格图行应带路径（own 或共享）"

    new_rel = "products/domestic/T100/platform/ebay/spec-new.jpg"
    _write(ias.DATA_DIR / new_rel, b"new-upload")
    ds.update_draft_sku(db, ebay, row, {"local_sku_image_path": new_rel})

    db.expire(ebay, ["images"])
    img = next(i for i in ebay.images
               if i.image_type == "spec" and (i.spec_value or "") == "黑色/带帽")
    assert img.local_path == new_rel, "已有规格图行也必须被替换指向"
    assert ds.draft_image_for_sku(ebay, row, {}) == new_rel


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

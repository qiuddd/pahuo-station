"""V2.1 平台方案 / 规格子集 / 素材包往返 回归测试。

用内存 SQLite + 临时图片目录，绝不碰真实 data/（与 test_stock_edit 同一套隔离方式）。
重点保护两条红线：
  1. 基础素材（Product/ProductSku/ProductImage）行为完全不变，平台方案只增自己的记录；
  2. 规格图文件名的净化规则「导出与传回必须是同一套」，否则归位全对不上。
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
    # 图片目录整体搬到临时目录，避免污染真实 data/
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
    specs = [("颜色", "黑色/带帽"), ("颜色", "白色")]
    for i, spec in enumerate(specs, start=1):
        sku = ProductSku(
            product_id=p.id, internal_sku_code=f"T100-{i:03d}",
            source_sku_id=f"s{i}", source_stock=100,
            source_unit_price_cents=1000 + i,
            list_price_cents=2000 + i,
            source_specification_json=json.dumps([{"name": spec[0], "value": spec[1]}],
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


# ---------- F1 平台方案 ----------

def test_platform_templates_seeded(db):
    codes = [t.code for t in ds.list_templates(db)]
    assert codes == ["xiaohongshu", "xianyu", "ebay"]
    ebay = ds.template_map(db)["ebay"]
    assert ebay.require_latin_spec is True and ebay.market == "AU"


def test_create_draft_copies_base_material(db, product):
    draft = ds.create_draft(db, product, "ebay")
    assert draft.title == product.source_title
    # 规格子集：默认全部上架（用户再去掉不上的）
    assert len(draft.skus) == 2 and all(s.is_listed for s in draft.skus)
    # 图片组：主图/详情图复制「记录」共享文件；规格图按规格值登记
    kinds = [i.image_type for i in draft.images]
    assert kinds.count("main") == 2
    assert kinds.count("detail") == 3
    assert kinds.count("spec") == 2
    assert kinds.count("video") == 1
    main_rows = [i for i in draft.images if i.image_type == "main"]
    assert all(r.image_id is not None for r in main_rows)   # 引用基础素材 = 不占额外磁盘


def test_create_duplicate_platform_draft_rejected(db, product):
    ds.create_draft(db, product, "ebay")
    with pytest.raises(ValueError, match="已有"):
        ds.create_draft(db, product, "ebay")


def test_base_material_untouched_by_draft(db, product):
    """红线：加了平台方案不能改变基础素材本身。"""
    before = {
        "title": product.work_title,
        "list_prices": [s.list_price_cents for s in product.skus],
        "sku_status": [s.manual_sale_status for s in product.skus],
        "images": len(product.images),
        "sku_paths": [s.local_sku_image_path for s in product.skus],
    }
    draft = ds.create_draft(db, product, "xiaohongshu")
    ds.update_draft(db, draft, {"title": "小红书标题", "default_price_cents": 3900})
    ds.set_sku_listed(db, draft, [{"product_sku_id": product.skus[0].id,
                                   "is_listed": False,
                                   "price_cents": 9900}])
    db.refresh(product)
    assert product.work_title == before["title"]
    assert [s.list_price_cents for s in product.skus] == before["list_prices"]
    assert [s.manual_sale_status for s in product.skus] == before["sku_status"]
    assert len(product.images) == before["images"]
    assert [s.local_sku_image_path for s in product.skus] == before["sku_paths"]


def test_delete_draft_keeps_base_and_other_drafts(db, product):
    a = ds.create_draft(db, product, "xiaohongshu")
    b = ds.create_draft(db, product, "ebay")
    ds.delete_draft(db, a)
    assert db.query(PlatformDraft).count() == 1
    assert db.query(DraftSku).filter(DraftSku.draft_id == b.id).count() == 2
    # 基础素材图片不受影响
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id).count() == 5


# ---------- F2 规格上架子集 ----------

def test_spec_subset_independent_per_platform(db, product):
    """同一货不同平台卖不同规格（V2.1 §6 的核心诉求）。"""
    xhs = ds.create_draft(db, product, "xiaohongshu")
    ebay = ds.create_draft(db, product, "ebay")
    sku_a, sku_b = product.skus

    ds.set_sku_listed(db, xhs, [{"product_sku_id": sku_a.id, "is_listed": True},
                                {"product_sku_id": sku_b.id, "is_listed": False}])
    ds.set_sku_listed(db, ebay, [{"product_sku_id": sku_a.id, "is_listed": False},
                                 {"product_sku_id": sku_b.id, "is_listed": True}])
    assert [r.is_listed for r in sorted(xhs.skus, key=lambda r: r.product_sku_id)] \
        == [True, False]
    assert [r.is_listed for r in sorted(ebay.skus, key=lambda r: r.product_sku_id)] \
        == [False, True]
    # 规格永不因某平台不上架而被删除
    assert db.query(DraftSku).count() == 4
    assert len(product.skus) == 2


def test_bulk_listed_by_spec_value(db, product):
    draft = ds.create_draft(db, product, "ebay")
    changed = ds.bulk_listed_by_rule(db, product, draft, "spec_value", False,
                                     dim="颜色", value="黑色/带帽")
    assert changed == 1
    rows = {r.product_sku_id: r.is_listed for r in draft.skus}
    assert rows[product.skus[0].id] is False
    assert rows[product.skus[1].id] is True


def test_bulk_exclude_out_of_stock_across_all_drafts(db, product):
    """断货规格一键取消勾选（全部平台）。"""
    ds.create_draft(db, product, "xiaohongshu")
    ds.create_draft(db, product, "ebay")
    dead = product.skus[0]
    dead.source_stock = 0
    db.commit()
    changed = ds.out_of_stock_sku_ids_all_drafts(db, product.id)
    assert changed == 2                     # 两个方案各取消 1 个
    for draft in db.query(PlatformDraft).all():
        rows = {r.product_sku_id: r.is_listed for r in draft.skus}
        assert rows[dead.id] is False


def test_spec_dims_listing(db, product):
    dims = ds.unspec_value_options(product)
    assert dims == [{"name": "颜色", "values": ["黑色/带帽", "白色"]}]


# ---------- F3 方案图片组 ----------

def test_draft_image_delete_only_removes_record(db, product):
    draft = ds.create_draft(db, product, "ebay")
    row = next(r for r in draft.images if r.image_type == "main")
    before_files = len(list((ias.PRODUCTS_DIR / "domestic" / "T100").rglob("*.jpg")))
    ds.remove_draft_image(db, draft, row.id)
    after_files = len(list((ias.PRODUCTS_DIR / "domestic" / "T100").rglob("*.jpg")))
    assert after_files == before_files      # 删图只删记录，文件不动
    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id).count() == 5


def test_draft_spec_image_override_only_affects_own_draft(db, product):
    """某平台单独换规格图，只影响那一个平台。"""
    xhs = ds.create_draft(db, product, "xiaohongshu")
    ebay = ds.create_draft(db, product, "ebay")
    own_rel = "products/domestic/T100/platform/xiaohongshu/spec-黑色_带帽.jpg"
    _write(ias.DATA_DIR / own_rel, b"draft-specific")
    ds.add_draft_image(db, xhs, "spec", None, own_rel, "黑色/带帽")

    base_images = {i.id: i for i in product.images}
    xhs_path = ds.draft_image_for_sku(xhs, product.skus[0], base_images)
    ebay_path = ds.draft_image_for_sku(ebay, product.skus[0], base_images)
    assert xhs_path == own_rel                                # 本方案换了
    assert ebay_path == product.skus[0].local_sku_image_path   # 其他方案不变
    assert product.skus[0].local_sku_image_path == ebay_path    # 基础素材不变


def test_copy_images_from_base_adds_missing(db, product):
    draft = ds.create_draft(db, product, "ebay")
    # 先清掉方案里的详情图记录，再从基础素材补拷
    for row in [r for r in draft.images if r.image_type == "detail"]:
        ds.remove_draft_image(db, draft, row.id)
    db.expire_all()                     # 关系集合从库里重新读
    draft = db.get(PlatformDraft, draft.id)
    added = ds.copy_draft_images_from_base(db, product, draft, "detail")
    assert added == 3
    db.expire_all()
    draft = db.get(PlatformDraft, draft.id)
    assert len([r for r in draft.images if r.image_type == "detail"]) == 3
    # 再拷一次不重复添加（幂等）
    assert ds.copy_draft_images_from_base(db, product, draft, "detail") == 0


# ---------- F10 就绪度体检 ----------

def test_readiness_empty_draft_scores_low(db, product):
    """标题/描述为空时，就绪度必须掉下来，且分项要能指出差在哪。"""
    draft = ds.create_draft(db, product, "ebay")
    ds.update_draft(db, draft, {"title": None, "description": None})
    result = ds.score_draft(db, product, draft)
    failed = {i["key"] for i in result["items"] if not i["passed"]}
    assert {"title", "description", "spec_localized", "detail_replaced"} <= failed
    # 分数 = 100 - 未通过项权重之和（自洽性）
    assert result["score"] == 100 - sum(
        i["weight"] for i in result["items"] if not i["passed"])
    assert result["score"] < 60


def test_readiness_flags_chinese_spec_on_overseas_platform(db, product):
    """eBay 方案规格值仍含中文 → 规格文案平台化不得分。"""
    draft = ds.create_draft(db, product, "ebay")
    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "spec_localized")
    assert item["passed"] is False
    assert "黑色/带帽" in item["detail"]


def test_readiness_spec_localized_after_mapping(db, product):
    draft = ds.create_draft(db, product, "ebay")
    ds.update_draft(db, draft, {
        "title": "Pet Plush Toy", "description": "Cute plush toy",
        "spec_text": {"黑色/带帽": "Black Hooded", "白色": "White"}})
    db.refresh(draft)
    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "spec_localized")
    assert item["passed"] is True
    # 映射也反映在序列化的规格写法上
    payload = ds.serialize_draft(db, product, draft)
    values = [i["value"] for i in payload["skus"][0]["localized_spec"]]
    assert "Black Hooded" in values


def test_readiness_reports_missing_spec_image(db, product):
    """勾选要上架但没有规格图的规格 → 扣分并提示（V2.1 §6 联动点 2）。"""
    draft = ds.create_draft(db, product, "xiaohongshu")
    for row in [r for r in draft.images if r.image_type == "spec"]:
        ds.remove_draft_image(db, draft, row.id)
    db.refresh(draft)
    product.skus[0].local_sku_image_path = None
    db.commit()
    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "spec_images")
    assert item["passed"] is False
    assert "1 个规格" in item["detail"]


def test_readiness_below_suggested_price(db, product):
    draft = ds.create_draft(db, product, "xiaohongshu")
    ds.update_draft(db, draft, {"default_price_cents": 100})   # 远低于建议价
    result = ds.score_draft(db, product, draft)
    item = next(i for i in result["items"] if i["key"] == "price_ok")
    assert item["passed"] is False


def test_readiness_weights_sum_to_100(db, product):
    draft = ds.create_draft(db, product, "xiaohongshu")
    result = ds.score_draft(db, product, draft)
    assert sum(i["weight"] for i in result["items"]) == 100
    assert 0 <= result["score"] <= 100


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
    # 规格图按规格值命名，含 Windows 非法字符的规格值被净化
    spec_names = [n for n in names if "/03-规格图/" in n]
    assert any("spec-黑色_带帽.jpg" in n for n in spec_names)
    assert any("spec-白色.jpg" in n for n in spec_names)


def test_asset_package_info_txt_has_mapping(db, product):
    buf, _ = ias.build_asset_package(db, product, None)
    with zipfile.ZipFile(buf) as zf:
        info = zf.read(f"{zf.namelist()[0].split('/')[0]}/商品信息.txt").decode("utf-8")
    assert "T100-001" in info           # SKU 清单
    assert "spec-黑色_带帽.jpg" in info  # 规格图对照表
    assert "黑色/带帽" in info           # 完整规格值（截断时供人工核对）


# ---------- F5 批量传回 ----------

def _make_package_folder(tmp_path: Path) -> Path:
    """模拟用户改图后的素材包目录。"""
    folder = tmp_path / "A0001-宠物毛绒玩具"
    (folder / "01-主图").mkdir(parents=True)
    (folder / "02-详情图").mkdir(parents=True)
    (folder / "03-规格图").mkdir(parents=True)
    # 主图/详情图自由增减：这里只剩 1 张主图、2 张详情图
    (folder / "01-主图" / "main-01.jpg").write_bytes(b"new-main-1")
    (folder / "02-详情图" / "detail-01.jpg").write_bytes(b"new-detail-1")
    (folder / "02-详情图" / "detail-02.jpg").write_bytes(b"new-detail-2")
    # 规格图按净化后的规格值命名
    (folder / "03-规格图" / "spec-黑色_带帽.jpg").write_bytes(b"new-spec-black")
    return folder


def test_preview_import_reports_counts_and_missing(db, product, tmp_path):
    folder = _make_package_folder(tmp_path)
    result = ias.preview_import(db, product, str(folder), "base", None)
    assert result["main"] == 1 and result["detail"] == 2 and result["spec"] == 1
    # 白色规格图没传 → 明确列出缺失规格名（警告但不阻断）
    assert result["missing_spec_values"] == ["白色"]
    assert any("规格图缺失" in w for w in result["warnings"])


def test_import_asset_folder_rebuilds_order_and_matches_spec(db, product, tmp_path):
    folder = _make_package_folder(tmp_path)
    before_main = db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").count()
    assert before_main == 2

    res = ias.import_asset_folder(db, product, str(folder), "base", None)
    assert res["imported"]["main"] == 1        # 少了不报错（预期行为）
    assert res["imported"]["detail"] == 2
    assert res["imported"]["spec"] == 1
    assert res["missing_spec_values"] == ["白色"]
    assert res["messages"]                     # 缺规格图给出警告

    # 主图重建为 1 张，顺序从 1 开始
    mains = db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").order_by(ProductImage.sort_order).all()
    assert len(mains) == 1 and mains[0].sort_order == 1
    # 规格图按规格值写回对应 SKU（黑色/带帽）
    db.refresh(product.skus[0])
    assert "new-spec-black" == Path(ias.DATA_DIR / product.skus[0].local_sku_image_path).read_bytes().decode()
    # 白色规格图没传 → 保持原样
    assert product.skus[1].local_sku_image_path.endswith("T100-002.jpg")
    # 原图进了回收站而不是被物理删除
    assert any((ias.ASSET_TRASH_DIR / res["batch_id"]).iterdir())


def test_import_then_undo_restores_previous_state(db, product, tmp_path):
    folder = _make_package_folder(tmp_path)
    before = [(i.image_type, i.sort_order, i.local_path) for i in
              db.query(ProductImage).filter(
                  ProductImage.product_id == product.id).all()]
    before_sku = product.skus[0].local_sku_image_path

    res = ias.import_asset_folder(db, product, str(folder), "base", None)
    latest = ias.latest_undoable_batch(db)
    assert latest["batch_id"] == res["batch_id"]

    ias.undo_import(db, res["batch_id"])
    after = [(i.image_type, i.sort_order, i.local_path) for i in
             db.query(ProductImage).filter(
                 ProductImage.product_id == product.id).all()]
    assert sorted(after) == sorted(before)                 # 图片清单还原
    db.refresh(product.skus[0])
    assert product.skus[0].local_sku_image_path == before_sku   # 规格图指向还原
    # 撤销过的批次不再出现在可撤销列表
    assert ias.latest_undoable_batch(db)["batch_id"] is None
    with pytest.raises(ValueError, match="已经撤销过"):
        ias.undo_import(db, res["batch_id"])


def test_import_to_draft_does_not_touch_base(db, product, tmp_path):
    """传回平台方案：基础素材与其他平台完全不动（V2.1 红线）。"""
    xhs = ds.create_draft(db, product, "xiaohongshu")
    ebay = ds.create_draft(db, product, "ebay")
    folder = _make_package_folder(tmp_path)
    base_images_before = db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").count()
    ebay_main_before = len([r for r in ebay.images if r.image_type == "main"])

    ias.import_asset_folder(db, product, str(folder), "draft", xhs)

    assert db.query(ProductImage).filter(
        ProductImage.product_id == product.id,
        ProductImage.image_type == "main").count() == base_images_before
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
    """目录里没有该类文件时保持原样，不误删。"""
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
        ProductImage.image_type == "detail").count() == 3   # 其他类型不动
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
    """只含已勾选规格，并重新连续编号（避免 001、003、007 断号）。"""
    draft = ds.create_draft(db, product, "ebay")
    ds.set_sku_listed(db, draft, [{"product_sku_id": product.skus[0].id,
                                   "is_listed": False}])
    db.refresh(draft)
    buf, filename = ias.build_listing_package(db, draft)
    with zipfile.ZipFile(buf) as zf:
        names = zf.namelist()
        root = names[0].split("/")[0]
        txt = zf.read(f"{root}/上架信息.txt").decode("utf-8")
    assert "T100-001" in txt
    # 上架规格清单只有一行（未勾选的规格不出现在清单里，只在括号里做追溯）
    listed_lines = [ln for ln in txt.splitlines() if ln.startswith("  T100-")]
    assert len(listed_lines) == 1
    assert listed_lines[0].startswith("  T100-001")
    assert "原编码 T100-002" in txt                     # 保留原编码追溯
    assert any("规格图/T100-001-" in n for n in names)
    # 数据库里也写回了连续编号
    listed = [r for r in draft.skus if r.is_listed]
    assert listed[0].platform_sku_code == "T100-001"


# ---------- 净化规则（红线） ----------

def test_spec_name_sanitization_is_symmetric():
    """导出与传回必须用同一套净化规则（V2.1 红线）。"""
    cases = {
        "黑色/带帽": "黑色_带帽",
        'a<b>c:d"e': "a_b_c_d_e",
        "x\\y|z?w*": "x_y_z_w_",
        "  空格  ": "空格",
        "尾点. ": "尾点",        # Windows 不允许文件名以点/空格结尾
        "a" * 80: "a" * 50,     # 超长截断（完整值留在商品信息.txt）
        "": "未命名",
    }
    for raw, expected in cases.items():
        assert ias.sanitize_spec_value(raw) == expected, raw
        # 同一个值反复净化结果稳定（导出→传回→再导出不会漂移）
        assert ias.sanitize_spec_value(ias.sanitize_spec_value(raw)) \
            == expected


def test_kind_of_file_recognition():
    assert ias._kind_of_file("main-01.jpg") == "main"
    assert ias._kind_of_file("detail-12.PNG") == "detail"
    assert ias._kind_of_file("spec-黑色.jpg") == "spec"
    assert ias._kind_of_file("video-01.mp4") == "video"
    assert ias._kind_of_file("随便.jpg") is None


# ---------- F12 备选货源模型（表结构层） ----------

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
    assert rows[0].is_primary is True          # 主货源排最前


def test_source_change_log_written(db):
    ds.log_source_change(db, 1, "price_up", "12.80", "15.60",
                         severity="important")
    db.commit()
    row = db.query(SourceChangeLog).first()
    assert row.change_type == "price_up"
    assert row.before_value == "12.80" and row.after_value == "15.60"

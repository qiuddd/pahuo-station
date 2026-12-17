"""v0.2.12 AI 本地化重写（localization_service）的回归测试：

1. 只改方案（draft_*），基础素材一个字段不动（与一键翻译同一条红线）；
2. 纯英文商品跳过；敏感品类直接拦掉；
3. 护栏：禁用词回退原文、标题超长截断、规格行数不一致整体回退；
4. 失败不中断（LLM 挂掉只记 failed，其他字段/商品照常）；
5. 缓存命中不重复调 LLM。

LLM 全程 mock（monkeypatch localization_service._call_deepseek），不真调 DeepSeek；
缓存文件指到 tmp_path，不碰真实 data/。
"""

import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import Product, ProductSku
from app.services import draft_service as ds
from app.services import localization_service as ls
from app.services.settings_service import ensure_defaults


@pytest.fixture
def db(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    ensure_defaults(session)
    # 缓存与 key 全部指到临时目录/假值，不碰真实 data/
    ls._CACHE_FILE = tmp_path / "llm_localize_cache.json"
    ls._STEP_DELAY = 0.0
    try:
        yield session
    finally:
        session.close()


def _make_product(db, code: str, title: str) -> Product:
    p = Product(product_code=code, source_platform="1688",
                source_product_id=code, source_title=title,
                source_url=f"https://detail.1688.com/offer/{code}.html",
                source_shipping_fee_cents=500, manual_sale_status="unlisted")
    db.add(p)
    db.flush()
    db.add(ProductSku(
        product_id=p.id, internal_sku_code=f"{code}-001", source_sku_id="s1",
        source_stock=100, source_unit_price_cents=1000, list_price_cents=2000,
        manual_sale_status="listed",
        source_specification_json=json.dumps([{"name": "颜色", "value": "黑色"}],
                                             ensure_ascii=False),
        work_specification_json=json.dumps([{"name": "颜色", "value": "黑色"}],
                                           ensure_ascii=False)))
    db.commit()
    db.refresh(p)
    return p


@pytest.fixture
def two_products(db):
    """两个商品：A 建了 eBay 方案，B 只在底座（没建方案）。"""
    a = _make_product(db, "T101", "宠物毛绒玩具")
    b = _make_product(db, "T102", "狗狗饮水器")
    ds.create_draft(db, a, "ebay")
    return a, b


def _first_draft(db) -> ds.PlatformDraft:
    return db.execute(select(ds.PlatformDraft)).scalars().first()


def _extract_payload(user_prompt: str) -> dict:
    """从构造好的 user prompt 里取回输入 JSON（fake LLM 的解析逻辑）。"""
    marker = "do not add or drop spec rows):\n"
    return json.loads(user_prompt.split(marker, 1)[1])


@pytest.fixture
def fake_llm(monkeypatch):
    """mock DeepSeek 调用：返回固定改写结果，并统计调用次数。"""
    calls = {"n": 0}

    def _fake(system_prompt: str, user_prompt: str) -> dict:
        calls["n"] += 1
        payload = _extract_payload(user_prompt)
        return {
            "title": "Cute Pet Plush Toy for Dogs and Cats",
            "subtitle": payload.get("subtitle") or "",
            "description": "Soft plush toy. Lovely gift idea.",
            "specs": [{"name": "Colour", "value": "Black"}
                      for _ in payload.get("specs") or []],
        }

    monkeypatch.setattr(ls, "_call_deepseek", _fake)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    return calls


# ---------- 主流程 ----------

def test_localize_writes_draft_only(db, two_products, fake_llm):
    a, b = two_products
    result = ls.localize_plan_texts(db, "ebay", "ebay_au")

    draft = _first_draft(db)
    assert draft.title == "Cute Pet Plush Toy for Dogs and Cats"
    assert draft.description == "Soft plush toy. Lovely gift idea."
    rows = sorted(draft.skus, key=lambda r: r.id)
    spec = json.loads(rows[0].work_specification_json)
    assert spec == [{"name": "Colour", "value": "Black"}]
    assert result["products"] == 1 and result["failed"] == []
    assert result["skipped"] == 0

    # 红线：基础素材一个字段都不动
    db.refresh(a)
    assert a.source_title == "宠物毛绒玩具"
    base_sku = sorted(a.skus, key=lambda s: s.id)[0]
    assert json.loads(base_sku.work_specification_json) == [
        {"name": "颜色", "value": "黑色"}]


def test_localize_uses_base_title_when_plan_title_empty(db, two_products, fake_llm):
    a, b = two_products
    draft = _first_draft(db)
    draft.title = None          # 方案没写标题 → 取底座标题送审，写回方案
    db.commit()
    ls.localize_plan_texts(db, "ebay", "ebay_au")
    assert draft.title == "Cute Pet Plush Toy for Dogs and Cats"
    db.refresh(a)
    assert a.source_title == "宠物毛绒玩具", "底座标题保持中文"


def test_localize_syncs_spec_image_values(db, two_products, fake_llm):
    """规格值被 AI 改写后，方案图片组里规格图行的归属值必须跟着改。

    不同步的话：抽屉显示 / 素材包导出 / 上架包全部找不到专属规格图
    （2026-09-23 用户实测：翻译后规格图导出 0 张）。
    """
    a, b = two_products
    draft = _first_draft(db)
    draft.images.append(ds.DraftImage(
        draft_id=draft.id, image_type="spec", spec_value="黑色",
        local_path="products/domestic/T101/platform/ebay/spec-黑色.jpg",
        sort_order=10))
    db.commit()
    ls.localize_plan_texts(db, "ebay", "ebay_au")
    db.expire(draft, ["images"])
    img = next(i for i in draft.images if i.image_type == "spec")
    assert img.spec_value == "Black", "规格图行归属值应跟随翻译后的规格值"


# ---------- 跳过与拦截 ----------

def test_localize_skips_all_english_product(db, two_products, fake_llm):
    a, b = two_products
    draft = _first_draft(db)
    draft.title = "Pure English"
    draft.description = "English only"
    row = sorted(draft.skus, key=lambda r: r.id)[0]
    row.work_specification_json = json.dumps(
        [{"name": "Colour", "value": "Black"}], ensure_ascii=False)
    db.commit()

    result = ls.localize_plan_texts(db, "ebay", "ebay_au")
    assert result["skipped"] == 1 and result["products"] == 0
    assert fake_llm["n"] == 0, "全英文商品不该发起 LLM 调用"
    assert draft.title == "Pure English", "纯英文商品保持原样"


def test_localize_blocks_sensitive_category(db, two_products, fake_llm):
    a, b = two_products
    draft = _first_draft(db)
    draft.title = "儿童玩具枪水弹"
    db.commit()

    result = ls.localize_plan_texts(db, "ebay", "ebay_au")
    assert result["skipped"] == 1 and fake_llm["n"] == 0, "敏感品类直接拦掉"
    db.refresh(draft)
    assert draft.title == "儿童玩具枪水弹"


# ---------- 护栏 ----------

def test_localize_banned_word_reverts_field(db, two_products, monkeypatch):
    """LLM 输出含禁用词：该字段回退原文，其余字段照常写回。"""
    a, b = two_products

    def _fake(system_prompt, user_prompt):
        return {"title": "Best Pet Plush Toy Ever",
                "subtitle": "", "description": "Soft plush toy.",
                "specs": [{"name": "Colour", "value": "Black"}]}

    monkeypatch.setattr(ls, "_call_deepseek", _fake)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    monkeypatch.setattr(ls, "_STEP_DELAY", 0.0)

    ls.localize_plan_texts(db, "ebay", "ebay_au")
    draft = _first_draft(db)
    assert draft.title == "宠物毛绒玩具", "含禁用词的标题应回退原文"
    assert draft.description == "Soft plush toy."
    spec = json.loads(sorted(draft.skus, key=lambda r: r.id)[0]
                      .work_specification_json)
    assert spec == [{"name": "Colour", "value": "Black"}]


def test_localize_truncates_long_title(db, two_products, monkeypatch):
    a, b = two_products
    long_title = ("Super Durable Cute Plush Pet Toy for Dogs Puppies Cats "
                  "Interactive Chew Squeaky Soft Comfortable Bedtime Companion Gift")
    assert len(long_title) > 80

    def _fake(system_prompt, user_prompt):
        return {"title": long_title, "subtitle": "", "description": "d",
                "specs": [{"name": "Colour", "value": "Black"}]}

    monkeypatch.setattr(ls, "_call_deepseek", _fake)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    monkeypatch.setattr(ls, "_STEP_DELAY", 0.0)

    ls.localize_plan_texts(db, "ebay", "ebay_au")
    draft = _first_draft(db)
    assert len(draft.title) <= 80, "eBay 标题超 80 字符必须截断"


def test_localize_spec_count_mismatch_reverts(db, two_products, monkeypatch):
    """LLM 返回的规格行数对不上：规格整体回退原文，标题照常。"""
    a, b = two_products

    def _fake(system_prompt, user_prompt):
        return {"title": "Cute Pet Plush Toy", "subtitle": "",
                "description": "d", "specs": []}       # 输入有 1 行规格，输出 0 行

    monkeypatch.setattr(ls, "_call_deepseek", _fake)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    monkeypatch.setattr(ls, "_STEP_DELAY", 0.0)

    ls.localize_plan_texts(db, "ebay", "ebay_au")
    draft = _first_draft(db)
    assert draft.title == "Cute Pet Plush Toy"
    spec = json.loads(sorted(draft.skus, key=lambda r: r.id)[0]
                      .work_specification_json)
    assert spec == [{"name": "颜色", "value": "黑色"}], "规格行数不一致应回退原文"


# ---------- 失败处理与缓存 ----------

def test_localize_llm_failure_recorded_not_raised(db, two_products, monkeypatch):
    a, b = two_products

    def _fake(system_prompt, user_prompt):
        raise RuntimeError("boom")

    monkeypatch.setattr(ls, "_call_deepseek", _fake)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    monkeypatch.setattr(ls, "_STEP_DELAY", 0.0)
    monkeypatch.setattr(ls, "_RETRY_BACKOFF", ())       # 测试里跳过重试等待

    result = ls.localize_plan_texts(db, "ebay", "ebay_au")
    assert len(result["failed"]) == 1
    assert "boom" in result["failed"][0]["error"]
    assert result["products"] == 0
    draft = _first_draft(db)
    assert draft.title == "宠物毛绒玩具", "失败的商品保持原文"


def test_parse_json_response_garbage_raises():
    """_parse_json_response：非 JSON 直接抛 ValueError（由调用方记入 failed）。"""
    with pytest.raises(ValueError):
        ls._parse_json_response("这不是 JSON")


def test_parse_json_response_markdown_wrapped():
    """模型偶尔用 ```json 包裹，容错能剥掉。"""
    out = ls._parse_json_response('```json\n{"title": "Toy"}\n```')
    assert out == {"title": "Toy"}


def test_localize_bad_llm_output_recorded(db, two_products, monkeypatch):
    """_call_deepseek 返回垃圾（非 dict）：不炸整批，记入 failed。"""
    a, b = two_products

    def _fake(system_prompt, user_prompt):
        return "这不是 JSON"            # 正常应返回 dict；垃圾输出走异常路径

    monkeypatch.setattr(ls, "_call_deepseek", _fake)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    monkeypatch.setattr(ls, "_STEP_DELAY", 0.0)
    monkeypatch.setattr(ls, "_RETRY_BACKOFF", ())

    result = ls.localize_plan_texts(db, "ebay", "ebay_au")
    assert len(result["failed"]) == 1
    draft = _first_draft(db)
    assert draft.title == "宠物毛绒玩具", "失败的商品保持原文"


def test_localize_cache_avoids_second_call(db, two_products, fake_llm):
    a, b = two_products
    ls.localize_plan_texts(db, "ebay", "ebay_au")
    assert fake_llm["n"] == 1

    # 重置方案文案为中文原文（payload 与第一次一致）→ 走缓存，不再调 LLM
    draft = _first_draft(db)
    draft.title = "宠物毛绒玩具"
    draft.description = None
    row = sorted(draft.skus, key=lambda r: r.id)[0]
    row.work_specification_json = json.dumps(
        [{"name": "颜色", "value": "黑色"}], ensure_ascii=False)
    db.commit()

    result = ls.localize_plan_texts(db, "ebay", "ebay_au")
    assert fake_llm["n"] == 1, "缓存命中不应再调 LLM"
    assert result["products"] == 1
    assert draft.title == "Cute Pet Plush Toy for Dogs and Cats"


# ---------- 参数校验 ----------

def test_localize_unknown_mode_raises(db, two_products, fake_llm):
    with pytest.raises(ValueError):
        ls.localize_plan_texts(db, "ebay", "nope")


def test_localize_without_key_raises(db, two_products, monkeypatch):
    monkeypatch.setattr(ls, "get_api_key", lambda: None)
    with pytest.raises(RuntimeError):
        ls.localize_plan_texts(db, "ebay", "ebay_au")


def test_banned_regex_behaviour():
    """禁用词正则：词边界不误伤 bestseller；符号/emoji 无边界也能命中。"""
    assert ls._BANNED_RE.search("Best Plush Toy")
    assert ls._BANNED_RE.search("Free Shipping offer")
    assert ls._BANNED_RE.search("RCM approved")
    assert ls._BANNED_RE.search("Hot ⭐ sale")
    assert not ls._BANNED_RE.search("Bestseller Plush Toy")
    assert not ls._BANNED_RE.search("Cute Pet Plush Toy for Dogs")


def test_sensitive_regex_no_single_char_false_positive():
    """敏感词表不许用单字（v0.2.12 实测：「弹」把「弹力球」宠物玩具误杀，
    A0020 因此永远跳过翻译）。"""
    assert not ls._sensitive({"title": "原创小型犬弹力球磨牙玩具",
                              "description": "", "specs": []})
    assert not ls._sensitive({"title": "宠物弹力球 bb 叫逗狗玩具",
                              "description": "", "specs": []})
    assert ls._sensitive({"title": "子弹壳造型工艺品", "description": "",
                          "specs": []})
    assert ls._sensitive({"title": "玩具手枪套装", "description": "",
                          "specs": []})


def test_localize_translates_attr_and_packaging_to_draft(db, fake_llm, monkeypatch):
    """属性/包装走 gtx 逐字段直译（v0.2.12 用户口径）：写方案副本（红线 8），
    结构逐字段重建，纯数字/英文原样保留。"""
    a = _make_product(db, "T201", "宠物饮水器挂笼款")
    a.source_attr_table_json = json.dumps({
        "highlights": [{"name": "材质", "value": "塑料"}],
        "items": [{"name": "颜色", "value": "白色"},
                  {"name": "重量", "value": "200克"}],
    }, ensure_ascii=False)
    a.source_packaging_json = json.dumps({
        "headers": ["装箱数", "毛重"],
        "rows": [["50", "10kg"], ["100", "20kg"]],
    }, ensure_ascii=False)
    db.commit()
    ds.create_draft(db, a, "ebay")

    mapping = {"材质": "Material", "塑料": "Plastic", "颜色": "Colour",
               "白色": "White", "重量": "Weight", "200克": "200g",
               "装箱数": "Carton Qty", "毛重": "Gross Weight"}

    def _fake_gtx(texts):
        return ({t: mapping.get(t, t) for t in texts}, [])

    monkeypatch.setattr(ls, "translate_texts", _fake_gtx)
    ls.localize_plan_texts(db, "ebay", "ebay_au")

    d = db.execute(select(ds.PlatformDraft).where(
        ds.PlatformDraft.product_id == a.id)).scalars().first()
    at = json.loads(d.attr_table_json)
    assert at["items"][0] == {"name": "Colour", "value": "White"}
    assert at["highlights"][0] == {"name": "Material", "value": "Plastic"}
    assert at["items"][1]["value"] == "200g"
    pk = json.loads(d.packaging_json)
    assert pk["headers"] == ["Carton Qty", "Gross Weight"]
    assert pk["rows"][0] == ["50", "10kg"], "纯数字/英文单元不走翻译"
    assert len(pk["rows"]) == 2
    # 底座一个字段都没动（红线 8）
    db.refresh(a)
    assert "材质" in a.source_attr_table_json


def test_localize_attr_english_copy_skipped(db, fake_llm, monkeypatch):
    """现存属性副本已是全英文：不再发起翻译（重复点击零请求）。"""
    a = _make_product(db, "T202", "宠物饮水器挂笼款")
    a.source_attr_table_json = json.dumps(
        {"highlights": [], "items": [{"name": "颜色", "value": "白色"}]},
        ensure_ascii=False)
    db.commit()
    d = ds.create_draft(db, a, "ebay")
    d.attr_table_json = json.dumps(
        {"highlights": [], "items": [{"name": "Colour", "value": "White"}]},
        ensure_ascii=False)
    db.commit()

    called: list[list[str]] = []

    def _fake_gtx(texts):
        called.append(list(texts))
        return ({t: "EN:" + t for t in texts}, [])

    monkeypatch.setattr(ls, "translate_texts", _fake_gtx)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    ls.localize_plan_texts(db, "ebay", "ebay_au")

    flat = [t for batch in called for t in batch]
    assert "白色" not in flat and "颜色" not in flat, "全英文副本不应再送翻"
    db.expire(d, ["attr_table_json"])
    assert json.loads(d.attr_table_json)["items"][0]["value"] == "White"


def test_localize_attr_cjk_residue_retranslated(db, fake_llm, monkeypatch):
    """旧副本带残留中文（AI 时代漏翻）：以底座为源重译覆盖，最终无中文。"""
    a = _make_product(db, "T203", "宠物饮水器挂笼款")
    a.source_attr_table_json = json.dumps(
        {"highlights": [], "items": [{"name": "颜色", "value": "白色"}]},
        ensure_ascii=False)
    db.commit()
    d = ds.create_draft(db, a, "ebay")
    d.attr_table_json = json.dumps(
        {"highlights": [], "items": [{"name": "Colour", "value": "白色"}]},
        ensure_ascii=False)
    db.commit()

    def _fake_gtx(texts):
        return ({t: {"颜色": "Colour", "白色": "White"}.get(t, t) for t in texts}, [])

    monkeypatch.setattr(ls, "translate_texts", _fake_gtx)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    ls.localize_plan_texts(db, "ebay", "ebay_au")

    db.expire(d, ["attr_table_json"])
    at = json.loads(d.attr_table_json)
    assert at["items"][0]["value"] == "White", "残留中文的副本必须被重译覆盖"


def test_localize_attr_residual_cjk_not_written(db, fake_llm, monkeypatch):
    """gtx 结果仍含中文（异常兜底）：整块不写方案副本，记入 failed。"""
    a = _make_product(db, "T204", "宠物饮水器挂笼款")
    a.source_attr_table_json = json.dumps(
        {"highlights": [], "items": [{"name": "颜色", "value": "白色"}]},
        ensure_ascii=False)
    db.commit()
    ds.create_draft(db, a, "ebay")

    def _bad_gtx(texts):
        return ({}, [])           # 译文缺失 → tx 原样回落中文 → 终检拦截

    monkeypatch.setattr(ls, "translate_texts", _bad_gtx)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    monkeypatch.setattr(ls, "_STEP_DELAY", 0.0)

    result = ls.localize_plan_texts(db, "ebay", "ebay_au")

    d = db.execute(select(ds.PlatformDraft).where(
        ds.PlatformDraft.product_id == a.id)).scalars().first()
    assert d.attr_table_json is None, "带中文的副本不许写进方案"
    assert any("仍含中文" in f["error"] for f in result["failed"])


def test_localize_gtx_failure_recorded(db, fake_llm, monkeypatch):
    """gtx 批量直译失败（网络/限流）：记入 failed 不中断，副本维持未写。"""
    a = _make_product(db, "T205", "宠物饮水器挂笼款")
    a.source_attr_table_json = json.dumps(
        {"highlights": [], "items": [{"name": "颜色", "value": "白色"}]},
        ensure_ascii=False)
    db.commit()
    ds.create_draft(db, a, "ebay")

    def _boom(texts):
        raise RuntimeError("gtx 429")

    monkeypatch.setattr(ls, "translate_texts", _boom)
    monkeypatch.setattr(ls, "get_api_key", lambda: "test-key")
    monkeypatch.setattr(ls, "_STEP_DELAY", 0.0)

    result = ls.localize_plan_texts(db, "ebay", "ebay_au")

    d = db.execute(select(ds.PlatformDraft).where(
        ds.PlatformDraft.product_id == a.id)).scalars().first()
    assert d.attr_table_json is None
    assert any("gtx 429" in f["error"] for f in result["failed"])

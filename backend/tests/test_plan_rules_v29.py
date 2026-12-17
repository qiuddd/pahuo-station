"""v0.2.9「方案自有规则集」改造的回归测试。

守几条红线：
  1. 规则**按方案各存一套**：在 eBay 方案改的规则只影响 eBay 视图，1688（base）不受影响；
  2. 方案首次使用时从 base 深拷贝一整套（幂等），列表 / 详情 / 概览 / 导出口径同源；
  3. 写接口必须校验 platform 归属（拿 base 的规则 id 在方案视图里改 → 400）；
  4. 删方案：该平台一个方案都不剩时才清掉它那套规则集，base 永不受影响；
  5. 老库迁移：覆盖行折算成方案规则集、开关照旧、优惠恢复默认、覆盖表删除、幂等。

v0.2.10 补的两条（用户实测反馈）：
  6. **方案视图里「还没建该方案」的商品，绝不回落 base 规则**——否则在 1688 改一个开关，
     eBay 视图里那些商品的数字会跟着变（两套方案就该各管各的）；
  7. 规则**都能删**（含系统内置项），所以必须有「恢复默认规则」这条回退路。
"""
import json
import sqlite3

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (PlatformDraft, PricingRuleDefinition, Product,
                        ProductSku)
from app.models.pricing import BASE_PLATFORM
from app.services import audit_service
from app.services import draft_service as ds
from app.services import product_service as ps
from app.services.pricing_service import (ensure_plan_rules, load_definitions,
                                          rules_for_platform)
from app.services.settings_service import ensure_defaults


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    data_dir = tmp_path / "data"
    for p in (data_dir, data_dir / "products", data_dir / "trash"):
        p.mkdir(parents=True, exist_ok=True)
    import app.config as config
    monkeypatch.setattr(config, "DATA_DIR", data_dir, raising=False)
    monkeypatch.setattr(ps, "DATA_DIR", data_dir)
    monkeypatch.setattr(ps, "PRODUCTS_DIR", data_dir / "products")
    monkeypatch.setattr(ps, "TRASH_DIR", data_dir / "trash")
    ensure_defaults(session)
    try:
        yield session
    finally:
        session.close()


def _make_product(db, code="T100", price=3000, ship=500):
    p = Product(product_code=code, source_platform="1688",
                source_title=f"测试商品{code}", source_shipping_fee_cents=ship,
                manual_sale_status="unlisted")
    db.add(p)
    db.flush()
    db.add(ProductSku(
        product_id=p.id, internal_sku_code=f"{code}-001", source_sku_id=f"s-{code}",
        source_stock=10, source_unit_price_cents=1000,
        list_price_cents=price,
        source_specification_json=json.dumps([{"name": "颜色", "value": "黑"}],
                                             ensure_ascii=False),
        work_specification_json=json.dumps([{"name": "颜色", "value": "黑"}],
                                           ensure_ascii=False)))
    db.commit()
    db.refresh(p)
    return p


def _rule(db, platform, name):
    return next(r for r in load_definitions(db, platform) if r.name == name)


def _cost_of(listed, name):
    return {i["name"]: i["amount_cents"]
            for i in listed["skus"][0]["pricing"]["cost_items"]}.get(name)


# ---------- 1. 方案规则集隔离 ----------

def test_plan_rule_sets_are_isolated(db):
    """base 与 eBay 各有一套规则：改 eBay 的数值只影响 eBay 视图的数字。"""
    p = _make_product(db)
    ds.create_draft(db, p, "ebay")

    ebay_ship = _rule(db, "ebay", "运费叠加")
    ebay_ship.default_value = 1200        # eBay 方案：运费叠加改成 12 元
    db.commit()

    base_listed = next(iter(ps.list_products(db, library="domestic")["items"]))
    ebay_listed = next(iter(ps.list_products(db, library="domestic",
                                             platform="ebay")["items"]))
    assert _cost_of(base_listed, "运费叠加") == 500
    assert _cost_of(ebay_listed, "运费叠加") == 1200
    assert base_listed["shipping_addon_cents"] == 500
    assert ebay_listed["shipping_addon_cents"] == 1200


def test_plan_rule_set_starts_as_base_copy_and_is_idempotent(db):
    """方案首次使用时从 base 深拷贝一整套；重复调用不会重复建。"""
    p = _make_product(db)
    base_count = len(load_definitions(db, BASE_PLATFORM))
    ds.create_draft(db, p, "ebay")

    ebay = load_definitions(db, "ebay")
    assert len(ebay) == base_count
    assert {r.name for r in ebay} == {r.name for r in load_definitions(db, BASE_PLATFORM)}
    assert ensure_plan_rules(db, "ebay") == 0          # 已有 → 不重复建
    assert len(load_definitions(db, "ebay")) == base_count


def test_list_matches_detail_rule_set(db):
    """商品库列表与详情抽屉必须用同一套规则（否则数字对不上）。"""
    p = _make_product(db)
    ds.create_draft(db, p, "ebay")
    _rule(db, "ebay", "运费宝").default_value = 999
    db.commit()

    listed = next(iter(ps.list_products(db, library="domestic",
                                        platform="ebay")["items"]))
    detail = ps.get_product_detail(db, p.id, platform="ebay")
    assert (_cost_of(listed, "运费宝")
            == _cost_of(detail, "运费宝") == 999)
    # 底座视图仍是自己的值
    assert _cost_of(ps.get_product_detail(db, p.id), "运费宝") == 50


# ---------- 2. 方案视图里未建方案的行：绝不回落 base ----------

def test_unplanned_rows_do_not_follow_base_rules(db):
    """在 1688 改规则，不能牵动 eBay 视图（用户实测反馈）。

    v0.2.11 起方案视图**只显示已建该方案的商品**——没方案的商品根本不进这个
    视图，自然不会被 1688 那套规则牵动；有方案的行走方案自己的规则，绝不回落 base。
    """
    p1 = _make_product(db, code="T110", price=4000)     # 有 eBay 方案
    p2 = _make_product(db, code="T111", price=4000)     # 还没建 eBay 方案
    ds.create_draft(db, p1, "ebay")

    _rule(db, BASE_PLATFORM, "运费叠加").default_value = 100000   # 1688 改成 1000 元
    db.commit()

    ebay_rows = {r["product_code"]: r for r in ps.list_products(
        db, library="domestic", platform="ebay")["items"]}
    assert set(ebay_rows) == {"T110"}     # 未建方案的 T111 不出现在方案视图里
    assert _cost_of(ebay_rows["T110"], "运费叠加") == 500   # 走方案规则，不跟随 1688 的改动
    # 概览条同源：只统计已建方案的商品
    overview = audit_service.overview_counts(
        db, library="domestic", platform="ebay")
    assert overview["total"] == 1
    assert overview["loss"] == 0

    base_rows = {r["product_code"]: r for r in ps.list_products(
        db, library="domestic")["items"]}
    assert _cost_of(base_rows["T110"], "运费叠加") == 100000
    assert _cost_of(base_rows["T111"], "运费叠加") == 100000
    assert audit_service.overview_counts(db, library="domestic")["loss"] == 2


def test_plan_with_empty_rule_set_does_not_fall_back_to_base(db):
    """方案存在、只是规则被删空 → 出空集，绝不悄悄换成 base（否则又是串味）。"""
    p = _make_product(db)
    ds.create_draft(db, p, "ebay")
    for r in list(load_definitions(db, "ebay")):
        db.delete(r)
    db.commit()

    assert load_definitions(db, "ebay") == []
    assert load_definitions(db, BASE_PLATFORM)      # 底座照旧


def test_platform_without_any_plan_falls_back_to_base(db):
    """压根没建过方案（比如前端拿了过期方案码）才用 base 兜底。"""
    assert ([r.name for r in load_definitions(db, "xianyu")]
            == [r.name for r in load_definitions(db, BASE_PLATFORM)])


# ---------- 3. 内置项也能删 + 恢复默认规则 ----------

def test_builtin_rules_can_be_deleted_and_restored(db):
    """优惠组（无 system_key）与成本组（带 system_key）都能删；恢复默认按身份补回。"""
    from app.api import settings_api
    p = _make_product(db)
    ds.create_draft(db, p, "ebay")
    total = len(load_definitions(db, "ebay"))

    cost_rule = _rule(db, "ebay", "运费宝")          # 成本组内置项（带 key）
    disc_rule = _rule(db, "ebay", "好评返现")        # 优惠组内置项（没有 key）
    assert cost_rule.system_key and not disc_rule.system_key

    settings_api.delete_rule(cost_rule.id, platform="ebay", db=db)
    settings_api.delete_rule(disc_rule.id, platform="ebay", db=db)
    left = {r.name for r in load_definitions(db, "ebay")}
    assert "运费宝" not in left and "好评返现" not in left
    assert len(load_definitions(db, "ebay")) == total - 2
    assert _rule(db, BASE_PLATFORM, "运费宝").default_value == 50   # 底座不动

    assert settings_api.restore_default_rules(platform="ebay", db=db)["restored"] == 2
    back = {r.name: r for r in load_definitions(db, "ebay")}
    assert back["运费宝"].default_value == 50
    assert len(load_definitions(db, "ebay")) == total
    # 已经齐了 → 再点一次补 0 条（不会越补越多）
    assert settings_api.restore_default_rules(platform="ebay", db=db)["restored"] == 0
    assert len(load_definitions(db, "ebay")) == total


def test_restore_defaults_on_base_uses_factory_values(db):
    """base 自己删过的内置项，恢复时用出厂默认补上（不会因为底座缺行就恢复不出来）。"""
    from app.api import settings_api
    rule = _rule(db, BASE_PLATFORM, "运费宝")
    settings_api.delete_rule(rule.id, platform="base", db=db)
    assert "运费宝" not in {r.name for r in load_definitions(db, BASE_PLATFORM)}

    assert settings_api.restore_default_rules(platform="base", db=db)["restored"] == 1
    assert _rule(db, BASE_PLATFORM, "运费宝").default_value == 50


# ---------- 4. 写接口的 platform 归属校验 ----------

def test_patch_rule_rejects_other_plan_rule(db):
    """拿 base 的规则 id 在 eBay 方案里改 → 必须报错（否则会静默改到底座）。"""
    from app.api import settings_api
    p = _make_product(db)
    ds.create_draft(db, p, "ebay")
    base_rule = next(r for r in db.query(PricingRuleDefinition).filter(
        PricingRuleDefinition.platform == BASE_PLATFORM,
        PricingRuleDefinition.name == "运费叠加").all())

    with pytest.raises(HTTPException) as e:
        settings_api.patch_rule(base_rule.id,
                                settings_api.RulePatch(platform="ebay",
                                                       default_value=1), db)
    assert e.value.status_code == 400
    db.rollback()
    assert _rule(db, BASE_PLATFORM, "运费叠加").default_value == 500


def test_create_and_delete_rule_scoped_to_plan(db):
    """新增/删除规则只落在目标方案上。"""
    from app.api import settings_api
    p = _make_product(db)
    ds.create_draft(db, p, "ebay")
    base_count = len(load_definitions(db, BASE_PLATFORM))

    res = settings_api.create_rule(settings_api.RuleIn(
        platform="ebay", name="测试成本", rule_group="cost",
        calculation_type="fixed_amount", calculation_basis="none",
        default_value=100), db)
    assert len(load_definitions(db, "ebay")) == base_count + 1
    assert len(load_definitions(db, BASE_PLATFORM)) == base_count

    settings_api.delete_rule(res["id"], platform="ebay", db=db)
    assert len(load_definitions(db, "ebay")) == base_count


def test_delete_rule_rejects_other_plan(db):
    from app.api import settings_api
    p = _make_product(db)
    ds.create_draft(db, p, "ebay")
    base_rule = next(r for r in db.query(PricingRuleDefinition).filter(
        PricingRuleDefinition.platform == BASE_PLATFORM,
        PricingRuleDefinition.name == "好评返现").all())
    with pytest.raises(HTTPException):
        settings_api.delete_rule(base_rule.id, platform="ebay", db=db)


# ---------- 5. 删方案与规则集清理 ----------

def test_delete_last_plan_drops_rule_set(db):
    """该平台还有别的方案时保留规则集；删掉最后一个才清掉（base 永不受影响）。"""
    p1 = _make_product(db, code="T101")
    p2 = _make_product(db, code="T102")
    d1 = ds.create_draft(db, p1, "ebay")
    d2 = ds.create_draft(db, p2, "ebay")
    assert load_definitions(db, "ebay")

    ds.delete_draft(db, d1)
    assert load_definitions(db, "ebay")          # 还有 p2 的 eBay 方案 → 留着

    ds.delete_draft(db, d2)
    assert not db.query(PricingRuleDefinition).filter(
        PricingRuleDefinition.platform == "ebay").count()
    assert load_definitions(db, BASE_PLATFORM)   # 底座那一套还在
    assert db.query(PlatformDraft).count() == 0


def test_bulk_delete_plans_drops_rule_set(db):
    p1 = _make_product(db, code="T103")
    p2 = _make_product(db, code="T104")
    ds.create_draft(db, p1, "ebay")
    ds.create_draft(db, p2, "ebay")

    assert ds.delete_plans(db, [p1.id, p2.id], "ebay") == 2
    assert not db.query(PricingRuleDefinition).filter(
        PricingRuleDefinition.platform == "ebay").count()
    assert load_definitions(db, BASE_PLATFORM)


# ---------- 6. 概览条 / 就绪度与列表同源 ----------

def test_overview_loss_matches_list_loss_filter_in_plan_mode(db):
    """方案视图下：概览条说亏几个，点进去就该筛出几个（两边必须是同一套规则）。"""
    p = _make_product(db, price=4000)            # 底座定价 40 元（不亏）
    draft = ds.create_draft(db, p, "ebay")
    row = sorted(draft.skus, key=lambda r: r.id)[0]
    row.list_price_cents = 1                    # 方案里定价 1 分 → 必亏
    db.commit()

    base_overview = audit_service.overview_counts(db, library="domestic")
    base_list = ps.list_products(db, library="domestic", loss=True)
    assert base_overview["loss"] == base_list["total"] == 0

    plan_overview = audit_service.overview_counts(db, library="domestic",
                                                 platform="ebay")
    plan_list = ps.list_products(db, library="domestic", platform="ebay",
                                 loss=True)
    assert plan_overview["loss"] == plan_list["total"] == 1


def test_overview_loss_follows_plan_rules(db):
    """把 eBay 方案的「运费叠加」调到极高 → eBay 视图变成亏损，底座不变。"""
    p = _make_product(db, price=4000)
    ds.create_draft(db, p, "ebay")
    _rule(db, "ebay", "运费叠加").default_value = 100000
    db.commit()

    assert audit_service.overview_counts(db, library="domestic")["loss"] == 0
    assert audit_service.overview_counts(db, library="domestic",
                                         platform="ebay")["loss"] == 1


# ---------- 7. 运费叠加字段与成本明细一致 ----------

def test_plan_view_shipping_addon_matches_cost(db):
    """方案视图的「运费叠加」字段必须与成本明细一致（以前写死 0，用户实测踩到）。"""
    p = _make_product(db)
    ds.create_draft(db, p, "ebay")

    listed = next(iter(ps.list_products(db, library="domestic",
                                        platform="ebay")["items"]))
    assert listed["shipping_addon_cents"] == _cost_of(listed, "运费叠加") == 500

    plans = ds.product_plans(db, db.get(Product, p.id))
    assert plans["drafts"][0]["shipping_addon_cents"] == 500

    # 方案里把这一项关掉 → 字段与成本明细一起归零（底座不受影响）
    _rule(db, "ebay", "运费叠加").enabled = False
    db.commit()
    listed2 = next(iter(ps.list_products(db, library="domestic",
                                         platform="ebay")["items"]))
    assert listed2["shipping_addon_cents"] == 0
    assert ds.product_plans(db, db.get(Product, p.id))["drafts"][0][
        "shipping_addon_cents"] == 0
    assert ps.get_product_detail(db, p.id)["shipping_addon_cents"] == 500


# ---------- 8. 导出固定用 base 那一套 ----------

def test_export_uses_base_rule_set(db):
    """导出永远是基础素材（base）的数字，不受方案规则集影响。"""
    from openpyxl import load_workbook

    from app.services.export_service import build_workbook

    p = _make_product(db)
    ds.create_draft(db, p, "ebay")
    _rule(db, "ebay", "运费叠加").default_value = 9900
    db.commit()

    buf, _ = build_workbook(db, "domestic")
    ws = load_workbook(buf).active
    headers = [c.value for c in ws[1]]
    row = [c.value for c in ws[2]]
    cost = row[headers.index("总成本(元)")]
    base_cost = next(iter(ps.list_products(db, library="domestic")["items"]))[
        "skus"][0]["pricing"]["total_cost_cents"]
    assert cost == round(base_cost / 100, 2)


# ---------- 9. 老库迁移：覆盖折算成方案规则集 ----------

_OLD_SCHEMA = """
    CREATE TABLE pricing_rule_definitions (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        rule_group TEXT NOT NULL,
        calculation_type TEXT NOT NULL,
        calculation_basis TEXT NOT NULL DEFAULT 'none',
        default_value INTEGER DEFAULT 0,
        enabled BOOLEAN DEFAULT 1,
        sort_order INTEGER DEFAULT 0,
        system_key TEXT,
        basis_config_json TEXT,
        is_cross_border BOOLEAN DEFAULT 0,
        created_at DATETIME,
        updated_at DATETIME
    );
    CREATE TABLE platform_drafts (
        id INTEGER PRIMARY KEY, product_id INTEGER, platform TEXT
    );
    CREATE TABLE product_rule_overrides (
        id INTEGER PRIMARY KEY,
        product_id INTEGER NOT NULL,
        rule_definition_id INTEGER NOT NULL,
        platform TEXT NOT NULL DEFAULT 'base',
        override_value INTEGER,
        enabled_override BOOLEAN,
        created_at DATETIME,
        updated_at DATETIME
    );
"""


def _make_old_db(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(str(path))
    conn.executescript(_OLD_SCHEMA)
    conn.executescript("""
        INSERT INTO pricing_rule_definitions
            (id, name, rule_group, calculation_type, calculation_basis,
             default_value, enabled, sort_order, system_key, is_cross_border)
        VALUES
            (1, '店铺优惠', 'discount', 'fixed_amount', 'none', 800, 1, 10, NULL, 0),
            (4, '运费叠加', 'cost', 'fixed_amount', 'none', 500, 1, 10, 'shipping', 0),
            (7, '预计退货损失', 'cost', 'system_formula', 'none', 0, 1, 40,
             'expected_return_loss', 0);
        INSERT INTO platform_drafts (id, product_id, platform) VALUES (1, 20, 'ebay');
        -- base：优惠被历史广播误关、运费叠加开着、预计退货损失关掉
        INSERT INTO product_rule_overrides
            (product_id, rule_definition_id, platform, enabled_override)
        VALUES
            (20, 1, 'base', 0), (20, 4, 'base', 1), (20, 7, 'base', 0),
            (20, 1, 'ebay', 0), (20, 4, 'ebay', 1), (20, 7, 'ebay', 0);
    """)
    conn.commit()
    conn.close()
    return create_engine(f"sqlite:///{path}")


def test_migration_folds_overrides_into_rule_sets(tmp_path):
    """老库：加 platform 列 → 折算开关（优惠恢复默认）→ 建方案规则集 → 删覆盖表；幂等。"""
    from app import migrations as M

    engine = _make_old_db(tmp_path)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text("ALTER TABLE pricing_rule_definitions ADD COLUMN "
                       "platform TEXT NOT NULL DEFAULT 'base'"))
        M._migrate_plan_rule_sets(c)

        tables = {r[0] for r in c.execute(text(
            "SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
        assert "product_rule_overrides" not in tables

        base = dict(c.execute(text(
            "SELECT name, enabled FROM pricing_rule_definitions "
            "WHERE platform='base'")).fetchall())
        ebay = dict(c.execute(text(
            "SELECT name, enabled FROM pricing_rule_definitions "
            "WHERE platform='ebay'")).fetchall())
        # 优惠被误关 → 恢复默认（开）；运费叠加照旧开；预计退货损失照旧关
        for got in (base, ebay):
            assert got["店铺优惠"] == 1
            assert got["运费叠加"] == 1
            assert got["预计退货损失"] == 0
        # 索引补回
        idx = {r[1] for r in c.execute(text(
            "PRAGMA index_list(pricing_rule_definitions)")).fetchall()}
        assert "ix_pricing_rule_definitions_platform" in idx

        # 幂等：再跑一次不会重复建方案规则集
        M._migrate_plan_rule_sets(c)
        assert c.execute(text(
            "SELECT count(*) FROM pricing_rule_definitions "
            "WHERE platform='ebay'")).scalar() == 3
        assert c.execute(text(
            "SELECT count(*) FROM pricing_rule_definitions "
            "WHERE platform='base'")).scalar() == 3
    engine.dispose()


def test_migration_keeps_override_value_out_of_rule_set(tmp_path):
    """折算只搬启用开关，数值一律用规则定义默认值（用户口径：金额恢复正常）。"""
    from app import migrations as M

    engine = _make_old_db(tmp_path)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text(
            "INSERT INTO product_rule_overrides "
            "(product_id, rule_definition_id, platform, override_value, "
            " enabled_override) VALUES (20, 4, 'ebay', 9999, 1)"))
        c.execute(text("ALTER TABLE pricing_rule_definitions ADD COLUMN "
                       "platform TEXT NOT NULL DEFAULT 'base'"))
        M._migrate_plan_rule_sets(c)
        assert c.execute(text(
            "SELECT default_value FROM pricing_rule_definitions "
            "WHERE platform='ebay' AND name='运费叠加'")).scalar() == 500
    engine.dispose()

import pytest

from app.pricing.engine import (EngineSettings, ResolvedRule, compute_pricing,
                                suggest_min_list_price, yuan_to_cents,
                                cents_to_yuan)


def rule(rid, name, group, ctype, basis, value, key=None, enabled=True):
    return ResolvedRule(id=rid, name=name, rule_group=group,
                        calculation_type=ctype, calculation_basis=basis,
                        value=value, enabled=enabled, system_key=key)


@pytest.fixture
def default_rules():
    """与 PRD #107 首次初始化数据一致的默认规则。"""
    return [
        rule(1, "店铺优惠", "discount", "fixed_amount", "none", 800),
        rule(2, "商家优惠", "discount", "fixed_amount", "none", 100),
        rule(3, "好评返现", "discount", "fixed_amount", "none", 0),
        rule(4, "预计采购运费", "cost", "fixed_amount", "none", 500, key="shipping"),
        rule(5, "平台佣金", "cost", "percentage", "sale_price", 60, key="platform_commission"),
        rule(6, "运费宝", "cost", "fixed_amount", "none", 50, key="shipping_insurance"),
        rule(7, "预计退货损失", "cost", "system_formula", "none", 0, key="expected_return_loss"),
        rule(8, "广告预算", "cost", "percentage", "sale_price", 0, key="advertising"),
        rule(9, "企业税负", "cost", "percentage", "sale_price", 0, key="business_tax"),
    ]


@pytest.fixture
def settings():
    return EngineSettings(target_margin_bps=3000, price_rounding_step_cents=10,
                          return_rate_bps=800, return_loss_per_order_cents=500)


def test_money_conversion():
    assert yuan_to_cents(17.90) == 1790
    assert yuan_to_cents("5.00") == 500
    assert cents_to_yuan(1790) == 17.90
    assert yuan_to_cents(None) is None


def test_pdr_126_example(default_rules, settings):
    """PRD #126 示例：定价17.90 优惠9 到手8.90 总成本8.35 利润0.55 利润率6.18%。"""
    r = compute_pricing(1790, 240, default_rules, settings)
    assert r.discount_total_cents == 900
    assert r.sale_price_cents == 890
    assert r.total_cost_cents == 835
    assert r.profit_cents == 55
    assert r.margin == pytest.approx(0.0618, abs=1e-4)


def test_commission_rounding_half_up(default_rules, settings):
    """8.90 × 0.6% = 0.0534 → ¥0.05（PRD #79）。"""
    r = compute_pricing(1790, 240, default_rules, settings)
    commission = [i for i in r.cost_items if i.system_key == "platform_commission"]
    assert commission[0].amount_cents == 5


def test_return_loss_formula(default_rules, settings):
    """退货损失 = 8% × ¥5 = ¥0.40（PRD #72）。"""
    r = compute_pricing(1790, 240, default_rules, settings)
    loss = [i for i in r.cost_items if i.system_key == "expected_return_loss"]
    assert loss[0].amount_cents == 40


def test_unpriced_sku(default_rules, settings):
    """未定价 SKU：成本中依赖到手价的项目为空，总价为空，给出建议价。"""
    r = compute_pricing(None, 240, default_rules, settings)
    assert r.sale_price_cents is None
    assert r.total_cost_cents is None
    assert r.margin is None
    assert "未定价" in r.errors
    assert r.recommended_min_list_price_cents is not None


def test_source_price_missing(default_rules, settings):
    r = compute_pricing(1790, None, default_rules, settings)
    assert "货源价待确认" in r.errors
    assert r.total_cost_cents is None
    assert r.recommended_min_list_price_cents is None


def test_disabled_rule_skipped(default_rules, settings):
    rules = [r for r in default_rules]
    for r in rules:
        if r.name == "店铺优惠":
            r.enabled = False
    r = compute_pricing(1790, 240, rules, settings)
    assert r.discount_total_cents == 100


def test_percentage_discount_on_list_price(settings):
    rules = [rule(1, "活动优惠", "discount", "percentage", "list_price", 1000)]
    r = compute_pricing(2000, 100, rules, settings)
    assert r.discount_total_cents == 200  # 20 × 10%
    assert r.sale_price_cents == 1800


def test_auto_price_meets_target(default_rules, settings):
    """建议价必须满足目标成本加成率（利润/总成本≥30%），且再低一个步长则不满足。"""
    suggested = suggest_min_list_price(240, default_rules, settings)
    assert suggested is not None
    assert suggested % 10 == 0
    ok = compute_pricing(suggested, 240, default_rules, settings)
    assert ok.profit_cents / ok.total_cost_cents >= 0.30
    lower = compute_pricing(suggested - 10, 240, default_rules, settings)
    assert lower.profit_cents is None or \
        lower.profit_cents / lower.total_cost_cents < 0.30


def test_auto_price_increases_with_cost(default_rules, settings):
    a = suggest_min_list_price(240, default_rules, settings)
    b = suggest_min_list_price(500, default_rules, settings)
    assert a is not None and b is not None
    assert b > a


def test_auto_price_unreachable(default_rules, settings):
    """优惠+百分比成本吃满到手价，任何定价都无法达标 → None。"""
    rules = [
        rule(1, "巨额优惠", "discount", "percentage", "list_price", 9000),
        rule(2, "巨额佣金", "cost", "percentage", "sale_price", 12000),
    ]
    assert suggest_min_list_price(240, rules, settings) is None


def test_zero_sale_price_invalid(default_rules, settings):
    """定价 9 元恰好等于优惠总额 → 到手价 0，利润率 N/A 并报错。"""
    r = compute_pricing(900, 240, default_rules, settings)
    assert r.sale_price_cents == 0
    assert r.margin is None
    assert any("N/A" in e for e in r.errors)


def test_shipping_override(default_rules, settings):
    """商品覆盖运费 ¥8（PRD #58）：成本使用覆盖值。"""
    rules = [r for r in default_rules]
    for r in rules:
        if r.system_key == "shipping":
            r.value = 800
            r.overridden = True
    r = compute_pricing(1790, 240, rules, settings)
    shipping = [i for i in r.cost_items if i.system_key == "shipping"]
    assert shipping[0].amount_cents == 800
    assert shipping[0].overridden is True


# ---------- 源运费计入总成本（2026-09-13 口径修正） ----------

def test_source_shipping_in_total_cost(default_rules, settings):
    """真实运费 = 源运费 + 运费叠加：两者都要进总成本。"""
    shipping = yuan_to_cents(4.50)  # 采集到的源运费 ¥4.50
    r = compute_pricing(yuan_to_cents(44.30), yuan_to_cents(21.00),
                        default_rules, settings, shipping)
    # 成本明细里出现「源运费」条目，排最前
    assert r.cost_items[0].name == "源运费"
    assert r.cost_items[0].amount_cents == 450
    # 总成本 = 货源价 21 + 源运费 4.50 + 运费叠加 5.00 + 运费宝 0.50
    #          + 退货损失 0.40 + 佣金(35.30×0.6%≈0.21) = 31.61（未计源运费时为 27.11）
    assert r.total_cost_cents == 3161
    # 利润 = 到手价 35.30 - 总成本 31.61 = 3.69
    assert r.profit_cents == 369


def test_source_shipping_raises_suggested_price(default_rules, settings):
    """建议价必须覆盖源运费：含运费的建议价 ≥ 不含运费的建议价。"""
    base = suggest_min_list_price(yuan_to_cents(21.00), default_rules, settings)
    with_shipping = suggest_min_list_price(
        yuan_to_cents(21.00), default_rules, settings, yuan_to_cents(4.50))
    assert base is not None and with_shipping is not None
    assert with_shipping > base


def test_no_source_shipping_unchanged(default_rules, settings):
    """未设置源运费（None）时行为与旧口径完全一致（不出现源运费条目）。"""
    r = compute_pricing(yuan_to_cents(44.30), yuan_to_cents(21.00),
                        default_rules, settings, None)
    assert all(item.name != "源运费" for item in r.cost_items)
    r2 = compute_pricing(yuan_to_cents(44.30), yuan_to_cents(21.00),
                         default_rules, settings)
    assert r.total_cost_cents == r2.total_cost_cents

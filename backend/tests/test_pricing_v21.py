"""V2.1 定价扩展回归：跨境成本新基准（按重量/市场/平台）与取整策略。

两条必须守住的线：
1. 新增跨境成本项默认关闭时，利润数字与 V2.1 之前**一分钱都不差**；
2. 取整策略与重量/市场/平台基准按 §11 的定义工作。
"""
import json

from app.pricing.engine import (CURRENCY_TIERS, CostContext, EngineSettings,
                                ResolvedRule, compute_pricing, parse_weight_kg,
                                round_price, suggest_min_list_price)

# 与 V2.1 之前完全一致的默认规则（跨境项不在这里 = 都处于关闭状态）
BASE_RULES = [
    ResolvedRule(id=1, name="店铺优惠", rule_group="discount",
                 calculation_type="fixed_amount", calculation_basis="none", value=800),
    ResolvedRule(id=2, name="商家优惠", rule_group="discount",
                 calculation_type="fixed_amount", calculation_basis="none", value=100),
    ResolvedRule(id=3, name="好评返现", rule_group="discount",
                 calculation_type="fixed_amount", calculation_basis="none", value=0),
    ResolvedRule(id=4, name="运费叠加", rule_group="cost",
                 calculation_type="fixed_amount", calculation_basis="none",
                 value=500, system_key="shipping"),
    ResolvedRule(id=5, name="平台佣金", rule_group="cost",
                 calculation_type="percentage", calculation_basis="sale_price",
                 value=60, system_key="platform_commission"),
    ResolvedRule(id=6, name="运费宝", rule_group="cost",
                 calculation_type="fixed_amount", calculation_basis="none",
                 value=50, system_key="shipping_insurance"),
    ResolvedRule(id=7, name="预计退货损失", rule_group="cost",
                 calculation_type="system_formula", calculation_basis="none",
                 value=0, system_key="expected_return_loss"),
    ResolvedRule(id=8, name="广告预算", rule_group="cost",
                 calculation_type="percentage", calculation_basis="sale_price",
                 value=0, system_key="advertising"),
    ResolvedRule(id=9, name="企业税负", rule_group="cost",
                 calculation_type="percentage", calculation_basis="sale_price",
                 value=0, system_key="business_tax"),
]


def settings(**kw) -> EngineSettings:
    base = dict(target_margin_bps=3000, price_rounding_step_cents=10,
                return_rate_bps=800, return_loss_per_order_cents=500)
    base.update(kw)
    return EngineSettings(**base)


# ---------- 红线：默认关闭的跨境项不影响任何数字 ----------

def test_cross_border_rules_disabled_do_not_change_numbers():
    """带 7 个跨境项（全部 disabled）与完全没有它们，结果必须逐字段一致。"""
    cross = [
        ResolvedRule(id=101, name="支付/提现手续费", rule_group="cost",
                     calculation_type="percentage", calculation_basis="sale_price",
                     value=300, enabled=False, system_key="payment_fee",
                     is_cross_border=True),
        ResolvedRule(id=102, name="跨境物流费", rule_group="cost",
                     calculation_type="fixed_amount", calculation_basis="weight",
                     value=0, enabled=False, system_key="cross_border_shipping",
                     basis_config_json='{"tiers": [{"max_kg": 0.5, "value": 1500}]}',
                     is_cross_border=True),
        ResolvedRule(id=103, name="关税/增值税", rule_group="cost",
                     calculation_type="percentage", calculation_basis="market",
                     value=0, enabled=False, system_key="tariff_vat",
                     basis_config_json='{"AU": 1000}', is_cross_border=True),
        ResolvedRule(id=104, name="包装耗材", rule_group="cost",
                     calculation_type="fixed_amount", calculation_basis="none",
                     value=300, enabled=False, system_key="packaging",
                     is_cross_border=True),
        ResolvedRule(id=105, name="汇率缓冲", rule_group="cost",
                     calculation_type="percentage", calculation_basis="sale_price",
                     value=200, enabled=False, system_key="fx_buffer",
                     is_cross_border=True),
        ResolvedRule(id=106, name="仅退款/售后损耗", rule_group="cost",
                     calculation_type="percentage", calculation_basis="sale_price",
                     value=500, enabled=False, system_key="refund_loss",
                     is_cross_border=True),
        ResolvedRule(id=107, name="海外仓储费", rule_group="cost",
                     calculation_type="fixed_amount", calculation_basis="none",
                     value=2000, enabled=False, system_key="overseas_warehouse",
                     is_cross_border=True),
    ]
    ctx = CostContext(weight_kg=0.4, market="AU", platform="ebay")
    before = compute_pricing(1790, 240, BASE_RULES, settings())
    after = compute_pricing(1790, 240, BASE_RULES + cross, settings(), None, ctx)

    assert after.sale_price_cents == before.sale_price_cents
    assert after.total_cost_cents == before.total_cost_cents
    assert after.profit_cents == before.profit_cents
    assert after.margin == before.margin
    # 关闭的项不出现在成本明细里
    names = [i.name for i in after.cost_items]
    assert "支付/提现手续费" not in names
    assert "海外仓储费" not in names
    assert len(after.cost_items) == len(before.cost_items)


# ---------- 按重量分段 ----------

def weight_rule(value_tiers, enabled=True):
    return ResolvedRule(
        id=200, name="跨境物流费", rule_group="cost", calculation_type="fixed_amount",
        calculation_basis="weight", value=0, enabled=enabled,
        system_key="cross_border_shipping",
        basis_config_json=json.dumps({"tiers": value_tiers}), is_cross_border=True)


def test_weight_tier_picks_matching_band():
    tiers = [{"max_kg": 0.5, "value": 1500}, {"max_kg": 1.0, "value": 2500},
             {"max_kg": 2.0, "value": 4000}]
    rules = BASE_RULES + [weight_rule(tiers)]
    r = compute_pricing(1790, 240, rules, settings(), None,
                        CostContext(weight_kg=0.8))
    item = next(i for i in r.cost_items if i.name == "跨境物流费")
    assert item.amount_cents == 2500


def test_weight_tier_caps_at_last_band_when_over():
    """超出最大档按最大档封顶（集运/直邮的实际计费方式）。"""
    tiers = [{"max_kg": 0.5, "value": 1500}, {"max_kg": 1.0, "value": 2500}]
    rules = BASE_RULES + [weight_rule(tiers)]
    r = compute_pricing(1790, 240, rules, settings(), None,
                        CostContext(weight_kg=7.5))
    item = next(i for i in r.cost_items if i.name == "跨境物流费")
    assert item.amount_cents == 2500


def test_weight_tier_raises_total_cost():
    tiers = [{"max_kg": 1.0, "value": 2500}]
    rules = BASE_RULES + [weight_rule(tiers)]
    base = compute_pricing(1790, 240, BASE_RULES, settings(), None,
                           CostContext(weight_kg=0.5))
    with_w = compute_pricing(1790, 240, rules, settings(), None,
                             CostContext(weight_kg=0.5))
    assert with_w.total_cost_cents == base.total_cost_cents + 2500
    assert with_w.profit_cents == base.profit_cents - 2500


def test_weight_missing_flags_error_and_skips():
    """有档位配置但商品无重量：明确提示，不静默按 0 计。"""
    tiers = [{"max_kg": 1.0, "value": 2500}]
    rules = BASE_RULES + [weight_rule(tiers)]
    r = compute_pricing(1790, 240, rules, settings(), None, CostContext())
    item = next(i for i in r.cost_items if i.name == "跨境物流费")
    assert item.amount_cents is None
    assert any("缺少重量" in e for e in r.errors)


def test_weight_no_tiers_configured_returns_none_without_noise():
    """档位还没配（空列表）时不计入，也不报缺少重量。"""
    rules = BASE_RULES + [weight_rule([])]
    r = compute_pricing(1790, 240, rules, settings(), None,
                        CostContext(weight_kg=0.5))
    item = next(i for i in r.cost_items if i.name == "跨境物流费")
    assert item.amount_cents is None
    assert not any("缺少重量" in e for e in r.errors)


# ---------- 按市场 / 按平台 ----------

def market_rule(config, enabled=True):
    return ResolvedRule(
        id=201, name="关税/增值税", rule_group="cost", calculation_type="percentage",
        calculation_basis="market", value=0, enabled=enabled, system_key="tariff_vat",
        basis_config_json=json.dumps(config), is_cross_border=True)


def test_market_percentage_uses_market_rate():
    """关税按市场取费率：AU 10% 作用于到手价（8.90 → 0.89）。"""
    rules = BASE_RULES + [market_rule({"AU": 1000, "US": 0, "EU": 1900})]
    r = compute_pricing(1790, 240, rules, settings(), None,
                        CostContext(market="AU"))
    item = next(i for i in r.cost_items if i.name == "关税/增值税")
    assert item.amount_cents == 89       # 8.90 × 10%


def test_market_unknown_key_is_zero():
    """配置里没有的市场按 0 计（国内平台不该被收关税）。"""
    rules = BASE_RULES + [market_rule({"AU": 1000})]
    r = compute_pricing(1790, 240, rules, settings(), None,
                        CostContext(market="CN"))
    item = next(i for i in r.cost_items if i.name == "关税/增值税")
    assert item.amount_cents == 0


def platform_rule(config, enabled=True):
    return ResolvedRule(
        id=202, name="平台佣金(按平台)", rule_group="cost",
        calculation_type="percentage", calculation_basis="platform", value=0,
        enabled=enabled, system_key="platform_commission",
        basis_config_json=json.dumps(config))


def test_platform_percentage_uses_platform_rate():
    rules = BASE_RULES + [platform_rule({"xiaohongshu": 500, "ebay": 1200})]
    r = compute_pricing(1790, 240, rules, settings(), None,
                        CostContext(platform="ebay"))
    item = next(i for i in r.cost_items if i.name == "平台佣金(按平台)")
    assert item.amount_cents == 107      # 8.90 × 12% = 1.068 → 1.07


def test_market_platform_need_context_but_not_crash_without():
    rules = BASE_RULES + [market_rule({"AU": 1000}), platform_rule({"ebay": 1200})]
    r = compute_pricing(1790, 240, rules, settings())   # 不传 context
    tariff = next(i for i in r.cost_items if i.name == "关税/增值税")
    assert tariff.amount_cents == 0                      # 无市场 → 0
    assert r.total_cost_cents is not None                # 不影响整体可算性


# ---------- 重量文本解析 ----------

def test_parse_weight_kg_variants():
    assert parse_weight_kg("0.5kg") == 0.5
    assert parse_weight_kg("500g") == 0.5
    assert parse_weight_kg("1.2千克") == 1.2
    assert parse_weight_kg("300 克") == 0.3
    assert parse_weight_kg("2") == 2.0
    assert parse_weight_kg("") is None
    assert parse_weight_kg(None) is None
    assert parse_weight_kg("未知") is None


# ---------- 取整策略（F15） ----------

def test_round_price_step_is_default_and_backward_compatible():
    assert round_price(1234, settings()) == 1240          # 步长 10 分
    assert round_price(1230, settings()) == 1230          # 已对齐不动


def test_round_price_integer():
    s = settings(price_rounding_strategy="integer")
    assert round_price(1230, s) == 1300
    assert round_price(1200, s) == 1200


def test_round_price_x99():
    s = settings(price_rounding_strategy="x99")
    assert round_price(1230, s) == 1299
    assert round_price(1299, s) == 1299                   # 已是 .99 不动
    assert round_price(1300, s) == 1399                   # 必须进位


def test_round_price_x9():
    s = settings(price_rounding_strategy="x9")
    assert round_price(1230, s) == 1290
    assert round_price(1290, s) == 1290


def test_round_price_currency_tier():
    s = settings(price_rounding_strategy="currency_tier", currency="AUD")
    assert round_price(1230, s) == 1290                   # 下一档 90
    assert round_price(1295, s) == 1295                   # 已命中 95 档
    assert round_price(1200, s) == 1200                   # 命中 00 档
    # CNY 档位含 50
    assert round_price(1230, settings(price_rounding_strategy="currency_tier",
                                      currency="CNY")) == 1250


def test_all_strategies_never_round_down():
    """任何策略都必须向上取整，否则会破坏目标加成率。"""
    for strategy in ("step", "integer", "x99", "x9", "currency_tier"):
        s = settings(price_rounding_strategy=strategy)
        for cents in (1, 99, 100, 1234, 1299, 1300, 99999):
            assert round_price(cents, s) >= cents, (strategy, cents)


def test_currency_tiers_cover_every_fraction():
    """档位表必须能兜住任意小数部分（不出现死循环/漏值）。"""
    for currency, tiers in CURRENCY_TIERS.items():
        s = settings(price_rounding_strategy="currency_tier", currency=currency)
        for frac in range(100):
            out = round_price(1000 + frac, s)
            assert out % 100 in tiers, (currency, frac, out)


def test_suggested_price_honours_rounding_strategy():
    s = settings(price_rounding_strategy="x99")
    price = suggest_min_list_price(240, BASE_RULES, s)
    assert price is not None
    assert price % 100 == 99
    # 仍然满足目标加成率
    r = compute_pricing(price, 240, BASE_RULES, s)
    assert r.profit_cents >= s.target_margin_bps / 10000 * r.total_cost_cents


def test_suggested_price_with_weight_context():
    tiers = [{"max_kg": 1.0, "value": 2500}]
    rules = BASE_RULES + [weight_rule(tiers)]
    ctx = CostContext(weight_kg=0.5)
    without = suggest_min_list_price(240, BASE_RULES, settings())
    with_w = suggest_min_list_price(240, rules, settings(), None, ctx)
    assert with_w > without          # 成本更高 → 建议价更高

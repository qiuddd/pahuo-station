"""PricingEngine —— 全项目唯一权威的成本 / 利润 / 自动定价逻辑。

所有地方（商品表、商品详情、自动定价、批量自动定价）都必须复用本模块。
金额单位：分（INTEGER cents）；百分比单位：basis points（bps，1% = 100 bps）。
每个成本/优惠项目计算完成后按 ROUND_HALF_UP 保留 2 位小数（PRD #79）。

V2.1 §11 扩展：成本项新增三种计算基准
  - weight   按重量分段（fixed_amount + basis_config_json.tiers）
  - market   按市场 × 百分比（percentage + basis_config_json.市场码→bps）
  - platform 按平台 × 百分比（percentage + basis_config_json.平台码→bps）
新增跨境成本项默认 enabled=False：关闭时完全不参与计算，也不出现在成本明细里，
因此现有商品的利润数字一分钱不变（V2.1 红线）。
"""
import json
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

CENT = Decimal("0.01")
ONE_HUNDRED = Decimal(100)

MAX_PRICE_CENTS = 100_000_00  # 自动定价搜索上限 ¥100,000.00

# 心理价位档位（V2.1 F15「货币档位」策略）：价格的小数部分落到这些分值上
CURRENCY_TIERS: dict[str, list[int]] = {
    "CNY": [0, 50, 90, 99],
    "AUD": [0, 90, 95, 99],
    "USD": [0, 90, 95, 99],
}


def to_cents(value: Decimal) -> int:
    """Decimal 元 → 分，ROUND_HALF_UP。"""
    return int((value.quantize(CENT, ROUND_HALF_UP) * 100).to_integral_value())


def yuan_to_cents(yuan: float | int | str | None) -> Optional[int]:
    if yuan is None or yuan == "":
        return None
    return to_cents(Decimal(str(yuan)))


def cents_to_yuan(cents: Optional[int]) -> Optional[float]:
    if cents is None:
        return None
    return float((Decimal(cents) / 100).quantize(CENT, ROUND_HALF_UP))


def _round2(d: Decimal) -> Decimal:
    return d.quantize(CENT, ROUND_HALF_UP)


def parse_weight_kg(raw: Optional[str]) -> Optional[float]:
    """把采集到的重量文本解析成千克（V2.1 §11 按重量计费要用）。

    支持 "0.5kg" / "500g" / "1.2千克" / "300 克" / "0.5" 等写法；
    解析不出来返回 None（此时按重量的成本项不参与计算，并在 errors 里提示）。
    """
    if not raw:
        return None
    text = str(raw).strip().lower().replace("，", "").replace(",", "")
    import re
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    try:
        value = float(m.group(1))
    except ValueError:
        return None
    if "kg" in text or "千克" in text or "公斤" in text:
        return value
    if "g" in text or "克" in text:
        return value / 1000
    return value  # 没写单位时按千克理解


def round_price(cents: int, settings: "EngineSettings") -> int:
    """按当前取整策略把价格**向上**取整（V2.1 F15）。

    所有策略都保证返回值 ≥ 传入值，所以向上取整不会破坏目标加成率。
    """
    strategy = getattr(settings, "price_rounding_strategy", "step") or "step"
    step = max(1, settings.price_rounding_step_cents)

    if strategy == "integer":                     # 取整元（如 ¥12.30 → ¥13）
        return ((cents + 99) // 100) * 100
    if strategy == "x99":                         # .99 结尾
        base = (cents // 100) * 100 + 99
        return base if base >= cents else base + 100
    if strategy == "x9":                          # .9 结尾（X.90）
        base = (cents // 100) * 100 + 90
        return base if base >= cents else base + 100
    if strategy == "currency_tier":               # 按币种常用档位
        tiers = sorted(CURRENCY_TIERS.get(
            getattr(settings, "currency", "CNY") or "CNY", CURRENCY_TIERS["CNY"]))
        yuan, frac = divmod(cents, 100)
        for f in tiers:
            if f >= frac:
                return yuan * 100 + f
        return (yuan + 1) * 100 + tiers[0]
    return ((cents + step - 1) // step) * step    # step（默认，原有行为）


@dataclass
class CostContext:
    """成本计算需要的商品上下文（V2.1 §11 新基准要用）。"""
    weight_kg: Optional[float] = None
    market: Optional[str] = None      # AU / US / EU / CN ...
    platform: Optional[str] = None    # xiaohongshu / xianyu / ebay


@dataclass
class ResolvedRule:
    """已应用商品覆盖后的规则。"""
    id: int
    name: str
    rule_group: str            # discount | cost
    calculation_type: str      # fixed_amount | percentage | system_formula
    calculation_basis: str     # list_price | sale_price | none | weight | market | platform
    value: int                 # 分（fixed_amount）或 bps（percentage）
    enabled: bool = True
    sort_order: int = 0
    system_key: Optional[str] = None
    overridden: bool = False   # 是否来自商品覆盖值
    basis_config_json: Optional[str] = None   # 多值基准配置（重量档位/市场/平台）
    is_cross_border: bool = False             # 跨境成本项（设置页单独分组）

    def basis_config(self) -> dict:
        if not self.basis_config_json:
            return {}
        try:
            data = json.loads(self.basis_config_json)
            return data if isinstance(data, dict) else {}
        except (ValueError, TypeError):
            return {}


@dataclass
class EngineSettings:
    target_margin_bps: int = 3000
    price_rounding_step_cents: int = 10
    return_rate_bps: int = 800
    return_loss_per_order_cents: int = 500
    price_rounding_strategy: str = "step"   # V2.1 F15
    currency: str = "CNY"                   # currency_tier 策略用


@dataclass
class PricingItem:
    """单条优惠/成本明细。"""
    rule_id: int
    name: str
    system_key: Optional[str]
    amount_cents: Optional[int]
    overridden: bool = False


@dataclass
class PricingResult:
    list_price_cents: Optional[int] = None
    discount_items: list[PricingItem] = field(default_factory=list)
    discount_total_cents: int = 0
    sale_price_cents: Optional[int] = None
    source_price_cents: Optional[int] = None
    cost_items: list[PricingItem] = field(default_factory=list)
    total_cost_cents: Optional[int] = None
    profit_cents: Optional[int] = None
    margin: Optional[float] = None          # 0.30 表示 30%
    recommended_min_list_price_cents: Optional[int] = None
    errors: list[str] = field(default_factory=list)


def _discount_amount(rule: ResolvedRule, list_price: Optional[Decimal]) -> Optional[Decimal]:
    if rule.calculation_type == "fixed_amount":
        return Decimal(rule.value) / 100
    if rule.calculation_type == "percentage":
        base = list_price if rule.calculation_basis == "list_price" else None
        if base is None:
            return None
        return _round2(base * Decimal(rule.value) / 10000)
    return None


def _cost_amount(rule: ResolvedRule, list_price: Optional[Decimal],
                 sale_price: Optional[Decimal],
                 settings: EngineSettings,
                 context: Optional[CostContext] = None) -> Optional[Decimal]:
    if rule.system_key == "expected_return_loss" or rule.calculation_type == "system_formula":
        # 预计退货损失 = 退货率 × 退货亏损/单（PRD #72）
        return _round2(Decimal(settings.return_rate_bps) / 10000
                       * Decimal(settings.return_loss_per_order_cents) / 100)

    # V2.1 §11 新基准：按重量分段 / 按市场 / 按平台
    if rule.calculation_basis == "weight":
        return _weight_tier_amount(rule, context)
    if rule.calculation_basis == "market":
        return _mapped_percentage(rule, context.market if context else None,
                                  sale_price, list_price)
    if rule.calculation_basis == "platform":
        return _mapped_percentage(rule, context.platform if context else None,
                                  sale_price, list_price)

    if rule.calculation_type == "fixed_amount":
        return Decimal(rule.value) / 100
    if rule.calculation_type == "percentage":
        if rule.calculation_basis == "sale_price":
            base = sale_price
        elif rule.calculation_basis == "list_price":
            base = list_price
        else:
            base = None
        if base is None:
            return None
        return _round2(base * Decimal(rule.value) / 10000)
    return None


def _weight_tier_amount(rule: ResolvedRule,
                        context: Optional[CostContext]) -> Optional[Decimal]:
    """按重量分段取档位金额（分）。无档位配置/无重量时返回 None（不参与计算）。

    超出最大档时按最大档封顶（集运/直邮的实际计费方式）。
    """
    tiers = rule.basis_config().get("tiers") or []
    tiers = [t for t in tiers if isinstance(t, dict) and t.get("max_kg") is not None]
    if not tiers or context is None or context.weight_kg is None:
        return None
    ordered = sorted(tiers, key=lambda t: float(t["max_kg"]))
    for t in ordered:
        if context.weight_kg <= float(t["max_kg"]):
            return Decimal(int(t.get("value") or 0)) / 100
    return Decimal(int(ordered[-1].get("value") or 0)) / 100


def _mapped_percentage(rule: ResolvedRule, key: Optional[str],
                       sale_price: Optional[Decimal],
                       list_price: Optional[Decimal]) -> Optional[Decimal]:
    """按市场/平台查费率（bps）× 到手价。配置里没有该键 → 该场景费率为 0。

    例：关税配置只有 AU/US/EU，国内平台（市场 CN）取不到 → 0，属预期。
    """
    cfg = rule.basis_config()
    base = sale_price if sale_price is not None else list_price
    if base is None:
        return None
    bps = 0 if not key else int(cfg.get(key) or 0)
    return _round2(base * Decimal(bps) / 10000)


def _compute_core(list_price_cents: Optional[int],
                  source_price_cents: Optional[int],
                  rules: list[ResolvedRule],
                  settings: EngineSettings,
                  source_shipping_fee_cents: Optional[int] = None,
                  context: Optional[CostContext] = None) -> PricingResult:
    """核心计算（不含建议价，供二分搜索复用避免递归）。

    source_shipping_fee_cents：商品级源运费（采集到的真实运费）；
    真实运费成本 = 源运费 + 运费叠加等规则，未设置（None）时不计。
    context：V2.1 §11 新基准（按重量/市场/平台）需要的商品上下文。
    """
    result = PricingResult()
    result.list_price_cents = list_price_cents
    result.source_price_cents = source_price_cents

    list_price = (Decimal(list_price_cents) / 100) if list_price_cents is not None else None

    # 优惠（折扣基准默认为定价 list_price，PRD #62）
    discount_total = Decimal(0)
    for r in rules:
        if r.rule_group != "discount" or not r.enabled:
            continue
        amount = _discount_amount(r, list_price)
        result.discount_items.append(PricingItem(
            rule_id=r.id, name=r.name, system_key=r.system_key,
            amount_cents=to_cents(amount) if amount is not None else None,
            overridden=r.overridden))
        if amount is not None:
            discount_total += amount
    result.discount_total_cents = to_cents(discount_total)

    if list_price is not None:
        sale_price = _round2(list_price - discount_total)
        result.sale_price_cents = to_cents(sale_price)
    else:
        sale_price = None
        result.errors.append("未定价")

    # 成本
    cost_parts: list[Optional[Decimal]] = []
    if source_price_cents is not None:
        cost_parts.append(Decimal(source_price_cents) / 100)
    else:
        cost_parts.append(None)
        result.errors.append("货源价待确认")

    # 源运费（商品级，采集到的真实运费）：真实运费成本 = 源运费 + 运费叠加等规则
    if source_shipping_fee_cents is not None:
        shipping = Decimal(source_shipping_fee_cents) / 100
        result.cost_items.append(PricingItem(
            rule_id=0, name="源运费", system_key="source_shipping",
            amount_cents=to_cents(shipping), overridden=False))
        cost_parts.append(shipping)

    for r in rules:
        if r.rule_group != "cost" or not r.enabled:
            continue
        amount = _cost_amount(r, list_price, sale_price, settings, context)
        # 按重量计费但商品没有可解析的重量时，明确提示而不是静默按 0 计
        if (amount is None and r.calculation_basis == "weight"
                and r.basis_config().get("tiers")):
            result.errors.append(f"{r.name}：商品缺少重量，未计入成本")
        result.cost_items.append(PricingItem(
            rule_id=r.id, name=r.name, system_key=r.system_key,
            amount_cents=to_cents(amount) if amount is not None else None,
            overridden=r.overridden))
        cost_parts.append(amount)

    if all(p is not None for p in cost_parts):
        total_cost = _round2(sum(cost_parts))
        result.total_cost_cents = to_cents(total_cost)
        if sale_price is not None:
            profit = _round2(sale_price - total_cost)
            result.profit_cents = to_cents(profit)
            if sale_price > 0:
                result.margin = float((profit / sale_price).quantize(
                    Decimal("0.0001"), ROUND_HALF_UP))
            else:
                result.errors.append("到手价≤0，利润率 N/A")

    result.recommended_min_list_price_cents = None
    return result


def compute_pricing(list_price_cents: Optional[int],
                    source_price_cents: Optional[int],
                    rules: list[ResolvedRule],
                    settings: EngineSettings,
                    source_shipping_fee_cents: Optional[int] = None,
                    context: Optional[CostContext] = None) -> PricingResult:
    """对单个 SKU 计算完整定价结果（含最低建议售价）。"""
    result = _compute_core(list_price_cents, source_price_cents, rules, settings,
                           source_shipping_fee_cents, context)
    result.recommended_min_list_price_cents = suggest_min_list_price(
        source_price_cents, rules, settings, source_shipping_fee_cents, context)
    return result


def _markup_ok(price_cents: int, source_price_cents: int,
               rules: list[ResolvedRule], settings: EngineSettings,
               target: Decimal,
               source_shipping_fee_cents: Optional[int] = None,
               context: Optional[CostContext] = None) -> bool:
    """加成率口径：利润 ÷ 总成本 ≥ 目标（成本加成定价）。"""
    r = _compute_core(price_cents, source_price_cents, rules, settings,
                      source_shipping_fee_cents, context)
    if (r.total_cost_cents is None or r.total_cost_cents <= 0
            or r.profit_cents is None):
        return False
    return Decimal(r.profit_cents) >= target * Decimal(r.total_cost_cents)


def suggest_min_list_price(source_price_cents: Optional[int],
                           rules: list[ResolvedRule],
                           settings: EngineSettings,
                           source_shipping_fee_cents: Optional[int] = None,
                           context: Optional[CostContext] = None) -> Optional[int]:
    """二分搜索满足目标成本加成率的最低定价，再按取整策略向上取整。

    加成率 = 利润 ÷ 总成本。例：100% 加成 → 定价使利润等于总成本（售价≈2倍成本）。
    总成本含源运费（传入时），建议价会覆盖真实运费。
    取整策略见 round_price（V2.1 F15：步长 / 整元 / .99 / .9 / 货币档位）。
    """
    if source_price_cents is None:
        return None
    step = max(1, settings.price_rounding_step_cents)
    target = Decimal(settings.target_margin_bps) / 10000

    def ok(price_cents: int) -> bool:
        return _markup_ok(price_cents, source_price_cents, rules, settings, target,
                          source_shipping_fee_cents, context)

    if not ok(MAX_PRICE_CENTS):
        return None  # 即使最高价也无法达到目标加成率

    lo, hi = step, MAX_PRICE_CENTS
    while lo < hi:
        mid = (lo + hi) // 2
        if ok(mid):
            hi = mid
        else:
            lo = mid + 1
    # 向上取整（加成率随价格单调不减，任何向上取整策略都仍满足目标）
    aligned = round_price(lo, settings)
    return aligned if ok(aligned) else None

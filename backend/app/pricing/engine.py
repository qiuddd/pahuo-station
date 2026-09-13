"""PricingEngine —— 全项目唯一权威的成本 / 利润 / 自动定价逻辑。

所有地方（商品表、商品详情、自动定价、批量自动定价）都必须复用本模块。
金额单位：分（INTEGER cents）；百分比单位：basis points（bps，1% = 100 bps）。
每个成本/优惠项目计算完成后按 ROUND_HALF_UP 保留 2 位小数（PRD #79）。
"""
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

CENT = Decimal("0.01")
ONE_HUNDRED = Decimal(100)

MAX_PRICE_CENTS = 100_000_00  # 自动定价搜索上限 ¥100,000.00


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


@dataclass
class ResolvedRule:
    """已应用商品覆盖后的规则。"""
    id: int
    name: str
    rule_group: str            # discount | cost
    calculation_type: str      # fixed_amount | percentage | system_formula
    calculation_basis: str     # list_price | sale_price | none
    value: int                 # 分（fixed_amount）或 bps（percentage）
    enabled: bool = True
    sort_order: int = 0
    system_key: Optional[str] = None
    overridden: bool = False   # 是否来自商品覆盖值


@dataclass
class EngineSettings:
    target_margin_bps: int = 3000
    price_rounding_step_cents: int = 10
    return_rate_bps: int = 800
    return_loss_per_order_cents: int = 500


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
                 settings: EngineSettings) -> Optional[Decimal]:
    if rule.system_key == "expected_return_loss" or rule.calculation_type == "system_formula":
        # 预计退货损失 = 退货率 × 退货亏损/单（PRD #72）
        return _round2(Decimal(settings.return_rate_bps) / 10000
                       * Decimal(settings.return_loss_per_order_cents) / 100)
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


def _compute_core(list_price_cents: Optional[int],
                  source_price_cents: Optional[int],
                  rules: list[ResolvedRule],
                  settings: EngineSettings,
                  source_shipping_fee_cents: Optional[int] = None) -> PricingResult:
    """核心计算（不含建议价，供二分搜索复用避免递归）。

    source_shipping_fee_cents：商品级源运费（采集到的真实运费）；
    真实运费成本 = 源运费 + 运费叠加等规则，未设置（None）时不计。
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
        amount = _cost_amount(r, list_price, sale_price, settings)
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
                    source_shipping_fee_cents: Optional[int] = None) -> PricingResult:
    """对单个 SKU 计算完整定价结果（含最低建议售价）。"""
    result = _compute_core(list_price_cents, source_price_cents, rules, settings,
                           source_shipping_fee_cents)
    result.recommended_min_list_price_cents = suggest_min_list_price(
        source_price_cents, rules, settings, source_shipping_fee_cents)
    return result


def _markup_ok(price_cents: int, source_price_cents: int,
               rules: list[ResolvedRule], settings: EngineSettings,
               target: Decimal,
               source_shipping_fee_cents: Optional[int] = None) -> bool:
    """加成率口径：利润 ÷ 总成本 ≥ 目标（成本加成定价）。"""
    r = _compute_core(price_cents, source_price_cents, rules, settings,
                      source_shipping_fee_cents)
    if (r.total_cost_cents is None or r.total_cost_cents <= 0
            or r.profit_cents is None):
        return False
    return Decimal(r.profit_cents) >= target * Decimal(r.total_cost_cents)


def suggest_min_list_price(source_price_cents: Optional[int],
                           rules: list[ResolvedRule],
                           settings: EngineSettings,
                           source_shipping_fee_cents: Optional[int] = None) -> Optional[int]:
    """二分搜索满足目标成本加成率的最低定价，再向上取整到价格步长。

    加成率 = 利润 ÷ 总成本。例：100% 加成 → 定价使利润等于总成本（售价≈2倍成本）。
    总成本含源运费（传入时），建议价会覆盖真实运费。
    """
    if source_price_cents is None:
        return None
    step = max(1, settings.price_rounding_step_cents)
    target = Decimal(settings.target_margin_bps) / 10000

    def ok(price_cents: int) -> bool:
        return _markup_ok(price_cents, source_price_cents, rules, settings, target,
                          source_shipping_fee_cents)

    if not ok(MAX_PRICE_CENTS):
        return None  # 即使最高价也无法达到目标加成率

    lo, hi = step, MAX_PRICE_CENTS
    while lo < hi:
        mid = (lo + hi) // 2
        if ok(mid):
            hi = mid
        else:
            lo = mid + 1
    # 向上取整到步长（加成率随价格单调不减，向上取整仍满足目标）
    aligned = ((lo + step - 1) // step) * step
    return aligned if ok(aligned) else None

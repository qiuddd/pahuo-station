"""规则解析：全局默认值 + 商品覆盖值 → ResolvedRule 列表（PRD #56~#59）。"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppSettings, PricingRuleDefinition, ProductRuleOverride
from app.pricing.engine import EngineSettings, ResolvedRule


def get_settings_row(db: Session) -> AppSettings:
    row = db.get(AppSettings, 1)
    assert row is not None, "settings not initialized"
    return row


def to_engine_settings(row: AppSettings) -> EngineSettings:
    return EngineSettings(
        target_margin_bps=row.target_margin_bps,
        price_rounding_step_cents=row.price_rounding_step_cents,
        return_rate_bps=row.return_rate_bps,
        return_loss_per_order_cents=row.return_loss_per_order_cents,
    )


def resolve_rules(db: Session, product_id: int | None = None,
                  overrides: list[ProductRuleOverride] | None = None
                  ) -> tuple[list[ResolvedRule], EngineSettings]:
    """返回（已应用覆盖的规则列表，引擎设置）。overrides 可预加载避免 N+1。"""
    defs = db.execute(
        select(PricingRuleDefinition).order_by(
            PricingRuleDefinition.rule_group,
            PricingRuleDefinition.sort_order,
            PricingRuleDefinition.id)
    ).scalars().all()

    if overrides is None and product_id is not None:
        overrides = db.execute(
            select(ProductRuleOverride).where(
                ProductRuleOverride.product_id == product_id)
        ).scalars().all()
    ov_map = {o.rule_definition_id: o for o in (overrides or [])}

    resolved: list[ResolvedRule] = []
    for d in defs:
        value, enabled, overridden = d.default_value, d.enabled, False
        ov = ov_map.get(d.id)
        if ov is not None:
            if ov.override_value is not None:
                value, overridden = ov.override_value, True
            if ov.enabled_override is not None:
                enabled = ov.enabled_override
        resolved.append(ResolvedRule(
            id=d.id, name=d.name, rule_group=d.rule_group,
            calculation_type=d.calculation_type,
            calculation_basis=d.calculation_basis, value=value,
            enabled=enabled, sort_order=d.sort_order,
            system_key=d.system_key, overridden=overridden))

    settings = to_engine_settings(get_settings_row(db))
    return resolved, settings

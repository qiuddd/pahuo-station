"""规则解析：**按方案取一整套规则**（v0.2.9 起每个方案各有一套完整规则集）。

`platform` = `base`（基础素材 / 1688 方案视图）或平台码（ebay / xiaohongshu / custom-xxx）。
基础素材那一套是底座（`settings_service.ensure_defaults` 的默认 16 条），
平台方案首次使用时从 base 深拷贝一整套（`ensure_plan_rules`），之后各改各的、互不影响；
列表 / 概览 / 详情 / 就绪度 / 试算都必须用同一个平台口径，否则同一处数字会在不同界面打架。
"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AppSettings, PricingRuleDefinition
from app.models.pricing import BASE_PLATFORM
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
        # V2.1 F15：取整策略可配置（老库缺列时 getattr 兜底，不因设置行损坏而报错）
        price_rounding_strategy=getattr(row, "price_rounding_strategy", None) or "step",
        currency="CNY",
    )


def _query_rules(db: Session, platform: str) -> list[PricingRuleDefinition]:
    return list(db.execute(
        select(PricingRuleDefinition).where(
            PricingRuleDefinition.platform == platform).order_by(
            PricingRuleDefinition.rule_group,
            PricingRuleDefinition.sort_order,
            PricingRuleDefinition.id)
    ).scalars().all())


def _platform_has_plan(db: Session, platform: str) -> bool:
    """该平台是否建过方案（用来区分「方案被删空/规则被删空」与「根本没这个方案」）。"""
    from app.models import PlatformDraft
    return bool(db.execute(
        select(func.count()).select_from(PlatformDraft).where(
            PlatformDraft.platform == platform)).scalar())


def load_definitions(db: Session, platform: str = BASE_PLATFORM
                     ) -> list[PricingRuleDefinition]:
    """该方案的规则定义（按分组/排序）。

    **只在「这个平台压根没建过方案」时**才回落 base 兜底（例如前端拿了个过期方案码），
    方案存在就一律出它自己那一套——哪怕用户把这套规则删空了也是空，绝不悄悄换成 base，
    否则「在 1688 改一下，eBay 视图跟着变」这类串味又会冒出来（v0.2.10）。
    """
    plat = platform or BASE_PLATFORM
    rows = _query_rules(db, plat)
    if (not rows and plat != BASE_PLATFORM
            and not _platform_has_plan(db, plat)):
        rows = _query_rules(db, BASE_PLATFORM)
    return rows


def build_resolved(defs) -> list[ResolvedRule]:
    """规则定义 → 引擎用的规则列表（v0.2.9 起没有商品级覆盖，`overridden` 恒 False）。"""
    return [ResolvedRule(
        id=d.id, name=d.name, rule_group=d.rule_group,
        calculation_type=d.calculation_type,
        calculation_basis=d.calculation_basis, value=d.default_value,
        enabled=d.enabled, sort_order=d.sort_order, system_key=d.system_key,
        overridden=False,
        basis_config_json=getattr(d, "basis_config_json", None),
        is_cross_border=bool(getattr(d, "is_cross_border", False)))
        for d in defs]


def rules_for_platform(db: Session, platform: str = BASE_PLATFORM
                       ) -> tuple[list[ResolvedRule], EngineSettings]:
    """返回（该方案的规则列表，引擎设置）—— 全站唯一的规则入口。"""
    return (build_resolved(load_definitions(db, platform)),
            to_engine_settings(get_settings_row(db)))


def ensure_plan_rules(db: Session, platform: str) -> int:
    """确保该方案有自己的一整套规则：没有就从 base 深拷贝一份（幂等），返回新增条数。

    新方案的规则集就以 base（已设计好的默认 16 条）为模板，之后各方案自己增删改。
    """
    plat = platform or BASE_PLATFORM
    if plat == BASE_PLATFORM or _query_rules(db, plat):
        return 0
    base_rows = _query_rules(db, BASE_PLATFORM)
    for r in base_rows:
        db.add(PricingRuleDefinition(
            platform=plat, name=r.name, rule_group=r.rule_group,
            calculation_type=r.calculation_type,
            calculation_basis=r.calculation_basis,
            default_value=r.default_value, enabled=r.enabled,
            sort_order=r.sort_order, system_key=r.system_key,
            basis_config_json=r.basis_config_json,
            is_cross_border=bool(getattr(r, "is_cross_border", False))))
    db.commit()
    return len(base_rows)


def _builtin_identity(item: dict) -> tuple:
    """内置规则的稳定身份：带 system_key 的按 key；优惠那 3 条没有 key，按「分组 + 名称」认。"""
    if item.get("system_key"):
        return ("key", item["system_key"])
    return ("name", item["rule_group"], item["name"])


def builtin_template(db: Session) -> list[dict]:
    """内置规则模板：出厂默认那一套，再被 base 当前的同类行覆盖。

    只用于「恢复默认规则」。base 里调过的数值才是各方案的起点，
    base 自己删过的项目则用出厂默认补上（否则 base 删一次就永远恢复不出来）。
    """
    from app.services.settings_service import builtin_rule_dicts
    items = [dict(d) for d in builtin_rule_dicts()]
    by_identity = {_builtin_identity(i): i for i in items}
    for r in _query_rules(db, BASE_PLATFORM):
        ident = ("key", r.system_key) if r.system_key else (
            "name", r.rule_group, r.name)
        if ident not in by_identity:
            continue
        by_identity[ident] = {
            "name": r.name, "rule_group": r.rule_group,
            "calculation_type": r.calculation_type,
            "calculation_basis": r.calculation_basis,
            "default_value": r.default_value, "sort_order": r.sort_order,
            "system_key": r.system_key,
            "basis_config_json": r.basis_config_json,
            "is_cross_border": bool(getattr(r, "is_cross_border", False)),
            "enabled": r.enabled}
    return list(by_identity.values())


def restore_builtin_rules(db: Session, platform: str = BASE_PLATFORM) -> int:
    """把该方案**缺失的内置规则**补回来（已有的不动），返回补回条数。

    规则集现在每个方案各一套、都能自由删除，「删错了」需要一条回退路——
    这就是弹窗里「恢复默认规则」按钮的实现。用户自己新增的规则不受影响；
    优惠那 3 条内置项没有 system_key，按「分组 + 名称」判重。
    """
    plat = platform or BASE_PLATFORM
    rows = _query_rules(db, plat)
    existing = {_builtin_identity({
        "system_key": r.system_key, "rule_group": r.rule_group,
        "name": r.name}) for r in rows}
    added = 0
    for item in builtin_template(db):
        if _builtin_identity(item) in existing:
            continue
        db.add(PricingRuleDefinition(platform=plat, **item))
        added += 1
    if added:
        db.commit()
    return added


def drop_plan_rules_if_unused(db: Session, platform: str) -> int:
    """删方案后的清理：该平台已经一个方案都不剩时，才删掉它那套规则集。

    调用方负责 commit（与删方案在同一个事务里）。
    """
    from app.models import PlatformDraft
    plat = platform or BASE_PLATFORM
    if plat == BASE_PLATFORM:
        return 0
    still = db.execute(
        select(func.count()).select_from(PlatformDraft).where(
            PlatformDraft.platform == plat)).scalar() or 0
    if still:
        return 0
    rows = _query_rules(db, plat)
    for r in rows:
        db.delete(r)
    return len(rows)
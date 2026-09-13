"""设置初始化：首次启动创建全局设置行与默认优惠/成本规则（PRD #107）。"""
from sqlalchemy.orm import Session

from app.config import DEFAULTS, MAX_BACKUP_KEEP
from app.models import AppSettings, PricingRuleDefinition

# 默认规则：优惠 3 项（可删除，system_key=null）+ 成本 6 项（带 system_key）
DEFAULT_RULES = [
    # rule_group, name, calculation_type, basis, default_value, sort_order, system_key
    ("discount", "店铺优惠", "fixed_amount", "none", 800, 10, None),
    ("discount", "商家优惠", "fixed_amount", "none", 100, 20, None),
    ("discount", "好评返现", "fixed_amount", "none", 0, 30, None),
    ("cost", "运费叠加", "fixed_amount", "none", 500, 10, "shipping"),
    ("cost", "平台佣金", "percentage", "sale_price", 60, 20, "platform_commission"),
    ("cost", "运费宝", "fixed_amount", "none", 50, 30, "shipping_insurance"),
    ("cost", "预计退货损失", "system_formula", "none", 0, 40, "expected_return_loss"),
    ("cost", "广告预算", "percentage", "sale_price", 0, 50, "advertising"),
    ("cost", "企业税负", "percentage", "sale_price", 0, 60, "business_tax"),
]


def ensure_defaults(db: Session) -> None:
    settings = db.get(AppSettings, 1)
    if settings is None:
        settings = AppSettings(id=1, **DEFAULTS)
        db.add(settings)
    # 存量数据里备份保留数超过上限的压回上限（最多 7 份）
    if settings.backup_keep_count is None or settings.backup_keep_count > MAX_BACKUP_KEEP:
        settings.backup_keep_count = MAX_BACKUP_KEEP
    if db.query(PricingRuleDefinition).count() == 0:
        for group, name, ctype, basis, value, order, key in DEFAULT_RULES:
            db.add(PricingRuleDefinition(
                name=name, rule_group=group, calculation_type=ctype,
                calculation_basis=basis, default_value=value,
                sort_order=order, system_key=key, enabled=True))
    db.commit()

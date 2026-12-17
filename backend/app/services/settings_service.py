"""设置初始化：首次启动创建全局设置行、默认优惠/成本规则与平台定义（PRD #107 / V2.1）。

新增规则按 system_key 幂等补齐：老数据库升级后也能拿到 V2.1 新增的跨境成本项，
不会因为「规则表非空」而漏种。
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import DEFAULTS, MAX_BACKUP_KEEP
from app.models import (AppSettings, PlatformTemplate,
                        PricingRuleDefinition)
from app.models.pricing import BASE_PLATFORM

# 默认规则：优惠 3 项（可删除，system_key=null）+ 成本 6 项（带 system_key）
#              + V2.1 跨境成本 7 项（默认关闭，开启前不影响任何现有数字）
# (rule_group, name, calculation_type, basis, default_value, sort_order, system_key,
#  basis_config_json, is_cross_border)
DEFAULT_RULES = [
    ("discount", "店铺优惠", "fixed_amount", "none", 800, 10, None, None, False),
    ("discount", "商家优惠", "fixed_amount", "none", 100, 20, None, None, False),
    ("discount", "好评返现", "fixed_amount", "none", 0, 30, None, None, False),
    ("cost", "运费叠加", "fixed_amount", "none", 500, 10, "shipping", None, False),
    # 平台佣金：现有规则保留原状（0.6% 按到手价），V2.1 起支持把基准切到「按平台」
    ("cost", "平台佣金", "percentage", "sale_price", 60, 20, "platform_commission",
     '{"AU": 0, "US": 0, "EU": 0}', False),
    ("cost", "运费宝", "fixed_amount", "none", 50, 30, "shipping_insurance", None, False),
    ("cost", "预计退货损失", "system_formula", "none", 0, 40, "expected_return_loss",
     None, False),
    ("cost", "广告预算", "percentage", "sale_price", 0, 50, "advertising", None, False),
    ("cost", "企业税负", "percentage", "sale_price", 0, 60, "business_tax", None, False),
    # ---- V2.1 §11 跨境成本（默认全部关闭；关闭时不参与计算、也不显示在成本明细列）----
    ("cost", "支付/提现手续费", "percentage", "sale_price", 300, 110,
     "payment_fee", None, True),
    ("cost", "跨境物流费", "fixed_amount", "weight", 0, 120,
     "cross_border_shipping", '{"tiers": []}', True),
    ("cost", "关税/增值税", "percentage", "market", 0, 130,
     "tariff_vat", '{"AU": 0, "US": 0, "EU": 0}', True),
    ("cost", "包装耗材", "fixed_amount", "none", 0, 140, "packaging", None, True),
    ("cost", "汇率缓冲", "percentage", "sale_price", 200, 150, "fx_buffer", None, True),
    ("cost", "仅退款/售后损耗", "percentage", "sale_price", 0, 160,
     "refund_loss", None, True),
    ("cost", "海外仓储费", "fixed_amount", "none", 0, 170,
     "overseas_warehouse", None, True),
]

# 平台定义与字段限制（V2.1 红线：字数/张数/规格数上限按可配置处理，不硬编码）
DEFAULT_PLATFORMS = [
    # code, label, title_max, subtitle_max, desc_max, main_min, detail_min,
    # currency, market, require_latin_spec, sort_order
    ("xiaohongshu", "小红书", 20, 20, 1000, 1, 3, "CNY", "CN", False, 10),
    ("xianyu", "闲鱼", 30, 30, 2000, 1, 0, "CNY", "CN", False, 20),
    ("ebay", "eBay", 80, 55, 5000, 1, 3, "AUD", "AU", True, 30),
    # 「自定义」兜底定义：新建方案时自己起名的方案（custom-<名称>）沿用这份规则，
    # enabled=False 表示不作为预设按钮出现（名称在新建弹窗里填）
    ("custom", "自定义", 60, 30, 2000, 1, 0, "CNY", "CN", False, 90),
]


def builtin_rule_dicts() -> list[dict]:
    """出厂内置的那一套规则（DEFAULT_RULES → 建表字段字典）。

    `ensure_defaults` 种 base 用它，「恢复默认规则」按钮也用它——
    两处必须同源，否则恢复出来的东西和首次建库的不一样。
    """
    return [{
        "name": name, "rule_group": group, "calculation_type": ctype,
        "calculation_basis": basis, "default_value": value,
        "sort_order": order, "system_key": key,
        "basis_config_json": basis_config, "is_cross_border": is_cross,
        # V2.1 §11：跨境成本项默认关闭（现有利润数字一分钱不变）
        "enabled": not is_cross,
    } for (group, name, ctype, basis, value, order, key,
           basis_config, is_cross) in DEFAULT_RULES]


def ensure_defaults(db: Session) -> None:
    settings = db.get(AppSettings, 1)
    if settings is None:
        settings = AppSettings(id=1, **DEFAULTS)
        db.add(settings)
    # 存量数据里备份保留数超过上限的压回上限（最多 7 份）
    if settings.backup_keep_count is None or settings.backup_keep_count > MAX_BACKUP_KEEP:
        settings.backup_keep_count = MAX_BACKUP_KEEP

    # 规则：只种/只查 **base 这一套**（基础素材=1688 方案视图）。
    # v0.2.9 起每个平台方案各有一套完整规则集，由 pricing_service.ensure_plan_rules
    # 在方案首次使用时从 base 深拷贝，这里若不带 platform 过滤会把方案规则集也算进来。
    has_any = db.query(PricingRuleDefinition).filter(
        PricingRuleDefinition.platform == BASE_PLATFORM).count() > 0
    existing_keys = {
        k for (k,) in db.execute(
            select(PricingRuleDefinition.system_key).where(
                PricingRuleDefinition.platform == BASE_PLATFORM,
                PricingRuleDefinition.system_key.is_not(None))).all()
    }
    for item in builtin_rule_dicts():
        key = item["system_key"]
        if key and key in existing_keys:
            continue
        if key is None and has_any:
            continue
        db.add(PricingRuleDefinition(platform=BASE_PLATFORM, **item))

    # 平台定义（幂等：按 code 补齐）
    existing_platforms = {
        c for (c,) in db.execute(select(PlatformTemplate.code)).all()
    }
    for (code, label, tmax, smax, dmax, main_min, detail_min,
         currency, market, latin, order) in DEFAULT_PLATFORMS:
        if code in existing_platforms:
            continue
        db.add(PlatformTemplate(
            code=code, label=label, title_max=tmax, subtitle_max=smax,
            description_max=dmax, main_image_min=main_min,
            detail_image_min=detail_min, currency=currency, market=market,
            require_latin_spec=latin, sort_order=order,
            # 自定义只是规则的兜底定义，不作为可勾选的预设平台出现
            enabled=(code != "custom")))

    db.commit()

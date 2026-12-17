"""设置 / 规则 / 自动定价 / 备份 API。"""
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (AppSettings, PRICE_ROUNDING_STRATEGIES,
                        PricingRuleDefinition, Product, ProductSku)
from app.models.pricing import EXTENDED_BASES, BASIS_WEIGHT
from app.pricing.engine import suggest_min_list_price, yuan_to_cents
from app.services import backup_service, exchange_rate_service
from app.services.pricing_service import get_settings_row, rules_for_platform
from app.services.settings_service import ensure_defaults

router = APIRouter(prefix="/api", tags=["settings"])


class SettingsIn(BaseModel):
    low_stock_threshold: Optional[int] = None
    target_margin_bps: Optional[int] = None
    price_rounding_step_cents: Optional[int] = None
    return_rate_bps: Optional[int] = None
    return_loss_per_order_cents: Optional[int] = None
    exchange_rate_mode: Optional[str] = None      # auto | manual
    exchange_rate: Optional[float] = None         # manual 模式下 1 CNY = x AUD
    exchange_rate_usd: Optional[float] = None     # manual 模式下 1 CNY = x USD
    backup_keep_count: Optional[int] = None
    backup_dir: Optional[str] = None              # 备份目录；空 = data/backups
    firecrawl_fallback_1688: Optional[bool] = None  # 1688 Firecrawl 兜底开关
    skip_1688_human_verification: Optional[bool] = None  # 旧设置兼容，采集流程不再跳过人工验证
    # V2.1：取整策略 / 数据陈旧阈值 / 商品库就绪度默认平台
    price_rounding_strategy: Optional[str] = None
    stale_source_days: Optional[int] = None
    default_platform: Optional[str] = None


@router.get("/settings")
def get_settings(db: Session = Depends(get_db)):
    s = get_settings_row(db)
    return {
        "low_stock_threshold": s.low_stock_threshold,
        "target_margin_bps": s.target_margin_bps,
        "price_rounding_step_cents": s.price_rounding_step_cents,
        "return_rate_bps": s.return_rate_bps,
        "return_loss_per_order_cents": s.return_loss_per_order_cents,
        "exchange_rate": s.exchange_rate,
        "exchange_rate_usd": s.exchange_rate_usd,
        "exchange_rate_date": s.exchange_rate_date,
        "exchange_rate_mode": s.exchange_rate_mode,
        "backup_keep_count": s.backup_keep_count,
        "backup_dir": s.backup_dir,
        "firecrawl_fallback_1688": getattr(s, "firecrawl_fallback_1688", True),
        "skip_1688_human_verification": getattr(s, "skip_1688_human_verification", False),
        "price_rounding_strategy": getattr(s, "price_rounding_strategy", None) or "step",
        "stale_source_days": getattr(s, "stale_source_days", None) or 15,
        "default_platform": getattr(s, "default_platform", None) or "xiaohongshu",
    }


@router.put("/settings")
def put_settings(payload: SettingsIn, db: Session = Depends(get_db)):
    s = get_settings_row(db)
    data = payload.model_dump(exclude_none=True)
    if data.get("exchange_rate_mode") not in (None, "auto", "manual"):
        raise HTTPException(400, "汇率模式只能是 auto 或 manual")
    if data.get("price_rounding_strategy") not in (None, *PRICE_ROUNDING_STRATEGIES):
        raise HTTPException(400, "取整策略不合法")
    if (data.get("stale_source_days") is not None
            and not 1 <= int(data["stale_source_days"]) <= 365):
        raise HTTPException(400, "数据陈旧阈值需在 1~365 天之间")
    for k, v in data.items():
        if k in ("exchange_rate", "exchange_rate_usd"):
            continue
        setattr(s, k, v)
    # 手动汇率单独处理
    if data.get("exchange_rate_mode") == "manual" and data.get("exchange_rate"):
        exchange_rate_service.set_manual_rate(
            db, data["exchange_rate"], data.get("exchange_rate_usd"))
    elif data.get("exchange_rate_mode") == "auto":
        s.exchange_rate_mode = "auto"
        db.commit()
        exchange_rate_service.refresh_exchange_rate(db)
    else:
        db.commit()
    return get_settings(db)


# ---------- 定价规则（PRD #60/#66/#127） ----------
# v0.2.9：规则**按方案各存一套**（platform = base / 平台码），全部增删改都从
# 商品库工具栏的「参数覆盖」弹窗发起；设置页里已无规则区块。

def _validate_rule_platform(platform: str, db: Session) -> str:
    """平台必须是 base / 已有模板码 / 自定义方案码。"""
    from app.services import draft_service as ds
    code = (platform or "base").strip() or "base"
    if code == "base":
        return code
    if code in ds.template_map(db) or ds.is_custom_platform(code):
        return code
    raise HTTPException(400, f"不支持的方案平台：{platform}")


class RuleIn(BaseModel):
    platform: str = "base"     # base / ebay / xiaohongshu / custom-xxx
    name: str
    rule_group: str            # discount | cost
    calculation_type: str      # fixed_amount | percentage | system_formula
    calculation_basis: str = "none"
    default_value: int = 0
    basis_config: Optional[dict] = None   # 按重量档位 / 按市场 / 按平台 的多值配置


class RulePatch(BaseModel):
    platform: str = "base"
    name: Optional[str] = None
    calculation_type: Optional[str] = None
    calculation_basis: Optional[str] = None
    default_value: Optional[int] = None
    enabled: Optional[bool] = None
    sort_order: Optional[int] = None
    basis_config: Optional[dict] = None   # 传 {} 表示清空


def _validate_rule(group: str, ctype: str, basis: str):
    if group not in ("discount", "cost"):
        raise HTTPException(400, "规则组只能是 discount 或 cost")
    if ctype not in ("fixed_amount", "percentage", "system_formula"):
        raise HTTPException(400, "计算类型不合法")
    # V2.1 §11：新增 weight（按重量）/ market（按市场）/ platform（按平台）三种基准
    if basis not in EXTENDED_BASES:
        raise HTTPException(400, "计算基准不合法")
    if basis == BASIS_WEIGHT and ctype != "fixed_amount":
        raise HTTPException(400, "按重量计费只能是固定金额（按重量分段取值）")


def _validate_basis_config(basis: str, cfg: Optional[dict]) -> Optional[str]:
    """把多值配置序列化成 JSON；顺带校验结构，避免把坏数据写进库。"""
    if cfg is None:
        return None
    if basis == "weight":
        tiers = cfg.get("tiers") or []
        if not isinstance(tiers, list):
            raise HTTPException(400, "重量档位必须是列表")
        for t in tiers:
            if not isinstance(t, dict) or t.get("max_kg") is None:
                raise HTTPException(400, "每个重量档位都要有 max_kg（千克上限）")
            try:
                float(t["max_kg"])
                int(t.get("value") or 0)
            except (TypeError, ValueError):
                raise HTTPException(400, "重量档位数值格式不对")
    elif basis in ("market", "platform"):
        if not isinstance(cfg, dict):
            raise HTTPException(400, "按市场/按平台的配置必须是「键→费率」对象")
        for k, v in cfg.items():
            try:
                int(v or 0)
            except (TypeError, ValueError):
                raise HTTPException(400, f"{k} 的费率必须是整数（bps）")
    return json.dumps(cfg, ensure_ascii=False)


@router.get("/pricing-rules")
def list_rules(platform: str = "base", db: Session = Depends(get_db)):
    """该方案的整套规则。方案还没建过规则集时，先从 base 深拷贝一份（幂等）。"""
    from app.services.pricing_service import ensure_plan_rules, load_definitions
    code = _validate_rule_platform(platform, db)
    ensure_plan_rules(db, code)
    rules = load_definitions(db, code)
    return {"platform": code,
            "rules": [{"id": r.id, "name": r.name, "rule_group": r.rule_group,
                       "calculation_type": r.calculation_type,
                       "calculation_basis": r.calculation_basis,
                       "default_value": r.default_value, "enabled": r.enabled,
                       "sort_order": r.sort_order, "system_key": r.system_key,
                       "basis_config": _parse_basis_config(r.basis_config_json),
                       "is_cross_border": bool(getattr(r, "is_cross_border", False))}
                      for r in rules]}


def _parse_basis_config(raw: Optional[str]) -> Optional[dict]:
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (ValueError, TypeError):
        return None


@router.post("/pricing-rules", status_code=201)
def create_rule(payload: RuleIn, db: Session = Depends(get_db)):
    _validate_rule(payload.rule_group, payload.calculation_type,
                   payload.calculation_basis)
    if not payload.name.strip():
        raise HTTPException(400, "名称不能为空")
    if payload.calculation_type == "system_formula":
        raise HTTPException(400, "系统公式规则不支持手工创建")
    code = _validate_rule_platform(payload.platform, db)
    rule = PricingRuleDefinition(
        platform=code,
        name=payload.name.strip(), rule_group=payload.rule_group,
        calculation_type=payload.calculation_type,
        calculation_basis=payload.calculation_basis,
        default_value=payload.default_value, system_key=None,
        basis_config_json=_validate_basis_config(payload.calculation_basis,
                                                 payload.basis_config))
    db.add(rule)
    db.commit()
    return {"id": rule.id, "platform": code}


def _get_rule_of_platform(db: Session, rule_id: int, platform: str):
    """取规则并校验它确实属于该方案——否则会拿 base 的 id 在方案视图里改到底座。"""
    code = _validate_rule_platform(platform, db)
    rule = db.get(PricingRuleDefinition, rule_id)
    if not rule:
        raise HTTPException(404, "规则不存在")
    if (rule.platform or "base") != code:
        raise HTTPException(400, "该规则不属于当前方案，请刷新后重试")
    return rule


@router.patch("/pricing-rules/{rule_id}")
def patch_rule(rule_id: int, payload: RulePatch,
               db: Session = Depends(get_db)):
    rule = _get_rule_of_platform(db, rule_id, payload.platform)
    data = payload.model_dump(exclude_none=True)
    data.pop("platform", None)
    if "calculation_type" in data and rule.system_key:
        raise HTTPException(400, "系统规则的计算类型不可修改")
    has_basis_cfg = "basis_config" in data
    basis_cfg = data.pop("basis_config", None)
    new_basis = data.get("calculation_basis", rule.calculation_basis)
    if {"calculation_type", "calculation_basis"} & data.keys():
        _validate_rule(rule.rule_group,
                       data.get("calculation_type", rule.calculation_type),
                       new_basis)
    for k, v in data.items():
        setattr(rule, k, v)
    if has_basis_cfg:
        # 传 {} 或空档位 = 清空配置（该成本项在有重量/市场时按 0 计）
        rule.basis_config_json = _validate_basis_config(new_basis or "none",
                                                        basis_cfg or {})
    db.commit()
    return {"ok": True}


@router.post("/pricing-rules/restore-defaults")
def restore_default_rules(platform: str = "base",
                          db: Session = Depends(get_db)):
    """把该方案**缺失的内置规则**补回来（用户在弹窗里删掉的），已有的不动。

    规则现在按方案各存一套、都能删，所以必须给一条回退路，否则误删了没法复原。
    """
    from app.services.pricing_service import restore_builtin_rules
    code = _validate_rule_platform(platform, db)
    return {"platform": code, "restored": restore_builtin_rules(db, code)}


@router.delete("/pricing-rules/{rule_id}")
def delete_rule(rule_id: int, platform: str = "base",
                db: Session = Depends(get_db)):
    """删除该方案的一条规则（**内置项也能删**，操作列与优惠组保持一致）。

    删错了可以在弹窗里点「恢复默认规则」补回来（按 system_key 补齐）。
    """
    rule = _get_rule_of_platform(db, rule_id, platform)
    db.delete(rule)
    db.commit()
    return {"ok": True}


# ---------- 建议价试算（利润率滑块实时计算） ----------

class SuggestIn(BaseModel):
    platform: str = "base"               # 用哪个方案的规则试算（抽屉跟随顶栏方案）
    source_price_cents: list[int]        # 去重后的货源价集合
    margin_bps: int                      # 目标成本加成率（bps）
    source_shipping_fee_cents: Optional[int] = None  # 商品级源运费（计入真实运费成本）


@router.post("/pricing/suggest")
def suggest_prices(payload: SuggestIn, db: Session = Depends(get_db)):
    """按指定目标成本加成率批量试算建议最低定价（不写库）。

    入参只有货源价、没有商品 id，所以直接用**该方案那一套规则**试算。
    """
    if not 0 <= payload.margin_bps <= 1_000_000:
        raise HTTPException(400, "加成率需在 0~10000% 之间")
    ensure_defaults(db)
    code = _validate_rule_platform(payload.platform, db)
    rules, esettings = rules_for_platform(db, code)
    esettings.target_margin_bps = payload.margin_bps
    prices: dict[str, int | None] = {}
    for sp in set(payload.source_price_cents):
        prices[str(sp)] = suggest_min_list_price(
            sp, rules, esettings, payload.source_shipping_fee_cents)
    return {"prices": prices}


# ---------- 批量自动定价（PRD #87） ----------

class AutoPriceIn(BaseModel):
    product_ids: list[int]
    apply: bool = False            # False=预览，True=写入
    target_margin_bps: Optional[int] = None  # 不传则用全局设置


@router.post("/pricing/auto-price")
def auto_price(payload: AutoPriceIn, db: Session = Depends(get_db)):
    if not payload.product_ids:
        raise HTTPException(400, "请先选择商品")
    ensure_defaults(db)
    # 这个按钮写的是**底座**的售价（ProductSku.list_price_cents），所以固定用 base 规则集
    # （v0.2.9：规则按方案各存一套，方案视图下改价请用方案自己的定价）
    from app.models.pricing import BASE_PLATFORM

    rows: list[dict] = []
    skus_to_update: list[tuple[ProductSku, int]] = []
    products = db.execute(select(Product).where(
        Product.id.in_(payload.product_ids))).scalars().all()
    rules, esettings = rules_for_platform(db, BASE_PLATFORM)
    if payload.target_margin_bps:
        esettings.target_margin_bps = payload.target_margin_bps

    for product in products:
        skus = db.execute(select(ProductSku).where(
            ProductSku.product_id == product.id).order_by(ProductSku.id)
        ).scalars().all()
        for sku in skus:
            suggested = suggest_min_list_price(
                sku.source_unit_price_cents, rules, esettings,
                product.source_shipping_fee_cents)
            old = sku.list_price_cents
            if suggested is None:
                rows.append({"product_id": product.id,
                             "product_code": product.product_code,
                             "sku_id": sku.id,
                             "sku_code": sku.internal_sku_code,
                             "spec": sku.internal_sku_code,
                             "old_list_price_cents": old,
                             "new_list_price_cents": None,
                             "reason": "货源价待确认或无法达到目标利润率"})
                continue
            rows.append({"product_id": product.id,
                         "product_code": product.product_code,
                         "sku_id": sku.id,
                         "sku_code": sku.internal_sku_code,
                         "spec": sku.internal_sku_code,
                         "old_list_price_cents": old,
                         "new_list_price_cents": suggested,
                         "reason": None})
            if old != suggested:
                skus_to_update.append((sku, suggested))

    if payload.apply:
        for sku, new_price in skus_to_update:
            sku.list_price_cents = new_price
        db.commit()

    return {"apply": payload.apply, "updated_count": len(skus_to_update),
            "rows": rows}


# ---------- 备份（PRD #129） ----------

@router.post("/backup")
def create_backup(db: Session = Depends(get_db)):
    name = backup_service.create_backup(db)
    return {"name": name}


@router.get("/backups")
def list_backups(db: Session = Depends(get_db)):
    return backup_service.list_backups(db)


@router.post("/backups/{name}/restore")
def restore_backup(name: str, db: Session = Depends(get_db)):
    try:
        return backup_service.restore_backup(db, name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        # Windows 下数据库/图片文件被占用（正在采集等）时替换失败，已自动回滚
        raise HTTPException(409, f"还原失败，数据未变动（可能有任务正在占用文件，请稍后再试）：{e}")


# ---------- 系统原生对话框 ----------

@router.post("/system/pick-folder")
def pick_folder():
    """弹出系统原生「浏览文件夹」窗口（后端与浏览器同机），返回所选路径。"""
    from app.services import system_dialogs
    try:
        return {"path": system_dialogs.pick_folder(title="选择备份保存目录")}
    except system_dialogs.DialogBusyError as e:
        raise HTTPException(409, str(e))
    except Exception as e:  # noqa: BLE001 — tkinter 缺失等环境问题
        raise HTTPException(500, f"无法打开系统选择窗口：{e}")

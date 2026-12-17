"""启动时数据库列迁移：SQLite create_all 只建新表不改已有表。

每个已上线版本的加列需求在此登记（表名 → 列名 → DDL 片段），
幂等执行：列已存在则跳过。
"""
from sqlalchemy import text

from app.db import engine
from app.logging_setup import init_logging

logger = init_logging()

# (表名, 列名, 列定义)
MIGRATIONS: list[tuple[str, str, str]] = [
    ("products", "sales_text", "TEXT"),
    ("products", "sales_count", "INTEGER"),
    ("app_settings", "backup_dir", "TEXT"),
    ("app_settings", "firecrawl_fallback_1688", "BOOLEAN DEFAULT 1"),
    ("app_settings", "skip_1688_human_verification", "BOOLEAN DEFAULT 0"),
    ("categories", "code_prefix", "TEXT"),
    # v0.2.12：方案级「商品属性 / 包装信息」本地化副本
    ("platform_drafts", "attr_table_json", "TEXT"),
    ("platform_drafts", "packaging_json", "TEXT"),
    ("product_skus", "manual_sale_status", "TEXT DEFAULT 'unlisted'"),
    # ---- V2.1 上架前准备工作台 ----
    ("app_settings", "price_rounding_strategy", "TEXT DEFAULT 'step'"),
    ("app_settings", "stale_source_days", "INTEGER DEFAULT 15"),
    ("app_settings", "default_platform", "TEXT DEFAULT 'xiaohongshu'"),
    ("pricing_rule_definitions", "basis_config_json", "TEXT"),
    ("pricing_rule_definitions", "is_cross_border", "BOOLEAN DEFAULT 0"),
    ("import_job_items", "duplicate_hint", "TEXT"),
    # ---- v0.2.5 商品属性 / 包装信息 ----
    ("products", "source_attr_table_json", "TEXT"),
    ("products", "source_packaging_json", "TEXT"),
    # ---- v0.2.9 规则按方案各存一套 ----
    ("pricing_rule_definitions", "platform", "TEXT NOT NULL DEFAULT 'base'"),
    # ---- v0.2.12 货源快照：备选货源自己 listing 的规格价格清单 ----
    ("supplier_offers", "skus_json", "TEXT"),
]


def _draft_skus_is_old_shape(conn) -> bool:
    """draft_skus 是否还是 v0.2.0 早期的「勾选层」结构（有 product_sku_id 列）。

    2026-09-18 口径变更：平台方案的行改成「基础 SKU 行的完整镜像」
    （可自由改价/换图/删行）。旧的勾选层没有 internal_sku_code 等必要字段、
    数据也无法映射到新结构，只能重建；重建后到方案里点「从基础素材同步」即可补回全部行。
    """
    try:
        cols = [c[1] for c in conn.execute(
            text("PRAGMA table_info(draft_skus)")).fetchall()]
    except Exception:  # noqa: BLE001 — 表还不存在
        return False
    return "product_sku_id" in cols and "internal_sku_code" not in cols


def _needs_rebuild(conn, table: str, unique_col: str) -> bool:
    """检测表是否仍是旧结构（unique_col 单列全局唯一索引存在）。"""
    indexes = conn.execute(text(f"PRAGMA index_list({table})")).fetchall()
    for idx in indexes:
        # idx: (seq, name, unique, origin, partial)
        if not idx[2]:
            continue
        cols = conn.execute(text(f"PRAGMA index_info({idx[1]})")).fetchall()
        if [c[2] for c in cols] == [unique_col]:
            return True
    return False


def _needs_products_rebuild(conn) -> bool:
    return _needs_rebuild(conn, "products", "product_code")


def _needs_skus_rebuild(conn) -> bool:
    return _needs_rebuild(conn, "product_skus", "internal_sku_code")


def _needs_overrides_rebuild(conn) -> bool:
    """覆盖表是否还是「(product_id, rule_definition_id) 两列唯一」的旧结构。

    只服务于 v0.2.8 的一次性升级：v0.2.9 起商品级覆盖已整体取消（表会被删掉），
    这个探测只在「还停在 v0.2.8 中间态」的库上命中。
    """
    try:
        indexes = conn.execute(
            text("PRAGMA index_list(product_rule_overrides)")).fetchall()
    except Exception:  # noqa: BLE001 — 表还不存在
        return False
    for idx in indexes:
        # idx: (seq, name, unique, origin, partial)
        if not idx[2]:
            continue
        cols = [c[2] for c in conn.execute(
            text(f"PRAGMA index_info({idx[1]})")).fetchall()]
        if cols == ["product_id", "rule_definition_id"]:
            return True
    return False


def _has_table(conn, table: str) -> bool:
    return conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name=:n"),
        {"n": table}).fetchone() is not None


def _table_columns(conn, table: str) -> list[str]:
    try:
        return [c[1] for c in conn.execute(
            text(f"PRAGMA table_info({table})")).fetchall()]
    except Exception:  # noqa: BLE001 — 表不存在
        return []


def _clone_rule_set(conn, platform: str, base_rows, ov_rows) -> int:
    """把 base 的整套规则复制给某个平台（数值一律用定义默认值）。

    启用状态「开关照旧」：该平台上同一规则的覆盖取值**组内一致**才采用，
    不一致（说明是历史广播写坏的）就用定义默认。
    **唯一例外是优惠组**：店铺优惠/商家优惠/好评返现被历史广播误关过，
    一律恢复定义默认（用户 2026-09-21 口径：优惠金额要恢复正常显示）。
    """
    votes: dict[int, set] = {}
    for rule_id, plat, enabled in ov_rows:
        if plat == platform:
            votes.setdefault(rule_id, set()).add(bool(enabled))
    added = 0
    for row in base_rows:
        (rid, name, group, ctype, basis, dvalue, enabled, order,
         key, cfg, cross) = row
        new_enabled = bool(enabled)
        voted = votes.get(rid)
        if voted and group != "discount":
            if len(voted) == 1:
                new_enabled = next(iter(voted))
            else:
                logger.warning("迁移：%s 的规则「%s」覆盖取值不一致，按定义默认处理",
                               platform, name)
        conn.execute(text(
            "INSERT INTO pricing_rule_definitions "
            "(platform, name, rule_group, calculation_type, calculation_basis, "
            " default_value, enabled, sort_order, system_key, basis_config_json, "
            " is_cross_border, created_at, updated_at) "
            "VALUES (:p, :n, :g, :t, :b, :v, :e, :s, :k, :c, :x, "
            "        CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"),
            {"p": platform, "n": name, "g": group, "t": ctype, "b": basis,
             "v": dvalue, "e": 1 if new_enabled else 0, "s": order,
             "k": key, "c": cfg, "x": 1 if cross else 0})
        added += 1
    return added


def _migrate_plan_rule_sets(conn) -> None:
    """v0.2.9：商品级参数覆盖 → 「方案自有规则集」，随后删掉覆盖表。

    1. 给规则表补 platform 索引（ALTER TABLE ADD COLUMN 不会建 index=True 的索引）
    2. base 自己也被历史广播改过开关：按「组内一致才采用、优惠组恢复默认」折算回定义
    3. 每个已建方案的平台（含覆盖表里出现过的平台）复制一套 base 规则
    4. DROP product_rule_overrides

    全程幂等：已有规则集的平台跳过、覆盖表不存在时跳过。
    """
    if not _has_table(conn, "pricing_rule_definitions"):
        return
    if "platform" not in _table_columns(conn, "pricing_rule_definitions"):
        return
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_pricing_rule_definitions_platform "
        "ON pricing_rule_definitions (platform)"))

    base_rows = conn.execute(text(
        "SELECT id, name, rule_group, calculation_type, calculation_basis, "
        "       default_value, enabled, sort_order, system_key, "
        "       basis_config_json, is_cross_border "
        "FROM pricing_rule_definitions WHERE platform = 'base' ORDER BY id"
    )).fetchall()

    ov_rows, ov_platforms = [], set()
    if _has_table(conn, "product_rule_overrides") and \
            "platform" in _table_columns(conn, "product_rule_overrides"):
        ov_rows = conn.execute(text(
            "SELECT rule_definition_id, platform, enabled_override "
            "FROM product_rule_overrides "
            "WHERE enabled_override IS NOT NULL")).fetchall()
        ov_platforms = {r[1] for r in ov_rows}
        ov_platforms |= {r[0] for r in conn.execute(text(
            "SELECT DISTINCT platform FROM product_rule_overrides"))}

    if base_rows:
        # base 自己的开关折算（优惠组恢复默认）
        votes: dict[int, set] = {}
        for rule_id, plat, enabled in ov_rows:
            if plat == "base":
                votes.setdefault(rule_id, set()).add(bool(enabled))
        for row in base_rows:
            rid, name, group, enabled = row[0], row[1], row[2], bool(row[6])
            voted = votes.get(rid)
            if not voted or group == "discount":
                continue
            if len(voted) == 1 and next(iter(voted)) != enabled:
                conn.execute(text(
                    "UPDATE pricing_rule_definitions SET enabled = :e WHERE id = :i"),
                    {"e": 1 if next(iter(voted)) else 0, "i": rid})
                logger.info("迁移：base 规则「%s」启用状态按覆盖折算为 %s",
                            name, next(iter(voted)))

        draft_platforms = set()
        if _has_table(conn, "platform_drafts"):
            draft_platforms = {r[0] for r in conn.execute(text(
                "SELECT DISTINCT platform FROM platform_drafts"))}
        existing = {r[0] for r in conn.execute(text(
            "SELECT DISTINCT platform FROM pricing_rule_definitions"))}
        for platform in sorted((ov_platforms | draft_platforms)
                               - {"base", "", None} - existing):
            n = _clone_rule_set(conn, platform, base_rows, ov_rows)
            logger.info("迁移：已为方案「%s」生成自有规则集（%d 条）", platform, n)

    if _has_table(conn, "product_rule_overrides"):
        conn.execute(text("DROP TABLE IF EXISTS product_rule_overrides"))
        logger.info("迁移：商品级参数覆盖已折算为方案规则集，覆盖表已删除")


def _rebuild_table(conn, table_name: str) -> None:
    """按当前模型定义重建表（去掉旧的列级唯一约束/修复悬空外键）。"""
    from sqlalchemy.schema import CreateIndex, CreateTable

    import app.models  # noqa: F401  确保全部模型注册进 metadata
    from app.db import Base
    table = Base.metadata.tables[table_name]
    ddl = str(CreateTable(table).compile(bind=engine))
    conn.execute(text(f"ALTER TABLE {table_name} RENAME TO {table_name}_old"))
    conn.execute(text(ddl))
    cols = [c[1] for c in conn.execute(
        text(f"PRAGMA table_info({table_name}_old)")).fetchall()]
    col_list = ", ".join(f'"{c}"' for c in cols)
    conn.execute(text(
        f"INSERT INTO {table_name} ({col_list}) "
        f"SELECT {col_list} FROM {table_name}_old"))
    conn.execute(text(f"DROP TABLE {table_name}_old"))
    # CreateTable 不含 index=True 生成的普通索引，必须在旧表 DROP 之后补建
    # （索引名在 SQLite 里是全局的，旧表还在时会重名冲突）
    for idx in table.indexes:
        sql = str(CreateIndex(idx).compile(bind=engine))
        conn.execute(text(sql.replace("CREATE INDEX", "CREATE INDEX IF NOT EXISTS", 1)))
    logger.info("迁移：%s 表已重建", table_name)


def _dangling_fk_tables(conn) -> list[str]:
    """外键仍指向 products_old 的子表（表重建改名的历史遗留）。"""
    out = []
    for t in ("product_skus", "product_images",
              "import_job_items", "source_snapshots"):
        try:
            fks = conn.execute(text(f"PRAGMA foreign_key_list({t})")).fetchall()
        except Exception:  # noqa: BLE001
            continue
        # fk 行: (id, seq, table, from, to, on_update, on_delete, match)
        if any(fk[2] == "products_old" for fk in fks):
            out.append(t)
    return out


def run_migrations() -> None:
    # AUTOCOMMIT 连接：PRAGMA foreign_keys 只在事务外生效；
    # 关外键是必须的——否则 DROP 旧表会级联删除子表数据
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        rebuild = _needs_products_rebuild(conn) or _needs_skus_rebuild(conn)
        dangling = _dangling_fk_tables(conn)
        old_draft_skus = _draft_skus_is_old_shape(conn)
        # v0.2.9：规则改按方案各存一套，覆盖表要删掉（DROP 需关外键）
        drop_overrides = _has_table(conn, "product_rule_overrides")
        if rebuild or dangling or old_draft_skus or drop_overrides:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
        for table, column, ddl in MIGRATIONS:
            cols = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
            if any(c[1] == column for c in cols):
                continue
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            logger.info("迁移：已为 %s 添加列 %s", table, column)
        if _needs_products_rebuild(conn):
            _rebuild_table(conn, "products")
        if _needs_skus_rebuild(conn):
            _rebuild_table(conn, "product_skus")
        # v0.2.9：覆盖折算成方案规则集，然后删掉覆盖表（须在加列之后做）
        _migrate_plan_rule_sets(conn)
        if old_draft_skus:
            # 旧勾选层的行无法映射到新结构（新结构要求编码/规格/价格等必填），
            # 直接重建；方案本身（platform_drafts）保留，到方案里点「从基础素材同步」补回行
            conn.execute(text("DROP TABLE draft_skus"))
            logger.warning("迁移：draft_skus 结构升级（勾选层 → 完整镜像），"
                           "旧勾选数据已重建，请在平台方案里点「从基础素材同步」补回规格行")
        # 修复指向 products_old 的悬空外键（重建子表，数据保留）
        for t in dangling:
            _rebuild_table(conn, t)
            logger.info("迁移：%s 外键已修复（products_old → products）", t)
        if rebuild or dangling or old_draft_skus or drop_overrides:
            conn.execute(text("PRAGMA foreign_keys=ON"))
        if old_draft_skus:
            from app.db import Base
            import app.models  # noqa: F401  确保全部模型注册进 metadata
            from sqlalchemy.schema import CreateTable
            ddl = str(CreateTable(Base.metadata.tables["draft_skus"]).compile(bind=engine))
            conn.execute(text(ddl))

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


def _rebuild_table(conn, table_name: str) -> None:
    """按当前模型定义重建表（去掉旧的列级唯一约束/修复悬空外键）。"""
    from sqlalchemy.schema import CreateTable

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
    logger.info("迁移：%s 表已重建", table_name)


def _dangling_fk_tables(conn) -> list[str]:
    """外键仍指向 products_old 的子表（表重建改名的历史遗留）。"""
    out = []
    for t in ("product_skus", "product_images", "product_rule_overrides",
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
        if rebuild or dangling or old_draft_skus:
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
        if rebuild or dangling or old_draft_skus:
            conn.execute(text("PRAGMA foreign_keys=ON"))
        if old_draft_skus:
            from app.db import Base
            import app.models  # noqa: F401  确保全部模型注册进 metadata
            from sqlalchemy.schema import CreateTable
            ddl = str(CreateTable(Base.metadata.tables["draft_skus"]).compile(bind=engine))
            conn.execute(text(ddl))

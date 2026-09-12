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
]


def run_migrations() -> None:
    with engine.begin() as conn:
        for table, column, ddl in MIGRATIONS:
            cols = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
            if any(c[1] == column for c in cols):
                continue
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            logger.info("迁移：已为 %s 添加列 %s", table, column)

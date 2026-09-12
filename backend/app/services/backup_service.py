"""本地备份：SQLite + 图片 → 备份目录 *.zip（PRD #129/#130）。

备份目录可在设置页自定义（AppSettings.backup_dir），留空用默认 data/backups。
"""
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import BACKUPS_DIR, DATA_DIR, DB_PATH, PRODUCTS_DIR, ensure_dirs
from app.logging_setup import init_logging
from app.models import AppSettings

logger = init_logging()


def get_backup_dir(db: Session) -> Path:
    """备份目录：设置值优先；目录不存在自动创建；异常回退默认目录。"""
    custom = None
    try:
        settings = db.get(AppSettings, 1)
        custom = (settings.backup_dir or "").strip() if settings else None
    except Exception:  # noqa: BLE001
        logger.warning("读取备份目录设置失败，使用默认目录", exc_info=True)
    if custom:
        try:
            path = Path(custom)
            path.mkdir(parents=True, exist_ok=True)
            return path
        except Exception:  # noqa: BLE001
            logger.warning("自定义备份目录不可用（%s），回退默认", custom)
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    return BACKUPS_DIR


def create_backup(db: Session) -> str:
    ensure_dirs()
    backup_dir = get_backup_dir(db)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = backup_dir / f"backup-{ts}.zip"
    tmp_db = DATA_DIR / f".backup-{ts}.db"

    # 用 SQLite backup API 生成一致性快照（避免 WAL 不一致）
    src = sqlite3.connect(str(DB_PATH))
    dst = sqlite3.connect(str(tmp_db))
    with dst:
        src.backup(dst)
    src.close()
    dst.close()

    try:
        with zipfile.ZipFile(backup_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, "app.db")
            if PRODUCTS_DIR.exists():
                for f in PRODUCTS_DIR.rglob("*"):
                    if f.is_file():
                        zf.write(f, f.relative_to(DATA_DIR))
    finally:
        tmp_db.unlink(missing_ok=True)

    prune_backups(db)
    logger.info("已创建备份：%s", backup_path.name)
    return backup_path.name


def prune_backups(db: Session) -> None:
    settings = db.get(AppSettings, 1)
    keep = settings.backup_keep_count if settings else 10
    backups = sorted(get_backup_dir(db).glob("backup-*.zip"))
    for old in backups[:-keep] if len(backups) > keep else []:
        old.unlink(missing_ok=True)
        logger.info("已清理旧备份：%s", old.name)


def auto_backup_on_startup(db: Session) -> None:
    today_prefix = f"backup-{datetime.now():%Y%m%d}"
    if not any(get_backup_dir(db).glob(f"{today_prefix}*")):
        create_backup(db)


def list_backups(db: Session) -> list[dict]:
    directory = get_backup_dir(db)
    return [{"name": f.name, "size_bytes": f.stat().st_size,
             "created_at": datetime.fromtimestamp(f.stat().st_mtime).isoformat()}
            for f in sorted(directory.glob("backup-*.zip"), reverse=True)]

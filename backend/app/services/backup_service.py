"""本地备份与还原：SQLite + 图片 → 备份目录 *.zip（PRD #129/#130）。

备份目录可在设置页自定义（AppSettings.backup_dir），留空用默认 data/backups；
最多保留 7 份（用户 2026-09 约定），还原时先自动做一次 pre-restore 安全备份。
"""
import os
import re
import shutil
import sqlite3
import time
import zipfile
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import (BACKUPS_DIR, DATA_DIR, DB_PATH, MAX_BACKUP_KEEP,
                        PRODUCTS_DIR, ensure_dirs)
from app.logging_setup import init_logging
from app.models import AppSettings

logger = init_logging()

SAFETY_KEEP = 3              # 还原前安全备份最多保留条数
SWAP_RETRY_TIMES = 20        # 换库时文件被占用的重试次数（合计约 5 秒窗口）
SWAP_RETRY_INTERVAL = 0.25   # 每次重试的间隔（秒）

_BACKUP_NAME_RE = re.compile(r"backup-[\w.-]+?\.zip")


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


def create_backup(db: Session, prefix: str = "backup") -> str:
    ensure_dirs()
    backup_dir = get_backup_dir(db)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = backup_dir / f"{prefix}-{ts}.zip"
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

    if prefix == "backup":
        prune_backups(db)
    else:
        _prune_by_prefix(backup_dir, f"{prefix}-*.zip", SAFETY_KEEP)
    logger.info("已创建备份：%s", backup_path.name)
    return backup_path.name


def prune_backups(db: Session) -> None:
    settings = db.get(AppSettings, 1)
    keep = min(settings.backup_keep_count if settings else MAX_BACKUP_KEEP,
               MAX_BACKUP_KEEP)
    _prune_by_prefix(get_backup_dir(db), "backup-*.zip", keep)


def _prune_by_prefix(backup_dir: Path, pattern: str, keep: int) -> None:
    backups = sorted(backup_dir.glob(pattern))
    for old in backups[:-keep] if len(backups) > keep else []:
        old.unlink(missing_ok=True)
        logger.info("已清理旧备份：%s", old.name)


def restore_backup(db: Session, name: str) -> dict:
    """还原指定备份：先自动做安全备份，再覆盖数据库与图片目录。

    返回 {"restored": 备份名, "safety_backup": 还原前的安全备份名}。
    数据库文件被占用（正在采集等）时抛 OSError，由接口层转成可读错误。
    """
    if not _BACKUP_NAME_RE.fullmatch(name):
        raise ValueError("备份文件名不合法")
    path = get_backup_dir(db) / name
    if not path.is_file():
        raise ValueError(f"备份不存在：{name}")

    # 1) 还原前的安全备份（独立命名，不占用 backup-* 展示名额）
    safety_name = create_backup(db, prefix="pre-restore")

    # 2) 解压到临时目录
    tmp = DATA_DIR / f".restore-{datetime.now():%Y%m%d%H%M%S%f}"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(path) as zf:
            if "app.db" not in zf.namelist():
                raise ValueError("备份包损坏：缺少数据库文件 app.db")
            zf.extractall(tmp)

        # 3) 换数据库：先释放连接，再整组替换，失败自动放回
        #
        # 顺序必须是「先 db.close() 再 dispose()」——请求会话的连接要先**还回连接池**
        # 再随连接池一起关掉；反过来（dispose → close）连接会还进已被丢弃的旧池，
        # SQLite 句柄一直攥着不放，Windows 上换库必然 WinError 32（2026-09-20 修）。
        db.close()
        _dispose_engine()
        _swap_database(tmp / "app.db")

        # 4) 换图片目录（备份包里带 products/ 才覆盖，老备份可能只有库）
        new_products = tmp / "products"
        if new_products.exists():
            if PRODUCTS_DIR.exists():
                shutil.rmtree(PRODUCTS_DIR)
            shutil.move(str(new_products), str(PRODUCTS_DIR))

        logger.info("已从 %s 还原数据（还原前安全备份：%s）", name, safety_name)
        return {"restored": name, "safety_backup": safety_name}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _swap_database(new_db: Path) -> None:
    """把当前库换成 new_db：旧的三件套（app.db / -wal / -shm）先整体挪走，失败全部放回。

    只有「还有连接没释放」才会挪不动，而这类占用多是刚结束/在途的请求，等一会儿
    连接归还并被 dispose 关掉后就松开了，所以留一个几秒的重试窗口。
    全程先挪走 → 再放新库 → 最后删旧库，任何一步失败都不会丢数据。
    """
    db_path = Path(DB_PATH)
    old_base = DATA_DIR / ".restore-old.db"
    suffixes = ("", "-wal", "-shm")
    last_err: OSError | None = None
    for _ in range(SWAP_RETRY_TIMES):
        moved: list[str] = []
        try:
            for suffix in suffixes:
                src = Path(str(db_path) + suffix)
                if src.exists():
                    os.replace(src, str(old_base) + suffix)
                    moved.append(suffix)
            os.replace(new_db, db_path)
        except OSError as e:
            last_err = e
            for suffix in reversed(moved):   # 放回原位：失败时数据一点都不能动
                try:
                    os.replace(str(old_base) + suffix, str(db_path) + suffix)
                except OSError:
                    logger.exception("回滚旧库文件失败：%s%s", old_base, suffix)
            _dispose_engine()
            time.sleep(SWAP_RETRY_INTERVAL)
            continue
        for suffix in suffixes:              # 换库成功，清掉挪走的旧文件
            Path(str(old_base) + suffix).unlink(missing_ok=True)
        return
    if last_err is not None:
        raise last_err
    raise OSError("数据库文件替换失败")


def _dispose_engine() -> None:
    """关闭 SQLAlchemy 连接池，让数据库文件句柄全部释放、可被替换。"""
    from app import db as db_module
    db_module.engine.dispose()


def auto_backup_on_startup(db: Session) -> None:
    today_prefix = f"backup-{datetime.now():%Y%m%d}"
    if not any(get_backup_dir(db).glob(f"{today_prefix}*")):
        create_backup(db)


def list_backups(db: Session) -> list[dict]:
    directory = get_backup_dir(db)
    return [{"name": f.name, "size_bytes": f.stat().st_size,
             "created_at": datetime.fromtimestamp(f.stat().st_mtime).isoformat()}
            for f in sorted(directory.glob("backup-*.zip"), reverse=True)]

"""备份还原 / 保留上限 / 目录选择弹窗接口测试。"""
import json
import os
import sqlite3
import zipfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import AppSettings
from app.services import backup_service as bs
from app.services.settings_service import ensure_defaults


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    ensure_defaults(session)
    yield session
    session.close()


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """把备份服务的数据库/图片/备份目录全部指进临时沙箱，绝不碰真实 data/。"""
    data = tmp_path / "data"
    (data / "products").mkdir(parents=True)
    (data / "backups").mkdir()
    db_path = data / "app.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE t(x INTEGER)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()
    (data / "products" / "pic.txt").write_text("old", encoding="utf-8")
    monkeypatch.setattr(bs, "DATA_DIR", data)
    monkeypatch.setattr(bs, "DB_PATH", db_path)
    monkeypatch.setattr(bs, "PRODUCTS_DIR", data / "products")
    monkeypatch.setattr(bs, "BACKUPS_DIR", data / "backups")
    # 测试里没有 SQLAlchemy 引擎连接沙箱库，替换文件无需释放连接池
    monkeypatch.setattr(bs, "_dispose_engine", lambda: None)
    return data


def _sandbox_rows(db_path):
    conn = sqlite3.connect(str(db_path))
    rows = conn.execute("SELECT x FROM t").fetchall()
    conn.close()
    return rows


def test_restore_replaces_db_and_products(db, sandbox):
    """还原：先做安全备份，再把数据库和图片目录恢复到备份时点。"""
    name = bs.create_backup(db)
    db_path = sandbox / "app.db"

    # 备份后数据发生变化（多一行 + 图片内容被改）
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT INTO t VALUES (2)")
    conn.commit()
    conn.close()
    (sandbox / "products" / "pic.txt").write_text("changed", encoding="utf-8")
    assert _sandbox_rows(db_path) == [(1,), (2,)]

    result = bs.restore_backup(db, name)
    assert result["restored"] == name
    # 数据库回到备份时点（只有 1 行）
    assert _sandbox_rows(db_path) == [(1,)]
    # 图片目录回到备份时点
    assert (sandbox / "products" / "pic.txt").read_text(encoding="utf-8") == "old"
    # 还原前自动做了安全备份，且不在 backup-* 展示名单里
    assert result["safety_backup"].startswith("pre-restore-")
    assert (sandbox / "backups" / result["safety_backup"]).is_file()
    names = [b["name"] for b in bs.list_backups(db)]
    assert name in names and result["safety_backup"] not in names


def test_restore_rejects_bad_names(db, sandbox):
    bs.create_backup(db)
    with pytest.raises(ValueError):
        bs.restore_backup(db, "../app.db")
    with pytest.raises(ValueError):
        bs.restore_backup(db, "backup-20990101-000000.zip")  # 不存在


@pytest.mark.skipif(os.name != "nt", reason="换不掉被占用的文件是 Windows 的行为")
def test_restore_gives_up_cleanly_when_db_locked(db, sandbox, monkeypatch):
    """数据库被占用时：还原报错但数据零改动（旧库放回原处、图片没动）。

    2026-09-20 修的问题：还原接口原来先 dispose 再 db.close()，请求会话的连接
    还进了已丢弃的旧池，SQLite 句柄一直不放 → 换库必然 WinError 32，还原从来没成功过。
    """
    name = bs.create_backup(db)
    db_path = sandbox / "app.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT INTO t VALUES (2)")
    conn.commit()
    conn.close()
    (sandbox / "products" / "pic.txt").write_text("changed", encoding="utf-8")

    lock = sqlite3.connect(str(db_path))         # 没关掉的连接 = 文件被占用
    lock.execute("SELECT * FROM t").fetchall()
    monkeypatch.setattr(bs, "SWAP_RETRY_TIMES", 2)
    monkeypatch.setattr(bs, "SWAP_RETRY_INTERVAL", 0)
    try:
        with pytest.raises(OSError):
            bs.restore_backup(db, name)
    finally:
        lock.close()

    # 数据既没被换掉也没丢：备份后新增的行还在，图片也还是改过的版本
    assert _sandbox_rows(db_path) == [(1,), (2,)]
    assert (sandbox / "products" / "pic.txt").read_text(encoding="utf-8") == "changed"
    # 挪出去的旧库文件要放回原位，不能留残骸
    assert not (sandbox / ".restore-old.db").exists()


def test_prune_keeps_at_most_seven(db, sandbox):
    """备份最多保留 7 份：设置更大也按上限 7 清理。"""
    settings = db.get(AppSettings, 1)
    settings.backup_keep_count = 50  # 即使配置超过上限也压到 7
    for i in range(9):
        (sandbox / "backups" / f"backup-2026090{i}-000000.zip").write_bytes(b"x")
    bs.prune_backups(db)
    left = sorted((sandbox / "backups").glob("backup-*.zip"))
    assert len(left) == 7
    assert left[0].name == "backup-20260902-000000.zip"  # 最旧的被清掉


def test_safety_backups_pruned_to_three(db, sandbox):
    """还原前的安全备份只保留最近 3 份。"""
    for i in range(5):
        (sandbox / "backups" / f"pre-restore-2026090{i}-000000.zip").write_bytes(b"x")
    bs.create_backup(db, prefix="pre-restore")
    left = sorted((sandbox / "backups").glob("pre-restore-*.zip"))
    assert len(left) == 3


def test_pick_folder_endpoint_lock_and_wiring(monkeypatch):
    """选目录接口：正常返回所选路径；已有窗口打开时返回 409。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import settings_api
    from app.services import system_dialogs

    app = FastAPI()
    app.include_router(settings_api.router)
    client = TestClient(app)

    monkeypatch.setattr(system_dialogs, "pick_folder",
                        lambda title: "D:/备份目录")
    r = client.post("/api/system/pick-folder")
    assert r.status_code == 200
    assert r.json() == {"path": "D:/备份目录"}

    monkeypatch.setattr(system_dialogs, "pick_folder",
                        lambda title: None)  # 用户取消
    assert client.post("/api/system/pick-folder").json() == {"path": None}

    def busy(title):
        raise system_dialogs.DialogBusyError("已有一个选择窗口打开")
    monkeypatch.setattr(system_dialogs, "pick_folder", busy)
    assert client.post("/api/system/pick-folder").status_code == 409

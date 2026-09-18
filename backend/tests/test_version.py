"""版本号一致性：VERSION 是唯一来源，后端与前端 package.json 必须跟它一致。

版本号曾散落在 main.py 与 package.json 两处各写一遍，容易改一处漏一处；
本测试在三处对不上时直接失败，提醒按 DEVELOPMENT §6 的流程同步。
"""
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import APP_VERSION, PROJECT_ROOT, VERSION_FILE, read_version
from app.main import app

client = TestClient(app)

PKG_JSON = PROJECT_ROOT / "frontend" / "package.json"


def test_version_file_exists_and_semver():
    assert VERSION_FILE.is_file(), "项目根目录缺少 VERSION 文件（版本号唯一来源）"
    assert re.fullmatch(r"\d+\.\d+\.\d+", APP_VERSION), f"VERSION 不是语义化版本：{APP_VERSION!r}"


def test_frontend_package_json_matches_version():
    pkg = json.loads(PKG_JSON.read_text(encoding="utf-8"))
    assert pkg["version"] == APP_VERSION, (
        f'frontend/package.json 版本 {pkg["version"]} 与 VERSION {APP_VERSION} 不一致'
    )


def test_fastapi_reports_same_version():
    assert app.version == APP_VERSION


def test_health_exposes_version():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"ok": True, "version": APP_VERSION}


def test_read_version_falls_back_when_file_missing(tmp_path, monkeypatch):
    import app.config as config

    monkeypatch.setattr(config, "VERSION_FILE", tmp_path / "不存在")
    assert config.read_version() == "0.0.0"


def test_read_version_strips_whitespace(tmp_path, monkeypatch):
    import app.config as config

    target = tmp_path / "VERSION"
    target.write_text("1.2.3\n", encoding="utf-8")
    monkeypatch.setattr(config, "VERSION_FILE", target)
    assert config.read_version() == "1.2.3"


def test_project_root_points_at_repo_root():
    """VERSION 放在仓库根，PROJECT_ROOT 必须解析到仓库根而不是 backend/。"""
    assert PROJECT_ROOT.name == Path(__file__).resolve().parents[2].name

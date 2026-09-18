"""全局配置：数据目录与运行参数。"""
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent          # backend/app
PROJECT_ROOT = APP_DIR.parents[1]                  # 项目根目录（爬货小站）
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "app.db"
PRODUCTS_DIR = DATA_DIR / "products"
RAW_DIR = DATA_DIR / "raw"
BROWSER_PROFILE_DIR = DATA_DIR / "browser" / "1688"
BACKUPS_DIR = DATA_DIR / "backups"
LOGS_DIR = DATA_DIR / "logs"
TRASH_DIR = DATA_DIR / "trash"

DATABASE_URL = f"sqlite:///{DB_PATH}".replace("\\", "/")

HOST = "127.0.0.1"
PORT = 8000

# 版本号唯一来源：项目根目录 VERSION 文件（打 tag 前先改它，见 DEVELOPMENT §6）
VERSION_FILE = PROJECT_ROOT / "VERSION"


def read_version() -> str:
    """读 VERSION；文件缺失或读不出时返回 "0.0.0"，不让版本号显示问题拖垮启动。"""
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


APP_VERSION = read_version()

# 首次初始化的默认运营参数（PRD #107）
# 备份最多保留条数（设置页可调但不超过此上限，2026-09 用户约定）
MAX_BACKUP_KEEP = 7

DEFAULTS = {
    "low_stock_threshold": 50,
    "target_margin_bps": 3000,          # 30%
    "price_rounding_step_cents": 10,    # ¥0.10
    "return_rate_bps": 800,             # 退货率 8%
    "return_loss_per_order_cents": 500, # 退货亏损/单 ¥5
    "exchange_rate_mode": "auto",
}


def ensure_dirs() -> None:
    for p in (DATA_DIR, PRODUCTS_DIR, RAW_DIR, BROWSER_PROFILE_DIR,
              BACKUPS_DIR, LOGS_DIR, TRASH_DIR):
        p.mkdir(parents=True, exist_ok=True)

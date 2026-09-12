"""统一日志：控制台 + data/logs/app.log 轮转。"""
import logging
from logging.handlers import RotatingFileHandler

from app.config import LOGS_DIR, ensure_dirs

_initialized = False


def init_logging() -> logging.Logger:
    global _initialized
    logger = logging.getLogger("app")
    if _initialized:
        return logger
    ensure_dirs()
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")

    file_handler = RotatingFileHandler(
        LOGS_DIR / "app.log", maxBytes=5 * 1024 * 1024,
        backupCount=5, encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    logger.addHandler(console)

    _initialized = True
    return logger

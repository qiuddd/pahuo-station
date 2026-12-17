"""FastAPI 主入口：127.0.0.1 本地运行（PRD #110）。"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import (categories, drafts, images, import_jobs, products,
                     settings_api, skus, sources)
from app.config import APP_VERSION, DATA_DIR, ensure_dirs
from app.db import Base, SessionLocal, engine
from app.logging_setup import init_logging
from app.migrations import run_migrations
from app.services.backup_service import auto_backup_on_startup
from app.services.exchange_rate_service import refresh_exchange_rate_async
from app.services.settings_service import ensure_defaults

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

logger = init_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_dirs()
    Base.metadata.create_all(engine)
    run_migrations()
    with SessionLocal() as db:
        ensure_defaults(db)
        try:
            auto_backup_on_startup(db)   # 每天首次启动自动备份（PRD #130）
        except Exception as e:  # noqa: BLE001
            logger.exception("自动备份失败")
    import asyncio
    asyncio.create_task(refresh_exchange_rate_async())
    yield
    from app.scrapers.alibaba1688 import browser
    from app.scrapers.amazon import browser as amazon_browser
    from app.scrapers.ebay import browser as ebay_browser
    await browser.close_browser()
    await amazon_browser.close_browser()
    await ebay_browser.close_browser()


app = FastAPI(title="爬货小站", version=APP_VERSION, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(products.router)
app.include_router(skus.router)
app.include_router(images.router)
app.include_router(categories.router)
app.include_router(import_jobs.router)
app.include_router(settings_api.router)
app.include_router(drafts.router)
app.include_router(sources.router)


@app.get("/api/health")
def health():
    return {"ok": True, "version": APP_VERSION}


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def generic_error_handler(request: Request, exc: Exception):
    logger.exception("未处理异常：%s %s", request.method, request.url.path)
    return JSONResponse(status_code=500,
                        content={"detail": "服务器内部错误，详情见 data/logs/app.log"})


# 本地图片静态服务：/files/products/A001/main/001.jpg
ensure_dirs()


class _NoCacheStaticFiles(StaticFiles):
    """/files/ 的图片会「同名换内容」——素材传回是原地覆盖（方案规格图
    spec-英文名.jpg 内容变了 URL 不变），必须让浏览器每次协商新鲜度：
    ETag 没变走 304（极快），变了立刻拿新图。否则启发式缓存会把旧图
    一直顶在页面上（2026-09-23 用户实测：A0022 传回后页面仍显示旧图）。"""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/files", _NoCacheStaticFiles(directory=str(DATA_DIR)), name="files")

# 托管前端构建产物（frontend/dist），实现单 URL 访问 http://127.0.0.1:8000
# 注意：SPA catch-all 必须最后注册，避免拦截 API 路由
if (FRONTEND_DIST / "index.html").exists():
    if (FRONTEND_DIST / "assets").exists():
        app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")),
                  name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path.startswith(("api/", "files/", "assets/")) or full_path in (
                "docs", "openapi.json", "redoc"):
            raise HTTPException(404, "Not Found")
        candidate = (FRONTEND_DIST / full_path).resolve()
        if (full_path and candidate.is_file()
                and str(candidate).startswith(str(FRONTEND_DIST.resolve()))):
            # index.html 必须每次校验新鲜度：它不带内容哈希，被缓存住会导致
            # 重新构建后页面仍引用旧 assets（"样式改了但界面没变"的常见原因）
            headers = ({"Cache-Control": "no-cache"} if candidate.name == "index.html"
                       else None)
            return FileResponse(candidate, headers=headers)
        return FileResponse(FRONTEND_DIST / "index.html",
                            headers={"Cache-Control": "no-cache"})

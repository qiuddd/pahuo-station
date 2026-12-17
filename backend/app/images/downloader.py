"""图片下载：按原始顺序保存到 data/products/{lib}/{code}/{main|detail}/，URL+hash 去重。

lib = domestic | overseas（国内/海外目录分桶，货号各自独立编号）。
"""
import hashlib
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import httpx

from app.config import PRODUCTS_DIR
from app.logging_setup import init_logging

logger = init_logging()

HEADERS = {
    "user-agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/126.0.0.0 Safari/537.36"),
    "referer": "https://detail.1688.com/",
}

MAX_IMAGES_PER_TYPE = 80


def _ext_from_url(url: str) -> str:
    path = urlparse(url).path.lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"):
        if path.endswith(ext):
            return ".jpg" if ext in (".jpeg",) else ext
    return ".jpg"


async def download_images(items: list[dict], product_code: str,
                          lib: str = "domestic", strict: bool = False) -> list[dict]:
    """items: [{source_url, image_type}]，保持原始顺序；返回已保存记录。

    URL 与文件 hash 去重（PRD #24）：工作图片列表默认去除完全重复图片。
    """
    saved: list[dict] = []
    seen_urls: set[str] = set()
    seen_hashes: set[str] = set()
    counters: dict[str, int] = {}
    limits: dict[str, int] = {}

    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 headers=HEADERS) as client:
        for item in items:
            url = item.get("source_url")
            image_type = item.get("image_type", "main")
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            if limits.get(image_type, 0) >= MAX_IMAGES_PER_TYPE:
                continue
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                content = resp.content
            except Exception as e:
                logger.warning("图片下载失败 [%s]：%s", url, e)
                if strict:
                    raise ValueError(f"图片下载失败：{url}") from e
                continue
            file_hash = hashlib.sha256(content).hexdigest()
            if file_hash in seen_hashes:
                continue
            seen_hashes.add(file_hash)

            counters[image_type] = counters.get(image_type, 0) + 1
            limits[image_type] = limits.get(image_type, 0) + 1
            seq = counters[image_type]
            rel_path = f"products/{lib}/{product_code}/{image_type}/{seq:03d}{_ext_from_url(url)}"
            abs_path = Path(PRODUCTS_DIR) / lib / product_code / image_type / f"{seq:03d}{_ext_from_url(url)}"
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            abs_path.write_bytes(content)
            saved.append({
                "source_url": url,
                "image_type": image_type,
                "local_path": rel_path.replace("\\", "/"),
                "sort_order": seq,
                "file_hash": file_hash,
            })
    return saved


def normalize_img_url(url: str) -> str:
    """协议相对 URL（//cbu...）补全 https，避免前端破图。"""
    if url.startswith("//"):
        return "https:" + url
    return url


async def download_video(source_url: str, product_code: str,
                         lib: str = "domestic") -> str | None:
    """下载商品视频到 products/{lib}/{code}/video.mp4，返回相对路径（失败返回 None）。"""
    if not source_url:
        return None
    url = normalize_img_url(source_url)
    directory = Path(PRODUCTS_DIR) / lib / product_code
    directory.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=120, follow_redirects=True,
                                 headers=HEADERS) as client:
        try:
            resp = await client.get(url)
            resp.raise_for_status()
            content = resp.content
        except Exception as e:  # noqa: BLE001
            logger.warning("视频下载失败 [%s]：%s", url, e)
            return None
    if len(content) < 1024:  # 过小的响应多为错误页
        return None
    rel = f"products/{lib}/{product_code}/video.mp4"
    (directory / "video.mp4").write_bytes(content)
    return rel


async def download_sku_images(skus: list, product_code: str,
                              lib: str = "domestic",
                              strict: bool = False) -> dict[int, str]:
    """下载 SKU 规格图到 products/{lib}/{code}/sku/{internal_sku_code}.{ext}。

    返回 {sku_id: local_path}（仅成功下载的）。带 Referer 请求规避防盗链。
    """
    out: dict[int, str] = {}
    todo = [s for s in skus
            if s.source_sku_image_url and not s.local_sku_image_path]
    if not todo:
        return out
    code = product_code
    directory = Path(PRODUCTS_DIR) / lib / code / "sku"
    directory.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 headers=HEADERS) as client:
        for sku in todo:
            url = normalize_img_url(sku.source_sku_image_url)
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                content = resp.content
            except Exception as e:
                logger.warning("规格图下载失败 [%s]：%s", url, e)
                if strict:
                    raise ValueError(f"规格图下载失败：{url}") from e
                continue
            file_name = f"{sku.internal_sku_code}{_ext_from_url(url)}"
            (directory / file_name).write_bytes(content)
            rel = f"products/{lib}/{code}/sku/{file_name}"
            sku.local_sku_image_path = rel.replace("\\", "/")
            out[sku.id] = sku.local_sku_image_path
    return out

"""一键翻译（2026-09-21）：把平台方案里的中文文案翻译成英文。

数据红线：**只写 draft_* 表**（方案是底座的独立副本），Product / ProductSku /
ProductImage 一个字段都不动。翻译范围 = 方案标题 / 副标题 / 描述 / 规格行的规格名与规格值。

翻译通道：Google 翻译的公开 gtx 接口（免 key；2026-09-21 本机实测直连可达）。
只翻译**含中文**的文本，纯英文内容原样跳过——重复点击不会把已翻译的内容再翻一遍。
同一批里的重复文本（如多行同规格值）只发一次请求。
"""

import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import PlatformDraft
from app.services.draft_service import sync_spec_image_values

_GTX_URL = "https://translate.googleapis.com/translate_a/single"
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_GET_LIMIT = 1500      # GET 的 q 长度上限（URL 过长会被服务端拒），超过改走表单 POST
_WORKERS = 2           # 并发数：gtx 对突发流量限流很敏感（httpx 5 并发实测 429），保守取 2
_STEP_DELAY = 0.4      # 单线程内的请求间隔（秒）
_RETRY_BACKOFF = (2.0, 4.0, 8.0)   # 429/5xx 的重试等待（秒），共 3 次重试


def contains_cjk(text: Optional[str]) -> bool:
    """是否含中文字符（只对含中文的文本做翻译，纯英文/数字跳过）。"""
    return bool(text) and bool(_CJK_RE.search(text))


def _request_gtx(text: str, timeout: float = 15.0) -> str:
    """调 gtx 接口。**必须走 urllib**：2026-09-21 实测 httpx 的请求指纹会被
    Google 判限流（单条也 429），urllib 直连稳定 200。"""
    if len(text) <= _GET_LIMIT:
        url = (_GTX_URL + "?client=gtx&sl=zh-CN&tl=en&dt=t&ie=UTF-8&oe=UTF-8&q="
               + urllib.parse.quote(text))
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    else:
        # 长文本（描述可能上千字）用表单 POST
        body = urllib.parse.urlencode({"q": text}).encode("utf-8")
        req = urllib.request.Request(
            _GTX_URL + "?client=gtx&sl=zh-CN&tl=en&dt=t&ie=UTF-8&oe=UTF-8",
            data=body, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    # 响应形如 [[["pet toys","宠物玩具",...], ["",null,...]], ...]；data[0] 是分段译文
    segments = data[0] if isinstance(data, list) and data else []
    out = "".join(seg[0] for seg in segments if seg and seg[0]).strip()
    return out or text


def translate_to_english(text: str, timeout: float = 15.0) -> str:
    """单段中文 → 英文。限流/网络错误按退避重试，仍失败抛异常由调用方记录。"""
    if not text or not contains_cjk(text):
        return text
    last_error: Exception = RuntimeError("translate: no attempt")
    for wait in (0.0,) + _RETRY_BACKOFF:
        if wait:
            time.sleep(wait)
        try:
            return _request_gtx(text, timeout)
        except urllib.error.HTTPError as e:
            last_error = e
            # 429/5xx 值得重试；其他 4xx（参数类）重试没意义
            if e.code != 429 and e.code < 500:
                raise
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as e:
            last_error = e
    raise last_error


def translate_texts(texts: list[str]) -> tuple[dict[str, str], list[dict]]:
    """并发 gtx 直译一批文本：去重、只翻含中文的（纯英文/数字原样返回调用方自查）。

    返回 ({原文: 译文}, failed)。failed = [{text, error}]，单个失败不中断整批。
    属性/包装这类「逐字段必须全译」的场景用它（v0.2.12 用户口径：AI 只管
    标题/描述/规格，属性/包装走 gtx 直译、禁止残留中文）。
    """
    todo: dict[str, str] = {}          # 原文去重（同一文本只翻一次）
    for text in texts:
        if contains_cjk(text):
            todo.setdefault(text, "")
    if not todo:
        return {}, []

    def _one(text: str) -> str:
        time.sleep(_STEP_DELAY)
        return translate_to_english(text)

    failed: list[dict] = []
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        futures = {text: pool.submit(_one, text) for text in todo}
        for text, fut in futures.items():
            try:
                todo[text] = fut.result()
            except Exception as e:                              # noqa: BLE001
                failed.append({"text": text[:60], "error": str(e)[:160]})
    return todo, failed


def translate_plan_texts(db: Session, platform: str,
                         product_ids: Optional[list[int]] = None) -> dict:
    """把一个平台方案里全部商品的标题/描述/规格翻译成英文（只改本方案）。

    返回 {"products": 触及方案数, "texts": 实际翻译文本数, "skipped": 无中文跳过数,
          "failed": [{text, error}]}。失败不中断：单个文本翻不出来就跳过并记录。
    """
    from app.services.product_service import parse_spec

    stmt = (select(PlatformDraft)
            .where(PlatformDraft.platform == platform)
            .options(selectinload(PlatformDraft.skus),
                     selectinload(PlatformDraft.product)))
    if product_ids:
        stmt = stmt.where(PlatformDraft.product_id.in_(product_ids))
    drafts = db.execute(stmt).scalars().unique().all()
    if not drafts:
        return {"products": 0, "texts": 0, "skipped": 0, "failed": []}

    # 1) 收集待翻译任务：(draft, 行, 字段, 原文)。文案按「方案自己的，没有用底座的」口径取
    jobs: list[tuple[PlatformDraft, object, str, str]] = []
    for draft in drafts:
        product = draft.product
        for field in ("title", "subtitle", "description"):
            own = getattr(draft, field)
            base = {"title": product.work_title or product.source_title,
                    "subtitle": None, "description": product.work_description}.get(field)
            text = (own if own not in (None, "") else base) or ""
            if text:
                jobs.append((draft, None, field, text))
        for row in draft.skus:
            spec = parse_spec(row.work_specification_json)
            for idx, item in enumerate(spec):
                for key in ("name", "value"):
                    if item.get(key):
                        jobs.append((draft, row, f"spec:{idx}:{key}", item[key]))

    skipped = sum(1 for _, _, _, text in jobs if not contains_cjk(text))

    # 2) 并发直译（去重；单个失败只记录、不中断整批）
    todo, failed = translate_texts([text for _, _, _, text in jobs])

    # 3) 写回（只写 draft_*）
    changed_texts = 0
    touched_products: set[int] = set()
    for draft, row, field, text in jobs:
        new = todo.get(text)
        if not new or new == text:
            continue
        if row is None:
            setattr(draft, field, new)
            touched_products.add(draft.product_id)
            changed_texts += 1
        else:
            # field = "spec:{idx}:{name|value}"
            _, idx_s, key = field.split(":")
            idx = int(idx_s)
            spec = parse_spec(row.work_specification_json)
            if 0 <= idx < len(spec):
                old_value = spec[idx][key]
                spec[idx][key] = new
                row.work_specification_json = json.dumps(spec, ensure_ascii=False)
                if key == "value":
                    # 规格值变了：同步方案图片组里规格图行的归属值
                    sync_spec_image_values(draft, [(old_value, new)])
                touched_products.add(draft.product_id)
                changed_texts += 1

    db.commit()
    return {"products": len(touched_products), "texts": changed_texts,
            "skipped": skipped, "failed": failed}

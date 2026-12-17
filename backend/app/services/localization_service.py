"""AI 本地化重写（2026-09-21）：把方案里的中文文案交给 LLM 改写成
适配目标平台/市场的合规英文 listing 文案，不是直译。

数据红线：**只写 draft_* 表**（方案是底座的独立副本），Product / ProductSku /
ProductImage 一个字段都不动。

分工（v0.2.12 用户口径，单按钮不再弹三选）：
- 标题/副标题/描述/规格 → DeepSeek AI 改写（本模块）；
- 商品属性/包装信息 → Google gtx 逐字段直译（复用 translation_service 通道），
  副本强制无中文——AI 会漏翻中文（2026-09-23 用户实测：品牌/尺寸清单/
  数量词残留），参数类内容不允许漏。

只重写**含中文**的文本，纯英文内容原样跳过——重复点击不会把已改写的内容再处理一遍。
同一批里的重复文本（如多行同规格值）只发一次请求，并落盘缓存避免重复花钱。

LLM 通道：DeepSeek-V4-Flash（OpenAI 兼容格式，走 https://api.deepseek.com）。
思考模式关闭（重写任务不复杂，关了更快更省），强制 JSON 输出。
调用前后有护栏：调用前预检敏感品类、调用后做标题长度/禁用词/JSON schema 校验，
失败则保留原文并记录到 failed 列表，不阻断整批。
"""

import json
import os
import re
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import DATA_DIR
from app.models import PlatformDraft
from app.services.draft_service import sync_spec_image_values
from app.services.translation_service import contains_cjk, translate_texts

# ---------- DeepSeek 配置 ----------

_API_BASE = "https://api.deepseek.com"
_MODEL = "deepseek-v4-flash"
_KEY_FILE = DATA_DIR / "llm_key.txt"
_CACHE_FILE = DATA_DIR / "llm_localize_cache.json"   # 原文 hash → 译文，避免重复花钱
_TIMEOUT = 60.0
_WORKERS = 2                                         # 并发：DeepSeek 限速友好
_STEP_DELAY = 0.3                                    # 单线程内的请求间隔（秒）
_RETRY_BACKOFF = (2.0, 6.0)                          # 网络错误的重试等待（秒）
_MAX_TITLE_LEN = 80                                  # eBay AU 标题硬上限（字符）
_AMAZON_TITLE_MAX = 200                              # 亚马逊 AU 标题上限（字符）

# 禁用词正则（eBay/Amazon 都禁：堆砌、绝对化、未授权认证、装饰符号）。
# 词类用 \b 包住避免误伤（如 bestseller 不算）；符号/emoji 不能用 \b（非词字符无边界面），单列一段
_BANNED_RE = re.compile(
    r"\b(best|cheapest|free\s+shipping|free\s+postage|guaranteed?|authentic|genuine)\b"
    r"|[⭐★🔥💯👍❤🚚🎁|]"
    r"|\brcm\b"
    r"|ce\s+certified",
    re.IGNORECASE)

# 敏感品类关键词（直译/上架都高风险，直接拦掉不让 LLM 改写）
# 注意别用单字（v0.2.12 教训：「弹」单字把「弹力球」宠物玩具误杀了），
# 必须用完整词；正则无 \b，中文词直接列举
_SENSITIVE_RE = re.compile(
    r"(军警|枪|弹药|子弹|霰弹|弹匣|弹壳|弹弓|刀具|管制|成人|情趣|毒品|处方|医疗器械|药品|"
    r"烟草|酒精|电子烟|cigarette|weapon|drug|tobacco)",
    re.IGNORECASE)


def get_api_key() -> Optional[str]:
    """API Key 来源：环境变量 LLM_API_KEY 优先，否则 data/llm_key.txt。"""
    key = os.environ.get("LLM_API_KEY")
    if key:
        return key.strip()
    if _KEY_FILE.exists():
        key = _KEY_FILE.read_text(encoding="utf-8").strip()
        if key:
            return key
    return None


def is_configured() -> bool:
    return get_api_key() is not None


# ---------- 本地化模式（prompt 模板） ----------

_MODES: dict[str, dict] = {
    "ebay_au": {
        "label": "澳洲 eBay",
        "title_max": _MAX_TITLE_LEN,
        "spelling": "Australian English (英式拼写: colour / centre / litre / metre / realise)",
        "platform_rules": (
            "eBay AU 标题硬上限 80 字符；核心关键词前置；"
            "禁用词：best / free shipping / guaranteed / authentic / 100% / 未持有的认证（RCM/CE）；"
            "不堆砌竞品品牌词；不暗示有保修/退货承诺（这些走卖家政策，不进标题）；"
            "电子产品如有电压属性必须显式标注 240V/50Hz；尺寸用 cm，重量用 g/kg；"
            "卖点要具体不空洞（写 '12H playtime' 不写 'long battery'）。"
        ),
        "spec_naming": (
            "规格名按平台习惯标准化：Colour / Size / Material / Capacity / "
            "Quantity / Voltage / Power / Weight / Dimensions；不要写「属性1」「规格1」"
        ),
    },
    "amazon_au": {
        "label": "澳洲亚马逊",
        "title_max": _AMAZON_TITLE_MAX,
        "spelling": "Australian English (英式拼写: colour / centre / litre / metre / realise)",
        "platform_rules": (
            "亚马逊 AU 标题上限 200 字符，建议 150-180；核心关键词前置；"
            "禁用词：best / free shipping / guaranteed / authentic / 100% / 未持有的认证；"
            "禁用堆砌竞品品牌、ASIN、促销词（sale / discount / limited offer）；"
            "电子产品如有电压属性必须显式标注 240V/50Hz；尺寸用 cm，重量用 g/kg；"
            "卖点要具体（写 '12H playtime' 不写 'long battery'）；"
            "标题结构 = [品牌位（如无留空）] + [核心品名] + [关键属性 1-3 个]，不写营销话术。"
        ),
        "spec_naming": (
            "规格名按亚马逊 AU 习惯：Colour / Size / Material / Capacity / "
            "Item Weight / Product Dimensions / Voltage / Batteries Required；"
            "数值带单位，如 '12 cm'、'240 V'"
        ),
    },
}


def list_modes() -> list[dict]:
    """前端弹窗用：返回支持的本地化模式列表。"""
    return [{"code": code, "label": m["label"]} for code, m in _MODES.items()]


def _build_prompt(mode_code: str, payload: dict) -> str:
    """构造系统 prompt + 用户消息。payload 形如：
    {"title": "...", "subtitle": "...", "description": "...",
     "specs": [{"name": "...", "value": "..."}, ...]}
    所有字段都可能为空字符串或纯英文（纯英文的请原样保留）。
    """
    m = _MODES[mode_code]
    return (
        "You are a senior listing copywriter for " + m["label"] + ". "
        "Rewrite the Chinese product info below into " + m["label"] +
        "-compliant English listing copy. This is REWRITING for a local market, "
        "NOT literal translation.\n\n"
        "Hard rules:\n"
        "- " + m["platform_rules"] + "\n"
        "- Spelling: " + m["spelling"] + "\n"
        "- Spec naming: " + m["spec_naming"] + "\n"
        "- Title must be ≤ " + str(m["title_max"]) + " characters.\n"
        "- If an input field is empty or already pure English, keep it as-is "
        "(return the same value).\n"
        "- Do NOT invent attributes not present in the source (no fake materials, "
        "no fake certifications, no fake dimensions).\n"
        "- Do NOT add emojis or symbols.\n\n"
        "Output strictly this JSON and nothing else:\n"
        '{"title": string, "subtitle": string, "description": string, '
        '"specs": [{"name": string, "value": string}, ...]}\n\n'
        "Input (specs order must be preserved; do not add or drop spec rows):\n"
        + json.dumps(payload, ensure_ascii=False)
    )


# ---------- LLM 调用 ----------

def _call_deepseek(system_prompt: str, user_prompt: str) -> dict:
    """调 DeepSeek-V4-Flash（非思考模式 + JSON 输出）。失败按退避重试。
    返回 dict（解析后的 JSON）。"""
    key = get_api_key()
    if not key:
        raise RuntimeError("未配置 DeepSeek API key（data/llm_key.txt）")

    body = json.dumps({
        "model": _MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        # 重写任务关掉思考模式（更快更省；DeepSeek 默认开，这里显式关）
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "temperature": 0.3,           # 稳一点，listing 文案不需要发散
        # 输出体量随商品规模走：大商品（几十个规格 + 属性 + 包装）的输出 JSON
        # 远超 1500 token，写死会截断成非法 JSON（2026-09-23 A0001/A0014 实测）
        "max_tokens": max(1500, min(8000, len(user_prompt))),
    }, ensure_ascii=False).encode("utf-8")

    last_error: Exception = RuntimeError("no attempt")
    for wait in (0.0,) + _RETRY_BACKOFF:
        if wait:
            time.sleep(wait)
        # Request 对象每次循环新建（失败重试时复用同一对象不可靠）
        req = urllib.request.Request(
            _API_BASE + "/chat/completions",
            data=body,
            method="POST",
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
            })
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            return _parse_json_response(content)
        except urllib.error.HTTPError as e:
            last_error = e
            # 429/5xx 重试；其他 4xx 直接抛
            if e.code != 429 and e.code < 500:
                raise
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as e:
            last_error = e
    raise last_error


def _parse_json_response(content: str) -> dict:
    """解析 LLM 返回的 JSON。模型偶尔会在 JSON 前后塞文字，做点容错。"""
    s = content.strip()
    # 去掉 markdown 代码块包裹（DeepSeek 偶尔会这么干）
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s).strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError as e:
        # 尝试截取第一个 { 到最后一个 }
        i, j = s.find("{"), s.rfind("}")
        if i >= 0 and j > i:
            return json.loads(s[i:j + 1])
        raise ValueError(f"LLM 返回非 JSON：{e}; 原文：{s[:200]}") from e


# ---------- 护栏 ----------

def _sensitive(payload: dict) -> bool:
    """预检：源文案含敏感品类词，直接拦掉不让 LLM 处理。"""
    blob = json.dumps(payload, ensure_ascii=False)
    return bool(_SENSITIVE_RE.search(blob))


def _validate_output(payload_in: dict, payload_out: dict,
                     mode_code: str) -> tuple[dict, list[str]]:
    """对 LLM 输出做护栏校验，返回 (清洗后的输出, 警告列表)。
    校验失败的字段回退为原文。"""
    m = _MODES[mode_code]
    cleaned = dict(payload_in)   # 默认走原文兜底
    warnings: list[str] = []

    # 1) 字段完整性
    for field in ("title", "subtitle", "description"):
        v = payload_out.get(field)
        if not isinstance(v, str) or not v.strip():
            warnings.append(f"{field}: 空或非字符串，回退原文")
            continue
        v = v.strip()
        # 2) 禁用词
        if _BANNED_RE.search(v):
            warnings.append(f"{field}: 含禁用词，回退原文")
            continue
        # 3) 标题长度：截断到上限（词边界回退），警告提示
        if field == "title" and len(v) > m["title_max"]:
            v = v[:m["title_max"]]
            if " " in v and m["title_max"] < len(v):
                v = v[:v.rfind(" ")] if v.rfind(" ") > 0 else v
            warnings.append(f"{field}: 超长，已截断到 {m['title_max']} 字符")
        cleaned[field] = v

    # 4) 规格：行数必须一致、name/value 都得是字符串、无禁用词
    in_specs = payload_in.get("specs") or []
    out_specs = payload_out.get("specs")
    if not isinstance(out_specs, list) or len(out_specs) != len(in_specs):
        warnings.append(f"specs: 行数不一致（{len(in_specs)}→"
                        f"{len(out_specs) if isinstance(out_specs, list) else '?'}），"
                        "规格回退原文")
    else:
        cleaned_specs = []
        for i, (a, b) in enumerate(zip(in_specs, out_specs)):
            name = b.get("name") if isinstance(b, dict) else None
            value = b.get("value") if isinstance(b, dict) else None
            if not isinstance(name, str) or not name.strip():
                name = a.get("name", "")
                warnings.append(f"specs[{i}].name: 空，回退")
            if not isinstance(value, str) or not value.strip():
                value = a.get("value", "")
                warnings.append(f"specs[{i}].value: 空，回退")
            name, value = name.strip(), value.strip()
            if _BANNED_RE.search(name + " " + value):
                name, value = a.get("name", ""), a.get("value", "")
                warnings.append(f"specs[{i}]: 含禁用词，回退原文")
            cleaned_specs.append({"name": name, "value": value})
        cleaned["specs"] = cleaned_specs

    return cleaned, warnings


def _load_obj(raw: Optional[str]) -> dict:
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _iter_texts(*objs: dict):
    """把 attr_table / packaging 里所有字符串叶子摊平（给 CJK 预检用）。"""
    def walk(x):
        if isinstance(x, str):
            yield x
        elif isinstance(x, list):
            for v in x:
                yield from walk(v)
        elif isinstance(x, dict):
            for v in x.values():
                yield from walk(v)
    for o in objs:
        yield from walk(o)


def _attr_texts(obj: dict) -> list[str]:
    """attr_table 按结构顺序摊平的全部文本（name/value 交替）。"""
    out: list[str] = []
    for grp in ("highlights", "items"):
        for item in obj.get(grp) or []:
            if isinstance(item, dict):
                out.append(item.get("name") or "")
                out.append(item.get("value") or "")
    return out


def _pack_texts(obj: dict) -> list[str]:
    """packaging 按结构顺序摊平的全部文本（headers + 每行 cells）。"""
    out: list[str] = [h for h in (obj.get("headers") or []) if isinstance(h, str)]
    for row in obj.get("rows") or []:
        if isinstance(row, list):
            out.extend(c for c in row if isinstance(c, str))
    return out


def _translate_obj(src: dict, kind: str, todo: dict[str, str]) -> dict:
    """按原文结构重建翻译副本：todo 里查得到就用 gtx 译文，查不到（纯英文/数字）
    原样保留。结构由本函数逐字段重建，不存在 LLM 结构跑偏的问题。"""
    def tx(s):
        return todo.get(s, s) if isinstance(s, str) else s

    if kind == "attr_table":
        out: dict = {}
        for grp in ("highlights", "items"):
            out[grp] = [{"name": tx(i.get("name")), "value": tx(i.get("value"))}
                        for i in src.get(grp) or [] if isinstance(i, dict)]
        return out
    return {"headers": [tx(h) for h in src.get("headers") or []],
            "rows": [[tx(c) for c in row] for row in src.get("rows") or []]}


def _derive_mode(platform: str) -> str:
    """单按钮口径（v0.2.12 用户口径：不再弹三选）：按方案平台自动选 AI 角色。"""
    if platform.startswith("amazon"):
        return "amazon_au"
    return "ebay_au"


# ---------- 缓存（原文 hash → 译文，避免重复花钱） ----------

def _cache_load() -> dict:
    if not _CACHE_FILE.exists():
        return {}
    try:
        return json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _cache_save(cache: dict) -> None:
    try:
        _CACHE_FILE.write_text(
            json.dumps(cache, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except Exception:
        pass    # 缓存写不进去不阻断主流程


def _cache_key(mode_code: str, payload: dict) -> str:
    """缓存 key = mode + 原文 json 的稳定 hash。"""
    import hashlib
    blob = mode_code + "\x00" + json.dumps(payload, ensure_ascii=False,
                                           sort_keys=True)
    return hashlib.md5(blob.encode("utf-8")).hexdigest()


# ---------- 主入口 ----------

def localize_plan_texts(db: Session, platform: str,
                        mode: Optional[str] = None,
                        product_ids: Optional[list[int]] = None) -> dict:
    """把一个平台方案里全部商品的文案翻译成英文（只改本方案，红线 8）。

    分工（v0.2.12 用户口径，单按钮不再弹三选）：
    - 标题/副标题/描述/规格 → DeepSeek AI 改写（listing 文案要卖点化）；
    - 商品属性/包装信息 → Google gtx 逐字段直译（AI 会漏翻中文，参数类内容
      不允许；最终副本强制无中文，带中文的旧副本重译覆盖）。

    mode 不传时按方案平台自动推导（ebay→ebay_au，亚马逊系→amazon_au）。
    返回 {"products": 触及方案数, "texts": 实际改写字段数, "skipped": 无中文跳过数,
          "failed": [{text, error}]}。失败不中断：单个商品翻不出来就跳过并记录。
    """
    from app.services.product_service import parse_spec

    if mode is None:
        mode = _derive_mode(platform)
    if mode not in _MODES:
        raise ValueError(f"未知本地化模式：{mode}")
    if not get_api_key():
        raise RuntimeError("未配置 DeepSeek API key（data/llm_key.txt）")

    stmt = (select(PlatformDraft)
            .where(PlatformDraft.platform == platform)
            .options(selectinload(PlatformDraft.skus),
                     selectinload(PlatformDraft.product)))
    if product_ids:
        stmt = stmt.where(PlatformDraft.product_id.in_(product_ids))
    drafts = db.execute(stmt).scalars().unique().all()
    if not drafts:
        return {"products": 0, "texts": 0, "skipped": 0, "failed": []}

    # 1) 收集每个商品的输入 payload（标题/副标题/描述 + 规格行）
    #    只取含中文的；纯英文商品跳过 AI 部分。属性/包装独立走 gtx，不受此判断影响
    tasks: list[tuple[PlatformDraft, dict]] = []
    skipped = 0
    attr_jobs: list[tuple[PlatformDraft, dict, dict]] = []
    for draft in drafts:
        product = draft.product
        title = draft.title or product.work_title or product.source_title or ""
        subtitle = draft.subtitle or ""
        desc = draft.description or product.work_description or ""
        specs_in: list[dict] = []
        for row in draft.skus:
            spec = parse_spec(row.work_specification_json)
            for item in spec:
                specs_in.append({
                    "name": item.get("name", "") or "",
                    "value": item.get("value", "") or "",
                })
        payload_in = {"title": title, "subtitle": subtitle,
                      "description": desc, "specs": specs_in}
        # 判断是否含中文（任一文案字段含就处理）
        if not any(contains_cjk(v) for v in (title, subtitle, desc)) \
           and not any(contains_cjk(s["name"] + s["value"]) for s in specs_in):
            skipped += 1
        elif _sensitive(payload_in):
            # 敏感品类预检：拦掉不让 LLM 处理（gtx 直译的属性/包装不受此限）
            skipped += 1
        else:
            tasks.append((draft, payload_in))
        # 属性/包装：以底座为源，与 AI 部分相互独立
        attr_src = _load_obj(product.source_attr_table_json)
        pack_src = _load_obj(product.source_packaging_json)
        if attr_src or pack_src:
            attr_jobs.append((draft, attr_src, pack_src))

    # 2) AI 改写文案（并发 + 缓存）；tasks 为空时自然跳过
    cache = _cache_load()
    failed: list[dict] = []
    results: list[tuple[PlatformDraft, dict, list[str]]] = []

    def _one(draft: PlatformDraft, payload_in: dict) \
            -> tuple[PlatformDraft, dict, list[str]]:
        key = _cache_key(mode, payload_in)
        cached = cache.get(key)
        if cached:
            return draft, cached, []
        time.sleep(_STEP_DELAY)
        system_prompt = ("You are a senior listing copywriter for "
                         + _MODES[mode]["label"] + ".")
        user_prompt = _build_prompt(mode, payload_in)
        raw = _call_deepseek(system_prompt, user_prompt)
        cleaned, warns = _validate_output(payload_in, raw, mode)
        cache[key] = cleaned
        return draft, cleaned, warns

    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        futures = [pool.submit(_one, d, p) for d, p in tasks]
        for (d, p), fut in zip(tasks, futures):
            try:
                results.append(fut.result())
            except Exception as e:                              # noqa: BLE001
                failed.append({"text": json.dumps(p, ensure_ascii=False)[:60],
                               "error": str(e)[:160]})

    _cache_save(cache)

    # 3) 写回 draft_*（只改本方案；规格名/值逐字段改）
    changed_texts = 0
    touched_products: set[int] = set()
    for draft, payload_out, warns in results:
        product = draft.product
        # 标题
        new_title = payload_out.get("title", "").strip()
        old_title = draft.title or product.work_title or product.source_title or ""
        if new_title and new_title != old_title:
            draft.title = new_title
            touched_products.add(draft.product_id)
            changed_texts += 1
        # 副标题
        new_sub = payload_out.get("subtitle", "").strip()
        if new_sub and new_sub != (draft.subtitle or ""):
            draft.subtitle = new_sub
            touched_products.add(draft.product_id)
            changed_texts += 1
        # 描述
        new_desc = payload_out.get("description", "").strip()
        old_desc = draft.description or product.work_description or ""
        if new_desc and new_desc != old_desc:
            draft.description = new_desc
            touched_products.add(draft.product_id)
            changed_texts += 1
        # 规格行
        specs_out = payload_out.get("specs") or []
        # specs_out 顺序对应 draft.skus 里每个 row 的 spec list 展开
        # （payload_in 收集时也是按 row 顺序、spec 顺序展开的）
        spec_iter = iter(specs_out)
        value_pairs: list[tuple[str, str]] = []   # (旧规格值, 新规格值)，用于同步图片行
        for row in draft.skus:
            spec = parse_spec(row.work_specification_json)
            changed = False
            for item in spec:
                try:
                    out_item = next(spec_iter)
                except StopIteration:
                    break
                new_name = out_item.get("name", "").strip()
                new_value = out_item.get("value", "").strip()
                if new_name and new_name != item.get("name"):
                    item["name"] = new_name
                    changed = True
                if new_value and new_value != item.get("value"):
                    value_pairs.append((item.get("value", ""), new_value))
                    item["value"] = new_value
                    changed = True
            if changed:
                row.work_specification_json = json.dumps(
                    spec, ensure_ascii=False)
                touched_products.add(draft.product_id)
                changed_texts += 1
        if value_pairs:
            # 规格值变了：同步方案图片组里规格图行的归属值（否则规格图
            # 在导出/传回/抽屉显示里全部失配，2026-09-23 用户实测教训）
            sync_spec_image_values(draft, value_pairs)

    # 3) 商品属性 / 包装信息：gtx 逐字段直译（v0.2.12 用户口径）。
    #    现存副本已全英文的跳过；带中文的（含 AI 时代的残留）以底座为源重译覆盖；
    #    最终副本强制无中文，译不干净的整块不写（显示层回落底座原文）
    gtx_texts: list[str] = []
    gtx_plans: list[tuple[PlatformDraft, list[tuple]]] = []
    for draft, attr_src, pack_src in attr_jobs:
        fields: list[tuple] = []
        for kind, src, col, collector in (
                ("attr_table", attr_src, "attr_table_json", _attr_texts),
                ("packaging", pack_src, "packaging_json", _pack_texts)):
            if not src:
                continue
            cur = _load_obj(getattr(draft, col))
            if cur and not any(contains_cjk(t) for t in _iter_texts(cur)):
                continue      # 已是全英文，不重复翻（重复点击不再发请求）
            fields.append((kind, src, col, collector))
            gtx_texts.extend(t for t in collector(src) if contains_cjk(t))
        if fields:
            gtx_plans.append((draft, fields))

    try:
        todo, gtx_failed = translate_texts(gtx_texts)
        failed.extend(gtx_failed)
    except Exception as e:                                  # noqa: BLE001
        # gtx 批量通道整体炸了（网络/限流）：记入 failed，属性/包装维持原状
        failed.append({"text": f"{len(gtx_texts)} 段属性/包装文本",
                       "error": str(e)[:160]})
        todo = {}

    for draft, fields in gtx_plans:
        for kind, src, col, collector in fields:
            new_obj = _translate_obj(src, kind, todo)
            residual = [t for t in _iter_texts(new_obj) if contains_cjk(t)]
            if residual:
                failed.append({"text": f"{draft.product.product_code} {kind}",
                               "error": "译文仍含中文（" + residual[0][:40] + "…），本次不写入"})
                continue
            new_json = json.dumps(new_obj, ensure_ascii=False)
            if new_json != (getattr(draft, col) or ""):
                setattr(draft, col, new_json)
                touched_products.add(draft.product_id)
                changed_texts += 1

    db.commit()
    return {"products": len(touched_products), "texts": changed_texts,
            "skipped": skipped, "failed": failed}

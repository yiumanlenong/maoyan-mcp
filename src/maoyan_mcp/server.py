"""MCP server entrypoint (FastMCP).

Domain-oriented read-only query tools (9 tools total) organized by product
category rather than platform:

* Performances (演出 — 演唱会/话剧/音乐剧/脱口秀/相声/音乐会/舞蹈/展览/Livehouse/体育…):
    - ``find_performances``       (aggregate 猫眼 + 大麦 by default, or pick one)
    - ``get_performance_detail``  (pass source="猫眼" / "大麦" / "自动")
    - ``get_performance_tickets`` (pass source="猫眼" / "大麦" / "自动")
* Movies (电影 — 猫眼):
    - ``find_movies``             (热映 / 待映 / 搜索)
    - ``get_movie_detail``
    - ``find_cinemas``            (城市影院 / 按片查远期预售及 IMAX 等影厅)
    - ``get_cinema_showtimes``    (具体场次，传 movie_id 支持远期预售)
* Helpers & Auth:
    - ``list_filters``
    - ``manage_auth``             (状态 / 导入 / 退出)

Every response tags its platform clearly in Chinese: ``"猫眼"`` or ``"大麦"``.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date

from fastmcp import FastMCP

from .auth import auth_status as _auth_status
from .auth import import_cookie as _import_cookie
from .auth import logout as _logout
from .cities import resolve_city
from .client import MaoyanClient
from .damai_auth import auth_status as _damai_auth_status
from .damai_auth import import_cookie as _damai_import_cookie
from .damai_auth import logout as _damai_logout
from .damai_client import DamaiClient
from .errors import MaoyanError
from .providers import damai as damai_provider
from .providers import maoyan as provider

mcp = FastMCP("maoyan-mcp")
_client = MaoyanClient()
_damai_client = DamaiClient()

SOURCE_MAOYAN = "猫眼"
SOURCE_DAMAI = "大麦"
SOURCE_ALL = "全部"
SOURCE_AUTO = "自动"


def _ok(data, **extra):
    out = {"ok": True, "data": data}
    out.update(extra)
    return out


def _guard(fn):
    """Run a provider call, converting MaoyanError to a structured dict."""
    try:
        return fn()
    except MaoyanError as e:
        return e.as_dict()


def _city(city: str | int) -> int:
    return resolve_city(_client, city)


def _today() -> str:
    return date.today().isoformat()


def _normalize_source(
    source: str | None,
    *,
    allow_all: bool = False,
    allow_auto: bool = False,
    default: str = SOURCE_ALL,
) -> str:
    raw = (source or "").strip()
    if not raw:
        return default
    low = raw.lower()
    if raw in (SOURCE_MAOYAN, "猫眼演出", "猫眼电影") or low in ("maoyan", "my"):
        return SOURCE_MAOYAN
    if raw in (SOURCE_DAMAI, "大麦网", "大麦演出") or low in ("damai", "dm"):
        return SOURCE_DAMAI
    if allow_all and (raw in (SOURCE_ALL, "双平台", "所有") or low in ("all", "both")):
        return SOURCE_ALL
    if allow_auto and (raw in (SOURCE_AUTO, "默认") or low in ("auto",)):
        return SOURCE_AUTO
    allowed = [SOURCE_MAOYAN, SOURCE_DAMAI]
    if allow_all:
        allowed.insert(0, SOURCE_ALL)
    if allow_auto:
        allowed.insert(0, SOURCE_AUTO)
    raise MaoyanError(
        f"不支持的平台来源：{raw}",
        hint=f"请传入：{' / '.join(allowed)}。",
    )


def _infer_performance_source(item_id: str, source: str | None) -> str:
    norm = _normalize_source(source, allow_auto=True, default=SOURCE_AUTO)
    if norm != SOURCE_AUTO:
        return norm
    digits = str(item_id).strip()
    if digits.isdigit() and len(digits) >= 10:
        return SOURCE_DAMAI
    return SOURCE_MAOYAN


def _unify_maoyan_perf(item: dict) -> dict:
    return {
        "source": SOURCE_MAOYAN,
        "id": str(item.get("id")),
        "name": item.get("name"),
        "category": item.get("category"),
        "city": item.get("city"),
        "venue": item.get("venue"),
        "address": item.get("address"),
        "show_time": item.get("show_time_range"),
        "price_range": item.get("price_range"),
        "lowest_price": item.get("lowest_price"),
        "status": item.get("status_text"),
        "has_inventory": item.get("has_inventory"),
        "tags": item.get("tags"),
        "url": item.get("url"),
    }


def _unify_damai_perf(item: dict) -> dict:
    return {
        "source": SOURCE_DAMAI,
        "id": str(item.get("id")),
        "name": item.get("name"),
        "category": item.get("sub_category") or item.get("category"),
        "city": item.get("city"),
        "venue": item.get("venue"),
        "performers": item.get("performers"),
        "show_time": item.get("show_time"),
        "price_range": item.get("price_str"),
        "lowest_price": item.get("price_low"),
        "score": item.get("score"),
        "discount_rate": item.get("discount_rate"),
        "promo_tags": item.get("promo_tags"),
        "status": item.get("status"),
        "url": item.get("url"),
    }


def _interleave(a: list[dict], b: list[dict]) -> list[dict]:
    out: list[dict] = []
    n = max(len(a), len(b))
    for i in range(n):
        if i < len(a):
            out.append(a[i])
        if i < len(b):
            out.append(b[i])
    return out


# ---------------------------------------------------------------------------
# 1. 演出（Performances — 自动聚合猫眼 + 大麦，也可指定单平台）
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "查找演出（演唱会、话剧、音乐剧、脱口秀、相声、音乐会、舞蹈、展览、Livehouse、亲子、体育等），无需登录。"
        "支持两种模式：① 不传 keyword：按城市 + 日期/日期区间/快捷时间 + 分类逛全城演出（如“25号北京有啥演出”“本周末上海脱口秀”）；"
        "② 传 keyword：按关键词搜演出（如“茶馆”“开心麻花”“周传雄”）。"
        "默认 source=\"全部\" 并发查猫眼与大麦两家，返回统一列表并在每条结果标注 source（\"猫眼\" 或 \"大麦\"）；"
        "若只想查某一家，可传 source=\"猫眼\" 或 source=\"大麦\"。"
    )
)
def find_performances(
    city: str = "北京",
    keyword: str | None = None,
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    time_filter: str | None = None,
    category: str | None = None,
    sort: str = "推荐",
    source: str = "全部",
    page: int = 1,
    limit: int = 20,
) -> dict:
    def run():
        src = _normalize_source(source, allow_all=True, default=SOURCE_ALL)
        kw = (keyword or "").strip() or None
        page_num = max(1, page)
        lim = max(1, min(limit, 50))
        per_limit = max(1, min(lim, 25)) if src == SOURCE_ALL else lim

        def fetch_maoyan():
            cid = _city(city)
            if kw:
                raw = provider.search_performances(
                    _client, kw, cid,
                    category=category, date=date or start_date,
                    page=page_num, limit=per_limit,
                )
                items = [_unify_maoyan_perf(x) for x in raw]
                return {"ok": True, "total": len(items), "has_more": len(items) >= per_limit, "items": items}
            res = provider.list_performances(
                _client, cid,
                date=date, start_date=start_date, end_date=end_date,
                time_filter=time_filter, category=category, sort=sort,
                page=page_num, limit=per_limit,
            )
            items = [_unify_maoyan_perf(x) for x in res["items"]]
            return {"ok": True, "total": res["total"], "has_more": res["has_more"], "items": items}

        def fetch_damai():
            if kw:
                raw = damai_provider.search_performances(
                    _damai_client, kw, city=city,
                    category=category, date=date, start_date=start_date,
                    end_date=end_date, limit=per_limit,
                )
                items = [_unify_damai_perf(x) for x in raw]
                return {"ok": True, "total": len(items), "has_more": False, "items": items}
            res = damai_provider.list_performances(
                _damai_client, city=city,
                date=date, start_date=start_date, end_date=end_date,
                time_filter=time_filter, category=category, sort=sort,
                page=page_num, limit=per_limit,
            )
            items = [_unify_damai_perf(x) for x in res["items"]]
            return {"ok": True, "total": res["total"], "has_more": res["has_more"], "items": items}

        def safe(fn):
            try:
                return fn()
            except MaoyanError as e:
                return e.as_dict()
            except Exception as e:
                return {"ok": False, "error": "unexpected_error", "message": str(e)}

        sources_summary: dict[str, dict] = {}
        my_items: list[dict] = []
        dm_items: list[dict] = []

        if src == SOURCE_MAOYAN:
            r = safe(fetch_maoyan)
            my_items = r.pop("items", []) if r.get("ok") else []
            sources_summary[SOURCE_MAOYAN] = {**r, "count": len(my_items)}
            items = my_items
        elif src == SOURCE_DAMAI:
            r = safe(fetch_damai)
            dm_items = r.pop("items", []) if r.get("ok") else []
            sources_summary[SOURCE_DAMAI] = {**r, "count": len(dm_items)}
            items = dm_items
        else:
            with ThreadPoolExecutor(max_workers=2) as pool:
                f_my = pool.submit(safe, fetch_maoyan)
                f_dm = pool.submit(safe, fetch_damai)
                r_my = f_my.result()
                r_dm = f_dm.result()
            my_items = r_my.pop("items", []) if r_my.get("ok") else []
            dm_items = r_dm.pop("items", []) if r_dm.get("ok") else []
            sources_summary[SOURCE_MAOYAN] = {**r_my, "count": len(my_items)}
            sources_summary[SOURCE_DAMAI] = {**r_dm, "count": len(dm_items)}
            items = _interleave(my_items, dm_items)

        return {
            "ok": any(v.get("ok") for v in sources_summary.values()),
            "query": {
                "city": city,
                "keyword": kw,
                "date": date,
                "start_date": start_date,
                "end_date": end_date,
                "time_filter": time_filter,
                "category": category,
                "sort": sort,
                "source": src,
                "page": page_num,
            },
            "sources": sources_summary,
            "items": items,
        }

    return _guard(run)


@mcp.tool(
    description=(
        "查看某场演出的详细信息（场馆、地址、时间范围、票价区间、开售时间、艺人、实名/限购、购票须知、巡演城市等），无需登录。"
        "item_id 来自 find_performances；source 可传 \"猫眼\"、\"大麦\" 或默认 \"自动\"（自动按 ID 识别来源）。"
    )
)
def get_performance_detail(
    item_id: str,
    source: str = "自动",
    city: str = "北京",
) -> dict:
    def run():
        src = _infer_performance_source(item_id, source)
        if src == SOURCE_DAMAI:
            detail = damai_provider.performance_detail(_damai_client, str(item_id))
        else:
            detail = provider.performance_detail(_client, str(item_id), _city(city))
        detail = {"source": src, **detail}
        return _ok(detail, source=src)

    return _guard(run)


@mcp.tool(
    description=(
        "查看某场演出的具体场次与票档余票。source 可传 \"猫眼\"、\"大麦\" 或默认 \"自动\"（按 ID 识别）。"
        "猫眼支持免登录查看所有演出日期（all_show_dates）、每场时间及逐档价格说明与有票状态（强烈建议传 date: YYYY-MM-DD 只查目标日期；"
        "仅预售专场或查精确数字余票时才需传 use_auth=true 并先导入猫眼 Cookie）。"
        "大麦公开详情目前暂不返回分场次列表，会如实返回时间范围与票价区间。"
    )
)
def get_performance_tickets(
    item_id: str,
    source: str = "自动",
    city: str = "北京",
    date: str | None = None,
    max_shows: int = 8,
    use_auth: bool = False,
) -> dict:
    def run():
        src = _infer_performance_source(item_id, source)
        if src == SOURCE_DAMAI:
            res = damai_provider.performance_tickets(_damai_client, str(item_id))
            return {**res, "source": src}
        res = provider.performance_tickets(
            _client, str(item_id), _city(city),
            date=date, max_shows=max_shows, use_auth=use_auth,
        )
        return {**res, "source": src}

    return _guard(run)


# ---------------------------------------------------------------------------
# 2. 电影（Movies — 来源：猫眼）
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "查找电影（正在热映 / 即将上映 / 按片名搜索），无需登录，数据来源：猫眼。"
        "mode 可传 \"热映\"（默认）、\"待映\" 或 \"搜索\"；只要传入了 keyword 会自动按片名搜索。"
    )
)
def find_movies(
    mode: str = "热映",
    keyword: str | None = None,
    city: str | int = "北京",
    limit: int = 15,
) -> dict:
    def run():
        kw = (keyword or "").strip()
        lim = max(1, min(limit, 30))
        m = (mode or "热映").strip().lower()
        if kw or m in ("搜索", "search"):
            if not kw:
                raise MaoyanError("搜索电影时请传入 keyword（片名关键词）。")
            items = provider.search_movies(_client, kw, _city(city))[:lim]
            used_mode = "搜索"
        elif m in ("待映", "即将上映", "coming"):
            items = provider.coming_movies(_client, _city(city), lim)
            used_mode = "待映"
        else:
            items = provider.hot_movies(_client, lim)
            used_mode = "热映"
        tagged = [{"source": SOURCE_MAOYAN, **x} for x in items]
        return _ok(tagged, source=SOURCE_MAOYAN, mode=used_mode)

    return _guard(run)


@mcp.tool(description="查看一部电影的详细信息：类型、导演、演员、时长、评分、简介等（数据来源：猫眼）。")
def get_movie_detail(movie_id: int) -> dict:
    def run():
        d = provider.movie_detail(_client, movie_id)
        return _ok({"source": SOURCE_MAOYAN, **d}, source=SOURCE_MAOYAN)

    return _guard(run)


@mcp.tool(
    description=(
        "查找影院（数据来源：猫眼，无需登录）。支持两种用法："
        "① 不传 movie_id：按城市和关键词查影院列表与起售价；"
        "② 传 movie_id：查该电影在指定日期（支持任意远期预售日期，不受 3 天限制！）全城有排片的影院及全部已开放预售日期（available_dates），"
        "并支持按影厅类型 hall_type（如 IMAX、杜比全景声、Dolby Cinema、CGS中国巨幕、LUXE、4DX、4K）和影院关键词筛选。"
    )
)
def find_cinemas(
    city: str | int = "北京",
    movie_id: int | None = None,
    date: str | None = None,
    hall_type: str | int | None = None,
    keyword: str | None = None,
    limit: int = 20,
) -> dict:
    def run():
        day = date or _today()
        cid = _city(city)
        lim = max(1, min(limit, 50))
        if movie_id is not None:
            res = provider.movie_showtimes_by_city(
                _client, movie_id, cid, day,
                hall_type=hall_type, keyword=keyword, limit=lim,
            )
            return _ok({"source": SOURCE_MAOYAN, **res}, source=SOURCE_MAOYAN)
        cinemas = provider.list_cinemas(_client, cid, day, keyword, lim)
        tagged = [{"source": SOURCE_MAOYAN, **c} for c in cinemas]
        return _ok(tagged, source=SOURCE_MAOYAN, date=day)

    return _guard(run)


@mcp.tool(
    description=(
        "查看某家影院的具体排片（场次时间、影厅、版本、语言、影城卡价 vip_price），数据来源：猫眼，无需登录。"
        "传入 movie_id 时会拉取该片全部已开预售的远期日期（不再局限于 3 天），并在 available_dates 返回所有有排片的日期；"
        "普通售价为猫眼石墨字体加密，sell_price 留空。"
    )
)
def get_cinema_showtimes(
    cinema_id: int,
    movie_id: int | None = None,
    date: str | None = None,
) -> dict:
    def run():
        res = provider.cinema_showtimes(_client, cinema_id, date, movie_id)
        return _ok(
            {"source": SOURCE_MAOYAN, **res},
            source=SOURCE_MAOYAN,
            note="普通售价为猫眼石墨字体加密，sell_price 为空；vip_price 为影城卡价（如有）。",
        )

    return _guard(run)


# ---------------------------------------------------------------------------
# 3. 辅助与登录凭证管理
# ---------------------------------------------------------------------------

@mcp.tool(description="列出所有可用的筛选选项：演出分类、时间快捷筛选、排序方式、平台来源值（全部/猫眼/大麦）以及电影影厅类型。")
def list_filters() -> dict:
    return _ok({
        "sources": [SOURCE_ALL, SOURCE_MAOYAN, SOURCE_DAMAI],
        "performance_categories": {
            SOURCE_MAOYAN: list(provider.available_categories().keys()),
            SOURCE_DAMAI: damai_provider.available_categories(),
        },
        "time_filters": ["全部", "今天", "明天", "本周末", "一周内(仅猫眼)", "一月内"],
        "sort_options": {
            SOURCE_MAOYAN: ["推荐", "热门", "最新", "低价优先", "最近开演"],
            SOURCE_DAMAI: ["推荐", "最新", "最近开演", "综合"],
        },
        "movie_hall_types": list(provider.available_hall_types().keys()),
    })


@mcp.tool(
    description=(
        "管理可选的平台登录凭证（绝大多数查询无需登录）。"
        "action 可传 \"状态\"（默认，查看登录状态）、\"导入\"（导入浏览器 Cookie）或 \"退出\"（删除本地凭证）；"
        "source 可传 \"全部\"（查看/退出两家）、\"猫眼\"（大众点评 dper=xxx，用于预售专场或精确数字余票）或 \"大麦\"（.damai.cn 的 cookie2=...; tb_token_=...，用于解锁大麦服务端搜索）。"
    )
)
def manage_auth(
    action: str = "状态",
    source: str = "全部",
    cookie: str | None = None,
) -> dict:
    def run():
        act = (action or "状态").strip().lower()
        if act in ("状态", "status"):
            src = _normalize_source(source, allow_all=True, default=SOURCE_ALL)
            if src == SOURCE_MAOYAN:
                return _ok(_auth_status(_client), source=SOURCE_MAOYAN)
            if src == SOURCE_DAMAI:
                return _ok(_damai_auth_status(_damai_client), source=SOURCE_DAMAI)
            return _ok({
                SOURCE_MAOYAN: _auth_status(_client),
                SOURCE_DAMAI: _damai_auth_status(_damai_client),
            })

        if act in ("导入", "import", "import_cookie"):
            src = _normalize_source(source, allow_all=False, default=SOURCE_MAOYAN)
            if not cookie or not cookie.strip():
                raise MaoyanError("导入登录凭证时请传入 cookie。")
            if src == SOURCE_DAMAI:
                return {"source": SOURCE_DAMAI, **_damai_import_cookie(_damai_client, cookie)}
            return {"source": SOURCE_MAOYAN, **_import_cookie(_client, cookie)}

        if act in ("退出", "logout"):
            src = _normalize_source(source, allow_all=True, default=SOURCE_ALL)
            if src == SOURCE_MAOYAN:
                return {"source": SOURCE_MAOYAN, **_logout()}
            if src == SOURCE_DAMAI:
                return {"source": SOURCE_DAMAI, **_damai_logout()}
            return _ok({
                SOURCE_MAOYAN: _logout(),
                SOURCE_DAMAI: _damai_logout(),
            })

        raise MaoyanError(
            f"不支持的 action：{action}",
            hint="请传入：状态 / 导入 / 退出。",
        )

    return _guard(run)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

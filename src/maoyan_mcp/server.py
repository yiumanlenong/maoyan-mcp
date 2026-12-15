"""MCP server entrypoint (FastMCP).

Read-only query tools for Maoyan (movies + performances) and Damai
(performances). Supports browsing full city performance catalogs by exact
date/date-range/category without keywords, cross-platform discovery,
full-catalog Maoyan performance search, no-login Maoyan show/ticket lookup,
and Maoyan movie far-future presale & IMAX/hall-type monitoring.
"""

from __future__ import annotations

import re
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
from .errors import LoginUnavailableError, MaoyanError
from .providers import damai as damai_provider
from .providers import maoyan as provider

mcp = FastMCP("maoyan-mcp")
_client = MaoyanClient()
_damai_client = DamaiClient()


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


# ---------------------------------------------------------------------------
# Discovery & Metadata (Cross-platform)
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "【推荐首选】一键同时查询猫眼 + 大麦双平台的演出列表，无需关键词！"
        "适合“某天某城市有啥演出”“北京 12 月 25 日有什么话剧/脱口秀/演唱会/展览”等场景。"
        "支持按城市、精确日期（date: YYYY-MM-DD）或日期区间（start_date/end_date）、"
        "快捷时间（time_filter: 今天/明天/本周末/一月内）、分类（如 演唱会/话剧/音乐剧/脱口秀/音乐会/相声/Livehouse/展览/舞蹈/亲子/体育）"
        "以及可选关键词（keyword）双平台并发查询并返回汇总结果。"
    )
)
def discover_performances(
    city: str = "北京",
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    time_filter: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
    sort: str = "recommend",
    limit_per_platform: int = 15,
) -> dict:
    def run():
        lim = max(1, min(limit_per_platform, 30))

        def fetch_maoyan():
            cid = _city(city)
            if keyword and keyword.strip():
                items = provider.search_performances(
                    _client, keyword.strip(), cid,
                    category=category, date=date or start_date, limit=lim,
                )
                return {"ok": True, "total": len(items), "items": items}
            res = provider.list_performances(
                _client, cid,
                date=date, start_date=start_date, end_date=end_date,
                time_filter=time_filter, category=category, sort=sort,
                page=1, limit=lim,
            )
            return {
                "ok": True,
                "total": res["total"],
                "has_more": res["has_more"],
                "items": res["items"],
            }

        def fetch_damai():
            if keyword and keyword.strip():
                items = damai_provider.search_performances(
                    _damai_client, keyword.strip(), city=city,
                    category=category, date=date, start_date=start_date,
                    end_date=end_date, limit=lim,
                )
                return {"ok": True, "total": len(items), "items": items}
            res = damai_provider.list_performances(
                _damai_client, city=city,
                date=date, start_date=start_date, end_date=end_date,
                time_filter=time_filter, category=category, sort=sort,
                page=1, limit=lim,
            )
            return {
                "ok": True,
                "total": res["total"],
                "has_more": res["has_more"],
                "items": res["items"],
            }

        def safe_call(fn):
            try:
                return fn()
            except MaoyanError as e:
                return e.as_dict()
            except Exception as e:
                return {"ok": False, "error": "unexpected_error", "message": str(e)}

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_my = pool.submit(safe_call, fetch_maoyan)
            f_dm = pool.submit(safe_call, fetch_damai)
            maoyan_res = f_my.result()
            damai_res = f_dm.result()

        return {
            "ok": bool(maoyan_res.get("ok") or damai_res.get("ok")),
            "query": {
                "city": city,
                "date": date,
                "start_date": start_date,
                "end_date": end_date,
                "time_filter": time_filter,
                "category": category,
                "keyword": keyword,
                "sort": sort,
            },
            "maoyan": maoyan_res,
            "damai": damai_res,
        }

    return _guard(run)


@mcp.tool(description="列出猫眼演出分类、大麦演出细分分类，以及猫眼电影影厅类型（如 IMAX/杜比全景声/Dolby Cinema 等），便于精准筛选。")
def list_categories() -> dict:
    return _ok({
        "maoyan_performance_categories": provider.available_categories(),
        "damai_performance_categories": damai_provider.available_categories(),
        "maoyan_movie_hall_types": provider.available_hall_types(),
        "time_filters": ["全部", "今天", "明天", "本周末", "一周内(仅猫眼)", "一月内"],
        "sort_options": {
            "maoyan": ["recommend(推荐)", "hot(热门)", "latest(最新)", "price_asc(低价优先)", "time(最近开演)"],
            "damai": ["recommend(推荐)", "latest(最新/热门)", "time(最近开演)", "default(综合)"],
        },
    })


# ---------------------------------------------------------------------------
# Maoyan Movies (m.maoyan.com)
# ---------------------------------------------------------------------------

@mcp.tool(description="正在热映的电影列表（全国热映榜，不分城市）。")
def get_hot_movies(limit: int = 10) -> dict:
    return _guard(lambda: _ok(provider.hot_movies(_client, limit=max(1, min(limit, 30)))))


@mcp.tool(description="即将上映的电影列表（按城市）。city 可传城市名如“北京”“深圳”或编号。")
def get_coming_movies(city: str | int = "北京", limit: int = 10) -> dict:
    return _guard(lambda: _ok(provider.coming_movies(_client, _city(city), max(1, min(limit, 30)))))


@mcp.tool(description="按片名搜索电影。city 可传城市名如“北京”“深圳”或编号。")
def search_movies(keyword: str, city: str | int = "北京") -> dict:
    return _guard(lambda: _ok(provider.search_movies(_client, keyword, _city(city))))


@mcp.tool(description="一部电影的详情：类型、导演、时长、评分、简介等。movie_id 来自搜索或热映列表。")
def get_movie_detail(movie_id: int) -> dict:
    return _guard(lambda: _ok(provider.movie_detail(_client, movie_id)))


@mcp.tool(description="某城市的影院列表，可按影院名/地址关键词筛选。day 为 YYYY-MM-DD，默认今天。")
def list_cinemas(city: str | int = "北京", keyword: str | None = None,
                 limit: int = 20, day: str | None = None) -> dict:
    day = day or _today()
    return _guard(lambda: _ok(provider.list_cinemas(_client, _city(city), day, keyword, max(1, min(limit, 100)))))


@mcp.tool(
    description=(
        "【预售/开票监测 + 影厅筛选】按电影 + 城市 + 任意已开预售日期（不受 3 天限制！）查询全城有排片的影院及所有已开放预售的日期列表。"
        "支持按影厅类型筛选 hall_type（如 IMAX、杜比全景声、Dolby Cinema、CGS中国巨幕、LUXE、4DX、4K 等）以及影院名/地址 keyword 筛选。"
        "查到影院 ID 后可再调 get_cinema_showtimes(cinema_id, date=..., movie_id=...) 看具体场次时间与影厅。"
    )
)
def get_movie_showtimes_by_city(
    movie_id: int,
    city: str | int = "北京",
    date: str | None = None,
    hall_type: str | int | None = None,
    keyword: str | None = None,
    limit: int = 20,
) -> dict:
    day = date or _today()
    return _guard(lambda: _ok(provider.movie_showtimes_by_city(
        _client, movie_id, _city(city), day,
        hall_type=hall_type, keyword=keyword, limit=max(1, min(limit, 50)),
    )))


@mcp.tool(
    description=(
        "某影院的排片：场次时间、影厅、版本、语言。传入 movie_id 时可查该片全部已开预售的远期日期（不再局限于 3 天！），"
        "并在 available_dates 中返回所有有排片的日期；未传 movie_id 时默认覆盖近期 3 天。"
        "售价为石墨字体加密，sell_price 为空，影城卡价（如有）在 vip_price。"
    )
)
def get_cinema_showtimes(cinema_id: int, date: str | None = None,
                         movie_id: int | None = None) -> dict:
    return _guard(lambda: _ok(provider.cinema_showtimes(_client, cinema_id, date, movie_id),
                              note="售价为猫眼石墨字体加密，接口未返回明文数字，故 sell_price 为空；vip_price 为影城卡价（如有）。"))


# ---------------------------------------------------------------------------
# Maoyan Performances (show.maoyan.com + yanchu.maoyan.com)
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "猫眼全量演出列表（无需关键词、无需登录！）。按城市 + 精确日期/日期区间/快捷时间 + 分类 + 排序 + 分页浏览全城演出。"
        "支持 date（单日 YYYY-MM-DD）、start_date/end_date（日期区间）、time_filter（今天/明天/本周末/一周内/一月内）、"
        "category（全部/演唱会/话剧音乐剧/脱口秀/相声/音乐会/舞蹈芭蕾/戏曲艺术/休闲展览/亲子演出/Livehouse/音乐节/体育赛事/戏剧影像/电竞赛事）、"
        "sort（recommend/hot/latest/price_asc/time）。返回 total、has_more 及每场演出的场馆、地址、时间范围、票价区间和购票链接。"
    )
)
def list_performances(
    city: str | int = "北京",
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    time_filter: str | None = None,
    category: str | int | None = None,
    sort: str = "recommend",
    page: int = 1,
    limit: int = 20,
) -> dict:
    return _guard(lambda: _ok(provider.list_performances(
        _client, _city(city),
        date=date, start_date=start_date, end_date=end_date,
        time_filter=time_filter, category=category, sort=sort,
        page=page, limit=max(1, min(limit, 50)),
    )))


@mcp.tool(
    description=(
        "猫眼演出全库关键词搜索（无需登录，不再局限于热门榜！如搜“茶馆”“开心麻花”“脱口秀”“前门”均可直接命中）。"
        "支持按城市、分类、可选日期（date: YYYY-MM-DD）和分页筛选。"
    )
)
def search_performances(
    keyword: str,
    city: str | int = "北京",
    category: str | int | None = None,
    date: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> dict:
    return _guard(lambda: _ok(provider.search_performances(
        _client, keyword, _city(city), category=category, date=date,
        page=page, limit=max(1, min(limit, 50)),
    )))


@mcp.tool(description="猫眼热门演出精选榜（按城市精选，可能含巡演推荐；若想按城市+日期查全量本地演出，请用 list_performances）。")
def get_hot_performances(city: str | int = "北京", limit: int = 20) -> dict:
    return _guard(lambda: _ok(provider.hot_performances(_client, _city(city), max(1, min(limit, 50)))))


@mcp.tool(description="猫眼演出详情：演出时间范围、城市、场馆、地址、票价区间、开售时间、购票须知、实名/限购要求、艺人、简介等，无需登录。")
def get_performance_detail(item_id: str, city: str | int = "北京") -> dict:
    return _guard(lambda: _ok(provider.performance_detail(_client, item_id, _city(city))))


@mcp.tool(
    description=(
        "猫眼演出逐场次与票档余票（现已支持免登录查询！）：返回所有演出日期（all_show_dates）、"
        "每场日期/星期/时间/是否有票（has_inventory），以及逐档票名/说明、票面价/实售价、是否有票（stockable/sold_out）。"
        "建议对多场演出传 date (YYYY-MM-DD) 精准查当天票档；如为未公开场次的预售专场，传 use_auth=true 并导入 dper Cookie 可查预选及精确余票数。"
    )
)
def get_performance_tickets(
    item_id: str,
    city: str | int = "北京",
    date: str | None = None,
    max_shows: int = 8,
    use_auth: bool = False,
) -> dict:
    return _guard(lambda: provider.performance_tickets(
        _client, item_id, _city(city), date=date, max_shows=max_shows, use_auth=use_auth
    ))


@mcp.tool(description="查看猫眼当前登录状态。")
def auth_status() -> dict:
    return _guard(lambda: _auth_status(_client))


@mcp.tool(description="导入猫眼登录 Cookie（仅查预售专场或精确数字余票时需要）：先在浏览器登录大众点评（www.dianping.com）取 .dianping.com 的 dper 值，传入 dper=xxx。")
def import_cookie(cookie: str) -> dict:
    return _guard(lambda: _import_cookie(_client, cookie))


@mcp.tool(description="退出猫眼登录：删除本机保存的登录凭证。")
def logout() -> dict:
    return _guard(lambda: _logout())


@mcp.tool(description="【暂未实现】发送猫眼短信验证码（美团/点评登录需过滑块验证）。")
def send_sms_code(phone: str) -> dict:
    if not re.fullmatch(r"1\d{10}", phone or ""):
        return {"ok": False, "error": "bad_phone", "message": "手机号格式不正确，应为 11 位、1 开头。"}
    return LoginUnavailableError().as_dict()


@mcp.tool(description="【暂未实现】用猫眼短信验证码登录。")
def login_with_sms(phone: str, code: str) -> dict:
    if not re.fullmatch(r"1\d{10}", phone or ""):
        return {"ok": False, "error": "bad_phone", "message": "手机号格式不正确，应为 11 位、1 开头。"}
    if not re.fullmatch(r"\d{4,8}", code or ""):
        return {"ok": False, "error": "bad_code", "message": "验证码格式不正确。"}
    return LoginUnavailableError().as_dict()


# ---------------------------------------------------------------------------
# Damai (大麦) — read-only performance queries. Damai has no movies.
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "大麦全量演出列表（无需关键词、无需登录！服务端按城市与日期精准筛选）。"
        "支持任意中国城市（如 北京/上海/深圳/杭州/成都 或“全国”）、精确日期（date: YYYY-MM-DD）或日期区间（start_date/end_date）、"
        "快捷时间（time_filter: 全部/今天/明天/本周末/一月内）、14 个细分分类（category: 全部/演唱会/音乐节/Livehouse/话剧音乐剧/脱口秀/"
        "展览/相声/戏曲/音乐会/舞蹈舞剧/沉浸式演出/儿童亲子/体育/演艺旅游/曲苑杂坛）、"
        "排序（sort: recommend/latest/time/default）与分页（page/limit）。返回 total、has_more 及详细演出列表。"
    )
)
def damai_list_performances(
    city: str | None = "北京",
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    time_filter: str | None = None,
    category: str | int | None = None,
    sort: str = "recommend",
    page: int = 1,
    limit: int = 20,
) -> dict:
    return _guard(lambda: _ok(damai_provider.list_performances(
        _damai_client,
        city=city, date=date, start_date=start_date, end_date=end_date,
        time_filter=time_filter, category=category, sort=sort,
        page=page, limit=max(1, min(limit, 50)),
    )))


@mcp.tool(
    description=(
        "大麦某城市热门演出列表（现已修复为服务端本城精准查询，不再受全国榜限制），支持按城市、分类和可选日期筛选。"
        "需要分页或排序时推荐用 damai_list_performances。"
    )
)
def damai_get_hot_performances(
    city: str | None = "北京",
    category: str | int | None = None,
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 20,
) -> dict:
    return _guard(lambda: _ok(damai_provider.hot_performances(
        _damai_client, city=city, category=category,
        date=date, start_date=start_date, end_date=end_date,
        limit=max(1, min(limit, 50)),
    )))


@mcp.tool(
    description=(
        "大麦按关键词搜演出（片名/艺人/场馆名/分类），支持同时限定城市、分类与日期/日期区间。"
        "未登录时会在该城市（及所选日期/分类）的本地列表前 300 条内筛选；导入大麦登录 Cookie 后自动使用大麦服务端搜索。"
    )
)
def damai_search_performances(
    keyword: str,
    city: str | None = "北京",
    category: str | int | None = None,
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 20,
) -> dict:
    return _guard(lambda: _ok(damai_provider.search_performances(
        _damai_client, keyword, city=city, category=category,
        date=date, start_date=start_date, end_date=end_date,
        limit=max(1, min(limit, 50)),
    )))


@mcp.tool(description="大麦演出详情：时间、城市、场馆、地址、票价区间、开售时间、艺人、巡演城市列表等，无需登录。item_id 来自大麦演出列表。")
def damai_get_performance_detail(item_id: str) -> dict:
    return _guard(lambda: _ok(damai_provider.performance_detail(_damai_client, item_id)))


@mcp.tool(description="大麦演出场次与票档。大麦公开 H5 详情接口目前不返回场次列表，本工具返回时间范围与票价区间并如实说明；如需逐场票档余票可同时查猫眼侧 get_performance_tickets（免登录）。")
def damai_get_performance_tickets(item_id: str) -> dict:
    return _guard(lambda: damai_provider.performance_tickets(_damai_client, item_id))


@mcp.tool(description="查看大麦当前登录状态。")
def damai_auth_status() -> dict:
    return _guard(lambda: _damai_auth_status(_damai_client))


@mcp.tool(description="导入大麦登录 Cookie（.damai.cn 的 cookie2=...; tb_token_=... 等，用于解锁大麦服务端全库关键词搜索）。")
def damai_import_cookie(cookie: str) -> dict:
    return _guard(lambda: _damai_import_cookie(_damai_client, cookie))


@mcp.tool(description="退出大麦登录：删除本机保存的大麦登录凭证。")
def damai_logout() -> dict:
    return _guard(lambda: _damai_logout())


@mcp.tool(description="【暂未实现】大麦发送短信验证码（淘宝/支付宝账号体系需滑块/扫码）。")
def damai_send_sms_code(phone: str) -> dict:
    if not re.fullmatch(r"1\d{10}", phone or ""):
        return {"ok": False, "error": "bad_phone", "message": "手机号格式不正确，应为 11 位、1 开头。"}
    return {"ok": False, "error": "sms_login_unavailable",
            "message": "短信验证码登录暂未实现：大麦登录是淘宝/支付宝账号体系，需要先通过滑块验证或 App 扫码，无法用纯接口完成。",
            "hint": "可用替代方案：damai_import_cookie，从浏览器导入登录后的 Cookie（cookie2、tb_token_ 等）。"}


@mcp.tool(description="【暂未实现】大麦用短信验证码登录。")
def damai_login_with_sms(phone: str, code: str) -> dict:
    if not re.fullmatch(r"1\d{10}", phone or ""):
        return {"ok": False, "error": "bad_phone", "message": "手机号格式不正确，应为 11 位、1 开头。"}
    if not re.fullmatch(r"\d{4,8}", code or ""):
        return {"ok": False, "error": "bad_code", "message": "验证码格式不正确。"}
    return {"ok": False, "error": "sms_login_unavailable",
            "message": "短信验证码登录暂未实现：大麦登录是淘宝/支付宝账号体系，需要先通过滑块验证或 App 扫码，无法用纯接口完成。",
            "hint": "可用替代方案：damai_import_cookie，从浏览器导入登录后的 Cookie（cookie2、tb_token_ 等）。"}


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

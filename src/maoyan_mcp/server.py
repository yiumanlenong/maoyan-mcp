"""MCP server entrypoint (FastMCP, stdio transport).

Read-only query tools for Maoyan movies + performances. No ordering,
no ticket grabbing, no payments. See README.md for setup and NOTES.md
for endpoint research.
"""

from __future__ import annotations

import re
from datetime import date

from fastmcp import FastMCP

from .auth import auth_status as _auth_status
from .auth import import_cookie as _import_cookie
from .auth import logout as _logout
from .cities import resolve_city
from .client import MaoyanClient
from .errors import LoginUnavailableError, MaoyanError
from .providers import maoyan as provider

mcp = FastMCP("maoyan-mcp")
_client = MaoyanClient()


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


@mcp.tool(description="正在热映的电影列表（全国热映榜，不分城市）。")
def get_hot_movies(limit: int = 10) -> dict:
    return _guard(lambda: _ok(provider.hot_movies(_client, limit=max(1, min(limit, 30)))))


@mcp.tool(description="即将上映的电影列表（按城市）。city 可传城市名如“深圳”或编号如 30。")
def get_coming_movies(city: str | int = "深圳", limit: int = 10) -> dict:
    return _guard(lambda: _ok(provider.coming_movies(_client, _city(city), max(1, min(limit, 30)))))


@mcp.tool(description="按片名搜索电影。city 可传城市名如“深圳”或编号如 30。")
def search_movies(keyword: str, city: str | int = "深圳") -> dict:
    return _guard(lambda: _ok(provider.search_movies(_client, keyword, _city(city))))


@mcp.tool(description="一部电影的详情：类型、导演、时长、评分、简介等。movie_id 来自搜索或热映列表。")
def get_movie_detail(movie_id: int) -> dict:
    return _guard(lambda: _ok(provider.movie_detail(_client, movie_id)))


@mcp.tool(description="某城市的影院列表，可按影院名/地址关键词筛选。day 为 YYYY-MM-DD，默认今天。")
def list_cinemas(city: str | int = "深圳", keyword: str | None = None,
                 limit: int = 20, day: str | None = None) -> dict:
    day = day or _today()
    return _guard(lambda: _ok(provider.list_cinemas(_client, _city(city), day, keyword, max(1, min(limit, 100)))))


@mcp.tool(description="某影院的排片：场次时间、影厅、版本、语言。只覆盖今天起 3 天；售价为石墨字体加密，返回为空，影城卡价（如有）在 vip_price。")
def get_cinema_showtimes(cinema_id: int, date: str | None = None,
                         movie_id: int | None = None) -> dict:
    return _guard(lambda: _ok(provider.cinema_showtimes(_client, cinema_id, date, movie_id),
                              note="售价为猫眼石墨字体加密，接口未返回明文数字，故 sell_price 为空；vip_price 为影城卡价（如有）。"))


@mcp.tool(description="某城市的热门演出列表（演唱会、话剧、音乐会等）。注意：这是猫眼按城市精选的热门榜，不是严格的本地演出表，个别条目可能是巡演项目、在其他城市开售，条目里的 on_sale_text 会注明。")
def search_performances(keyword: str, city: str | int = "深圳",
                        category: str | None = None, limit: int = 20) -> dict:
    def run():
        items = provider.search_performances(_client, keyword, _city(city), category, max(1, min(limit, 50)))
        return _ok(items, note="猫眼没有公开的演出关键词搜索接口，本工具是在该城市热门演出列表内筛选；如需查指定演出，请用演出编号调 get_performance_detail。")
    return _guard(run)


@mcp.tool(description="热门演出列表（不指定关键词时用这个）。city 可传城市名或编号；返回的是按城市精选的热门榜，个别条目可能是巡演项目、在其他城市开售。")
def get_hot_performances(city: str | int = "深圳", limit: int = 20) -> dict:
    return _guard(lambda: _ok(provider.hot_performances(_client, _city(city), max(1, min(limit, 50)))))


@mcp.tool(description="演出详情：时间、城市、场馆、票价档、开售时间等，无需登录。item_id 来自热门演出列表。")
def get_performance_detail(item_id: str) -> dict:
    return _guard(lambda: _ok(provider.performance_detail(_client, item_id)))


@mcp.tool(description="演出场次与票档：每场的时间、票档名、票面价/实售价、余票、限购。需要登录（import_cookie 后可用）。预售期走预选接口，已开售走场次+票档接口，两条都已实测；未登录会明确报错，不返回假数据。")
def get_performance_tickets(item_id: str, city: str | int = "深圳") -> dict:
    return _guard(lambda: provider.performance_tickets(_client, item_id, _city(city)))


@mcp.tool(description="查看当前登录状态。")
def auth_status() -> dict:
    return _guard(lambda: _auth_status(_client))


@mcp.tool(description="导入登录 Cookie（后备登录方式）：先在浏览器里登录大众点评（www.dianping.com）再取 .dianping.com 的 dper 值，如 dper=xxx——只登录猫眼演出拿不到它。验证通过后保存在本机 ~/.maoyan-mcp/auth.json（0600），不上传。")
def import_cookie(cookie: str) -> dict:
    return _guard(lambda: _import_cookie(_client, cookie))


@mcp.tool(description="退出登录：删除本机保存的登录凭证。")
def logout() -> dict:
    return _guard(lambda: _logout())


@mcp.tool(description="【暂未实现】发送短信验证码。美团/大众点评登录需先过滑块验证，无法用纯接口完成，调用会明确返回不可用及替代方案。")
def send_sms_code(phone: str) -> dict:
    if not re.fullmatch(r"1\d{10}", phone or ""):
        return {"ok": False, "error": "bad_phone", "message": "手机号格式不正确，应为 11 位、1 开头。"}
    return LoginUnavailableError().as_dict()


@mcp.tool(description="【暂未实现】用短信验证码登录。原因同 send_sms_code：需先过滑块验证，无法用纯接口完成。")
def login_with_sms(phone: str, code: str) -> dict:
    if not re.fullmatch(r"1\d{10}", phone or ""):
        return {"ok": False, "error": "bad_phone", "message": "手机号格式不正确，应为 11 位、1 开头。"}
    if not re.fullmatch(r"\d{4,8}", code or ""):
        return {"ok": False, "error": "bad_code", "message": "验证码格式不正确。"}
    return LoginUnavailableError().as_dict()


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

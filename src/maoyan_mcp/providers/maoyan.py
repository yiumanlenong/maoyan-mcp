"""Maoyan provider: movie + performance (演出) read-only queries.

Endpoints verified live on 2026-12-03 (see NOTES.md for the full table).
Everything in this module works WITHOUT login, except
``performance_tickets`` which needs a ``dper`` token (see auth.py).

Known limitation — ticket prices: the showtime list returns the selling
price inside a ``<span class="stonefont">`` element whose glyphs are
custom-font code points (e.g. ``&#xe886;``), not real digits. They cannot be
decoded without the per-response font file, so this module does NOT present
them as prices. It returns the plain ``vipPrice`` (影城卡价, when present)
as ``vip_price`` and leaves ``sell_price`` as null with a note.
"""

from __future__ import annotations

import re
from datetime import date as _date

from ..auth import get_token
from ..client import MOVIE_BASE, YANHU_BASE, MaoyanClient
from ..errors import AuthRequiredError, MaoyanError, NotFoundError, UpstreamError

# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------

_PERF_CATEGORIES = {
    "1": "演唱会", "2": "体育赛事", "3": "戏曲艺术", "4": "话剧音乐剧",
    "5": "舞蹈芭蕾", "6": "音乐会", "7": "亲子演出", "9": "休闲展览",
    "10": "音乐节", "12": "电竞赛事", "15": "脱口秀", "16": "相声",
    "17": "Livehouse",
}


def _movie(m: dict) -> dict:
    return {
        "id": m.get("id"),
        "name": m.get("nm"),
        "english_name": m.get("enm"),
        "categories": m.get("cat"),
        "score": m.get("sc"),
        "wish_count": m.get("wish"),
        "release_date": m.get("rt"),
        "show_info": m.get("showInfo"),
        "stars": m.get("star"),
        "director": m.get("dir"),
        "duration_min": m.get("dur"),
        "version": m.get("version"),
        "poster_url": m.get("img"),
    }


def _strip_stonefont(html: str | None) -> str | None:
    """Remove stonefont spans; returns None (the glyphs are not digits)."""
    return None


def _clean_price(value) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Movies (m.maoyan.com /ajax/*)
# ---------------------------------------------------------------------------

def hot_movies(client: MaoyanClient, limit: int = 10) -> list[dict]:
    """正在热映 (first page of the hot list; no city parameter on this endpoint)."""
    data = client.get_json(f"{MOVIE_BASE}/ajax/movieOnInfoList?token=")
    return [_movie(m) for m in data.get("movieList", [])[:limit]]


def coming_movies(client: MaoyanClient, city_id: int, limit: int = 10) -> list[dict]:
    data = client.get_json(
        f"{MOVIE_BASE}/ajax/comingList",
        params={"ci": city_id, "token": "", "limit": limit},
    )
    return [_movie(m) for m in data.get("coming", [])[:limit]]


def search_movies(client: MaoyanClient, keyword: str, city_id: int) -> list[dict]:
    data = client.get_json(
        f"{MOVIE_BASE}/ajax/search",
        params={"kw": keyword, "cityId": city_id, "stype": -1},
    )
    movies = (data.get("movies") or {}).get("list", [])
    return [_movie(m) for m in movies]


def movie_detail(client: MaoyanClient, movie_id: int) -> dict:
    data = client.get_json(
        f"{MOVIE_BASE}/ajax/detailmovie", params={"movieId": movie_id}
    )
    d = data.get("detailMovie") or {}
    if not d.get("id"):
        raise NotFoundError(f"找不到电影：{movie_id}")
    out = _movie(d)
    out.update({
        "description": d.get("dra"),
        "actors": d.get("actors"),
        "photos": d.get("photos"),
        "score_count": d.get("scoreCount"),
        "show_time": d.get("showTime"),
        "ori_lang": d.get("oriLang"),
    })
    return out


def list_cinemas(
    client: MaoyanClient,
    city_id: int,
    day: str,
    keyword: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Cinemas in a city on a given day, optionally filtered by name/address."""
    found: list[dict] = []
    offset = 0
    page_size = 100
    while len(found) < limit:
        data = client.get_json(
            f"{MOVIE_BASE}/ajax/cinemaList",
            params={
                "day": day, "offset": offset, "limit": page_size,
                "districtId": -1, "lineId": -1, "hallType": -1, "brandId": -1,
                "serviceId": -1, "areaId": -1, "stationId": -1, "item": -1,
                "updateShowDay": "true", "reqId": 1, "cityId": city_id,
            },
        )
        cinemas = data.get("cinemas", [])
        if not cinemas:
            break
        for c in cinemas:
            if keyword and keyword not in c.get("nm", "") and keyword not in c.get("addr", ""):
                continue
            found.append({
                "id": c.get("id"),
                "name": c.get("nm"),
                "address": c.get("addr"),
                "starting_price": _clean_price(c.get("sellPrice")),
                "distance": c.get("distance"),
            })
            if len(found) >= limit:
                break
        paging = data.get("paging") or {}
        if not paging.get("hasMore"):
            break
        offset += len(cinemas)
    return found


def cinema_showtimes(
    client: MaoyanClient,
    cinema_id: int,
    day: str | None = None,
    movie_id: int | None = None,
) -> dict:
    """Showtimes for one cinema.

    The endpoint returns today + the next 2 days; ``day`` filters locally.
    Prices: see the module docstring — selling prices are stonefont-encoded
    and are NOT decoded; ``vip_price`` (影城卡价) is returned when present.
    """
    data = client.get_json(
        f"{MOVIE_BASE}/ajax/cinemaDetail", params={"cinemaId": cinema_id}
    )
    show_data = data.get("showData") or {}
    if not show_data.get("cinemaId"):
        raise NotFoundError(f"找不到影院：{cinema_id}")
    movies_out: list[dict] = []
    for m in show_data.get("movies", []):
        if movie_id is not None and int(m.get("id", -1)) != movie_id:
            continue
        shows_out: list[dict] = []
        for show in m.get("shows", []):
            if day is not None and show.get("showDate") != day:
                continue
            for p in show.get("plist", []):
                shows_out.append({
                    "date": p.get("dt"),
                    "time": p.get("tm"),
                    "hall": p.get("th"),
                    "version": p.get("tp"),
                    "language": p.get("lang"),
                    "seq_no": p.get("seqNo"),
                    "vip_price": _clean_price(p.get("vipPrice")),
                    "sell_price": _strip_stonefont(p.get("sellPr")),
                    "price_note": "售价为猫眼石墨字体加密，接口未返回明文数字；vip_price 为影城卡价（如有）",
                })
        if shows_out:
            movies_out.append({
                "movie_id": m.get("id"),
                "movie_name": m.get("nm"),
                "duration_min": m.get("dur"),
                "score": m.get("sc"),
                "show_count": m.get("showCount"),
                "shows": shows_out,
            })
    return {
        "cinema_id": show_data.get("cinemaId"),
        "cinema_name": show_data.get("cinemaName"),
        "date": day,
        "movies": movies_out,
        "note": "排片仅覆盖今天起 3 天；如需更远的日期，猫眼暂不提供。",
    }


# ---------------------------------------------------------------------------
# Performances / 演出 (yanchu.maoyan.com)
# ---------------------------------------------------------------------------

def hot_performances(client: MaoyanClient, city_id: int, limit: int = 20) -> list[dict]:
    """City hot-performance list.

    Verified 2026-12-03: ``cityId`` DOES change the list (Shenzhen 30,
    Dongguan 91 and Huizhou 281 return disjoint id sets), but the feed is
    a city-curated "hot today" list, not a strictly local one — entries
    are often touring projects whose ``on_sale_text`` names another city
    (e.g. "哈尔滨已开售"). Treat it as "hot for this city", not as
    "playing in this city"; ``performance_detail`` reports the project's
    own ``city``.
    """
    data = client.get_json(
        f"{YANHU_BASE}/my/ianvs/movie/hotShows",
        base="yanchu",
        params={"cityId": city_id},
    )
    records = (data.get("data") or {}).get("recordList", [])
    return [_performance(r) for r in records[:limit]]


def _performance(r: dict) -> dict:
    performers = [c.get("celebrityName") for c in r.get("celebrityVOList") or [] if c.get("celebrityName")]
    return {
        "id": r.get("projectId"),
        "name": r.get("projectName"),
        "category_id": r.get("categoryId"),
        "category": r.get("categoryName"),
        "performers": performers,
        "poster_url": r.get("posterUrl"),
        "price": _clean_price(r.get("price")),
        "on_sale_text": r.get("onSaleTimeDisplay"),
        "on_sale_time": r.get("onSaleTime"),
        "url": f"https://show.maoyan.com/qqw#/detail/{r.get('projectId')}",
    }


def search_performances(
    client: MaoyanClient,
    keyword: str,
    city_id: int,
    category: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Search performances by filtering the city's hot list.

    Maoyan exposes no public keyword-search endpoint for performances, so
    this searches within the hot list (``hotShows``) and says so in the
    result note. Note the hot list is city-curated, not strictly local
    (see ``hot_performances``). For a specific show, use
    ``performance_detail`` by id.
    """
    items = hot_performances(client, city_id, limit=200)
    kw = keyword.strip()
    out = []
    for it in items:
        hay = (it["name"] or "") + "、".join(it["performers"] or [])
        if kw and kw not in hay:
            continue
        if category:
            cat = category.strip()
            if cat not in (str(it["category_id"]), it["category"] or ""):
                continue
        out.append(it)
        if len(out) >= limit:
            break
    return out


def performance_detail(client: MaoyanClient, item_id: str) -> dict:
    """Performance detail — works without login via the yanchu host.

    (The same path on m.dianping.com returns 403 without an H5guard
    signature; the yanchu host does not require one. Verified 2026-12-03.)
    """
    data = client.get_json(
        f"{YANHU_BASE}/my/odea/project/detail",
        base="yanchu",
        params={
            "buyInstructionType": "1", "supportNewPromotion": "true",
            "projectId": item_id, "detailType": "1",
            "clientPlatform": "3", "sellChannel": "1", "cityId": "1",
        },
    )
    d = data.get("data") or {}
    b = d.get("baseProjectVO") or {}
    if not b.get("performanceId"):
        raise NotFoundError(f"找不到演出：{item_id}")
    shop = d.get("shopVO") or {}
    price_vo = d.get("priceVO") or {}
    sale = d.get("saleRemindVO") or {}
    return {
        "id": b.get("performanceId"),
        "name": b.get("name"),
        "category_id": b.get("categoryId"),
        "category": _PERF_CATEGORIES.get(str(b.get("categoryId")), ""),
        "city": b.get("cityName"),
        "show_time_range": b.get("showTimeRange"),
        "venue": shop.get("shopName"),
        "venue_address": shop.get("address"),
        "lowest_price": _clean_price(b.get("lowestPrice")),
        "sell_prices": price_vo.get("sellPriceList"),
        "status_text": (b.get("buttonContext") or {}).get("message"),
        "on_sale_time": sale.get("onSaleTime"),
        "poster_url": b.get("posterUrl"),
        "url": f"https://show.maoyan.com/qqw#/detail/{b.get('performanceId')}",
    }


def _normalize_ticket(t: dict) -> dict:
    """One ticket tier, from either the preselect or the on-sale ticketsVO."""
    price = t.get("ticketPriceVO") or {}
    limit = t.get("ticketBuyLimitVO") or {}
    return {
        "ticket_id": t.get("ticketId"),
        # Upstream sometimes returns an empty name (e.g. seat-area tiers
        # for 话剧《茶馆》): the tier is then only distinguished by price
        # and colour. Keep None rather than inventing a name.
        "name": t.get("ticketName") or None,
        "color": t.get("rgb"),
        "face_price": _clean_price(price.get("ticketPrice")),
        "sell_price": _clean_price(price.get("sellPrice")),
        "total_price": _clean_price(price.get("totalPrice")),
        "remaining_stock": t.get("remainingStock"),
        "max_buy_limit": limit.get("maxBuyLimit"),
        "sold_out": t.get("showStatus") == 2,
        "display": t.get("shouldDisplay") is not False,
    }


def _normalize_show(s: dict, tickets: list[dict] | None = None) -> dict:
    return {
        "show_id": s.get("showId"),
        "show_name": s.get("showName"),
        "date": s.get("startTimeDateFormatted"),
        "weekday": s.get("startTimeWeekFormatted"),
        "time": s.get("startTimeTimeFormatted"),
        "start_time_ms": s.get("startTime"),
        "end_time_ms": s.get("endTime"),
        "status": s.get("showStatus"),
        "max_buy_per_order": (s.get("showOrderLimitVO") or {}).get("maxBuyLimitPerOrder"),
        "tickets": tickets or [],
    }


def _preselect_tickets(client: MaoyanClient, item_id: str, show_id, city_id: int, token: str) -> list[dict]:
    """Ticket tiers for one pre-sale show (unsigned yanchu endpoint)."""
    data = client.get_json(
        f"{YANHU_BASE}/my/odea/show/tickets/preselect",
        base="yanchu",
        params={"projectId": item_id, "showId": show_id,
                "cityId": city_id, "token": token, "cn_pt": "RN"},
    )
    tiers = (data.get("data") or {}).get("ticketsVO", [])
    return [_normalize_ticket(t) for t in tiers if t.get("shouldDisplay") is not False]


def _on_sale_shows(client: MaoyanClient, item_id: str, city_id: int, token: str) -> dict:
    """On-sale shows + per-show ticket tiers (verified 2026-12-03).

    POST yanchu /my/odea/project/shows with the dper token as a Cookie
    header (not a ``token`` query param), JSON body {"projectId": ...},
    and NO sellChannel/optimus_* params — those trigger the H5guard
    signature check (HTTP 403). Per-show tiers come from GET
    /my/odea/show/tickets with the same Cookie auth. No mtgsig needed.
    """
    import time

    data = client.request_json(
        "POST",
        f"{YANHU_BASE}/my/odea/project/shows",
        params={"projectId": item_id, "cityId": city_id},
        json_body={"projectId": item_id},
        cookie=token,
    )
    d = data.get("data") or {}
    shows = d.get("showListVO", [])
    if not shows:
        raise UpstreamError(
            "猫眼没有返回场次（可能未开票）。",
            hint="可先用 performance_detail 确认演出状态和开售时间。",
        )
    out = []
    for i, s in enumerate(shows):
        if i:
            time.sleep(1.0)  # one tickets call per show; stay at browsing rate
        tiers = []
        try:
            tdata = client.request_json(
                "GET",
                f"{YANHU_BASE}/my/odea/show/tickets",
                params={"showId": s.get("showId"), "projectId": item_id, "cityId": city_id},
                cookie=token,
            )
            tiers = [_normalize_ticket(t) for t in
                     ((tdata.get("data") or {}).get("ticketsVO", []))
                     if t.get("shouldDisplay") is not False]
        except MaoyanError:
            # A single show's tiers failing must not drop the other shows.
            tiers = []
        out.append(_normalize_show(s, tiers))
    return {
        "project_name": d.get("projectName"),
        "city": d.get("cityName"),
        "venue": d.get("shopName"),
        "shows": out,
    }


def performance_tickets(client: MaoyanClient, item_id: str, city_id: int) -> dict:
    """Show/session + ticket tiers for a performance. REQUIRES login.

    Two paths, both verified against live data:
    * Pre-sale: unsigned yanchu ``shows/preselect`` (+ per-show
      ``show/tickets/preselect``). If the project is already on sale the
      server answers business code 1007 "该项目已经开售了~".
    * On-sale: POST yanchu ``project/shows`` + GET ``show/tickets`` with
      the dper token as a Cookie header (see ``_on_sale_shows``).
      No H5guard/mtgsig signing is needed for either path.
    Nothing is mocked: every field comes from the upstream response.
    """
    from ..errors import MaoyanError

    token = get_token()
    if not token:
        raise AuthRequiredError(
            "查询场次和票档需要登录。",
            hint="请先用 import_cookie 导入登录后的 dper Cookie。",
        )
    # --- pre-sale path -------------------------------------------------
    try:
        data = client.get_json(
            f"{YANHU_BASE}/my/odea/project/shows/preselect",
            base="yanchu",
            params={"projectId": item_id, "cityId": city_id, "token": token, "cn_pt": "RN"},
        )
        shows = (data.get("data") or {}).get("showListVO", [])
        if not shows:
            raise UpstreamError(
                "猫眼没有返回场次（可能未开票）。",
                hint="可先用 performance_detail 确认演出状态和开售时间。",
            )
        import time

        out = []
        for i, s in enumerate(shows):
            if i:
                time.sleep(1.0)
            try:
                tiers = _preselect_tickets(client, item_id, s.get("showId"), city_id, token)
            except MaoyanError:
                tiers = []
            out.append(_normalize_show(s, tiers))
        return {"ok": True, "item_id": item_id, "on_sale": False, "shows": out}
    except MaoyanError as e:
        # Business code 1007 = already on sale: fall through to the
        # on-sale path. Any other error is real and must surface.
        if "已经开售" not in str(e):
            raise
    # --- on-sale path --------------------------------------------------
    result = _on_sale_shows(client, item_id, city_id, token)
    return {"ok": True, "item_id": item_id, "on_sale": True, **result}

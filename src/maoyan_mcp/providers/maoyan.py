"""Maoyan provider: movie + performance (演出) read-only queries.

* Movies (``m.maoyan.com/ajax/*``): hot/coming/search/detail, city cinemas,
  per-movie presale dates & hall-type cinema lookup (e.g. IMAX / Dolby),
  and cinema showtimes (passing ``movieId`` unlocks full presale dates).
* Performances (``show.maoyan.com/maoyansh/myshow/ajax/*``): full city
  catalog with exact date-range / category / sort / pagination, full-catalog
  keyword search, detail, and per-show ticket tiers — ALL without login.
* Authenticated fallback (``yanchu.maoyan.com``): retained for pre-sale
  performances or exact remaining stock when a ``dper`` cookie is imported.
"""

from __future__ import annotations

import html as _html
import re
import time
from datetime import date as _date
from urllib.parse import quote

from ..auth import get_token
from ..client import MOVIE_BASE, SHOW_BASE, YANHU_BASE, MaoyanClient
from ..errors import AuthRequiredError, MaoyanError, NotFoundError, UpstreamError

# ---------------------------------------------------------------------------
# Constants & category / hall / sort maps
# ---------------------------------------------------------------------------

_PERF_CATEGORIES: dict[str, str] = {
    "0": "全部",
    "1": "演唱会",
    "2": "体育赛事",
    "3": "戏曲艺术",
    "4": "话剧音乐剧",
    "5": "舞蹈芭蕾",
    "6": "音乐会",
    "7": "亲子演出",
    "8": "戏剧影像",
    "9": "休闲展览",
    "10": "音乐节",
    "12": "电竞赛事",
    "15": "脱口秀",
    "16": "相声",
    "17": "Livehouse",
}

_PERF_CATEGORY_ALIASES: dict[str, int] = {
    "全部": 0, "all": 0,
    "演唱会": 1, "concert": 1,
    "体育赛事": 2, "体育": 2,
    "戏曲艺术": 3, "戏曲": 3, "曲艺": 3,
    "话剧音乐剧": 4, "话剧歌剧": 4, "话剧": 4, "音乐剧": 4, "舞台剧": 4,
    "舞蹈芭蕾": 5, "舞蹈": 5, "舞剧": 5, "舞蹈舞剧": 5,
    "音乐会": 6,
    "亲子演出": 7, "亲子": 7, "儿童亲子": 7,
    "戏剧影像": 8, "高清影像": 8,
    "休闲展览": 9, "展览休闲": 9, "展览": 9,
    "音乐节": 10,
    "电竞赛事": 12, "电竞": 12,
    "脱口秀": 15, "喜剧": 15,
    "相声": 16, "曲苑杂坛": 16,
    "livehouse": 17, "Livehouse": 17, "音乐现场": 17,
}

_PERF_SORT_MAP: dict[str, int] = {
    "hot": 0, "热门": 0,
    "latest": 1, "最新": 1,
    "recommend": 4, "推荐": 4, "综合": 4,
    "price_asc": 5, "低价": 5, "低价优先": 5,
    "time": 6, "最近开演": 6,
}

_PERF_TIME_FILTERS: dict[str, int] = {
    "全部": 0, "all": 0,
    "今天": 1, "today": 1,
    "明天": 2, "tomorrow": 2,
    "本周末": 3, "周末": 3, "weekend": 3,
    "一周内": 4, "本周": 4, "week": 4,
    "一月内": 5, "本月": 5, "month": 5,
}

_TICKET_STATUS_LABELS: dict[int, str] = {
    1: "即将开票",
    2: "预售中",
    3: "售票中",
    4: "已售罄",
    5: "已结束",
}

HALL_TYPES: dict[str, int] = {
    "全部": -1,
    "IMAX": 2, "IMAX厅": 2, "imax": 2,
    "CGS": 3, "CGS中国巨幕厅": 3, "中国巨幕": 3, "中国巨幕厅": 3,
    "4DX": 4, "4DX厅": 4, "4dx": 4,
    "LUXE": 5, "LUXE巨幕厅": 5, "luxe": 5,
    "4D": 7, "4D厅": 7, "4d": 7,
    "4K": 8, "4K厅": 8, "4k": 8,
    "杜比全景声": 9, "杜比全景声厅": 9, "杜比": 9, "atmos": 9,
    "RealD": 10, "RealD厅": 10, "reald": 10,
    "Dolby Cinema": 22, "Dolby Cinema厅": 22, "杜比影院": 22, "dolby cinema": 22,
    "儿童厅": 24,
    "DTS:X": 25, "DTS:X 临境音厅": 25, "临境音": 25,
}


def available_categories() -> dict[str, int]:
    return {name: int(cid) for cid, name in _PERF_CATEGORIES.items()}


def available_hall_types() -> dict[str, int]:
    return {
        "全部": -1,
        "IMAX厅": 2,
        "CGS中国巨幕厅": 3,
        "4DX厅": 4,
        "LUXE巨幕厅": 5,
        "4D厅": 7,
        "4K厅": 8,
        "杜比全景声厅": 9,
        "RealD厅": 10,
        "Dolby Cinema厅": 22,
        "儿童厅": 24,
        "DTS:X 临境音厅": 25,
    }


# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------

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


def _validate_date(value: str | None, field: str = "date") -> str | None:
    if value is None:
        return None
    s = value.strip()
    if not s:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        raise MaoyanError(f"{field} 格式应为 YYYY-MM-DD，收到：{s}")
    try:
        _date.fromisoformat(s)
    except ValueError as e:
        raise MaoyanError(f"{field} 不是合法日期：{s}") from e
    return s


def _resolve_category(category: str | int | None) -> int:
    if category is None:
        return 0
    if isinstance(category, int):
        return category
    text = str(category).strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    if text in _PERF_CATEGORY_ALIASES:
        return _PERF_CATEGORY_ALIASES[text]
    low = text.lower()
    if low in _PERF_CATEGORY_ALIASES:
        return _PERF_CATEGORY_ALIASES[low]
    for k, v in _PERF_CATEGORY_ALIASES.items():
        if text in k or k in text:
            return v
    return 0


def _resolve_sort(sort: str | int | None) -> int:
    if sort is None:
        return 4
    if isinstance(sort, int):
        return sort
    s = str(sort).strip()
    if s.isdigit():
        return int(s)
    return _PERF_SORT_MAP.get(s, _PERF_SORT_MAP.get(s.lower(), 4))


def _resolve_time_filter(tf: str | int | None) -> int:
    if tf is None:
        return 0
    if isinstance(tf, int):
        return tf
    s = str(tf).strip()
    if s.isdigit():
        return int(s)
    return _PERF_TIME_FILTERS.get(s, _PERF_TIME_FILTERS.get(s.lower(), 0))


def _resolve_hall_type(hall_type: str | int | None) -> int:
    if hall_type is None:
        return -1
    if isinstance(hall_type, int):
        return hall_type
    s = str(hall_type).strip()
    if not s:
        return -1
    if s.lstrip("-").isdigit():
        return int(s)
    if s in HALL_TYPES:
        return HALL_TYPES[s]
    low = s.lower()
    for k, v in HALL_TYPES.items():
        if k.lower() == low or low in k.lower() or k.lower() in low:
            return v
    return -1


def _strip_html(raw: str | None, max_len: int = 800) -> str | None:
    if not raw:
        return None
    text = re.sub(r"<(br|p|div|h[1-6]|li)[^>]*>", "\n", raw, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = _html.unescape(text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    joined = "\n".join(lines)
    if len(joined) > max_len:
        joined = joined[:max_len] + "…"
    return joined or None


def _norm_show_item(r: dict) -> dict:
    """Normalize one item from show.maoyan.com/maoyansh/myshow/ajax/*."""
    pid = r.get("performanceId")
    cat_id = r.get("categoryId")
    t_status = r.get("ticketStatus")
    tags = []
    for t in (r.get("normalTags") or r.get("tags") or []):
        if isinstance(t, dict) and t.get("name"):
            tags.append(t["name"])
        elif isinstance(t, str):
            tags.append(t)
    return {
        "id": pid,
        "name": r.get("name"),
        "category_id": cat_id,
        "category": _PERF_CATEGORIES.get(str(cat_id), ""),
        "city": r.get("cityName"),
        "city_id": r.get("cityId"),
        "venue": r.get("shopName"),
        "address": r.get("address"),
        "show_time_range": r.get("showTimeRange"),
        "price_range": r.get("priceRange") or r.get("sellPriceRange"),
        "lowest_price": _clean_price(r.get("lowestPrice") or r.get("minTicketOrSellPrice")),
        "ticket_status": t_status,
        "status_text": _TICKET_STATUS_LABELS.get(t_status) if isinstance(t_status, int) else None,
        "has_inventory": not r.get("stockOut") if r.get("stockOut") is not None else None,
        "tags": tags or None,
        "poster_url": r.get("posterUrl"),
        "url": f"https://show.maoyan.com/qqw#/detail/{pid}",
    }


def _date_in_range_str(show_time_range: str | None, target_date: str) -> bool:
    """Best-effort check whether ``target_date`` (YYYY-MM-DD) falls inside a Maoyan showTimeRange."""
    if not show_time_range:
        return True
    try:
        want = _date.fromisoformat(target_date)
    except ValueError:
        return True
    # Match full YYYY.MM.DD or YYYY.M.D dates
    full = re.findall(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", show_time_range)
    # Match short MM.DD after a range separator
    if len(full) >= 2:
        d1 = _date(int(full[0][0]), int(full[0][1]), int(full[0][2]))
        d2 = _date(int(full[-1][0]), int(full[-1][1]), int(full[-1][2]))
        if "-" in show_time_range or "~" in show_time_range or "至" in show_time_range:
            return d1 <= want <= d2
        return want in {_date(int(y), int(m), int(d)) for y, m, d in full}
    if len(full) == 1:
        y1, m1, d1_i = int(full[0][0]), int(full[0][1]), int(full[0][2])
        d1 = _date(y1, m1, d1_i)
        rest = show_time_range[show_time_range.find(f"{full[0][0]}.{full[0][1]}.{full[0][2]}") + len(f"{full[0][0]}.{full[0][1]}.{full[0][2]}"):]
        short = re.findall(r"(?<!\d)(\d{1,2})\.(\d{1,2})(?!\d)", rest)
        if short:
            m2, d2_i = int(short[-1][0]), int(short[-1][1])
            y2 = y1 + 1 if (m2, d2_i) < (m1, d1_i) else y1
            d2 = _date(y2, m2, d2_i)
            if "-" in rest or "~" in rest or "至" in rest:
                return d1 <= want <= d2
            dates = {d1}
            for sm, sd in short:
                mi, di = int(sm), int(sd)
                yi = y1 + 1 if (mi, di) < (m1, d1_i) else y1
                dates.add(_date(yi, mi, di))
            return want in dates
        return want == d1
    return True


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


def movie_showtimes_by_city(
    client: MaoyanClient,
    movie_id: int,
    city_id: int,
    day: str,
    hall_type: str | int | None = None,
    keyword: str | None = None,
    limit: int = 20,
) -> dict:
    """Find cinemas playing a movie on a given date (including far-future presales)
    and return all open presale dates for that movie in the city.
    """
    day = _validate_date(day, "date") or _date.today().isoformat()
    hall_id = _resolve_hall_type(hall_type)
    found: list[dict] = []
    available_dates: list[str] = []
    total = 0
    offset = 0
    page_size = min(max(limit, 20), 100) if not keyword else 100
    max_pages = 5 if keyword else 2

    for _ in range(max_pages):
        req_id = str(int(time.time() * 1000))
        data = client.post_form_json(
            f"{MOVIE_BASE}/ajax/movie",
            params={"forceUpdate": req_id},
            data={
                "movieId": str(movie_id),
                "day": day,
                "offset": str(offset),
                "limit": str(page_size),
                "districtId": "-1",
                "lineId": "-1",
                "hallType": str(hall_id),
                "brandId": "-1",
                "serviceId": "-1",
                "areaId": "-1",
                "stationId": "-1",
                "item": "",
                "updateShowDay": "true",
                "reqId": req_id,
                "cityId": str(city_id),
            },
        )
        if not available_dates:
            dates = ((data.get("showDays") or {}).get("dates")) or []
            available_dates = [d.get("date") for d in dates if d.get("date")]
        paging = data.get("paging") or {}
        total = paging.get("total", total)
        cinemas = data.get("cinemas") or []
        if not cinemas:
            break
        for c in cinemas:
            if keyword and keyword not in (c.get("nm") or "") and keyword not in (c.get("addr") or ""):
                continue
            tag = c.get("tag") or {}
            found.append({
                "id": c.get("id"),
                "name": c.get("nm"),
                "address": c.get("addr"),
                "starting_price": _clean_price(c.get("sellPrice")),
                "hall_types": tag.get("hallType") or [],
                "allow_refund": bool(tag.get("allowRefund")),
                "endorse": bool(tag.get("endorse")),
                "vip_tag": tag.get("vipTag") or None,
                "distance": c.get("distance"),
            })
            if len(found) >= limit:
                break
        if len(found) >= limit or not paging.get("hasMore"):
            break
        offset += len(cinemas)

    return {
        "movie_id": movie_id,
        "city_id": city_id,
        "date": day,
        "hall_type_filter": hall_type,
        "hall_type_id": hall_id,
        "available_dates": available_dates,
        "total_cinemas_on_date": total,
        "cinemas": found,
    }


def cinema_showtimes(
    client: MaoyanClient,
    cinema_id: int,
    day: str | None = None,
    movie_id: int | None = None,
) -> dict:
    """Showtimes for one cinema.

    Passing ``movie_id`` queries ``ajax/cinemaDetail?cinemaId=...&movieId=...``
    which returns ALL open presale dates for that movie (not just 3 days).
    """
    day = _validate_date(day, "date")
    params: dict[str, int] = {"cinemaId": cinema_id}
    if movie_id is not None:
        params["movieId"] = movie_id
    data = client.get_json(f"{MOVIE_BASE}/ajax/cinemaDetail", params=params)
    show_data = data.get("showData") or {}
    if not show_data.get("cinemaId"):
        raise NotFoundError(f"找不到影院：{cinema_id}")
    movies_out: list[dict] = []
    available_dates: set[str] = set()
    for m in show_data.get("movies", []):
        if movie_id is not None and int(m.get("id", -1)) != movie_id:
            continue
        movie_dates: list[str] = []
        shows_out: list[dict] = []
        for show in m.get("shows", []):
            sd = show.get("showDate")
            if sd:
                available_dates.add(sd)
                movie_dates.append(sd)
            if day is not None and sd != day:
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
        if shows_out or (movie_id is not None and movie_dates):
            movies_out.append({
                "movie_id": m.get("id"),
                "movie_name": m.get("nm"),
                "duration_min": m.get("dur"),
                "score": m.get("sc"),
                "show_count": m.get("showCount"),
                "available_dates": movie_dates,
                "shows": shows_out,
            })
    return {
        "cinema_id": show_data.get("cinemaId"),
        "cinema_name": show_data.get("cinemaName"),
        "date": day,
        "available_dates": sorted(available_dates),
        "movies": movies_out,
        "note": (
            "已按 movie_id 拉取该片全部已开预售日期的排片。"
            if movie_id is not None
            else "未指定 movie_id 时默认仅返回近期 3 天排片；传入 movie_id 可查更远的已开预售日期。"
        ),
    }


# ---------------------------------------------------------------------------
# Performances / 演出 (show.maoyan.com + yanchu.maoyan.com)
# ---------------------------------------------------------------------------

def list_performances(
    client: MaoyanClient,
    city_id: int,
    *,
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    time_filter: str | int | None = None,
    category: str | int | None = None,
    sort: str | int = "recommend",
    page: int = 1,
    limit: int = 20,
) -> dict:
    """Browse full Maoyan performance catalog for a city by date / category / sort.

    No keyword and no login required. Uses ``show.maoyan.com/maoyansh/myshow/ajax/performances/``.
    """
    d_single = _validate_date(date, "date")
    sd = _validate_date(start_date, "start_date") or d_single
    ed = _validate_date(end_date, "end_date") or d_single or sd
    if sd and ed and ed < sd:
        raise MaoyanError(f"end_date（{ed}）不能早于 start_date（{sd}）")

    cat_id = _resolve_category(category)
    st = _resolve_sort(sort)
    tft = 0 if sd else _resolve_time_filter(time_filter)
    page = max(1, page)
    limit = max(1, min(limit, 50))

    matrix = f"{cat_id};st={st};p={page};s={limit};tft={tft}"
    if sd:
        matrix += f";sd={sd};ed={ed}"

    data = client.get_json(
        f"{SHOW_BASE}/maoyansh/myshow/ajax/performances/{matrix}",
        base="show",
        params={"sellChannel": "13", "cityId": str(city_id), "lng": "0", "lat": "0"},
    )
    items = [_norm_show_item(r) for r in (data.get("data") or [])]
    paging = data.get("paging") or {}
    return {
        "total": paging.get("totalHits", len(items)),
        "page": paging.get("pageNo", page),
        "page_size": paging.get("pageSize", limit),
        "has_more": bool(paging.get("hasMore", False)),
        "filters": {
            "city_id": city_id,
            "category_id": cat_id,
            "category": _PERF_CATEGORIES.get(str(cat_id), str(cat_id)),
            "start_date": sd,
            "end_date": ed,
            "time_filter": tft,
            "sort": st,
        },
        "items": items,
    }


def hot_performances(client: MaoyanClient, city_id: int, limit: int = 20) -> list[dict]:
    """City hot-performance list (yanchu hotShows)."""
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
    category: str | int | None = None,
    date: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> list[dict]:
    """Full-catalog keyword search on show.maoyan.com (replaces hot-list filter)."""
    kw = (keyword or "").strip()
    if not kw:
        return list_performances(
            client, city_id, date=date, category=category, page=page, limit=limit
        )["items"]

    d_target = _validate_date(date, "date")
    cat_id = _resolve_category(category)
    page = max(1, page)
    limit = max(1, min(limit, 50))
    # Request extra if date filtering locally
    fetch_size = min(50, limit * 2) if d_target else limit
    url = f"{SHOW_BASE}/maoyansh/myshow/ajax/search/{cat_id};k={quote(kw)};st=0;p={page};s={fetch_size}"
    data = client.get_json(
        url,
        base="show",
        params={"sellChannel": "13", "cityId": str(city_id)},
    )
    body = data.get("data") or {}
    raw_list = body.get("performanceVOList") or []
    out: list[dict] = []
    for r in raw_list:
        item = _norm_show_item(r)
        if d_target and not _date_in_range_str(item.get("show_time_range"), d_target):
            continue
        out.append(item)
        if len(out) >= limit:
            break
    return out


def performance_detail(client: MaoyanClient, item_id: str, city_id: int = 1) -> dict:
    """Performance detail via show.maoyan.com (reliable, no 403, no login)."""
    try:
        data = client.get_json(
            f"{SHOW_BASE}/maoyansh/myshow/ajax/performance/{item_id}",
            base="show",
            params={"sellChannel": "13", "cityId": str(city_id)},
        )
        d = data.get("data") or {}
        if not d.get("performanceId"):
            raise NotFoundError(f"找不到演出：{item_id}")
        sale = d.get("saleRemindVO") or {}
        celebs = [
            c.get("celebrityName") or c.get("name")
            for c in (d.get("celebrityVOS") or [])
            if isinstance(c, dict) and (c.get("celebrityName") or c.get("name"))
        ]
        tags = []
        for t in (d.get("normalTags") or d.get("tags") or []):
            if isinstance(t, dict) and t.get("name"):
                tags.append(t["name"])
            elif isinstance(t, str):
                tags.append(t)
        notes = []
        for n in (d.get("ticketNotes") or []):
            if isinstance(n, dict):
                title = n.get("title") or n.get("name") or ""
                content = n.get("content") or n.get("desc") or ""
                if title or content:
                    notes.append(f"{title}: {content}".strip(": "))
            elif isinstance(n, str):
                notes.append(n)
        t_status = d.get("ticketStatus")
        return {
            "id": d.get("performanceId"),
            "name": d.get("name"),
            "category_id": d.get("categoryId"),
            "category": _PERF_CATEGORIES.get(str(d.get("categoryId")), ""),
            "city": d.get("cityName"),
            "show_time_range": d.get("showTimeRange"),
            "play_time": d.get("playTime") or None,
            "venue": d.get("shopName"),
            "venue_address": d.get("address"),
            "lat": d.get("lat"),
            "lng": d.get("lng"),
            "price_range": d.get("priceRange") or d.get("sellPriceRange"),
            "lowest_price": _clean_price(d.get("lowestPrice") or d.get("lowestSellPrice")),
            "sell_prices": d.get("ticketPriceList"),
            "ticket_status": t_status,
            "status_text": _TICKET_STATUS_LABELS.get(t_status) if isinstance(t_status, int) else None,
            "stock_out": d.get("stockOut"),
            "on_sale_time": sale.get("onSaleTime") or sale.get("onSaleTimeDisplay"),
            "need_real_name": d.get("needRealName"),
            "max_buy_limit_per_order": d.get("maxBuyLimitPerOrder"),
            "score": d.get("score"),
            "intended_num": d.get("intendedNum"),
            "celebrities": celebs or None,
            "tags": tags or None,
            "ticket_notes": notes[:8] or None,
            "summary": _strip_html(d.get("summary") or d.get("detail"), max_len=600),
            "poster_url": d.get("posterUrl"),
            "url": f"https://show.maoyan.com/qqw#/detail/{d.get('performanceId')}",
        }
    except NotFoundError:
        raise
    except MaoyanError:
        # Fallback to yanchu host if show.maoyan.com fails
        data = client.get_json(
            f"{YANHU_BASE}/my/odea/project/detail",
            base="yanchu",
            params={
                "buyInstructionType": "1", "supportNewPromotion": "true",
                "projectId": item_id, "detailType": "1",
                "clientPlatform": "3", "sellChannel": "1", "cityId": str(city_id),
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
    """One ticket tier, from authenticated yanchu preselect/on-sale ticketsVO."""
    price = t.get("ticketPriceVO") or {}
    limit = t.get("ticketBuyLimitVO") or {}
    return {
        "ticket_id": t.get("ticketId"),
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


def _normalize_public_ticket(t: dict) -> dict:
    """One ticket tier from public show.maoyan.com/maoyansh/myshow/ajax/v2/show/{id}/tickets."""
    stockable = t.get("stockable")
    return {
        "ticket_id": t.get("showTicketClassId") or t.get("ticketClassId"),
        "name": t.get("ticketName") or t.get("description") or None,
        "description": t.get("description") or None,
        "ticket_level": t.get("ticketLevel") or None,
        "color": t.get("rgb"),
        "face_price": _clean_price(t.get("ticketPrice")),
        "sell_price": _clean_price(t.get("sellPrice") or t.get("ticketPrice")),
        "set_number": t.get("setNumber"),
        "stockable": stockable,
        "sold_out": (not stockable) if stockable is not None else None,
    }


def _normalize_show(s: dict, tickets: list[dict] | None = None) -> dict:
    tlist = tickets if tickets is not None else []
    has_avail = (
        any(t.get("stockable") is True or t.get("sold_out") is False for t in tlist)
        if tlist
        else s.get("hasInventory")
    )
    return {
        "show_id": s.get("showId"),
        "show_name": s.get("showName") or s.get("name"),
        "date": s.get("startTimeDateFormatted"),
        "weekday": s.get("startTimeWeekFormatted"),
        "time": s.get("startTimeTimeFormatted"),
        "start_time_ms": s.get("startTime"),
        "end_time_ms": s.get("endTime"),
        "has_available_tickets": has_avail,
        "status": s.get("showStatus"),
        "max_buy_per_order": (s.get("showOrderLimitVO") or {}).get("maxBuyLimitPerOrder"),
        "tickets": tlist,
    }


def _public_performance_tickets(
    client: MaoyanClient,
    item_id: str,
    city_id: int,
    *,
    date: str | None = None,
    max_shows: int = 8,
) -> dict | None:
    """Fetch shows & per-show ticket tiers from show.maoyan.com WITHOUT login."""
    data = client.get_json(
        f"{SHOW_BASE}/maoyansh/myshow/ajax/performance/{item_id}/shows",
        base="show",
        params={"sellChannel": "13", "cityId": str(city_id)},
    )
    shows = data.get("data") or []
    if not shows:
        return None

    all_dates = sorted({s.get("startTimeDateFormatted") for s in shows if s.get("startTimeDateFormatted")})
    filtered = [
        s for s in shows
        if not date or s.get("startTimeDateFormatted") == date
    ]
    selected = filtered[: max(1, min(max_shows, 20))]

    out_shows: list[dict] = []
    for s in selected:
        sid = s.get("showId")
        tiers: list[dict] = []
        if sid:
            try:
                tdata = client.get_json(
                    f"{SHOW_BASE}/maoyansh/myshow/ajax/v2/show/{sid}/tickets",
                    base="show",
                    params={"sellChannel": "13", "cityId": str(city_id)},
                )
                tiers = [_normalize_public_ticket(t) for t in (tdata.get("data") or [])]
            except MaoyanError:
                tiers = []
        out_shows.append(_normalize_show(s, tiers))

    result = {
        "ok": True,
        "item_id": str(item_id),
        "api_mode": "public_show_api",
        "login_used": False,
        "date_filter": date,
        "total_shows": len(shows),
        "matched_shows": len(filtered),
        "all_show_dates": all_dates,
        "shows": out_shows,
    }
    if len(filtered) > len(selected):
        result["note"] = (
            f"共匹配 {len(filtered)} 个场次，本次已返回前 {len(selected)} 场的详细票档；"
            "传入 date (YYYY-MM-DD) 可精确查看指定日期的场次与票档。"
        )
    return result


def _preselect_tickets(client: MaoyanClient, item_id: str, show_id, city_id: int, token: str) -> list[dict]:
    data = client.get_json(
        f"{YANHU_BASE}/my/odea/show/tickets/preselect",
        base="yanchu",
        params={"projectId": item_id, "showId": show_id,
                "cityId": city_id, "token": token, "cn_pt": "RN"},
    )
    tiers = (data.get("data") or {}).get("ticketsVO", [])
    return [_normalize_ticket(t) for t in tiers if t.get("shouldDisplay") is not False]


def _on_sale_shows(client: MaoyanClient, item_id: str, city_id: int, token: str) -> dict:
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
            hint="可先用 get_performance_detail 确认演出状态和开售时间。",
        )
    out = []
    for i, s in enumerate(shows):
        if i:
            time.sleep(1.0)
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
            tiers = []
        out.append(_normalize_show(s, tiers))
    return {
        "project_name": d.get("projectName"),
        "city": d.get("cityName"),
        "venue": d.get("shopName"),
        "shows": out,
    }


def performance_tickets(
    client: MaoyanClient,
    item_id: str,
    city_id: int,
    *,
    date: str | None = None,
    max_shows: int = 8,
    use_auth: bool = False,
) -> dict:
    """Show/session + ticket tiers for a performance.

    Primary path uses ``show.maoyan.com`` public API (NO login required!)
    and returns all show dates, per-show times, ticket tiers, prices,
    descriptions, and stock availability (``stockable``).

    If ``use_auth=True`` (or the public endpoint returns no shows, e.g.
    pre-sale only) and a ``dper`` cookie is imported, uses the authenticated
    ``yanchu`` endpoints for exact numeric ``remaining_stock`` and preselect tiers.
    """
    d_filter = _validate_date(date, "date")

    if not use_auth:
        try:
            pub = _public_performance_tickets(
                client, item_id, city_id, date=d_filter, max_shows=max_shows
            )
            if pub is not None:
                return pub
        except MaoyanError:
            pass

    token = get_token()
    if not token:
        raise AuthRequiredError(
            "该演出公开场次接口暂无数据（可能为预售专场），需要登录后查询。",
            hint="请先用 import_cookie 导入登录后的大众点评 dper Cookie，或先用 get_performance_detail 确认开售时间。",
        )
    # --- authenticated pre-sale path -----------------------------------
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
                hint="可先用 get_performance_detail 确认演出状态和开售时间。",
            )
        out = []
        for i, s in enumerate(shows):
            if d_filter and s.get("startTimeDateFormatted") != d_filter:
                continue
            if i:
                time.sleep(1.0)
            try:
                tiers = _preselect_tickets(client, item_id, s.get("showId"), city_id, token)
            except MaoyanError:
                tiers = []
            out.append(_normalize_show(s, tiers))
        return {"ok": True, "item_id": item_id, "on_sale": False, "login_used": True, "shows": out}
    except MaoyanError as e:
        if "已经开售" not in str(e):
            raise
    # --- authenticated on-sale path ------------------------------------
    result = _on_sale_shows(client, item_id, city_id, token)
    if d_filter:
        result["shows"] = [s for s in result["shows"] if s.get("date") == d_filter]
    return {"ok": True, "item_id": item_id, "on_sale": True, "login_used": True, **result}

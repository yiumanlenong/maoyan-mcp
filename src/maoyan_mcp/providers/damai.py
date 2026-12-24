"""Damai (大麦) provider: performance (演出) read-only queries.

* City list: ``mtop.damai.wireless.area.groupcity`` (v1.2), cached in memory.
* Full city / date-range / fine-grained category listing:
  ``mtop.damai.wireless.search.project.classify`` (v1.0) with ``cityOption=0``
  (server-side city filtering -> ``data.currentCity``), ``dateType=5`` +
  ``startDate``/``endDate`` (server-side exact date filtering), and ``groupId``
  (14 fine-grained categories including 演唱会/音乐节/Livehouse/话剧音乐剧/脱口秀/
  相声/音乐会/舞蹈舞剧/展览/沉浸式演出/儿童亲子/体育/戏曲/演艺旅游).
* Keyword search: uses ``mtop.damai.wireless.search.search`` when Damai login
  cookies are imported; otherwise scans the city-local (and date-filtered)
  classify feed.
* Detail: ``mtop.alibaba.damai.detail.getdetail`` (v1.2), no login required.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date as _date

from ..damai_auth import get_cookies
from ..damai_client import DamaiClient
from ..errors import AuthRequiredError, MaoyanError, NotFoundError, UpstreamError

_DM_CHANNEL = "damai@damaih5_h5"

# Legacy top-level classify categoryId values (0 = 全部).
CATEGORIES: dict[str, int] = {
    "全部": 0, "all": 0,
    "演唱会": 1, "音乐会": 2, "话剧歌剧": 3, "话剧": 3,
    "舞蹈芭蕾": 4, "舞蹈": 4, "曲苑杂坛": 5,
    "体育": 6, "展览休闲": 7, "展览": 7,
}

# Fine-grained Damai CMS groupId categories (from mtop.damai.wireless.search.cms.category.get).
GROUP_CATEGORIES: dict[str, str] = {
    "演唱会": "2394", "concert": "2394",
    "音乐节": "2396",
    "Livehouse": "2395", "livehouse": "2395", "音乐现场": "2395",
    "话剧音乐剧": "2333", "话剧歌剧": "2333", "话剧": "2333", "音乐剧": "2333", "舞台剧": "2333",
    "脱口秀": "2416", "喜剧": "2416",
    "展览": "2370", "展览休闲": "2370", "休闲展览": "2370",
    "相声": "2368",
    "戏曲": "2618", "戏曲艺术": "2618",
    "音乐会": "2346",
    "舞蹈舞剧": "2362", "舞蹈芭蕾": "2362", "舞蹈": "2362", "舞剧": "2362",
    "沉浸式演出": "2360", "沉浸式": "2360",
    "儿童亲子": "2361", "亲子": "2361", "亲子演出": "2361",
    "体育": "2384", "体育赛事": "2384",
    "演艺旅游": "4478", "旅游": "4478",
}

_SORT_MAP: dict[str, int] = {
    "latest": 1, "最新": 1, "热门": 1, "hot": 1,
    "recommend": 3, "推荐": 3,
    "time": 8, "最近开演": 8,
    "default": 10, "综合": 10,
}

_TIME_FILTERS: dict[str, int] = {
    "全部": 0, "all": 0,
    "今天": 1, "today": 1,
    "明天": 2, "tomorrow": 2,
    "本周末": 3, "周末": 3, "weekend": 3,
    "一月内": 4, "本月": 4, "month": 4,
}

# Built-in fallback for common cities (supplemented live by area.groupcity v1.2).
_FALLBACK_CITIES: dict[str, str] = {
    "北京": "852", "上海": "872", "广州": "893", "深圳": "906",
    "杭州": "1580", "成都": "1377", "南京": "1038", "武汉": "586",
    "西安": "3250", "重庆": "200", "天津": "1209", "苏州": "1087",
    "佛山": "923", "东莞": "917", "长沙": "702", "厦门": "1126",
    "郑州": "2148", "青岛": "1465", "宁波": "1621", "合肥": "2495",
    "沈阳": "1685", "大连": "1703", "昆明": "2648", "哈尔滨": "1847",
    "福州": "1110", "济南": "1450", "南昌": "2722", "太原": "2984",
    "贵阳": "201", "无锡": "1047", "珠海": "908", "石家庄": "137",
    "中国香港": "848", "香港": "848", "中国澳门": "849", "澳门": "849",
}

_city_cache: dict[str, object] = {"at": 0.0, "by_name": {}, "by_id": {}}
_CITY_CACHE_TTL = 24 * 3600


def available_categories() -> list[str]:
    return [
        "全部", "演唱会", "音乐节", "Livehouse", "话剧音乐剧", "脱口秀",
        "展览", "相声", "戏曲", "音乐会", "舞蹈舞剧", "沉浸式演出",
        "儿童亲子", "体育", "演艺旅游", "曲苑杂坛",
    ]


def _refresh_cities(client: DamaiClient) -> tuple[dict[str, str], dict[str, str]]:
    now = time.time()
    if now - float(_city_cache["at"]) < _CITY_CACHE_TTL and _city_cache["by_name"]:
        return _city_cache["by_name"], _city_cache["by_id"]  # type: ignore[return-value]
    by_name: dict[str, str] = dict(_FALLBACK_CITIES)
    by_id: dict[str, str] = {v: k for k, v in _FALLBACK_CITIES.items()}
    try:
        res = client.mtop("mtop.damai.wireless.area.groupcity", "1.2", {"dmChannel": _DM_CHANNEL})
        groups = (res.get("data") or {}).get("groups") or []
        for g in groups:
            for site in g.get("sites") or []:
                cid = str(site.get("cityId") or "").strip()
                cname = str(site.get("cityName") or "").strip()
                if cid and cname:
                    by_name[cname] = cid
                    by_id[cid] = cname
    except Exception:
        pass
    _city_cache["at"] = now
    _city_cache["by_name"] = by_name
    _city_cache["by_id"] = by_id
    return by_name, by_id


def resolve_damai_city(client: DamaiClient, city: str | int | None) -> tuple[str, str]:
    """Resolve city name or id to ``(city_id, display_name)``.

    ``None`` / ``""`` / ``"全国"`` / ``"0"`` resolves to ``("0", "全国")``.
    """
    if city is None:
        return "0", "全国"
    text = str(city).strip()
    if not text or text in ("全国", "0", "全部"):
        return "0", "全国"
    by_name, by_id = _refresh_cities(client)
    if text.isdigit():
        return text, by_id.get(text, text)
    clean = text.rstrip("市")
    if text in by_name:
        return by_name[text], text
    if clean in by_name:
        return by_name[clean], clean
    matches = [(name, cid) for name, cid in by_name.items() if clean in name or name in clean]
    if matches:
        matches.sort(key=lambda kv: -len(kv[0]))
        return matches[0][1], matches[0][0]
    raise NotFoundError(
        f"大麦找不到城市：{text}",
        hint="请传入城市名（如“北京”“深圳”“上海”）或“全国”。",
    )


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


def _resolve_category(category) -> tuple[int, str | None]:
    """Return ``(categoryId, groupId)`` for Damai classify."""
    if category is None:
        return 0, None
    if isinstance(category, int):
        return category, None
    text = str(category).strip()
    if not text or text in ("全部", "all", "0"):
        return 0, None
    if text.isdigit():
        # Small ints (1..7) are legacy categoryIds; larger ints are groupIds.
        val = int(text)
        return (val, None) if val < 100 else (0, text)
    if text in GROUP_CATEGORIES:
        return 0, GROUP_CATEGORIES[text]
    low = text.lower()
    if low in GROUP_CATEGORIES:
        return 0, GROUP_CATEGORIES[low]
    if text in CATEGORIES:
        return CATEGORIES[text], None
    for k, v in GROUP_CATEGORIES.items():
        if text in k or k in text:
            return 0, v
    return 0, None


def _resolve_sort(sort: str | int | None) -> int:
    if sort is None:
        return 3
    if isinstance(sort, int):
        return sort
    s = str(sort).strip()
    if s.isdigit():
        return int(s)
    return _SORT_MAP.get(s, _SORT_MAP.get(s.lower(), 3))


def _resolve_time_filter(tf: str | int | None) -> int:
    if tf is None:
        return 0
    if isinstance(tf, int):
        return tf
    s = str(tf).strip()
    if s.isdigit():
        return int(s)
    return _TIME_FILTERS.get(s, _TIME_FILTERS.get(s.lower(), 0))


def _norm_item(it: dict) -> dict:
    promos = [
        p.get("tag") or p.get("shortTag")
        for p in (it.get("marketPromotionTags") or [])
        if isinstance(p, dict) and (p.get("tag") or p.get("shortTag"))
    ]
    return {
        "id": it.get("id"),
        "name": it.get("name"),
        "category": it.get("categoryName"),
        "guide_category": it.get("guideCategoryName"),
        "sub_category": it.get("guideSubCategoryName") or None,
        "performers": it.get("actores") or None,
        "city": it.get("venueCity") or it.get("cityName"),
        "city_id": it.get("cityId"),
        "venue": it.get("venueName"),
        "venue_id": it.get("venueId"),
        "show_time": it.get("showTime"),
        "nearest_perform_time_ms": it.get("nearestPerformTime"),
        "last_perform_time_ms": it.get("lastPerformTime"),
        "price_str": it.get("priceStr") or it.get("formattedPriceStr"),
        "price_low": _clean_price(it.get("priceLow")),
        "score": it.get("itemScore") or None,
        "discount_rate": it.get("discountRate") or None,
        "promo_tags": promos or None,
        "status": (it.get("showStatus") or {}).get("desc"),
        "poster_url": it.get("verticalPic"),
        "url": f"https://detail.damai.cn/item.htm?id={it.get('id')}",
    }


def _classify_request(
    client: DamaiClient,
    *,
    city_id: str,
    category_id: int = 0,
    group_id: str | None = None,
    date_type: int = 0,
    start_date: str | None = None,
    end_date: str | None = None,
    sort_type: int = 3,
    page: int = 1,
    size: int = 20,
) -> tuple[list[dict], int | None]:
    """One page of Damai classify (server-side city, date, category, sort)."""
    is_national = (city_id == "0")
    data: dict[str, object] = {
        "currentCityId": city_id,
        "cityId": city_id,
        "cityOption": 1 if is_national else 0,
        "pageIndex": page,
        "pageSize": size,
        "sortType": sort_type,
        "categoryId": category_id,
        "returnItemOption": 4,
        "dateType": date_type,
        "dmChannel": _DM_CHANNEL,
    }
    if group_id:
        data["groupId"] = group_id
    if date_type == 5 and start_date:
        data["startDate"] = start_date
        data["endDate"] = end_date or start_date
    payload = client.mtop("mtop.damai.wireless.search.project.classify", "1.0", data)
    d = payload.get("data") or {}
    if is_national:
        items = d.get("nearByCity") or []
    else:
        items = d.get("currentCity") or []
    total = d.get("total")
    return items, total


def list_performances(
    client: DamaiClient,
    *,
    city: str | int | None = "北京",
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    time_filter: str | int | None = None,
    category: str | int | None = None,
    sort: str | int = "recommend",
    page: int = 1,
    limit: int = 20,
) -> dict:
    """Browse Damai performances by city, date / date range, category, and sort.

    No keyword and no login required. Server-side filtering via ``currentCity``.
    """
    d_single = _validate_date(date, "date")
    sd = _validate_date(start_date, "start_date") or d_single
    ed = _validate_date(end_date, "end_date") or d_single or sd
    if sd and ed and ed < sd:
        raise MaoyanError(f"end_date（{ed}）不能早于 start_date（{sd}）")

    city_id, city_label = resolve_damai_city(client, city)
    cat_id, group_id = _resolve_category(category)
    sort_type = _resolve_sort(sort)
    date_type = 5 if sd else _resolve_time_filter(time_filter)
    page = max(1, page)
    limit = max(1, min(limit, 50))

    raw_items, total = _classify_request(
        client,
        city_id=city_id,
        category_id=cat_id,
        group_id=group_id,
        date_type=date_type,
        start_date=sd,
        end_date=ed,
        sort_type=sort_type,
        page=page,
        size=limit,
    )
    items = [_norm_item(it) for it in raw_items]
    has_more = (
        (page * limit < total) if isinstance(total, int)
        else (len(items) >= limit)
    )
    return {
        "city": city_label,
        "city_id": city_id,
        "total": total if isinstance(total, int) else len(items),
        "page": page,
        "page_size": limit,
        "has_more": has_more,
        "filters": {
            "category": category or "全部",
            "category_id": cat_id,
            "group_id": group_id,
            "start_date": sd,
            "end_date": ed,
            "date_type": date_type,
            "sort_type": sort_type,
        },
        "items": items,
    }


def hot_performances(
    client: DamaiClient,
    city: str | int | None = None,
    category=None,
    limit: int = 20,
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict]:
    """Hot performances in a city (or nationwide if city is None), with optional date filter."""
    res = list_performances(
        client,
        city=city,
        date=date,
        start_date=start_date,
        end_date=end_date,
        category=category,
        sort="recommend",
        page=1,
        limit=limit,
    )
    return res["items"]


def search_performances(
    client: DamaiClient,
    keyword: str,
    city: str | int | None = None,
    category=None,
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 20,
    max_pages: int = 10,
) -> list[dict]:
    """Search Damai performances.

    * If Damai login cookies are configured and no date filter is set, tries
      ``mtop.damai.wireless.search.search`` (true server-side keyword search).
    * Otherwise scans the city-local (and date/category-filtered) classify feed
      (up to ``max_pages`` x 30 = 300 city-local items).
    """
    kw = (keyword or "").strip()
    d_single = _validate_date(date, "date")
    sd = _validate_date(start_date, "start_date") or d_single
    ed = _validate_date(end_date, "end_date") or d_single or sd
    city_id, _ = resolve_damai_city(client, city)
    limit = max(1, min(limit, 50))

    if not kw:
        return list_performances(
            client, city=city, start_date=sd, end_date=ed, category=category, limit=limit
        )["items"]

    # Try authenticated server-side search if cookies are present
    cookies = get_cookies()
    if cookies and not sd and category is None:
        try:
            payload = client.mtop(
                "mtop.damai.wireless.search.search",
                "1.0",
                {
                    "keyword": kw,
                    "channel": "10001",
                    "returnItemOption": 4,
                    "cityId": city_id,
                    "pageIndex": 1,
                    "pageSize": limit,
                    "sortType": 3,
                    "dmChannel": _DM_CHANNEL,
                },
                login_cookies=cookies,
            )
            projs = (payload.get("data") or {}).get("projectInfo") or []
            if projs:
                return [_norm_item(it) for it in projs[:limit]]
        except MaoyanError:
            pass

    cat_id, group_id = _resolve_category(category)
    date_type = 5 if sd else 0
    found: list[dict] = []
    kw_low = kw.lower()
    for page in range(1, max_pages + 1):
        items, total = _classify_request(
            client,
            city_id=city_id,
            category_id=cat_id,
            group_id=group_id,
            date_type=date_type,
            start_date=sd,
            end_date=ed,
            sort_type=3,
            page=page,
            size=30,
        )
        if not items:
            break
        for it in items:
            hay = " ".join([
                it.get("name") or "",
                it.get("actores") or "",
                it.get("venueName") or "",
                it.get("categoryName") or "",
                it.get("guideSubCategoryName") or "",
            ]).lower()
            if kw_low not in hay:
                continue
            found.append(_norm_item(it))
            if len(found) >= limit:
                return found
        if isinstance(total, int) and page * 30 >= total:
            break
    return found


def performance_detail(client: DamaiClient, item_id: str) -> dict:
    """Performance detail — works without login via the mtop H5 API."""
    payload = client.mtop(
        "mtop.alibaba.damai.detail.getdetail", "1.2",
        {"itemId": str(item_id), "platform": "8", "comboChannel": "2",
         "dmChannel": _DM_CHANNEL},
        extra_params={"forceAntiCreep": "true", "AntiCreep": "true",
                      "useH5": "true"},
    )
    result = json.loads((payload.get("data") or {}).get("result", "{}"))
    mid = (result.get("detailViewComponentMap") or {}).get("item") or {}
    base = (mid.get("staticData") or {}).get("itemBase") or {}
    if not base.get("itemId"):
        raise NotFoundError(f"找不到演出：{item_id}")
    venue = (mid.get("staticData") or {}).get("venue") or {}
    inner = mid.get("item") or {}
    artists = [
        a.get("artistName")
        for a in ((mid.get("dynamicExtData") or {}).get("artists") or [])
        if a.get("artistName")
    ]
    tours = [
        {"item_id": t.get("itemId"), "city": t.get("cityName"),
         "show_time": t.get("showTime")}
        for t in ((mid.get("staticData") or {}).get("tourProjects") or [])
    ]
    notes = [
        n.get("tagName")
        for n in (base.get("serviceNotes") or [])
        if n.get("tagName")
    ]
    return {
        "id": base.get("itemId"),
        "name": base.get("itemName"),
        "category_id": base.get("categoryId"),
        "city": base.get("cityName"),
        "show_time": base.get("showTime"),
        "show_duration": base.get("showDuration"),
        "venue": venue.get("venueName"),
        "venue_address": venue.get("venueAddr"),
        "venue_city": venue.get("venueCityName"),
        "longitude": venue.get("lng"),
        "latitude": venue.get("lat"),
        "price_range": inner.get("priceRange"),
        "sell_start_time": inner.get("sellStartTimeStr"),
        "buy_status": inner.get("buyBtnText"),
        "artists": artists,
        "service_notes": notes,
        "tour_projects": tours,
        "poster_url": base.get("itemPic"),
        "url": f"https://detail.damai.cn/item.htm?id={base.get('itemId')}",
    }


def _subpage_tickets(client: DamaiClient, item_id: str, show_id: str,
                     cookies: dict[str, str]) -> list[dict]:
    payload = client.mtop(
        "mtop.alibaba.detail.subpage.getdetail", "2.0",
        {"itemId": str(item_id), "bizCode": "ali.china.damai",
         "scenario": "itemsku",
         "exParams": json.dumps(
             {"dataType": 2, "dataId": str(show_id), "privilegeActId": ""},
             separators=(",", ":")),
         "platform": "8", "comboChannel": "2", "dmChannel": _DM_CHANNEL},
        login_cookies=cookies,
    )
    result = json.loads((payload.get("data") or {}).get("result", "{}"))
    tiers = []
    for seat in ((result.get("perform") or {}).get("skuList") or []):
        tiers.append({
            "ticket_id": seat.get("skuId"),
            "name": seat.get("priceName") or None,
            "face_price": _clean_price(seat.get("price")),
            "sell_price": _clean_price(seat.get("sellPrice") or seat.get("price")),
            "remaining_stock": seat.get("stock") if seat.get("stock") is not None else None,
            "salable": seat.get("skuSalable") != "false",
            "sold_out": seat.get("skuSalable") == "false",
        })
    return tiers


def performance_tickets(client: DamaiClient, item_id: str) -> dict:
    """Sessions + ticket tiers for a Damai performance."""
    detail = performance_detail(client, item_id)
    payload = client.mtop(
        "mtop.alibaba.damai.detail.getdetail", "1.2",
        {"itemId": str(item_id), "platform": "8", "comboChannel": "2",
         "dmChannel": _DM_CHANNEL},
        extra_params={"forceAntiCreep": "true", "AntiCreep": "true",
                      "useH5": "true"},
    )
    result = json.loads((payload.get("data") or {}).get("result", "{}"))
    mid = (result.get("detailViewComponentMap") or {}).get("item") or {}
    inner = mid.get("item") or {}
    bases = inner.get("performBases") or []
    if not bases:
        logged_in = bool(get_cookies())
        return {
            "ok": True,
            "item_id": str(item_id),
            "name": detail["name"],
            "city": detail["city"],
            "venue": detail["venue"],
            "show_time": detail["show_time"],
            "price_range": detail["price_range"],
            "sessions_available": False,
            "shows": [],
            "note": (
                "大麦公开的 H5 详情接口目前不返回场次列表（performBases 为空），"
                + ("已登录，但仍无场次可查；" if logged_in else "且按场次查票档需要登录后的淘宝 Cookie（cookie2 + tb_token_）；")
                + "本次返回演出的时间范围与票价区间。如需逐场票档与有票状态，可在猫眼侧搜索同名演出并调 get_performance_tickets（猫眼现已免登录可查）。"
            ),
        }
    session = get_cookies()
    if not session:
        raise AuthRequiredError(
            "查询场次票档需要登录大麦。",
            hint="请先用 damai_import_cookie 导入浏览器里 .damai.cn 的登录 Cookie（cookie2、tb_token_ 等）。",
        )
    shows = []
    for base in bases:
        for perform in base.get("performs") or []:
            show_id = perform.get("performId")
            try:
                tiers = _subpage_tickets(client, item_id, show_id, session)
            except MaoyanError:
                tiers = []
            shows.append({
                "show_id": show_id,
                "show_name": perform.get("performName"),
                "tickets": tiers,
            })
    return {
        "ok": True,
        "item_id": str(item_id),
        "name": detail["name"],
        "city": detail["city"],
        "venue": detail["venue"],
        "show_time": detail["show_time"],
        "price_range": detail["price_range"],
        "sessions_available": True,
        "shows": shows,
    }

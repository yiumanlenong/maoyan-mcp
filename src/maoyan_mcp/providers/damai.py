"""Damai (大麦) provider: performance (演出) read-only queries.

Endpoints verified live on 2026-12-03 (see NOTES.md for the full table).
Everything here works WITHOUT login, except per-session ticket tiers
(see ``performance_tickets``).

How Damai works, in brief:
* List/search go through the H5 mtop gateway
  (``mtop.damai.wireless.search.project.classify``). It returns a
  *national* hot feed — the ``currentCityId`` parameter is ignored by
  the server — so city filtering is done locally on ``venueCity``,
  exactly like Maoyan's hot list. There is no public mtop keyword
  search API (candidate names answer ``FAIL_SYS_API_NOT_FOUNDED``) and
  ``search.damai.cn`` answers with Alibaba's anti-bot page from this
  network, so keyword search filters the same feed locally.
* Detail goes through ``mtop.alibaba.damai.detail.getdetail`` (1.2).
* Per-session ticket tiers need the subpage API
  (``mtop.alibaba.detail.subpage.getdetail``), which is login-gated
  (``FAIL_SYS_USER_VALIDATE`` without the Taobao login cookies —
  ``cookie2`` + ``tb_token_``/``_tb_token_``; there is NO ``SESSION``
  cookie in a current Damai login, verified 2026-12-03) — and the
  public H5 detail response currently returns an empty ``performBases``
  list, so there is no session id to query with at all. See
  ``performance_tickets``: it reports this honestly instead of
  inventing sessions.

Damai has no movie showtimes — do not add movie tools for Damai.
"""

from __future__ import annotations

import json

from ..damai_auth import get_cookies
from ..damai_client import DamaiClient
from ..errors import AuthRequiredError, MaoyanError, NotFoundError, UpstreamError

_DM_CHANNEL = "damai@damaih5_h5"

# classify categoryId values, verified 2026-12-03 (0 = 全部).
CATEGORIES: dict[str, int] = {
    "演唱会": 1, "音乐会": 2, "话剧歌剧": 3, "话剧": 3,
    "舞蹈芭蕾": 4, "舞蹈": 4, "曲苑杂坛": 5, "脱口秀": 5,
    "体育": 6, "展览休闲": 7, "展览": 7,
}


def _clean_price(value) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _city_match(venue_city: str | None, city: str | None) -> bool:
    if not city:
        return True
    want = city.strip().rstrip("市")
    got = (venue_city or "").strip().rstrip("市")
    return want in got or got in want


def _norm_item(it: dict) -> dict:
    return {
        "id": it.get("id"),
        "name": it.get("name"),
        "category": it.get("categoryName"),
        "guide_category": it.get("guideCategoryName"),
        "performers": it.get("actores") or None,
        "city": it.get("venueCity"),
        "city_id": it.get("cityId"),
        "venue": it.get("venueName"),
        "venue_id": it.get("venueId"),
        "show_time": it.get("showTime"),
        "nearest_perform_time_ms": it.get("nearestPerformTime"),
        "last_perform_time_ms": it.get("lastPerformTime"),
        "price_str": it.get("priceStr"),
        "price_low": _clean_price(it.get("priceLow")),
        "status": (it.get("showStatus") or {}).get("desc"),
        "poster_url": it.get("verticalPic"),
        "url": f"https://detail.damai.cn/item.htm?id={it.get('id')}",
    }


def _classify_page(
    client: DamaiClient, category_id: int, page: int, size: int = 30
) -> list[dict]:
    """One page of the national classify feed."""
    data = {
        "currentCityId": "0", "cityOption": 1, "pageIndex": page,
        "pageSize": size, "sortType": 3, "categoryId": category_id,
        "returnItemOption": 4, "dateType": 0, "dmChannel": _DM_CHANNEL,
    }
    payload = client.mtop(
        "mtop.damai.wireless.search.project.classify", "1.0", data
    )
    return (payload.get("data") or {}).get("nearByCity") or []


def _category_id(category) -> int:
    if category is None:
        return 0
    if isinstance(category, int):
        return category
    text = str(category).strip()
    if text.isdigit():
        return int(text)
    return CATEGORIES.get(text, 0)


def hot_performances(
    client: DamaiClient,
    city: str | None = None,
    category=None,
    limit: int = 20,
    max_pages: int = 5,
) -> list[dict]:
    """Hot performances, optionally filtered to one city (local filter).

    The classify feed is national and popularity-sorted, so a city
    filter scans up to ``max_pages`` pages (150 items) and may still
    return few items for smaller cities — that is the feed's coverage,
    not a bug. Returns items in feed order.
    """
    cat_id = _category_id(category)
    found: list[dict] = []
    for page in range(1, max_pages + 1):
        items = _classify_page(client, cat_id, page)
        if not items:
            break
        for it in items:
            if not _city_match(it.get("venueCity"), city):
                continue
            found.append(_norm_item(it))
            if len(found) >= limit:
                return found
    return found


def search_performances(
    client: DamaiClient,
    keyword: str,
    city: str | None = None,
    category=None,
    limit: int = 20,
    max_pages: int = 5,
) -> list[dict]:
    """Search performances by filtering the classify feed.

    Damai exposes no public keyword-search endpoint that works from
    here (mtop search API names do not exist; search.damai.cn is
    anti-bot guarded), so this scans the feed and matches the keyword
    against name / performer / venue, exactly like Maoyan's
    ``search_performances``. For a specific show, use
    ``performance_detail`` by id.
    """
    cat_id = _category_id(category)
    kw = keyword.strip()
    found: list[dict] = []
    for page in range(1, max_pages + 1):
        items = _classify_page(client, cat_id, page)
        if not items:
            break
        for it in items:
            if not _city_match(it.get("venueCity"), city):
                continue
            hay = "".join([
                it.get("name") or "",
                it.get("actores") or "",
                it.get("venueName") or "",
            ])
            if kw and kw not in hay:
                continue
            found.append(_norm_item(it))
            if len(found) >= limit:
                return found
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
    """Ticket tiers for one session (login-gated subpage API)."""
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
    """Sessions + ticket tiers for a performance.

    Honest limitation (verified 2026-12-03): the public H5 detail
    endpoint returns an empty ``performBases`` list for every project
    tested, so there is no session id to query tiers with — and the
    subpage tiers API is login-gated anyway
    (``FAIL_SYS_USER_VALIDATE`` without the Taobao login cookies
    ``cookie2`` + ``tb_token_``/``_tb_token_``). This
    tool therefore returns the detail's show time and price range with
    ``sessions_available: false`` and a note, instead of inventing
    sessions. If Damai ever returns ``performBases`` again, the code
    below queries per-session tiers (with the stored login cookies,
    or an explicit auth error without them).
    """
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
                + ("已登录，但仍无场次可查；" if logged_in else "且按场次查票档的接口需要登录后的淘宝登录 Cookie（cookie2 + tb_token_），请先用 damai_import_cookie 导入登录后的 Cookie；")
                + "因此本次只返回了演出的时间范围与票价区间，没有编造场次。等大麦恢复返回场次列表后再试。"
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

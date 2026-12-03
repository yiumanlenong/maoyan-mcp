"""City resolution for Maoyan.

Maoyan movie APIs and the performance (演出) APIs both identify a city by
the same numeric id (``ci`` / ``cityId``), e.g. 北京 1, 上海 10, 广州 20,
深圳 30, 东莞 91, 惠州 281.

The full list is fetched live from Maoyan's own city list
(``https://m.maoyan.com/dianying/cities.json``) and cached in memory; a small
built-in fallback table covers the common cities if that request fails.
"""

from __future__ import annotations

import time

from .client import MaoyanClient
from .errors import NotFoundError

CITY_LIST_URL = "https://m.maoyan.com/dianying/cities.json"

# Fallback for the cities users ask about most, verified 2026-12-03.
FALLBACK_CITIES: dict[str, int] = {
    "北京": 1,
    "上海": 10,
    "广州": 20,
    "深圳": 30,
    "天津": 40,
    "杭州": 50,
    "南京": 55,
    "成都": 59,
    "武汉": 57,
    "西安": 42,
    "重庆": 45,
    "苏州": 80,
    "东莞": 91,
    "佛山": 92,
    "珠海": 108,
    "中山": 113,
    "汕头": 117,
    "惠州": 281,
    "江门": 277,
}

_cache: dict[str, object] = {"at": 0.0, "by_name": {}}
_CACHE_TTL = 24 * 3600


def _refresh(client: MaoyanClient) -> dict[str, int]:
    now = time.time()
    if now - float(_cache["at"]) < _CACHE_TTL and _cache["by_name"]:
        return _cache["by_name"]  # type: ignore[return-value]
    by_name: dict[str, int] = dict(FALLBACK_CITIES)
    try:
        data = client.get_json(CITY_LIST_URL, base="movie")
        for item in data.get("cts", []):
            by_name[item["nm"]] = int(item["id"])
    except Exception:
        # Live list failed: fall back to the built-in table.
        pass
    _cache["at"] = now
    _cache["by_name"] = by_name
    return by_name


def resolve_city(client: MaoyanClient, city: str | int) -> int:
    """Resolve a city name (e.g. ``"深圳"``) or id (e.g. ``30``) to a numeric id."""
    if isinstance(city, int):
        return city
    text = str(city).strip()
    if text.isdigit():
        return int(text)
    by_name = _refresh(client)
    if text in by_name:
        return by_name[text]
    # Substring match, e.g. "深圳市" -> 深圳; longest match wins.
    matches = [(name, cid) for name, cid in by_name.items() if name in text or text in name]
    if matches:
        matches.sort(key=lambda kv: -len(kv[0]))
        return matches[0][1]
    raise NotFoundError(
        f"找不到城市：{text}",
        hint="请传入城市名（如“深圳”）或猫眼城市编号（如 30）。",
    )


def city_name(client: MaoyanClient, city_id: int) -> str | None:
    by_name = _refresh(client)
    for name, cid in by_name.items():
        if cid == city_id:
            return name
    return None

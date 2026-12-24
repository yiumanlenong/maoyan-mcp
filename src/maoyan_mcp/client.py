"""HTTP client for Maoyan's public web endpoints.

Three hosts are used:

* ``m.maoyan.com`` — movie APIs (``/ajax/*``), no login, mobile User-Agent.
* ``show.maoyan.com`` — public performance (演出) catalog, search, detail,
  shows and ticket tiers (``/maoyansh/myshow/ajax/*``), no login, mobile UA.
* ``yanchu.maoyan.com`` — hot-list & authenticated performance ticket APIs
  (``/my/odea/*``), desktop/Chrome UA.

Requests are kept at an ordinary-use rate (minimum ~0.4 s between calls)
and guarded by a lock so concurrent HTTP MCP tool calls stay thread-safe.
"""

from __future__ import annotations

import os
import ssl
import threading
import time

import httpx

from .errors import AuthRequiredError, UpstreamError

MOVIE_BASE = "https://m.maoyan.com"
SHOW_BASE = "https://show.maoyan.com"
YANHU_BASE = "https://yanchu.maoyan.com"
USERCENTER_BASE = "https://usercenter-inf.maoyan.com"

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)
DESKTOP_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36"
)
H5_REFERER = "https://h5.dianping.com/"
H5_ORIGIN = "https://h5.dianping.com"

# Minimum gap between requests: stay at ordinary browsing rate.
MIN_INTERVAL = 0.4


class MaoyanClient:
    def __init__(self) -> None:
        proxy = (
            os.environ.get("https_proxy")
            or os.environ.get("HTTPS_PROXY")
            or os.environ.get("http_proxy")
            or os.environ.get("HTTP_PROXY")
        )
        self._http = httpx.Client(
            timeout=15.0,
            follow_redirects=True,
            trust_env=False,
            proxy=proxy,
            verify=ssl.create_default_context(),
        )
        self._lock = threading.Lock()
        self._last_at = 0.0

    def _throttle(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = MIN_INTERVAL - (now - self._last_at)
            if wait > 0:
                time.sleep(wait)
            self._last_at = time.monotonic()

    @staticmethod
    def _headers_for_base(base: str) -> dict[str, str]:
        if base == "yanchu":
            return {"User-Agent": DESKTOP_UA, "Accept-Encoding": "gzip"}
        if base == "show":
            return {
                "User-Agent": MOBILE_UA,
                "Referer": "https://show.maoyan.com/",
                "Accept": "application/json, text/plain, */*",
            }
        return {"User-Agent": MOBILE_UA, "Referer": "https://m.maoyan.com/"}

    def get_json(
        self,
        url: str,
        *,
        base: str = "movie",
        params: dict | None = None,
        token: str | None = None,
    ) -> dict:
        """GET ``url`` (absolute) and return the parsed JSON body."""
        self._throttle()
        headers = self._headers_for_base(base)
        if token:
            params = {**(params or {}), "token": token}
        resp = self._http.get(url, params=params, headers=headers)
        return self._parse(resp, url)

    def post_form_json(
        self,
        url: str,
        *,
        data: dict | None = None,
        params: dict | None = None,
        base: str = "movie",
    ) -> dict:
        """POST form-encoded ``data`` to ``url`` and return parsed JSON."""
        self._throttle()
        headers = self._headers_for_base(base)
        headers["Accept"] = "application/json, text/plain, */*"
        resp = self._http.post(url, params=params, data=data, headers=headers)
        return self._parse(resp, url)

    def request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        json_body: dict | None = None,
        cookie: str | None = None,
    ) -> dict:
        """A request to the H5 ticket/show endpoints (authenticated)."""
        self._throttle()
        headers = {
            "User-Agent": CHROME_UA,
            "Accept": "application/json, text/plain, */*",
            "Referer": H5_REFERER,
            "Origin": H5_ORIGIN,
        }
        if cookie:
            headers["Cookie"] = f"dper={cookie}"
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        resp = self._http.request(
            method, url, params=params, json=json_body, headers=headers
        )
        return self._parse(resp, url)

    @staticmethod
    def _parse(resp: httpx.Response, url: str) -> dict:
        if resp.status_code in (403, 429):
            raise UpstreamError(
                f"猫眼拒绝了请求（HTTP {resp.status_code}）",
                hint="可能触发了限频，请降低查询频率，几分钟后再试。",
            )
        if resp.status_code == 404:
            raise UpstreamError(f"猫眼接口不存在（HTTP 404）：{url}")
        if not resp.is_success:
            raise UpstreamError(f"猫眼返回 HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError:
            raise UpstreamError("猫眼返回的不是 JSON（接口可能已变更）")
        if isinstance(data, dict) and data.get("success") is False:
            err = data.get("error") or {}
            code = err.get("code")
            if code == 403:
                raise AuthRequiredError(err.get("message") or "请先登录")
            raise UpstreamError(err.get("message") or data.get("msg") or "猫眼返回业务错误")
        if not isinstance(data, dict):
            raise UpstreamError("猫眼返回了意外的结构")
        return data

    def close(self) -> None:
        self._http.close()

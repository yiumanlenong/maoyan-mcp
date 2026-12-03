"""HTTP client for Maoyan's public web endpoints.

Two hosts are used, both verified 2026-12-03 (see NOTES.md):

* ``m.maoyan.com`` — movie APIs (``/ajax/*``), no login, mobile User-Agent.
* ``yanchu.maoyan.com`` — performance (演出) APIs, no login for the hot
  list and project detail, desktop User-Agent. The ticket/show endpoints
  on this host require a logged-in ``dper`` token.

Requests are kept at an ordinary-use rate (minimum ~0.4 s between calls)
and the client never sends credentials unless a tool explicitly needs them.
"""

from __future__ import annotations

import os
import ssl
import time

import httpx

from .errors import AuthRequiredError, UpstreamError

MOVIE_BASE = "https://m.maoyan.com"
YANHU_BASE = "https://yanchu.maoyan.com"
USERCENTER_BASE = "https://usercenter-inf.maoyan.com"

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)
DESKTOP_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
# Full desktop Chrome UA, used for the H5 (dianping) endpoints: the
# ticket/show APIs reject the bare DESKTOP_UA above.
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
        # Do NOT let httpx parse the environment's NO_PROXY list: bracketed
        # IPv6 entries (e.g. "[::1]") make it raise InvalidURL. Pass the
        # egress proxy explicitly instead (value taken from the environment,
        # never logged or stored).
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
            # Use the OS default TLS context (which honours SSL_CERT_FILE /
            # the egress CA bundle) instead of httpx's bundled certifi store.
            verify=ssl.create_default_context(),
        )
        self._last_at = 0.0

    def _throttle(self) -> None:
        now = time.monotonic()
        wait = MIN_INTERVAL - (now - self._last_at)
        if wait > 0:
            time.sleep(wait)
        self._last_at = time.monotonic()

    def get_json(
        self,
        url: str,
        *,
        base: str = "movie",
        params: dict | None = None,
        token: str | None = None,
    ) -> dict:
        """GET ``url`` (absolute) and return the parsed JSON body.

        ``base`` selects the User-Agent / Referer pair: ``"movie"`` for
        m.maoyan.com, ``"yanchu"`` for yanchu.maoyan.com.
        """
        self._throttle()
        if base == "yanchu":
            headers = {"User-Agent": DESKTOP_UA, "Accept-Encoding": "gzip"}
        else:
            headers = {"User-Agent": MOBILE_UA, "Referer": "https://m.maoyan.com/"}
        if token:
            params = {**(params or {}), "token": token}
        resp = self._http.get(url, params=params, headers=headers)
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
        """A request to the H5 ticket/show endpoints.

        Verified 2026-12-03: the on-sale show/ticket APIs accept requests
        that (a) carry the logged-in ``dper`` as a ``Cookie`` header (NOT
        as a ``token`` query param), (b) use the full Chrome UA with the
        h5.dianping.com Referer/Origin, and (c) do NOT carry
        ``sellChannel`` / ``optimus_*`` query params — those trigger the
        H5guard signature check and the server answers 403. No mtgsig is
        needed for this path. ``cookie`` is the raw ``dper`` value; it is
        never logged.
        """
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
            raise UpstreamError(err.get("message") or "猫眼返回业务错误")
        if not isinstance(data, dict):
            raise UpstreamError("猫眼返回了意外的结构")
        return data

    def close(self) -> None:
        self._http.close()

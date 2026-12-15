"""HTTP client for Damai's (大麦) public H5/mtop endpoints."""

from __future__ import annotations

import hashlib
import json
import os
import ssl
import threading
import time

import httpx

from .errors import AuthRequiredError, UpstreamError

MTOP_BASE = "https://mtop.damai.cn/h5"
APP_KEY = "12574478"

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Damai/7.2.0"
)

MIN_INTERVAL = 0.4
_TOKEN_TTL = 3600


def _parse_cookie_string(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            out["SESSION"] = part
            continue
        name, value = part.split("=", 1)
        name, value = name.strip(), value.strip()
        if name:
            out[name] = value
    return out


class DamaiClient:
    def __init__(self) -> None:
        proxy = (
            os.environ.get("https_proxy")
            or os.environ.get("HTTPS_PROXY")
            or os.environ.get("http_proxy")
            or os.environ.get("HTTP_PROXY")
        )
        self._http = httpx.Client(
            timeout=30.0,
            follow_redirects=True,
            trust_env=False,
            proxy=proxy,
            verify=ssl.create_default_context(),
        )
        self._lock = threading.RLock()
        self._last_at = 0.0
        self._token: str | None = None
        self._token_at = 0.0
        self._login_cookies: dict[str, str] = {}

    def set_login_cookies(self, cookies: dict[str, str] | None) -> None:
        with self._lock:
            self._login_cookies = {
                k: v for k, v in (cookies or {}).items()
                if k not in ("_m_h5_tk", "_m_h5_tk_enc")
            }
            self._apply_login_cookies()

    def _apply_login_cookies(self) -> None:
        for name, value in self._login_cookies.items():
            self._http.cookies.set(name, value, domain="mtop.damai.cn")

    def _throttle(self) -> None:
        now = time.monotonic()
        wait = MIN_INTERVAL - (now - self._last_at)
        if wait > 0:
            time.sleep(wait)
        self._last_at = time.monotonic()

    def _harvest_token(self) -> str:
        self._throttle()
        self._http.get(
            f"{MTOP_BASE}/mtop.damai.wireless.search.project.classify/1.0/",
            params={
                "jsv": "2.7.2", "appKey": APP_KEY,
                "t": str(int(time.time() * 1000)), "sign": "0" * 32,
                "api": "mtop.damai.wireless.search.project.classify",
                "v": "1.0", "type": "originaljson", "dataType": "json",
                "H5Request": "true", "data": "{}",
            },
            headers={"User-Agent": MOBILE_UA, "Referer": "https://m.damai.cn/"},
        )
        raw = self._http.cookies.get("_m_h5_tk") or ""
        token = raw.split("_")[0]
        if not token:
            raise UpstreamError("大麦没有返回登录令牌（_m_h5_tk 为空）")
        self._token = token
        self._token_at = time.time()
        return token

    def _token_now(self) -> str:
        if not self._token or time.time() - self._token_at > _TOKEN_TTL:
            return self._harvest_token()
        return self._token

    def mtop(
        self,
        api: str,
        version: str,
        data: dict,
        *,
        extra_params: dict | None = None,
        login_cookies: dict[str, str] | str | None = None,
        session_cookie: str | None = None,
        _retry: bool = True,
    ) -> dict:
        with self._lock:
            if session_cookie is not None and login_cookies is None:
                login_cookies = session_cookie
            if isinstance(login_cookies, str):
                login_cookies = _parse_cookie_string(login_cookies)
            if login_cookies:
                self.set_login_cookies(login_cookies)
            token = self._token_now()
            self._apply_login_cookies()
            t = int(time.time() * 1000)
            data_s = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            sign = hashlib.md5(f"{token}&{t}&{APP_KEY}&{data_s}".encode("utf-8")).hexdigest()
            params = {
                "jsv": "2.7.2", "appKey": APP_KEY, "t": str(t), "sign": sign,
                "api": api, "v": version, "type": "originaljson",
                "dataType": "json", "H5Request": "true", "data": data_s,
            }
            if extra_params:
                params.update(extra_params)
            headers = {
                "User-Agent": MOBILE_UA,
                "Referer": "https://m.damai.cn/",
                "Accept": "application/json, text/plain, */*",
            }
            self._throttle()
            resp = self._http.get(
                f"{MTOP_BASE}/{api}/{version}/", params=params, headers=headers
            )
            return self._parse(resp, api, version, login_cookies, data, extra_params, _retry)

    def _parse(self, resp, api, version, login_cookies, data, extra_params, _retry) -> dict:
        if resp.status_code in (403, 429):
            raise UpstreamError(
                f"大麦拒绝了请求（HTTP {resp.status_code}）",
                hint="可能触发了限频，请降低查询频率，几分钟后再试。",
            )
        if not resp.is_success:
            raise UpstreamError(f"大麦返回 HTTP {resp.status_code}")
        try:
            payload = resp.json()
        except ValueError:
            raise UpstreamError("大麦返回的不是 JSON（接口可能已变更）")
        if not isinstance(payload, dict):
            raise UpstreamError("大麦返回了意外的结构")
        ret = payload.get("ret") or []
        ret_text = " ".join(str(x) for x in ret)
        if ("FAIL_SYS_TOKEN_EMPTY" in ret_text or "FAIL_SYS_TOKEN_EXOIRED" in ret_text or "FAIL_SYS_TOKEN_EXPIRED" in ret_text) and _retry:
            self._token = None
            return self.mtop(api, version, data, extra_params=extra_params,
                             login_cookies=login_cookies, _retry=False)
        if "FAIL_SYS_API_NOT_FOUNDED" in ret_text:
            raise UpstreamError(f"大麦接口不存在：{api}")
        if "FAIL_SYS_USER_VALIDATE" in ret_text:
            raise AuthRequiredError(
                "大麦要求登录（该接口需要登录后的淘宝登录 Cookie：cookie2 + _tb_token_/tb_token_）。",
                hint="请先用 damai_import_cookie 导入浏览器里 .damai.cn 的登录 Cookie（cookie2、tb_token_ 等）。",
            )
        if not any("SUCCESS" in str(x) for x in ret):
            raise UpstreamError(f"大麦返回业务错误：{ret_text or '未知错误'}")
        return payload

    def close(self) -> None:
        self._http.close()

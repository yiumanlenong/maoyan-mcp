"""Damai login state: Taobao login-cookie import.

Damai's login is a Taobao/Alipay/Damai account (phone + SMS behind a
slider captcha, or Taobao app scan). There is no headless SMS-only flow,
so — like Maoyan's SMS tools — Damai SMS login is intentionally NOT
implemented.

CORRECTION (2026-12-03, verified from a real logged-in browser):
there is NO ``SESSION`` cookie in a current Damai login. The earlier
assumption came from old public write-ups. On both passport.damai.cn
and www.damai.cn the ``.damai.cn`` cookies of a logged-in user
(user_id 535789332) are: ``cookie2``, ``tb_token_``, ``cna``, ``t``,
``_hvn_login``, ``damai.cn_user``, ``damai.cn_nickName``,
``_m_h5_tk``/``_m_h5_tk_enc``, ``isg``, ``sgcookie``, ``cookie2`` etc.
— no ``SESSION`` row anywhere. The mtop gateway validates a
login-gated call against the Taobao login cookie set, as the
long-running open-source Damai tools do (full cookie string copied
from the browser's Network request headers, must contain
``_m_h5_tk``; cf. shiyutim/tickets README, and the 2022
Automatic_ticket_purchase cookie list: ``cookie2``,
``_tb_token_``, ``_hvn_login``, ``damai.cn_user``, ``cna``, ``t``,
``munb``, ``xlly_s``, ``csg``).

What this module therefore stores and sends:
* Required: ``cookie2`` (Taobao login session) + a token cookie,
  ``tb_token_`` (Damai H5 spelling) or ``_tb_token_``.
* Also stored if supplied: the rest of the ``.damai.cn`` login set
  (``cna``, ``t``, ``_hvn_login``, ``damai.cn_user``,
  ``damai.cn_nickName``, ``isg``, ``sgcookie``, ``munb``,
  ``xlly_s``, ``user_id``/``userId`` …) — the gateway may check
  more than the two required names, so importing the whole string
  is the safest option.
* ``_m_h5_tk``/``_m_h5_tk_enc`` are NOT stored: DamaiClient
  re-harvests them fresh for signing on every call.

Stored only on this machine at ``~/.maoyan-mcp/damai_auth.json``
with mode 0600, and never printed, logged, or committed.

Validation is best-effort and honest about it: the stored cookies
are checked against the login-gated subpage tickets API for a known
project. Without a valid login the API answers
``FAIL_SYS_USER_VALIDATE``; with a valid one it should answer
SUCCESS (or a busy error when the upstream is crowded). This check
has NOT yet been verified with real user cookies — see NOTES.md.
``auth_status`` therefore reports ``confirmed`` only when the check
succeeds, and ``unconfirmed`` otherwise.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .damai_client import DamaiClient, _parse_cookie_string
from .errors import AuthRequiredError, MaoyanError

AUTH_DIR = Path.home() / ".maoyan-mcp"
AUTH_FILE = AUTH_DIR / "damai_auth.json"

# A project known to be on sale, used only to probe login state.
_PROBE_ITEM_ID = "1095761949422"

# The two cookies that carry the Taobao login for mtop.
_REQUIRED = "cookie2"
_TOKEN_NAMES = ("tb_token_", "_tb_token_")
# Extra .damai.cn login cookies worth keeping when supplied.
_KEEP_NAMES = {
    "cna", "t", "_hvn_login", "damai.cn_user", "damai.cn_user_new",
    "damai.cn_nickName", "damai.cn_email", "isg", "sgcookie", "munb",
    "xlly_s", "csg", "cookie2", "tb_token_", "_tb_token_",
    "user_id", "userId", "atpsida", "sca", "tfstk",
    "h5token", "loginkey", "destCity", "_samesite_flag_",
}


def parse_cookie_string(text: str) -> dict[str, str]:
    """Parse a browser ``"k=v; k2=v2"`` cookie string (values never logged)."""
    return _parse_cookie_string(text)


def _load() -> dict | None:
    try:
        return json.loads(AUTH_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def get_cookies() -> dict[str, str] | None:
    """Stored login cookies, or None when not logged in.

    Old files written by the SESSION-based version
    (``{"session": ...}``) are read back as ``{"SESSION": ...}``.
    """
    data = _load()
    if not data:
        return None
    cookies = data.get("cookies")
    if isinstance(cookies, dict) and cookies:
        return dict(cookies)
    if data.get("session"):
        return {"SESSION": data["session"]}
    return None


def get_session() -> str | None:
    """Backward-compat: stored cookies as one ``"k=v; ..."`` string."""
    cookies = get_cookies()
    if not cookies:
        return None
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


def _save(cookies: dict[str, str], user_id: str | None = None) -> None:
    AUTH_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload: dict = {"cookies": cookies}
    if user_id:
        payload["user_id"] = user_id
    fd = os.open(AUTH_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(AUTH_FILE, 0o600)


def _check_session(client: DamaiClient, cookies: dict[str, str]) -> str:
    """Probe login state: 'confirmed', 'invalid', or 'unconfirmed'.

    Calls the login-gated subpage API with the login cookies. The
    endpoint answers FAIL_SYS_USER_VALIDATE without a valid login.
    """
    try:
        payload = client.mtop(
            "mtop.alibaba.detail.subpage.getdetail", "2.0",
            {"itemId": _PROBE_ITEM_ID, "bizCode": "ali.china.damai",
             "scenario": "itemsku",
             "exParams": json.dumps(
                 {"dataType": 2, "dataId": _PROBE_ITEM_ID,
                  "privilegeActId": ""}, separators=(",", ":")),
             "platform": "8", "comboChannel": "2",
             "dmChannel": "damai@damaih5_h5"},
            login_cookies=cookies,
        )
        ret = " ".join(str(x) for x in (payload.get("ret") or []))
        if "SUCCESS" in ret:
            return "confirmed"
        if "USER_VALIDATE" in ret:
            return "invalid"
        return "unconfirmed"
    except AuthRequiredError:
        return "invalid"
    except MaoyanError:
        # Upstream busy / rate-limited etc.: cannot tell either way.
        return "unconfirmed"


def import_cookie(client: DamaiClient, cookie: str) -> dict:
    """Import Damai login cookies, check them, and save them locally.

    Accepts the full cookie string copied from the browser
    (``"cookie2=...; tb_token_=...; ..."``) or just the key cookies.
    Requires ``cookie2`` + ``tb_token_``/``_tb_token_``. A lone
    ``SESSION`` value is kept for backward compat if supplied
    alongside the required cookies, but a SESSION-only import is
    rejected: SESSION does not exist in a current Damai login.
    """
    parsed = parse_cookie_string(cookie or "")
    missing = []
    if _REQUIRED not in parsed:
        missing.append("cookie2")
    if not any(name in parsed for name in _TOKEN_NAMES):
        missing.append("tb_token_（或 _tb_token_）")
    if missing:
        present = sorted(parsed) if parsed else []
        raise MaoyanError(
            "bad_cookie",
            "登录 Cookie 里缺少 " + "、".join(missing) + "。"
            + (
                "注意：大麦现在的登录里没有 SESSION 这个 Cookie，"
                "只传 SESSION 是不行的。"
                if "SESSION" in parsed else ""
            ),
            hint=(
                "在浏览器里登录大麦后，开发者工具 → Application → "
                "Cookies → .damai.cn，双击 Value 单元格复制 cookie2、"
                "tb_token_ 等的值，整串以 \"k=v; k2=v2\" 的形式传入。"
                + (f"本次只识别到：{', '.join(present)}。" if present else "")
            ),
        )
    cookies = {k: v for k, v in parsed.items() if k in _KEEP_NAMES or k == "SESSION"}
    user_id = parsed.get("user_id") or parsed.get("userId")
    state = _check_session(client, cookies)
    if state == "invalid":
        raise AuthRequiredError("登录凭证无效或已过期，请重新登录大麦后复制新的登录 Cookie。")
    _save(cookies, user_id)
    return {
        "ok": True,
        "logged_in": state == "confirmed",
        "confirmed": state == "confirmed",
        "method": "cookie",
        "user_id": user_id,
        "cookie_names": sorted(cookies),
        "note": (
            "登录凭证已保存。"
            if state == "confirmed"
            else "登录凭证已保存，但上游没有明确确认登录状态（可能繁忙），"
                 "请用 damai_get_performance_tickets 再验证一次。"
        ),
    }


def auth_status(client: DamaiClient) -> dict:
    cookies = get_cookies()
    if not cookies:
        return {"ok": True, "logged_in": False, "user": None, "method": None}
    state = _check_session(client, cookies)
    if state == "invalid":
        return {"ok": True, "logged_in": False, "user": None, "method": None,
                "note": "保存的登录凭证已失效，请重新导入。"}
    data = _load() or {}
    return {
        "ok": True,
        "logged_in": state == "confirmed",
        "confirmed": state == "confirmed",
        "method": "cookie",
        "user": {"user_id": data.get("user_id")} if data.get("user_id") else None,
        "cookie_names": sorted(cookies),
        "note": (
            None if state == "confirmed"
            else "上游没有明确确认登录状态（可能繁忙），凭证已保存。"
        ),
    }


def logout() -> dict:
    try:
        AUTH_FILE.unlink()
    except FileNotFoundError:
        pass
    return {"ok": True, "logged_in": False}

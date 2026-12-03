"""Local session storage and the cookie-import login fallback.

Login state is a single ``dper`` token (the ``.dianping.com`` cookie that
Maoyan演出 uses as its login token). It is stored only on this machine at
``~/.maoyan-mcp/auth.json`` with mode 0600, and it is never printed, logged,
or committed.

How to get a ``dper`` value (manual step, done by the user in their own
browser):
1. Log in to 大众点评 (www.dianping.com) in the browser, with the same
   phone number as Maoyan. NOTE: logging in to Maoyan演出 alone does NOT
   set a ``.dianping.com`` cookie — verified 2026-12-03, only a Dianping
   login creates ``dper``.
2. Open developer tools → Application → Cookies → ``.dianping.com`` and
   copy the value of the ``dper`` cookie.
3. Call the ``import_cookie`` tool with ``dper=<value>`` (or the whole
   cookie string); the tool validates it against Maoyan before saving.

SMS login is intentionally NOT implemented: Meituan/Dianping login requires
an interactive slider/click captcha (verify.meituan.com, yoda) whose
``behavior``/``_token`` parameters are bound to a real browser interaction,
so there is no headless SMS-only flow. See NOTES.md.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .client import USERCENTER_BASE, MaoyanClient
from .errors import AuthRequiredError, MaoyanError

AUTH_DIR = Path.home() / ".maoyan-mcp"
AUTH_FILE = AUTH_DIR / "auth.json"


def _load() -> dict | None:
    try:
        return json.loads(AUTH_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def get_token() -> str | None:
    data = _load()
    return data.get("dper") if data else None


def _save(dper: str, user: dict | None = None) -> None:
    AUTH_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = {"dper": dper}
    if user:
        payload["user"] = {
            "user_id": user.get("userId"),
            "nickname": user.get("nickName") or user.get("nickname"),
        }
    fd = os.open(AUTH_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(AUTH_FILE, 0o600)


def validate_token(client: MaoyanClient, dper: str) -> dict:
    """Check a dper token against Maoyan's user-info endpoint."""
    data = client.get_json(
        f"{USERCENTER_BASE}/api/account/v1/getUserInfoByToken",
        base="yanchu",
        params={"token": dper},
    )
    user = data.get("data") or data
    if data.get("success") is False or not user.get("userId"):
        raise AuthRequiredError("登录凭证无效或已过期")
    return user


def import_cookie(client: MaoyanClient, cookie: str) -> dict:
    """Import a ``dper`` cookie value, validate it, and save it locally."""
    match = re.search(r"dper=([^;\s]+)", cookie)
    if not match:
        raise MaoyanError(
            "bad_cookie",
            "Cookie 里没有 dper，请传入形如 dper=<值> 的内容。",
            hint="在浏览器开发者工具 → Application → Cookies → .dianping.com 里复制 dper 的值。",
        )
    dper = match.group(1)
    user = validate_token(client, dper)
    _save(dper, user)
    return {
        "ok": True,
        "logged_in": True,
        "method": "cookie",
        "user": {
            "user_id": str(user.get("userId")),
            "nickname": user.get("nickName") or user.get("nickname"),
        },
    }


def auth_status(client: MaoyanClient) -> dict:
    dper = get_token()
    if not dper:
        return {"ok": True, "logged_in": False, "user": None, "method": None}
    try:
        user = validate_token(client, dper)
    except AuthRequiredError:
        return {"ok": True, "logged_in": False, "user": None, "method": None,
                "note": "保存的登录凭证已失效，请重新导入。"}
    return {
        "ok": True,
        "logged_in": True,
        "method": "cookie",
        "user": {
            "user_id": str(user.get("userId")),
            "nickname": user.get("nickName") or user.get("nickname"),
        },
    }


def logout() -> dict:
    try:
        AUTH_FILE.unlink()
    except FileNotFoundError:
        pass
    return {"ok": True, "logged_in": False}

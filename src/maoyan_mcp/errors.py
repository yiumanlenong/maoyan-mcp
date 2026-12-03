"""Error types for maoyan-mcp.

All user-facing errors are plain dicts / MaoyanError exceptions so the MCP
tools can return a structured ``{"ok": false, ...}`` payload instead of
crashing the server. Never include credentials or raw cookies in errors.
"""


class MaoyanError(Exception):
    """Base error: ``code`` is a short machine-readable string."""

    def __init__(self, code: str, message: str, hint: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def as_dict(self) -> dict:
        out: dict = {"ok": False, "error": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        return out


class UpstreamError(MaoyanError):
    def __init__(self, message: str, hint: str | None = None):
        super().__init__("upstream_error", message, hint)


class NotFoundError(MaoyanError):
    def __init__(self, message: str, hint: str | None = None):
        super().__init__("not_found", message, hint)


class AuthRequiredError(MaoyanError):
    def __init__(self, message: str, hint: str | None = None):
        super().__init__(
            "auth_required",
            message,
            hint or "请先用 import_cookie 导入登录后的 dper Cookie，或在猫眼 App 内登录后重试。",
        )


class LoginUnavailableError(MaoyanError):
    """Raised by the SMS-login tools, which are intentionally not implemented.

    Meituan/Dianping login requires an interactive slider/click captcha
    (verify.meituan.com, yoda) whose behaviour/_token parameters are bound
    to a real browser interaction. There is no headless SMS-only flow.
    """

    def __init__(self):
        super().__init__(
            "sms_login_unavailable",
            "短信验证码登录暂未实现：美团/大众点评登录需要先通过滑块验证，无法用纯接口完成。",
            "可用替代方案：import_cookie，从浏览器导入登录后的 dper Cookie；"
            "或在大众点评 App 内扫码登录（该流程需要 H5guard 签名，见 NOTES.md，暂未实现）。",
        )

"""Test Damai login cookies against the login-gated subpage API.

Reads ONE cookie string from stdin only — never from a command-line
argument, and never prints or logs any cookie value. The string is
the full ``.damai.cn`` login set copied from the browser, e.g.
``cookie2=...; tb_token_=...; cna=...; ...``.

What it does:
  1. Calls mtop.alibaba.detail.subpage.getdetail/2.0 (scenario
     itemsku) for probe item 1095761949422 (周传雄深圳站) WITHOUT
     login cookies, to confirm the baseline (expected:
     FAIL_SYS_USER_VALIDATE).
  2. Calls the same API WITH the stdin cookies.
  3. Prints only the ret codes and whether any ticket tiers came
     back (count only) — no cookie values, no ticket prices.

Exit codes: 0 = logged-in call returned SUCCESS,
1 = logged-in call still FAIL_SYS_USER_VALIDATE (login rejected),
2 = other upstream error / bad input.

Usage:
    printf '%s' 'cookie2=...; tb_token_=...; ...' \
        | .venv/bin/python scripts/test_damai_auth.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from maoyan_mcp.damai_auth import parse_cookie_string
from maoyan_mcp.damai_client import DamaiClient
from maoyan_mcp.errors import AuthRequiredError, MaoyanError

PROBE_ITEM_ID = "1095761949422"


def _probe(client: DamaiClient, cookies: dict | None) -> tuple[str, int]:
    """Return (ret_text, tier_count). Raises on upstream errors."""
    payload = client.mtop(
        "mtop.alibaba.detail.subpage.getdetail", "2.0",
        {"itemId": PROBE_ITEM_ID, "bizCode": "ali.china.damai",
         "scenario": "itemsku",
         "exParams": json.dumps(
             {"dataType": 2, "dataId": PROBE_ITEM_ID,
              "privilegeActId": ""}, separators=(",", ":")),
         "platform": "8", "comboChannel": "2",
         "dmChannel": "damai@damaih5_h5"},
        login_cookies=cookies,
    )
    ret = " ".join(str(x) for x in (payload.get("ret") or []))
    try:
        result = json.loads((payload.get("data") or {}).get("result", "{}"))
        tiers = (result.get("perform") or {}).get("skuList") or []
    except (ValueError, TypeError):
        tiers = []
    return ret, len(tiers)


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        print("ERROR: no cookie string on stdin.", file=sys.stderr)
        print("Usage: printf '%s' 'cookie2=...; tb_token_=...' | "
              ".venv/bin/python scripts/test_damai_auth.py", file=sys.stderr)
        return 2
    cookies = parse_cookie_string(raw)
    # Never print values — names only.
    print(f"cookie names supplied: {', '.join(sorted(cookies))}")
    missing = []
    if "cookie2" not in cookies:
        missing.append("cookie2")
    if not any(n in cookies for n in ("tb_token_", "_tb_token_")):
        missing.append("tb_token_ (or _tb_token_)")
    if missing:
        print(f"ERROR: missing required cookie(s): {', '.join(missing)}",
              file=sys.stderr)
        return 2

    client = DamaiClient()
    try:
        try:
            ret, _ = _probe(client, None)
            print(f"baseline (no cookies): ret=[{ret}]")
        except AuthRequiredError:
            print("baseline (no cookies): FAIL_SYS_USER_VALIDATE (expected)")
        except MaoyanError as e:
            print(f"baseline (no cookies): upstream error: {e}", file=sys.stderr)

        try:
            ret, tiers = _probe(client, cookies)
        except AuthRequiredError:
            print("with cookies: FAIL_SYS_USER_VALIDATE — login rejected")
            return 1
        except MaoyanError as e:
            print(f"with cookies: upstream error: {e}", file=sys.stderr)
            return 2
        print(f"with cookies: ret=[{ret}] tier_count={tiers}")
        if "SUCCESS" in ret:
            print("RESULT: SUCCESS — login cookies accepted by Damai")
            return 0
        print("RESULT: login not confirmed (ret did not contain SUCCESS)")
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())

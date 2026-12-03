"""Smoke test for Damai per-session tickets.

Expected outcome (2026-12-03, verified): the public H5 detail endpoint
returns no session list, so the tool honestly reports
sessions_available=false with the show time / price range — it does NOT
invent sessions. If Damai restores performBases, this script will show
real sessions and tiers instead (login via damai_import_cookie first).

Usage:
    .venv/bin/python scripts/smoke_damai_tickets.py [item_id ...]
    Default: 1095761949422 (周传雄深圳站) and 1101026106334 (回春丹佛山站).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from maoyan_mcp.damai_auth import auth_status
from maoyan_mcp.damai_client import DamaiClient
from maoyan_mcp.errors import MaoyanError
from maoyan_mcp.providers import damai as d


def main():
    ids = sys.argv[1:] or ["1095761949422", "1101026106334"]
    client = DamaiClient()
    try:
        print("大麦登录状态:", json.dumps(auth_status(client), ensure_ascii=False))
        ok = True
        for item_id in ids:
            print(f"\n== 大麦演出 {item_id} 票档 ==")
            try:
                r = d.performance_tickets(client, item_id)
            except MaoyanError as e:
                print("FAILED:", json.dumps(e.as_dict(), ensure_ascii=False))
                ok = False
                continue
            print(f"项目: {r.get('name')} | 城市: {r.get('city')} | 场馆: {r.get('venue')}")
            print(f"时间: {r.get('show_time')} | 票价: {r.get('price_range')} | "
                  f"场次可用: {r.get('sessions_available')}")
            for s in r.get("shows", []):
                print(f"  场次: {s.get('show_name')} ({s.get('show_id')})")
                for t in s.get("tickets", []):
                    print(f"    - {t.get('name')}: ¥{t.get('sell_price')} 余票 {t.get('remaining_stock')}")
            if r.get("note"):
                print("说明:", r["note"])
        print("\nSMOKE_DAMAI_TICKETS OK" if ok else "\nSMOKE_DAMAI_TICKETS FAILED")
        sys.exit(0 if ok else 1)
    finally:
        client.close()


if __name__ == "__main__":
    main()

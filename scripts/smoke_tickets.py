"""Smoke test for the fixed on-sale tickets path. Requires login (import_cookie
already done). Prints real show times / ticket tiers for two on-sale shows.
Never prints the token.

Usage:
    .venv/bin/python scripts/smoke_tickets.py [project_id ...]
    Default: 518642 ([第25小时]跨年演唱会) and 509000 (话剧《茶馆》).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from maoyan_mcp.auth import auth_status
from maoyan_mcp.client import MaoyanClient
from maoyan_mcp.errors import MaoyanError
from maoyan_mcp.providers import maoyan as m


def main():
    ids = sys.argv[1:] or ["518642", "509000"]
    client = MaoyanClient()
    try:
        print("登录状态:", json.dumps(auth_status(client), ensure_ascii=False))
        ok = True
        for item_id in ids:
            print(f"\n== 演出 {item_id} 票档 ==")
            try:
                r = m.performance_tickets(client, item_id, city_id=30)
            except MaoyanError as e:
                print("FAILED:", json.dumps(e.as_dict(), ensure_ascii=False))
                ok = False
                continue
            print(f"项目: {r.get('project_name')} | 城市: {r.get('city')} | "
                  f"场馆: {r.get('venue')} | 已开售: {r.get('on_sale')}")
            for s in r["shows"]:
                print(f"  场次: {s['show_name']} ({s['date']} {s['time']})")
                for t in s["tickets"]:
                    name = t["name"] or "未命名票档"
                    print(f"    - {name}: 票面 ¥{t['face_price']} "
                          f"实售 ¥{t['sell_price']} 余票 {t['remaining_stock']} "
                          f"限购 {t['max_buy_limit']}{' 售罄' if t['sold_out'] else ''}")
                if not s["tickets"]:
                    print("    (本场次未返回票档)")
        print("\nSMOKE_TICKETS OK" if ok else "\nSMOKE_TICKETS FAILED")
        sys.exit(0 if ok else 1)
    finally:
        client.close()


if __name__ == "__main__":
    main()

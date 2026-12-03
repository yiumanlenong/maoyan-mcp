"""Smoke test for the Damai provider. No login needed.

Prints real hot/search/detail data from Damai's public mtop endpoints.
Usage:
    .venv/bin/python scripts/smoke_damai.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from maoyan_mcp.damai_client import DamaiClient
from maoyan_mcp.errors import MaoyanError
from maoyan_mcp.providers import damai as d


def main():
    client = DamaiClient()
    ok = True
    try:
        print("== 大麦热门演出 · 深圳 ==")
        try:
            items = d.hot_performances(client, city="深圳", limit=5)
            for it in items:
                print(f"  [{it['id']}] {it['name']} | {it['city']} {it['venue']} | "
                      f"{it['show_time']} | {it['price_str']}")
            if not items:
                print("  (深圳暂无演出——热门榜为全国榜，本地筛选后为空)")
        except MaoyanError as e:
            print("  FAILED:", json.dumps(e.as_dict(), ensure_ascii=False)); ok = False

        print("\n== 大麦热门演出 · 不限城市（前 5）==")
        try:
            items = d.hot_performances(client, city=None, limit=5)
            for it in items:
                print(f"  [{it['id']}] {it['name']} | {it['city']} | {it['show_time']} | {it['price_str']}")
        except MaoyanError as e:
            print("  FAILED:", json.dumps(e.as_dict(), ensure_ascii=False)); ok = False

        print("\n== 大麦搜索：演唱会 ==")
        try:
            items = d.search_performances(client, "演唱会", limit=5)
            for it in items:
                print(f"  [{it['id']}] {it['name']} | {it['city']} | {it['show_time']}")
        except MaoyanError as e:
            print("  FAILED:", json.dumps(e.as_dict(), ensure_ascii=False)); ok = False

        print("\n== 大麦详情（深圳周传雄 / 佛山回春丹）==")
        for item_id in ["1095761949422", "1101026106334"]:
            try:
                r = d.performance_detail(client, item_id)
                print(f"  [{r['id']}] {r['name']}")
                print(f"    城市: {r['city']} | 场馆: {r['venue']} | 地址: {r['venue_address']}")
                print(f"    时间: {r['show_time']} | 时长: {r['show_duration']} | 票价: {r['price_range']}")
                print(f"    开售: {r['sell_start_time']} | 状态: {r['buy_status']} | 艺人: {r['artists']}")
            except MaoyanError as e:
                print(f"  {item_id} FAILED:", json.dumps(e.as_dict(), ensure_ascii=False)); ok = False

        print("\nSMOKE_DAMAI OK" if ok else "\nSMOKE_DAMAI FAILED")
        sys.exit(0 if ok else 1)
    finally:
        client.close()


if __name__ == "__main__":
    main()

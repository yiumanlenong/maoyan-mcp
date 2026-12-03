"""Smoke test: run the public (no-login) query functions against live Maoyan
and print a short summary. No credentials, no ordering, no ticket grabbing.

Usage:
    .venv/bin/python scripts/smoke.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from maoyan_mcp.auth import auth_status
from maoyan_mcp.cities import resolve_city
from maoyan_mcp.client import MaoyanClient
from maoyan_mcp.providers import maoyan as m


def show(title, value):
    print(f"\n== {title} ==")
    print(json.dumps(value, ensure_ascii=False)[:1500])


def main():
    client = MaoyanClient()
    try:
        show("登录状态 (应为未登录)", auth_status(client))

        hot = m.hot_movies(client, limit=5)
        show("深圳热映 (前 5)", [(x["name"], x["score"]) for x in hot])

        found = m.search_movies(client, "饥饿游戏", resolve_city(client, "深圳"))
        show("搜索 饥饿游戏", [(x["id"], x["name"], x["duration_min"]) for x in found])
        hunger_id = found[0]["id"] if found else None
        if hunger_id:
            show("电影详情", m.movie_detail(client, hunger_id))

        # 东莞石龙的影院 (ci=91)，再查其中一家 2026-12-05 的排片
        cinemas = m.list_cinemas(client, resolve_city(client, "东莞"), "2026-12-05",
                                 keyword="石龙", limit=10)
        show("东莞·石龙影院", [(c["id"], c["name"]) for c in cinemas])
        if cinemas:
            # 注：截至 2026-12-03 实测，该影院的《饥饿游戏》只排到 12-04，
            # 12-05 尚未排片，故这里查 12-04 以验证场次解析。
            st = m.cinema_showtimes(client, cinemas[0]["id"], day="2026-12-04",
                                    movie_id=hunger_id)
            print("\n== 石龙首家影院 2026-12-05 饥饿游戏场次 ==")
            for mv in st["movies"]:
                for s in mv["shows"][:8]:
                    print(f"  {s['date']} {s['time']} {s['hall']} {s['version']} "
                          f"{s['language']} vip价={s['vip_price']}")

        # 惠州 (ci=281) 影院
        hz = m.list_cinemas(client, resolve_city(client, "惠州"), "2026-12-05",
                            keyword="石湾", limit=10)
        show("惠州·石湾影院", [(c["id"], c["name"], c["address"]) for c in hz])

        perfs = m.search_performances(client, "演唱会", resolve_city(client, "深圳"), limit=5)
        show("深圳热门演出·含演唱会 (前 5)", [(p["id"], p["name"]) for p in perfs])
        if perfs:
            # 演出详情接口目前不稳定（见 NOTES.md）：成功时返回详情，
            # 被风控拦截时返回结构化错误，不伪造数据。
            from maoyan_mcp.errors import MaoyanError
            try:
                show("演出详情", m.performance_detail(client, str(perfs[0]["id"])))
            except MaoyanError as e:
                show("演出详情 (接口暂被风控拦截)", e.as_dict())

        print("\nSMOKE OK")
    finally:
        client.close()


if __name__ == "__main__":
    main()

"""Provider interface.

A provider is one ticket platform (Maoyan today, Damai later). Providers
only implement *query* methods and return plain JSON-able dicts; the MCP
server layer in ``server.py`` only maps tools to providers. No provider
may place orders, grab tickets, or perform payments.
"""

from __future__ import annotations

from typing import Protocol


class TicketProvider(Protocol):
    name: str

    def hot_performances(self, city_id: int, limit: int) -> list[dict]:
        ...

    def performance_detail(self, item_id: str) -> dict:
        ...

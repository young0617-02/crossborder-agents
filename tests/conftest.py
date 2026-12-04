"""测试共享夹具。"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import pytest

# psycopg 异步在 Windows 上不支持 ProactorEventLoop，测试统一使用 Selector
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


class FakeToolbox:
    """按 ``(server, tool)`` 返回预设结果的假工具箱，并记录调用轨迹。"""

    def __init__(self, responses: dict[tuple[str, str], Any] | None = None) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self._responses = responses or {}

    def set_response(self, server: str, tool: str, value: Any) -> None:
        """为某个工具注册预设返回（支持可调用对象，接收 arguments）。"""

        self._responses[(server, tool)] = value

    async def call(
        self, server: str, tool: str, arguments: dict[str, Any] | None = None
    ) -> Any:
        args = dict(arguments or {})
        self.calls.append((server, tool, args))
        value = self._responses.get((server, tool))
        return value(args) if callable(value) else value


class FakeLLM:
    """按 system/user 文本路由的假 LLM，并记录每次提示词。"""

    def __init__(self, handler: Any = None) -> None:
        self.calls: list[dict[str, str]] = []
        self._handler = handler

    async def complete_json(
        self, *, system: str, user: str
    ) -> dict[str, Any] | None:
        self.calls.append({"system": system, "user": user})
        return self._handler(system, user) if self._handler else None


@pytest.fixture
def market_toolbox() -> FakeToolbox:
    """提供市场榜单、评论洞察、销售概览与活动规则的假工具箱。"""

    return FakeToolbox(
        {
            ("market_data", "list_top_categories"): [
                {"category": "宠物饮水机", "gmv_index": 92, "growth": 0.31, "competition": "中"},
                {"category": "便携榨汁杯", "gmv_index": 78, "growth": 0.12, "competition": "高"},
            ],
            ("market_data", "analyze_reviews"): {
                "pain_points": ["水泵噪音大", "滤芯更换频繁"],
                "selling_points": ["静音", "大容量"],
                "avg_rating": 4.1,
            },
            ("market_data", "get_sales_summary"): {
                "market": "US",
                "top_category": "宠物饮水机",
                "week_growth": 0.18,
                "avg_order_value": 42.5,
            },
            ("platform", "list_campaigns"): [
                {
                    "campaign_id": "CMP-PET-SUMMER",
                    "name": "宠物夏季大促",
                    "categories": ["宠物饮水机"],
                    "traffic_index": 88,
                },
                {
                    "campaign_id": "CMP-SITE-WIDE",
                    "name": "站内全场满减",
                    "categories": [],
                    "traffic_index": 60,
                },
            ],
        }
    )

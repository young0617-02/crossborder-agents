"""MCP 链路测试：验证 Agent 侧是通过 MCP 协议（而非直接 import）调用工具。"""

from __future__ import annotations

import pytest

from crossborder.mcp.toolbox import MCPToolbox


async def test_market_data_server_exposes_readonly_tools() -> None:
    async with MCPToolbox() as toolbox:
        tools = await toolbox.list_tools("market_data")
        platform_tools = await toolbox.list_tools("platform")

    assert {"list_top_categories", "analyze_reviews", "get_sales_summary"} <= set(tools)
    assert {"list_campaigns", "create_listing", "enroll_campaign"} <= set(platform_tools)


async def test_call_market_data_over_mcp_protocol() -> None:
    async with MCPToolbox() as toolbox:
        board = await toolbox.call(
            "market_data", "list_top_categories", {"market": "US", "limit": 2}
        )
        insight = await toolbox.call(
            "market_data", "analyze_reviews", {"category": "宠物饮水机", "market": "US"}
        )

    assert isinstance(board, list) and len(board) == 2
    assert board[0]["gmv_index"] >= board[1]["gmv_index"]
    assert insight["category"] == "宠物饮水机"
    assert insight["pain_points"]


async def test_call_platform_write_tool_over_mcp_protocol() -> None:
    async with MCPToolbox() as toolbox:
        result = await toolbox.call(
            "platform",
            "create_listing",
            {"sku": "SKU-001", "title": "静音宠物饮水机", "price": 39.9, "market": "US"},
        )

    assert result["sku"] == "SKU-001"
    assert result["status"] == "published"


async def test_unknown_server_raises() -> None:
    async with MCPToolbox() as toolbox:
        with pytest.raises(KeyError):
            await toolbox.call("not_exist", "any_tool", {})


async def test_analytics_and_campaign_tools_over_mcp_protocol() -> None:
    async with MCPToolbox() as toolbox:
        summary = await toolbox.call("market_data", "get_sales_summary", {"market": "US"})
        campaigns = await toolbox.call("platform", "list_campaigns", {"market": "US"})

    assert summary["top_category"] == "宠物饮水机"
    assert any(item["campaign_id"] == "CMP-PET-SUMMER" for item in campaigns)

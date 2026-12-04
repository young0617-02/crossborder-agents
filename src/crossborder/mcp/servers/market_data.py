"""市场数据 MCP Server（只读工具）。

配置了 ``CB_PLATFORM_BASE_URL`` 时转发到真实平台接口，否则返回示例数据。
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from crossborder.config import get_settings
from crossborder.platform.client import PlatformClient

mcp = MCPServer(
    name="market-data",
    instructions="跨境电商市场数据只读工具：类目榜单、评论洞察、销售概览。",
)

# 示例榜单：gmv_index 为相对热度指数（0-100），growth 为同比增速
_CATEGORY_BOARD: dict[str, list[dict]] = {
    "US": [
        {"category": "宠物饮水机", "gmv_index": 92, "growth": 0.31, "competition": "中"},
        {"category": "便携榨汁杯", "gmv_index": 78, "growth": 0.12, "competition": "高"},
        {"category": "露营折叠桌", "gmv_index": 64, "growth": 0.18, "competition": "低"},
    ],
    "EU": [
        {"category": "节能暖气片", "gmv_index": 85, "growth": 0.27, "competition": "中"},
        {"category": "户外储能电源", "gmv_index": 71, "growth": 0.35, "competition": "高"},
    ],
}

_REVIEW_INSIGHTS: dict[str, dict] = {
    "宠物饮水机": {
        "pain_points": ["水泵噪音大", "滤芯更换频繁", "清洗死角多"],
        "selling_points": ["静音", "大容量", "易拆洗"],
        "avg_rating": 4.1,
    },
    "便携榨汁杯": {
        "pain_points": ["续航短", "杯体渗漏"],
        "selling_points": ["便携", "快充"],
        "avg_rating": 3.9,
    },
}

# 市场整体销售概览（示例数据）
_SALES_SUMMARY: dict[str, dict] = {
    "US": {"top_category": "宠物饮水机", "week_growth": 0.18, "avg_order_value": 42.5},
    "EU": {"top_category": "节能暖气片", "week_growth": 0.09, "avg_order_value": 58.0},
}


def _configured_client() -> PlatformClient | None:
    """按环境变量返回真实平台客户端；未配置时返回 None。"""

    settings = get_settings()
    if not settings.platform_base_url:
        return None
    return PlatformClient(
        settings.platform_base_url,
        settings.platform_token,
        timeout=settings.platform_timeout,
    )


@mcp.tool()
async def list_top_categories(market: str = "US", limit: int = 3) -> list[dict]:
    """返回目标市场的热销类目榜单（按热度降序）。

    Args:
        market: 市场代码，如 US / EU。
        limit: 返回条数上限。
    """

    client = _configured_client()
    if client is None:
        board = _CATEGORY_BOARD.get(market.upper(), [])
        return board[: max(1, limit)]
    async with client:
        return await client.list_top_categories(market=market.upper(), limit=limit)


@mcp.tool()
async def analyze_reviews(category: str, market: str = "US") -> dict:
    """汇总指定类目的用户评论痛点与卖点。

    Args:
        category: 类目名称。
        market: 市场代码，如 US / EU。
    """

    client = _configured_client()
    if client is not None:
        async with client:
            return await client.analyze_reviews(
                category=category, market=market.upper()
            )

    insight = _REVIEW_INSIGHTS.get(
        category,
        {"pain_points": [], "selling_points": [], "avg_rating": None},
    )
    return {"market": market.upper(), "category": category, **insight}


@mcp.tool()
async def get_sales_summary(market: str = "US") -> dict:
    """返回市场整体销售概览：头部类目、周增速、客单价。

    Args:
        market: 市场代码，如 US / EU。
    """

    client = _configured_client()
    if client is not None:
        async with client:
            return await client.get_sales_summary(market=market.upper())

    summary = _SALES_SUMMARY.get(market.upper())
    if summary is None:
        return {
            "market": market.upper(),
            "top_category": None,
            "week_growth": 0.0,
            "avg_order_value": None,
        }
    return {"market": market.upper(), **summary}


if __name__ == "__main__":
    mcp.run()

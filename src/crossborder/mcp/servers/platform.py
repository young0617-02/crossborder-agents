"""平台侧 MCP Server：活动规则读取 + 上架/报名写入。

写入工具由编排层在**人工审批通过后**才调用；本 Server 自身不做权限判断，
护栏责任在调用方（编排层），这是刻意的单一职责划分。

配置了 ``CB_PLATFORM_BASE_URL`` 时转发到真实平台接口，否则返回示例数据。
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from crossborder.config import get_settings
from crossborder.platform.client import PlatformClient

mcp = MCPServer(
    name="platform",
    instructions="跨境电商平台侧工具：活动规则查询、创建 Listing、报名营销活动。",
)

# 活动配置（示例数据）；categories 为空表示全场通用
_CAMPAIGNS: dict[str, list[dict]] = {
    "US": [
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
        {
            "campaign_id": "CMP-OUTDOOR",
            "name": "户外露营季",
            "categories": ["露营折叠桌"],
            "traffic_index": 72,
        },
    ],
    "EU": [
        {
            "campaign_id": "CMP-HEAT-WINTER",
            "name": "欧洲取暖季",
            "categories": ["节能暖气片"],
            "traffic_index": 80,
        }
    ],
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
async def list_campaigns(market: str = "US") -> list[dict]:
    """返回目标市场可报名的营销活动（读操作）。

    Args:
        market: 市场代码，如 US / EU。
    """

    client = _configured_client()
    if client is None:
        return _CAMPAIGNS.get(market.upper(), [])
    async with client:
        return await client.list_campaigns(market=market.upper())


@mcp.tool()
async def create_listing(sku: str, title: str, price: float, market: str = "US") -> dict:
    """在平台创建商品 Listing(写操作)。

    Args:
        sku: 商品编码。
        title: 商品标题。
        price: 售价(美元)。
        market: 市场代码。
    """

    client = _configured_client()
    if client is None:
        return {
            "sku": sku,
            "title": title,
            "price": price,
            "market": market.upper(),
            "status": "published",
        }
    async with client:
        return await client.create_listing(
            sku=sku, title=title, price=price, market=market.upper()
        )


@mcp.tool()
async def enroll_campaign(sku: str, campaign_id: str) -> dict:
    """为商品报名平台营销活动(写操作)。

    Args:
        sku: 商品编码。
        campaign_id: 活动 ID。
    """

    client = _configured_client()
    if client is None:
        return {"sku": sku, "campaign_id": campaign_id, "status": "enrolled"}
    async with client:
        return await client.enroll_campaign(sku=sku, campaign_id=campaign_id)


if __name__ == "__main__":
    mcp.run()

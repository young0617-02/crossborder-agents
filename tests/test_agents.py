"""专业 Agent 测试：工具调用边界与「草稿不产生写操作」。"""

from __future__ import annotations

import pytest

from crossborder.agents.analytics import AnalyticsAgent, AnalyticsError
from crossborder.agents.campaign import CampaignAgent, CampaignError
from crossborder.agents.listing import ListingAgent
from crossborder.agents.sourcing import SourcingAgent, SourcingError
from tests.conftest import FakeToolbox


async def test_sourcing_agent_reads_market_data_only(market_toolbox: FakeToolbox) -> None:
    agent = SourcingAgent(market_toolbox)

    result = await agent.run(market="US")

    used_tools = [call[1] for call in market_toolbox.calls]
    assert used_tools == ["list_top_categories", "analyze_reviews"]
    assert all(call[0] == "market_data" for call in market_toolbox.calls)
    assert result["category"] == "宠物饮水机"
    assert result["selling_points"] == ["静音", "大容量"]


async def test_sourcing_agent_picks_highest_gmv(market_toolbox: FakeToolbox) -> None:
    agent = SourcingAgent(market_toolbox)

    result = await agent.run(market="US")

    assert result["gmv_index"] == 92
    assert "热度 92" in result["reason"]


async def test_sourcing_agent_raises_when_board_empty() -> None:
    agent = SourcingAgent(FakeToolbox({("market_data", "list_top_categories"): []}))

    with pytest.raises(SourcingError):
        await agent.run(market="US")


async def test_listing_agent_builds_draft_without_side_effect(
    market_toolbox: FakeToolbox,
) -> None:
    seller = ListingAgent()
    sourcing = {
        "category": "宠物饮水机",
        "gmv_index": 92,
        "growth": 0.31,
        "selling_points": ["静音", "大容量"],
    }

    draft = await seller.draft(sourcing=sourcing, market="US")

    assert draft["sku"].startswith("SKU-")
    assert draft["title"] == "宠物饮水机 | 静音、大容量"
    assert draft["price"] == 39.9
    assert draft["market"] == "US"
    # 草稿阶段不得触碰平台写工具
    assert market_toolbox.calls == []


async def test_listing_agent_uses_default_price_for_unknown_category() -> None:
    seller = ListingAgent()
    sourcing = {"category": "未知类目", "selling_points": []}

    draft = await seller.draft(sourcing=sourcing, market="EU")

    assert draft["price"] == 29.9
    assert draft["title"] == "未知类目 | 高性价比"


async def test_analytics_agent_reads_sales_summary(
    market_toolbox: FakeToolbox,
) -> None:
    agent = AnalyticsAgent(market_toolbox)

    result = await agent.run(market="US")

    assert result["top_category"] == "宠物饮水机"
    assert "本周增长 18%" in result["insight"]
    assert market_toolbox.calls[-1][:2] == ("market_data", "get_sales_summary")


async def test_analytics_agent_raises_when_summary_empty() -> None:
    agent = AnalyticsAgent(
        FakeToolbox({("market_data", "get_sales_summary"): {"top_category": None}})
    )

    with pytest.raises(AnalyticsError):
        await agent.run(market="US")


async def test_campaign_agent_selects_highest_traffic_match(
    market_toolbox: FakeToolbox,
) -> None:
    agent = CampaignAgent(market_toolbox)

    campaign = await agent.select(market="US", category="宠物饮水机")

    assert campaign["campaign_id"] == "CMP-PET-SUMMER"
    assert market_toolbox.calls[-1][:2] == ("platform", "list_campaigns")


async def test_campaign_agent_raises_when_no_match(
    market_toolbox: FakeToolbox,
) -> None:
    market_toolbox.set_response(
        "platform",
        "list_campaigns",
        [{"campaign_id": "CMP-OUTDOOR", "categories": ["露营折叠桌"], "traffic_index": 72}],
    )
    agent = CampaignAgent(market_toolbox)

    with pytest.raises(CampaignError):
        await agent.select(market="US", category="宠物饮水机")


async def test_campaign_proposal_is_snapshot_only(
    market_toolbox: FakeToolbox,
) -> None:
    agent = CampaignAgent(market_toolbox)

    proposal = agent.proposal(sku="SKU-1", campaign={"campaign_id": "CMP-PET-SUMMER"})

    assert proposal == {"sku": "SKU-1", "campaign_id": "CMP-PET-SUMMER"}
    assert market_toolbox.calls == []

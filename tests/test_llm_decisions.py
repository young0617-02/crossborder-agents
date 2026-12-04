"""LLM 决策测试：结构化输出校验、幻觉值拒绝、失败回退。"""

from __future__ import annotations

from typing import Any

from crossborder.agents.analytics import AnalyticsAgent
from crossborder.agents.campaign import CampaignAgent
from crossborder.agents.listing import ListingAgent
from crossborder.agents.sourcing import SourcingAgent
from crossborder.guardrails import (
    ApprovalService,
    InMemoryApprovalRepository,
)
from crossborder.orchestrator.graph import build_runner
from crossborder.orchestrator.planner import LLMPlanner, RuleBasedPlanner
from tests.conftest import FakeLLM, FakeToolbox


def _route(handler_map: dict[str, Any]) -> Any:
    """按 system 提示词中的关键词路由到固定返回值。"""

    def handler(system: str, user: str) -> Any:
        for keyword, value in handler_map.items():
            if keyword in system:
                return value
        return None

    return handler


# ---------------- 任务拆解 ----------------


async def test_planner_uses_llm_steps_and_fills_prerequisites() -> None:
    llm = FakeLLM(_route({"任务拆解": {"steps": ["campaign"]}}))

    plan = await LLMPlanner(llm).plan(goal="帮我报活动", market="US")

    assert plan.steps == ("sourcing", "listing", "campaign")


async def test_planner_rejects_unknown_and_duplicate_steps() -> None:
    llm = FakeLLM(
        _route({"任务拆解": {"steps": ["analytics", "analytics", "unknown", "listing"]}})
    )

    plan = await LLMPlanner(llm).plan(goal="分析并上架", market="US")

    assert plan.steps == ("sourcing", "analytics", "listing")


async def test_planner_falls_back_when_llm_returns_none() -> None:
    planner = LLMPlanner(FakeLLM(None))

    plan = await planner.plan(goal="帮我选品、分析数据并上架报活动", market="US")

    assert plan.steps == ("sourcing", "analytics", "listing", "campaign")


async def test_planner_falls_back_when_steps_invalid() -> None:
    llm = FakeLLM(_route({"任务拆解": {"steps": "not-a-list"}}))

    plan = await LLMPlanner(llm).plan(goal="帮我选品", market="US")

    assert plan.steps == ("sourcing",)


async def test_rule_planner_is_awaitable_and_campaign_implies_listing() -> None:
    plan = await RuleBasedPlanner().plan(goal="帮我报活动", market="US")

    assert plan.steps == ("sourcing", "listing", "campaign")


# ---------------- 选品 ----------------


async def test_sourcing_uses_llm_choice_within_board(
    market_toolbox: FakeToolbox,
) -> None:
    llm = FakeLLM(
        _route(
            {
                "选品专家": {
                    "category": "便携榨汁杯",
                    "reason": "增速稳定且竞争可接受",
                }
            }
        )
    )

    result = await SourcingAgent(market_toolbox, llm=llm).run(market="US")

    assert result["category"] == "便携榨汁杯"
    assert result["gmv_index"] == 78
    assert result["reason"] == "增速稳定且竞争可接受"


async def test_sourcing_rejects_hallucinated_category(
    market_toolbox: FakeToolbox,
) -> None:
    llm = FakeLLM(_route({"选品专家": {"category": "不存在的类目", "reason": "幻觉"}}))

    result = await SourcingAgent(market_toolbox, llm=llm).run(market="US")

    assert result["category"] == "宠物饮水机"
    assert "热度 92" in result["reason"]


# ---------------- 上架 ----------------


_SOURCING = {
    "category": "宠物饮水机",
    "gmv_index": 92,
    "growth": 0.31,
    "selling_points": ["静音", "大容量"],
    "pain_points": ["水泵噪音大"],
}


async def test_listing_uses_llm_title_and_price() -> None:
    llm = FakeLLM(
        _route({"上架 Listing": {"title": "静音宠物饮水机 3L 大容量", "price": 42.5}})
    )

    draft = await ListingAgent(llm=llm).draft(sourcing=_SOURCING, market="US")

    assert draft["title"] == "静音宠物饮水机 3L 大容量"
    assert draft["price"] == 42.5
    assert draft["sku"].startswith("SKU-")


async def test_listing_rejects_out_of_range_price_and_empty_title() -> None:
    llm = FakeLLM(_route({"上架 Listing": {"title": "", "price": 9999}}))

    draft = await ListingAgent(llm=llm).draft(sourcing=_SOURCING, market="US")

    assert draft["title"] == "宠物饮水机 | 静音、大容量"
    assert draft["price"] == 39.9


# ---------------- 报活动 ----------------


async def test_campaign_uses_llm_choice_within_candidates(
    market_toolbox: FakeToolbox,
) -> None:
    llm = FakeLLM(_route({"活动运营": {"campaign_id": "CMP-SITE-WIDE"}}))

    campaign = await CampaignAgent(market_toolbox, llm=llm).select(
        market="US", category="宠物饮水机"
    )

    assert campaign["campaign_id"] == "CMP-SITE-WIDE"


async def test_campaign_rejects_hallucinated_id(
    market_toolbox: FakeToolbox,
) -> None:
    llm = FakeLLM(_route({"活动运营": {"campaign_id": "CMP-NOT-EXIST"}}))

    campaign = await CampaignAgent(market_toolbox, llm=llm).select(
        market="US", category="宠物饮水机"
    )

    assert campaign["campaign_id"] == "CMP-PET-SUMMER"


# ---------------- 数据分析 ----------------


async def test_analytics_uses_llm_insight(market_toolbox: FakeToolbox) -> None:
    llm = FakeLLM(_route({"数据分析师": {"insight": "宠物饮水机连续三周领跑，建议加投入。"}}))

    result = await AnalyticsAgent(market_toolbox, llm=llm).run(market="US")

    assert result["insight"] == "宠物饮水机连续三周领跑，建议加投入。"
    assert result["top_category"] == "宠物饮水机"


async def test_analytics_falls_back_when_insight_too_long(
    market_toolbox: FakeToolbox,
) -> None:
    llm = FakeLLM(_route({"数据分析师": {"insight": "太" * 400}}))

    result = await AnalyticsAgent(market_toolbox, llm=llm).run(market="US")

    assert "本周增长 18%" in result["insight"]


# ---------------- 全链路 ----------------


async def test_full_flow_uses_llm_decisions(market_toolbox: FakeToolbox) -> None:
    market_toolbox.set_response(
        "platform", "create_listing", lambda args: {**args, "status": "published"}
    )
    market_toolbox.set_response(
        "platform", "enroll_campaign", lambda args: {**args, "status": "enrolled"}
    )
    llm = FakeLLM(
        _route(
            {
                "任务拆解": {"steps": ["sourcing", "analytics", "listing", "campaign"]},
                "选品专家": {"category": "便携榨汁杯", "reason": "LLM 选品理由"},
                "上架 Listing": {"title": "便携榨汁杯 快充版", "price": 26.9},
                "活动运营": {"campaign_id": "CMP-SITE-WIDE"},
                "数据分析师": {"insight": "LLM 分析结论"},
            }
        )
    )
    approvals = ApprovalService(InMemoryApprovalRepository())
    runner = build_runner(market_toolbox, approvals, llm=llm)

    snapshot = await runner.start(goal="帮我选品、分析并上架报活动", market="US")

    assert snapshot["plan"] == ["sourcing", "analytics", "listing", "campaign"]
    assert snapshot["sourcing"]["category"] == "便携榨汁杯"
    assert snapshot["analytics"]["insight"] == "LLM 分析结论"
    assert snapshot["draft"]["title"] == "便携榨汁杯 快充版"
    assert snapshot["draft"]["price"] == 26.9

    await approvals.decide(snapshot["approval_id"], approved=True)
    second = await runner.resume(task_id=snapshot["task_id"], approved=True)
    assert second["campaign"]["campaign_id"] == "CMP-SITE-WIDE"

    await approvals.decide(second["approval_id"], approved=True)
    final = await runner.resume(task_id=snapshot["task_id"], approved=True)
    assert final["status"] == "completed"

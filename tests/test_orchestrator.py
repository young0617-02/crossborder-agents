"""编排测试：只读并行扇出、逐个审批、拒绝无副作用。"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from crossborder.guardrails import (
    ApprovalService,
    ApprovalStatus,
    InMemoryApprovalRepository,
)
from crossborder.orchestrator.graph import TaskRunner, TaskStateLost, build_runner
from tests.conftest import FakeToolbox

GOAL_FULL = "帮我选品、分析数据并上架报活动"
_WRITE_TOOLS = {"create_listing", "enroll_campaign"}


@dataclass
class Env:
    runner: TaskRunner
    toolbox: FakeToolbox
    approvals: ApprovalService


@pytest.fixture
def env(market_toolbox: FakeToolbox) -> Env:
    market_toolbox.set_response(
        "platform", "create_listing", lambda args: {**args, "status": "published"}
    )
    market_toolbox.set_response(
        "platform", "enroll_campaign", lambda args: {**args, "status": "enrolled"}
    )
    approvals = ApprovalService(InMemoryApprovalRepository())
    return Env(build_runner(market_toolbox, approvals), market_toolbox, approvals)


def _writes(toolbox: FakeToolbox) -> list[tuple[str, str, dict]]:
    """只统计真正的写工具调用。"""

    return [call for call in toolbox.calls if call[1] in _WRITE_TOOLS]


async def test_run_stops_at_approval_without_write(env: Env) -> None:
    snapshot = await env.runner.start(goal="帮我选品并上架", market="US")

    assert snapshot["status"] == "awaiting_approval"
    assert snapshot["approval_id"]
    assert snapshot["draft"]["title"].startswith("宠物饮水机")
    assert _writes(env.toolbox) == []

    pending = await env.approvals.pending()
    assert [record.id for record in pending] == [snapshot["approval_id"]]
    assert pending[0].arguments == snapshot["draft"]


async def test_approve_executes_write_exactly_once(env: Env) -> None:
    snapshot = await env.runner.start(goal="帮我选品并上架", market="US")
    await env.approvals.decide(
        snapshot["approval_id"], approved=True, reason="价格核对无误"
    )

    final = await env.runner.resume(
        task_id=snapshot["task_id"], approved=True, reason="价格核对无误"
    )

    assert final["status"] == "completed"
    assert final["result"]["listing"]["status"] == "published"
    assert final["rejection_reason"] is None
    assert [call[1] for call in _writes(env.toolbox)] == ["create_listing"]

    record = await env.approvals.get(snapshot["approval_id"])
    assert record.status is ApprovalStatus.APPROVED
    assert record.result == final["result"]["listing"]


async def test_reject_leaves_no_platform_side_effect(env: Env) -> None:
    snapshot = await env.runner.start(goal="帮我选品并上架", market="US")
    await env.approvals.decide(
        snapshot["approval_id"], approved=False, reason="定价过低"
    )

    final = await env.runner.resume(
        task_id=snapshot["task_id"], approved=False, reason="定价过低"
    )

    assert final["status"] == "rejected"
    assert final["rejection_reason"] == "定价过低"
    assert _writes(env.toolbox) == []

    record = await env.approvals.get(snapshot["approval_id"])
    assert record.status is ApprovalStatus.REJECTED
    assert record.result is None


async def test_sourcing_only_goal_completes_without_approval(env: Env) -> None:
    snapshot = await env.runner.start(goal="帮我选品", market="US")

    assert snapshot["status"] == "completed"
    assert snapshot["approval_id"] is None
    assert snapshot["sourcing"]["category"] == "宠物饮水机"
    assert await env.approvals.pending() == []


async def test_reads_fan_out_before_any_write(env: Env) -> None:
    snapshot = await env.runner.start(goal=GOAL_FULL, market="US")

    assert snapshot["plan"] == ["sourcing", "analytics", "listing", "campaign"]
    assert snapshot["sourcing"]["category"] == "宠物饮水机"
    assert snapshot["analytics"]["top_category"] == "宠物饮水机"

    used_reads = {
        call[1]
        for call in env.toolbox.calls
        if call[1] in {"list_top_categories", "analyze_reviews", "get_sales_summary"}
    }
    assert used_reads == {"list_top_categories", "analyze_reviews", "get_sales_summary"}
    assert _writes(env.toolbox) == []


async def test_two_sequential_approvals(env: Env) -> None:
    snapshot = await env.runner.start(goal=GOAL_FULL, market="US")
    first_id = snapshot["approval_id"]
    assert snapshot["interrupt"]["action"] == "上架商品"

    await env.approvals.decide(first_id, approved=True)
    second = await env.runner.resume(task_id=snapshot["task_id"], approved=True)

    assert second["status"] == "awaiting_approval"
    assert second["approval_id"] != first_id
    assert second["interrupt"]["action"] == "报名活动"
    assert second["result"]["listing"]["status"] == "published"
    assert second["campaign"]["campaign_id"] == "CMP-PET-SUMMER"

    await env.approvals.decide(second["approval_id"], approved=True)
    final = await env.runner.resume(task_id=snapshot["task_id"], approved=True)

    assert final["status"] == "completed"
    assert final["result"]["campaign"]["status"] == "enrolled"
    assert [call[1] for call in _writes(env.toolbox)] == [
        "create_listing",
        "enroll_campaign",
    ]
    assert await env.approvals.pending() == []


async def test_campaign_reject_keeps_enroll_untouched(env: Env) -> None:
    snapshot = await env.runner.start(goal=GOAL_FULL, market="US")
    await env.approvals.decide(snapshot["approval_id"], approved=True)
    second = await env.runner.resume(task_id=snapshot["task_id"], approved=True)

    await env.approvals.decide(
        second["approval_id"], approved=False, reason="活动与类目不匹配"
    )
    final = await env.runner.resume(
        task_id=snapshot["task_id"], approved=False, reason="活动与类目不匹配"
    )

    assert final["status"] == "rejected"
    assert final["result"]["listing"]["status"] == "published"
    assert "campaign" not in (final["result"] or {})
    assert [call[1] for call in _writes(env.toolbox)] == ["create_listing"]


async def test_campaign_goal_implies_listing_first(env: Env) -> None:
    snapshot = await env.runner.start(goal="帮我报活动", market="US")

    assert "listing" in snapshot["plan"]
    assert "campaign" in snapshot["plan"]
    assert snapshot["interrupt"]["action"] == "上架商品"


async def test_resume_unknown_task_raises_state_lost(env: Env) -> None:
    with pytest.raises(TaskStateLost):
        await env.runner.resume(task_id="not-exist", approved=True)

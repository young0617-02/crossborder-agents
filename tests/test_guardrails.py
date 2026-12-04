"""审批护栏测试：快照登记、状态机、幂等与冲突。"""

from __future__ import annotations

import pytest

from crossborder.guardrails import (
    ApprovalConflict,
    ApprovalNotFound,
    ApprovalService,
    ApprovalStatus,
    InMemoryApprovalRepository,
)


@pytest.fixture
def service() -> ApprovalService:
    return ApprovalService(InMemoryApprovalRepository())


async def test_register_creates_pending_snapshot(service: ApprovalService) -> None:
    record = await service.register(
        task_id="task-1",
        action="上架商品",
        server="platform",
        tool="create_listing",
        arguments={"sku": "SKU-001", "title": "静音宠物饮水机", "price": 39.9},
    )

    assert record.id
    assert record.status is ApprovalStatus.PENDING
    assert record.arguments["sku"] == "SKU-001"
    assert record.decided_at is None


async def test_register_isolates_arguments_from_caller(service: ApprovalService) -> None:
    args = {"sku": "SKU-001", "price": 39.9}
    record = await service.register(
        task_id="task-1",
        action="上架商品",
        server="platform",
        tool="create_listing",
        arguments=args,
    )

    args["price"] = 0.01  # 调用方事后修改不应影响已登记快照

    assert record.arguments["price"] == 39.9


async def test_approve_moves_to_approved(service: ApprovalService) -> None:
    record = await service.register(
        task_id="task-1",
        action="上架商品",
        server="platform",
        tool="create_listing",
        arguments={"sku": "SKU-001"},
    )

    decided = await service.decide(record.id, approved=True, reason="价格核对无误")

    assert decided.status is ApprovalStatus.APPROVED
    assert decided.decided_at is not None
    assert decided.reason == "价格核对无误"


async def test_reject_moves_to_rejected(service: ApprovalService) -> None:
    record = await service.register(
        task_id="task-1",
        action="上架商品",
        server="platform",
        tool="create_listing",
        arguments={"sku": "SKU-001"},
    )

    decided = await service.decide(record.id, approved=False, reason="定价过低")

    assert decided.status is ApprovalStatus.REJECTED
    assert decided.reason == "定价过低"


async def test_decide_twice_raises_conflict(service: ApprovalService) -> None:
    record = await service.register(
        task_id="task-1",
        action="上架商品",
        server="platform",
        tool="create_listing",
        arguments={"sku": "SKU-001"},
    )
    await service.decide(record.id, approved=True)

    with pytest.raises(ApprovalConflict):
        await service.decide(record.id, approved=False)


async def test_pending_only_lists_unresolved(service: ApprovalService) -> None:
    first = await service.register(
        task_id="task-1",
        action="上架商品",
        server="platform",
        tool="create_listing",
        arguments={"sku": "SKU-001"},
    )
    second = await service.register(
        task_id="task-2",
        action="报名活动",
        server="platform",
        tool="enroll_campaign",
        arguments={"sku": "SKU-002"},
    )
    await service.decide(first.id, approved=True)

    pending = await service.pending()

    assert [item.id for item in pending] == [second.id]


async def test_get_unknown_raises_not_found(service: ApprovalService) -> None:
    with pytest.raises(ApprovalNotFound):
        await service.get("no-such-id")


async def test_record_result_after_execution(service: ApprovalService) -> None:
    record = await service.register(
        task_id="task-1",
        action="上架商品",
        server="platform",
        tool="create_listing",
        arguments={"sku": "SKU-001"},
    )
    await service.decide(record.id, approved=True)

    updated = await service.record_result(record.id, {"status": "published"})

    assert updated.result == {"status": "published"}

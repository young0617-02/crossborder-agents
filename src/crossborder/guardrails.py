"""审批护栏：写操作参数快照登记 + 待审/批准/拒绝状态机。

设计要点：``ApprovalService`` 只负责状态流转，不执行副作用；
真正落地由编排层在审批通过后调用平台工具完成。
"""

from __future__ import annotations

import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Protocol, runtime_checkable


class ApprovalStatus(str, Enum):
    """审批状态。"""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass
class ApprovalRecord:
    """一次待审批动作的完整快照。"""

    id: str
    task_id: str
    action: str
    server: str
    tool: str
    arguments: dict[str, Any]
    status: ApprovalStatus = ApprovalStatus.PENDING
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    decided_at: datetime | None = None
    reason: str | None = None
    result: dict[str, Any] | None = None


class ApprovalNotFound(KeyError):
    """审批记录不存在。"""


class ApprovalConflict(RuntimeError):
    """审批记录已决议，不可重复决议。"""


@runtime_checkable
class ApprovalRepository(Protocol):
    """审批记录存储协议：内存与 PostgreSQL 两种实现共用。"""

    async def add(self, record: ApprovalRecord) -> None: ...

    async def get(self, approval_id: str) -> ApprovalRecord | None: ...

    async def save(self, record: ApprovalRecord) -> None: ...

    async def list(self, status: ApprovalStatus | None = None) -> list[ApprovalRecord]: ...


class InMemoryApprovalRepository:
    """进程内实现：零依赖，用于开发与测试。"""

    def __init__(self) -> None:
        self._items: dict[str, ApprovalRecord] = {}

    async def add(self, record: ApprovalRecord) -> None:
        self._items[record.id] = deepcopy(record)

    async def get(self, approval_id: str) -> ApprovalRecord | None:
        record = self._items.get(approval_id)
        return deepcopy(record) if record is not None else None

    async def save(self, record: ApprovalRecord) -> None:
        self._items[record.id] = deepcopy(record)

    async def list(self, status: ApprovalStatus | None = None) -> list[ApprovalRecord]:
        items = [
            deepcopy(record)
            for record in self._items.values()
            if status is None or record.status is status
        ]
        items.sort(key=lambda record: record.created_at)
        return items


class ApprovalService:
    """审批护栏服务。"""

    def __init__(self, repository: ApprovalRepository) -> None:
        self._repository = repository

    async def register(
        self,
        *,
        task_id: str,
        action: str,
        server: str,
        tool: str,
        arguments: dict[str, Any],
    ) -> ApprovalRecord:
        """登记参数快照，返回 pending 记录（不执行任何副作用）。"""

        record = ApprovalRecord(
            id=uuid.uuid4().hex,
            task_id=task_id,
            action=action,
            server=server,
            tool=tool,
            arguments=deepcopy(arguments),
        )
        await self._repository.add(record)
        return deepcopy(record)

    async def get(self, approval_id: str) -> ApprovalRecord:
        record = await self._repository.get(approval_id)
        if record is None:
            raise ApprovalNotFound(approval_id)
        return record

    async def pending(self) -> list[ApprovalRecord]:
        """列出所有待审记录。"""

        return await self._repository.list(ApprovalStatus.PENDING)

    async def decide(
        self, approval_id: str, *, approved: bool, reason: str | None = None
    ) -> ApprovalRecord:
        """人工决议；仅 pending 可决议，重复决议抛 ``ApprovalConflict``。"""

        record = await self.get(approval_id)
        if record.status is not ApprovalStatus.PENDING:
            raise ApprovalConflict(f"审批 {approval_id} 已处于 {record.status.value} 状态")

        record.status = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
        record.decided_at = datetime.now(timezone.utc)
        record.reason = reason
        await self._repository.save(record)
        return record

    async def record_result(
        self, approval_id: str, result: dict[str, Any]
    ) -> ApprovalRecord:
        """记录审批通过后的落地结果。"""

        record = await self.get(approval_id)
        record.result = deepcopy(result)
        await self._repository.save(record)
        return record

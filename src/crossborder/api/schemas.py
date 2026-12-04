"""API 请求/响应模型。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from crossborder.guardrails import ApprovalRecord


class RunRequest(BaseModel):
    """发起一次运营任务。"""

    goal: str = Field(min_length=1, max_length=200, examples=["帮我选品并上架"])
    market: str = Field(default="US", min_length=2, max_length=8)


class DecisionRequest(BaseModel):
    """人工审批决议。"""

    approved: bool
    reason: str | None = Field(default=None, max_length=500)


def approval_to_public(record: ApprovalRecord) -> dict[str, Any]:
    """审批记录转 JSON 友好结构。"""

    return {
        "id": record.id,
        "task_id": record.task_id,
        "action": record.action,
        "server": record.server,
        "tool": record.tool,
        "arguments": record.arguments,
        "status": record.status.value,
        "created_at": record.created_at.isoformat(),
        "decided_at": record.decided_at.isoformat() if record.decided_at else None,
        "reason": record.reason,
        "result": record.result,
    }

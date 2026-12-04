"""编排流程状态定义。"""

from __future__ import annotations

from typing import Any, TypedDict


class WorkflowState(TypedDict, total=False):
    """LangGraph 在节点间传递的状态。

    status 取值：running / awaiting_approval / approved / rejected / completed
    """

    task_id: str
    goal: str
    market: str
    plan: list[str]

    # 只读 Agent 产出（并行扇出，各写各的 key）
    sourcing: dict[str, Any]
    analytics: dict[str, Any]

    # 写操作提案
    draft: dict[str, Any]
    campaign: dict[str, Any]
    campaign_proposal: dict[str, Any]
    approval_id: str | None

    # 写操作落地结果
    listing_result: dict[str, Any] | None
    campaign_result: dict[str, Any] | None

    status: str
    rejection_reason: str | None

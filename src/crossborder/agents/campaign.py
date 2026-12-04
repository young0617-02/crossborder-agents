"""报活动 Agent：读取活动规则并给出报名建议；报名写操作由审批通过后执行。

LLM 只能在真实候选活动中选择，幻觉出的 campaign_id 会被拒绝并回退到流量最高策略。
"""

from __future__ import annotations

import json
from typing import Any

from crossborder.llm import LLMClient
from crossborder.mcp.toolbox import Toolbox

_SYSTEM_PROMPT = (
    "你是跨境电商活动运营。根据类目与候选活动，选择一个最合适的活动。"
    "只输出 JSON：{\"campaign_id\": \"候选活动ID\"}，必须严格来自候选列表。"
)


class CampaignError(RuntimeError):
    """无匹配活动，无法给出报名建议。"""


class CampaignAgent:
    """报活动专职 Agent。

    技能边界：``select`` 只读活动规则；真正的 ``enroll_campaign`` 写调用
    由编排层在审批通过后执行，Agent 自身不产生副作用。
    """

    name = "campaign"

    def __init__(self, toolbox: Toolbox, llm: LLMClient | None = None) -> None:
        self._toolbox = toolbox
        self._llm = llm

    async def select(self, *, market: str, category: str) -> dict[str, Any]:
        """按类目匹配度选出流量最高的可报名活动（LLM 优先）。"""

        campaigns = (
            await self._toolbox.call("platform", "list_campaigns", {"market": market})
        ) or []
        eligible = [
            item
            for item in campaigns
            if not item.get("categories") or category in item["categories"]
        ]
        if not eligible:
            raise CampaignError(f"市场 {market} 无匹配类目「{category}」的活动")

        best = max(eligible, key=lambda item: item.get("traffic_index", 0))
        if self._llm is None:
            return best

        payload = await self._llm.complete_json(
            system=_SYSTEM_PROMPT,
            user=json.dumps(
                {"market": market, "category": category, "candidates": eligible},
                ensure_ascii=False,
            ),
        )
        chosen = _match_campaign(eligible, payload)
        return chosen or best

    def proposal(self, *, sku: str, campaign: dict[str, Any]) -> dict[str, Any]:
        """生成报名参数快照。"""

        return {"sku": sku, "campaign_id": campaign["campaign_id"]}


def _match_campaign(
    eligible: list[dict[str, Any]], payload: dict[str, Any] | None
) -> dict[str, Any] | None:
    """LLM 选中的活动必须存在于候选列表。"""

    if not payload:
        return None
    campaign_id = payload.get("campaign_id")
    if not isinstance(campaign_id, str):
        return None
    return next(
        (item for item in eligible if item.get("campaign_id") == campaign_id), None
    )

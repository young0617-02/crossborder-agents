"""任务拆解：LLM 优先，失败或输出非法时回退到规则化拆解。

业务规则：报名活动需要商品 SKU，因此 plan 中出现 ``campaign`` 时自动包含 ``listing``；
所有写操作都依赖选品结果，因此 ``sourcing`` 始终保留。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from crossborder.llm import LLMClient

_ALLOWED_STEPS = ("sourcing", "analytics", "listing", "campaign")

_SYSTEM_PROMPT = (
    "你是跨境电商运营主管，负责把用户目标拆解为执行步骤。"
    "只输出 JSON：{\"steps\": [...]}；steps 只能取 "
    "sourcing（选品）、analytics（数据分析）、listing（上架）、campaign（报活动）。"
    "报名活动依赖商品 SKU，因此出现 campaign 时必须包含 listing。不要输出其他内容。"
)


@dataclass(frozen=True, slots=True)
class Plan:
    """Manager 拆解出的执行步骤（有序）。"""

    steps: tuple[str, ...]


@runtime_checkable
class Planner(Protocol):
    """拆解协议：规则与 LLM 两种实现共用。"""

    async def plan(self, *, goal: str, market: str) -> Plan: ...


class RuleBasedPlanner:
    """基于关键词的确定性拆解。"""

    _LISTING_KEYWORDS = ("上架", "发布", "listing")
    _ANALYTICS_KEYWORDS = ("分析", "复盘", "数据", "增长")
    _CAMPAIGN_KEYWORDS = ("报活动", "报名", "活动", "营销")

    async def plan(self, *, goal: str, market: str) -> Plan:
        lowered = goal.lower()

        needs_campaign = any(keyword in lowered for keyword in self._CAMPAIGN_KEYWORDS)
        needs_listing = any(
            keyword in lowered for keyword in self._LISTING_KEYWORDS
        ) or needs_campaign

        steps: list[str] = ["sourcing"]
        if any(keyword in lowered for keyword in self._ANALYTICS_KEYWORDS):
            steps.append("analytics")
        if needs_listing:
            steps.append("listing")
        if needs_campaign:
            steps.append("campaign")
        return Plan(tuple(steps))


class LLMPlanner:
    """LLM 拆解；输出非法时回退到 ``fallback``（默认规则拆解）。"""

    def __init__(
        self, llm: LLMClient, fallback: Planner | None = None
    ) -> None:
        self._llm = llm
        self._fallback = fallback or RuleBasedPlanner()

    async def plan(self, *, goal: str, market: str) -> Plan:
        payload = await self._llm.complete_json(
            system=_SYSTEM_PROMPT,
            user=json.dumps({"goal": goal, "market": market}, ensure_ascii=False),
        )
        steps = _normalize_steps(payload.get("steps")) if payload else None
        if steps is None:
            return await self._fallback.plan(goal=goal, market=market)
        return Plan(steps)


def _normalize_steps(raw: Any) -> tuple[str, ...] | None:
    """校验并规范化 LLM 给出的步骤；无合法步骤时返回 None。"""

    if not isinstance(raw, list):
        return None

    chosen = {step for step in raw if isinstance(step, str) and step in _ALLOWED_STEPS}
    if not chosen:
        return None

    chosen.add("sourcing")
    if "campaign" in chosen:
        chosen.add("listing")
    return tuple(step for step in _ALLOWED_STEPS if step in chosen)

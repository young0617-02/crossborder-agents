"""选品 Agent：只读市场数据，产出结构化选品结论。

决策优先交给 LLM，但选中的类目必须来自真实榜单；否则回退到 GMV 最高策略。
"""

from __future__ import annotations

import json
from typing import Any

from crossborder.llm import LLMClient
from crossborder.mcp.toolbox import Toolbox

_SYSTEM_PROMPT = (
    "你是跨境电商选品专家。根据给定类目榜单选择一个最适合进入的类目。"
    "只输出 JSON：{\"category\": \"榜单中的类目名\", \"reason\": \"不超过80字的理由\"}。"
    "category 必须严格来自榜单，不得虚构。"
)


class SourcingError(RuntimeError):
    """选品失败（无可用数据）。"""


class SourcingAgent:
    """选品专职 Agent。

    技能边界：只调用 ``market_data`` Server 的只读工具，不触碰平台写操作。
    """

    name = "sourcing"

    def __init__(self, toolbox: Toolbox, llm: LLMClient | None = None) -> None:
        self._toolbox = toolbox
        self._llm = llm

    async def run(self, *, market: str) -> dict[str, Any]:
        board = await self._toolbox.call(
            "market_data", "list_top_categories", {"market": market, "limit": 3}
        )
        if not board:
            raise SourcingError(f"市场 {market} 无可用类目榜单")

        best = max(board, key=lambda item: item.get("gmv_index", 0))
        growth = best.get("growth") or 0
        reason = (
            f"{best['category']} 热度 {best.get('gmv_index')}、"
            f"增速 {growth:.0%}，竞争度 {best.get('competition', '未知')}"
        )

        if self._llm is not None:
            payload = await self._llm.complete_json(
                system=_SYSTEM_PROMPT,
                user=json.dumps(
                    {"market": market, "categories": board}, ensure_ascii=False
                ),
            )
            chosen = _match_category(board, payload)
            if chosen is not None:
                best = chosen
                candidate_reason = _valid_reason(payload)
                if candidate_reason is not None:
                    reason = candidate_reason

        insight = (
            await self._toolbox.call(
                "market_data",
                "analyze_reviews",
                {"category": best["category"], "market": market},
            )
            or {}
        )

        return {
            "category": best["category"],
            "gmv_index": best.get("gmv_index"),
            "growth": best.get("growth") or 0,
            "competition": best.get("competition"),
            "pain_points": insight.get("pain_points", []),
            "selling_points": insight.get("selling_points", []),
            "reason": reason,
        }


def _match_category(
    board: list[dict[str, Any]], payload: dict[str, Any] | None
) -> dict[str, Any] | None:
    """LLM 选中的类目必须能在榜单中精确匹配。"""

    if not payload:
        return None
    category = payload.get("category")
    if not isinstance(category, str):
        return None
    return next((item for item in board if item.get("category") == category), None)


def _valid_reason(payload: dict[str, Any] | None) -> str | None:
    if not payload:
        return None
    reason = payload.get("reason")
    if not isinstance(reason, str):
        return None
    reason = reason.strip()
    return reason if 1 <= len(reason) <= 200 else None

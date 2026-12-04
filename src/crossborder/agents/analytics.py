"""数据分析 Agent：只读销售概览，产出市场洞察。

数值字段始终来自工具，LLM 只负责生成结论文案；文案非法时回退到模板。
"""

from __future__ import annotations

import json
from typing import Any

from crossborder.llm import LLMClient
from crossborder.mcp.toolbox import Toolbox

_SYSTEM_PROMPT = (
    "你是跨境电商数据分析师。根据销售概览写一句运营结论。"
    "只输出 JSON：{\"insight\": \"不超过120字的结论\"}，不要编造数字。"
)

_MAX_INSIGHT = 300
_MIN_INSIGHT = 5


class AnalyticsError(RuntimeError):
    """数据分析失败（无可用数据）。"""


class AnalyticsAgent:
    """数据分析专职 Agent。

    技能边界：只调用 ``market_data`` Server 的只读工具。
    """

    name = "analytics"

    def __init__(self, toolbox: Toolbox, llm: LLMClient | None = None) -> None:
        self._toolbox = toolbox
        self._llm = llm

    async def run(self, *, market: str) -> dict[str, Any]:
        summary = await self._toolbox.call(
            "market_data", "get_sales_summary", {"market": market}
        )
        if not summary or not summary.get("top_category"):
            raise AnalyticsError(f"市场 {market} 无可用销售概览")

        growth = summary.get("week_growth") or 0
        aov = summary.get("avg_order_value")
        insight = f"{summary['top_category']} 本周增长 {growth:.0%}，客单价 ${aov}"

        if self._llm is not None:
            payload = await self._llm.complete_json(
                system=_SYSTEM_PROMPT,
                user=json.dumps(
                    {"market": market, "summary": summary}, ensure_ascii=False
                ),
            )
            candidate = _valid_insight(payload)
            if candidate is not None:
                insight = candidate

        return {**summary, "insight": insight}


def _valid_insight(payload: dict[str, Any] | None) -> str | None:
    if not payload:
        return None
    insight = payload.get("insight")
    if not isinstance(insight, str):
        return None
    insight = insight.strip()
    return insight if _MIN_INSIGHT <= len(insight) <= _MAX_INSIGHT else None

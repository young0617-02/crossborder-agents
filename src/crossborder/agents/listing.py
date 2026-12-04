"""上架 Agent：只生成 Listing 草稿，写操作交给审批通过后的编排层执行。

标题与定价可由 LLM 生成，但必须通过边界校验（标题长度、价格区间）；
不合法字段逐个回退到确定性策略。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from crossborder.llm import LLMClient

# 类目 -> 建议售价（美元），示例定价策略
_PRICE_TABLE: dict[str, float] = {
    "宠物饮水机": 39.9,
    "便携榨汁杯": 25.9,
    "露营折叠桌": 49.9,
}
_DEFAULT_PRICE = 29.9

_MIN_PRICE, _MAX_PRICE = 5.0, 500.0
_MIN_TITLE, _MAX_TITLE = 5, 120

_SYSTEM_PROMPT = (
    "你是跨境电商上架 Listing 运营。根据选品信息生成英文或中文商品标题与售价。"
    "只输出 JSON：{\"title\": \"标题\", \"price\": 数字}。"
    "标题 5-120 字，售价 5-500 美元，不得包含促销违规词。"
)


class ListingAgent:
    """上架专职 Agent。

    技能边界：只负责把选品结论转成 Listing 草稿，**不调用任何写工具**，
    从而保证「未审批不产生副作用」。
    """

    name = "listing"

    def __init__(self, llm: LLMClient | None = None) -> None:
        self._llm = llm

    async def draft(self, *, sourcing: dict[str, Any], market: str) -> dict[str, Any]:
        category = sourcing.get("category")
        if not category:
            raise ValueError("选品结果缺少 category，无法生成 Listing 草稿")

        selling_points = sourcing.get("selling_points") or []
        highlight = "、".join(selling_points[:2]) or "高性价比"
        sku = "SKU-" + hashlib.sha1(
            f"{category}:{market}".encode("utf-8")
        ).hexdigest()[:8].upper()
        title = f"{category} | {highlight}"
        price = _PRICE_TABLE.get(category, _DEFAULT_PRICE)

        if self._llm is not None:
            payload = await self._llm.complete_json(
                system=_SYSTEM_PROMPT,
                user=json.dumps(
                    {
                        "market": market,
                        "category": category,
                        "selling_points": selling_points,
                        "pain_points": sourcing.get("pain_points", []),
                    },
                    ensure_ascii=False,
                ),
            )
            if payload:
                title = _valid_title(payload.get("title")) or title
                price = _valid_price(payload.get("price")) or price

        return {
            "sku": sku,
            "title": title,
            "price": price,
            "market": market,
        }


def _valid_title(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    title = value.strip()
    return title if _MIN_TITLE <= len(title) <= _MAX_TITLE else None


def _valid_price(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    price = round(float(value), 2)
    return price if _MIN_PRICE <= price <= _MAX_PRICE else None

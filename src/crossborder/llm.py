"""LLM 客户端：OpenAI 兼容 Chat Completions，只产出结构化 JSON。

所有决策点共用 :class:`LLMClient`：网络异常、超时、返回非 JSON 等情况
一律返回 ``None``，由调用方回退到确定性策略，保证流程不依赖模型可用性。
"""

from __future__ import annotations

import json
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class LLMClient(Protocol):
    """决策用 LLM 协议，便于测试注入假实现。"""

    async def complete_json(
        self, *, system: str, user: str
    ) -> dict[str, Any] | None: ...


class OpenAICompatibleLLM:
    """基于 OpenAI SDK 的兼容实现（ModelScope / DeepSeek 等同协议）。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float = 30.0,
    ) -> None:
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(
            api_key=api_key, base_url=base_url, timeout=timeout
        )
        self._model = model

    async def complete_json(
        self, *, system: str, user: str
    ) -> dict[str, Any] | None:
        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0,
            )
            content = response.choices[0].message.content or ""
        except Exception:  # noqa: BLE001 - 任何失败都回退到确定性策略
            return None
        return extract_json_object(content)


def extract_json_object(raw: str) -> dict[str, Any] | None:
    """从模型输出中提取第一个 JSON 对象，兼容 ```json 围栏与多余说明文字。"""

    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None

"""平台 HTTP 客户端：Bearer 鉴权、超时、重试与错误映射。

设计目标：凭据与地址到位即可切换到真实平台，未配置时 MCP Server 继续使用
示例数据。接口路径集中在此文件，接入真实平台时只需调整这里。
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

# 可重试的状态码：限流与服务端错误
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class PlatformAPIError(RuntimeError):
    """平台接口错误。``retryable`` 表示该错误是否由瞬时故障引起。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class PlatformClient:
    """真实平台接口的异步客户端。"""

    def __init__(
        self,
        base_url: str,
        token: str = "",
        *,
        timeout: float = 10.0,
        max_retries: int = 2,
        backoff: float = 0.2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            timeout=httpx.Timeout(timeout),
            headers=headers,
            transport=transport,
        )
        self._max_retries = max(0, max_retries)
        self._backoff = max(0.0, backoff)

    async def __aenter__(self) -> "PlatformClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    # ---------------- 只读接口 ----------------

    async def list_top_categories(
        self, *, market: str = "US", limit: int = 3
    ) -> list[dict[str, Any]]:
        return await self._request(
            "GET", "market/categories", params={"market": market, "limit": limit}
        )

    async def analyze_reviews(
        self, *, category: str, market: str = "US"
    ) -> dict[str, Any]:
        return await self._request(
            "GET", "market/reviews", params={"category": category, "market": market}
        )

    async def get_sales_summary(self, *, market: str = "US") -> dict[str, Any]:
        return await self._request(
            "GET", "market/sales-summary", params={"market": market}
        )

    async def list_campaigns(self, *, market: str = "US") -> list[dict[str, Any]]:
        return await self._request("GET", "campaigns", params={"market": market})

    # ---------------- 写接口 ----------------

    async def create_listing(
        self, *, sku: str, title: str, price: float, market: str = "US"
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "listings",
            json={"sku": sku, "title": title, "price": price, "market": market},
        )

    async def enroll_campaign(
        self, *, sku: str, campaign_id: str
    ) -> dict[str, Any]:
        return await self._request(
            "POST", "campaigns/enroll", json={"sku": sku, "campaign_id": campaign_id}
        )

    # ---------------- 传输与重试 ----------------

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        error: PlatformAPIError | None = None

        for attempt in range(self._max_retries + 1):
            try:
                response = await self._client.request(
                    method, path, params=params, json=json
                )
            except httpx.TimeoutException as exc:
                error = PlatformAPIError(
                    f"平台接口超时: {method} {path}", retryable=True
                )
                error.__cause__ = exc
            except httpx.HTTPError as exc:
                error = PlatformAPIError(
                    f"平台接口请求失败: {exc}", retryable=True
                )
                error.__cause__ = exc
            else:
                if response.status_code < 400:
                    return _decode(response)
                retryable = response.status_code in _RETRYABLE_STATUS
                error = PlatformAPIError(
                    f"平台接口返回 {response.status_code}: {_error_detail(response)}",
                    status_code=response.status_code,
                    retryable=retryable,
                )
                if not retryable:
                    raise error

            if attempt < self._max_retries and self._backoff:
                await asyncio.sleep(self._backoff * (2**attempt))

        assert error is not None  # 循环至少执行一次
        raise error


def _decode(response: httpx.Response) -> Any:
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError as exc:
        raise PlatformAPIError(
            "平台接口返回非 JSON 内容",
            status_code=response.status_code,
            retryable=False,
        ) from exc


def _error_detail(response: httpx.Response) -> str:
    """尽量从错误响应中提取可读信息，避免把整段 HTML 抛给上层。"""

    try:
        payload = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(payload, dict):
        for key in ("detail", "error", "message"):
            value = payload.get(key)
            if isinstance(value, str):
                return value[:200]
    return str(payload)[:200]

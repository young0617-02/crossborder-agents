"""平台适配层测试：Bearer 鉴权、重试与错误映射（不联网）。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from crossborder.platform.client import PlatformAPIError, PlatformClient


def _client(handler: Any, *, max_retries: int = 2) -> PlatformClient:
    return PlatformClient(
        "https://api.example.com",
        "secret-token",
        max_retries=max_retries,
        backoff=0,
        transport=httpx.MockTransport(handler),
    )


async def test_list_campaigns_sends_bearer_and_query() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization")
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["market"] = request.url.params.get("market")
        return httpx.Response(200, json=[{"campaign_id": "CMP-1"}])

    client = _client(handler)
    try:
        data = await client.list_campaigns(market="US")
    finally:
        await client.close()

    assert seen == {
        "auth": "Bearer secret-token",
        "method": "GET",
        "path": "/campaigns",
        "market": "US",
    }
    assert data == [{"campaign_id": "CMP-1"}]


async def test_create_listing_posts_json_body() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"sku": "SKU-1", "status": "published"})

    client = _client(handler)
    try:
        result = await client.create_listing(
            sku="SKU-1", title="标题", price=19.9, market="US"
        )
    finally:
        await client.close()

    assert seen["body"] == {
        "sku": "SKU-1",
        "title": "标题",
        "price": 19.9,
        "market": "US",
    }
    assert result["status"] == "published"


async def test_retries_on_429_then_succeeds() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"detail": "rate limited"})
        return httpx.Response(200, json={"ok": True})

    client = _client(handler)
    try:
        result = await client.get_sales_summary(market="US")
    finally:
        await client.close()

    assert attempts == 2
    assert result == {"ok": True}


async def test_retries_exhausted_on_5xx_raises_mapped_error() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503, json={"detail": "unavailable"})

    client = _client(handler, max_retries=2)
    try:
        with pytest.raises(PlatformAPIError) as info:
            await client.analyze_reviews(category="宠物饮水机", market="US")
    finally:
        await client.close()

    assert attempts == 3
    assert info.value.status_code == 503
    assert info.value.retryable is True


async def test_4xx_is_not_retried() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(404, json={"detail": "not found"})

    client = _client(handler)
    try:
        with pytest.raises(PlatformAPIError) as info:
            await client.list_campaigns(market="US")
    finally:
        await client.close()

    assert attempts == 1
    assert info.value.status_code == 404
    assert info.value.retryable is False


async def test_timeout_is_retried_then_mapped() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectTimeout("timeout", request=request)

    client = _client(handler, max_retries=1)
    try:
        with pytest.raises(PlatformAPIError) as info:
            await client.list_top_categories(market="US")
    finally:
        await client.close()

    assert attempts == 2
    assert info.value.status_code is None
    assert info.value.retryable is True

"""PostgreSQL 存储集成测试。

默认跳过；需要真实数据库时：

    $env:CB_TEST_POSTGRES="1"
    uv run pytest tests/test_postgres_repository.py -q
"""

from __future__ import annotations

import os
import uuid

import pytest

from crossborder.config import get_settings
from crossborder.db import PostgresApprovalRepository
from crossborder.guardrails import ApprovalService, ApprovalStatus

DSN = os.getenv("CB_TEST_POSTGRES_DSN") or get_settings().database_url

pytestmark = pytest.mark.skipif(
    os.getenv("CB_TEST_POSTGRES") != "1",
    reason="需要 PostgreSQL：设置 CB_TEST_POSTGRES=1 启用",
)


async def test_postgres_approval_roundtrip() -> None:
    repository = PostgresApprovalRepository(DSN)
    await repository.connect()
    service = ApprovalService(repository)
    task_id = f"pg-test-{uuid.uuid4().hex[:8]}"

    try:
        record = await service.register(
            task_id=task_id,
            action="上架商品",
            server="platform",
            tool="create_listing",
            arguments={"sku": "PG-001", "price": 1.5},
        )

        fetched = await service.get(record.id)
        assert fetched.arguments == {"sku": "PG-001", "price": 1.5}
        assert fetched.status is ApprovalStatus.PENDING

        await service.decide(record.id, approved=True, reason="ok")
        await service.record_result(record.id, {"status": "published"})

        saved = await service.get(record.id)
        assert saved.status is ApprovalStatus.APPROVED
        assert saved.result == {"status": "published"}
        assert record.id not in [item.id for item in await service.pending()]
    finally:
        # 清理本用例数据，避免污染开发库
        if repository._pool is not None:
            await repository._pool.execute(
                "DELETE FROM approvals WHERE task_id = $1", task_id
            )
        await repository.close()

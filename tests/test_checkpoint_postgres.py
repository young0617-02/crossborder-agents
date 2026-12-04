"""PostgreSQL 图检查点：验证进程重启后可恢复进行中的任务。

默认跳过；需要真实数据库时：

    $env:CB_TEST_POSTGRES="1"
    uv run pytest tests/test_checkpoint_postgres.py -q
"""

from __future__ import annotations

import os

import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from crossborder.config import get_settings
from crossborder.guardrails import ApprovalService, InMemoryApprovalRepository
from crossborder.orchestrator.graph import build_runner
from tests.conftest import FakeToolbox

DSN = os.getenv("CB_TEST_POSTGRES_DSN") or get_settings().database_url

pytestmark = pytest.mark.skipif(
    os.getenv("CB_TEST_POSTGRES") != "1",
    reason="需要 PostgreSQL：设置 CB_TEST_POSTGRES=1 启用",
)


def _toolbox() -> FakeToolbox:
    box = FakeToolbox(
        {
            ("market_data", "list_top_categories"): [
                {"category": "宠物饮水机", "gmv_index": 92, "growth": 0.31, "competition": "中"}
            ],
            ("market_data", "analyze_reviews"): {
                "pain_points": [],
                "selling_points": ["静音"],
                "avg_rating": 4.1,
            },
        }
    )
    box.set_response(
        "platform", "create_listing", lambda args: {**args, "status": "published"}
    )
    return box


async def _cleanup(thread_id: str) -> None:
    """清理本用例写入的检查点，避免污染开发库。"""

    import psycopg

    async with await psycopg.AsyncConnection.connect(DSN) as conn:
        for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
            await conn.execute(f"DELETE FROM {table} WHERE thread_id = %s", (thread_id,))


async def test_task_resumes_after_process_restart() -> None:
    toolbox = _toolbox()
    approvals = ApprovalService(InMemoryApprovalRepository())

    async with AsyncPostgresSaver.from_conn_string(DSN) as saver:
        await saver.setup()
        first_runner = build_runner(toolbox, approvals, checkpointer=saver)
        snapshot = await first_runner.start(goal="帮我选品并上架", market="US")
        task_id = snapshot["task_id"]
        assert snapshot["status"] == "awaiting_approval"

    # 连接关闭 = 进程重启；新连接 + 新图实例只靠数据库检查点恢复
    async with AsyncPostgresSaver.from_conn_string(DSN) as saver:
        second_runner = build_runner(toolbox, approvals, checkpointer=saver)
        final = await second_runner.resume(task_id=task_id, approved=True)

    assert final["status"] == "completed"
    assert final["result"]["listing"]["status"] == "published"

    await _cleanup(task_id)

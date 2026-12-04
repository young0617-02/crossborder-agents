"""审批记录持久化：PostgreSQL 实现与存储工厂。

PostgreSQL 需先建库（示例）::

    CREATE DATABASE crossborder_agents;
"""

from __future__ import annotations

import json

import asyncpg

from crossborder.config import Settings
from crossborder.guardrails import (
    ApprovalRecord,
    ApprovalRepository,
    ApprovalStatus,
    InMemoryApprovalRepository,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    id          text PRIMARY KEY,
    task_id     text NOT NULL,
    action      text NOT NULL,
    server      text NOT NULL,
    tool        text NOT NULL,
    arguments   jsonb NOT NULL DEFAULT '{}'::jsonb,
    status      text NOT NULL,
    created_at  timestamptz NOT NULL,
    decided_at  timestamptz,
    reason      text,
    result      jsonb
);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals (status);
"""

_COLUMNS = (
    "id, task_id, action, server, tool, arguments, status, "
    "created_at, decided_at, reason, result"
)


def _to_record(row: asyncpg.Record) -> ApprovalRecord:
    return ApprovalRecord(
        id=row["id"],
        task_id=row["task_id"],
        action=row["action"],
        server=row["server"],
        tool=row["tool"],
        arguments=row["arguments"] or {},
        status=ApprovalStatus(row["status"]),
        created_at=row["created_at"],
        decided_at=row["decided_at"],
        reason=row["reason"],
        result=row["result"],
    )


async def _init_connection(conn: asyncpg.Connection) -> None:
    """让 jsonb 自动在 dict 与文本之间转换。"""

    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


class PostgresApprovalRepository:
    """PostgreSQL 18 实现。"""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        self._pool = await asyncpg.create_pool(
            self._dsn, min_size=1, max_size=5, init=_init_connection
        )
        async with self._pool.acquire() as conn:
            await conn.execute(_SCHEMA)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    def _require_pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("PostgresApprovalRepository 尚未 connect()")
        return self._pool

    async def add(self, record: ApprovalRecord) -> None:
        await self._require_pool().execute(
            f"INSERT INTO approvals ({_COLUMNS}) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)",
            record.id,
            record.task_id,
            record.action,
            record.server,
            record.tool,
            record.arguments,
            record.status.value,
            record.created_at,
            record.decided_at,
            record.reason,
            record.result,
        )

    async def get(self, approval_id: str) -> ApprovalRecord | None:
        row = await self._require_pool().fetchrow(
            f"SELECT {_COLUMNS} FROM approvals WHERE id = $1", approval_id
        )
        return _to_record(row) if row is not None else None

    async def save(self, record: ApprovalRecord) -> None:
        await self._require_pool().execute(
            "UPDATE approvals SET status=$2, decided_at=$3, reason=$4, result=$5 "
            "WHERE id=$1",
            record.id,
            record.status.value,
            record.decided_at,
            record.reason,
            record.result,
        )

    async def list(
        self, status: ApprovalStatus | None = None
    ) -> list[ApprovalRecord]:
        if status is None:
            rows = await self._require_pool().fetch(
                f"SELECT {_COLUMNS} FROM approvals ORDER BY created_at"
            )
        else:
            rows = await self._require_pool().fetch(
                f"SELECT {_COLUMNS} FROM approvals WHERE status=$1 ORDER BY created_at",
                status.value,
            )
        return [_to_record(row) for row in rows]


async def create_approval_repository(settings: Settings) -> ApprovalRepository:
    """按配置返回存储实现。"""

    if settings.store_backend == "postgres":
        repository = PostgresApprovalRepository(settings.database_url)
        await repository.connect()
        return repository
    return InMemoryApprovalRepository()

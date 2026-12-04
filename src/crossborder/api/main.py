"""FastAPI 入口：发起任务、查看待审、提交审批决议。"""

from __future__ import annotations

import asyncio
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from crossborder import __version__
from crossborder.api.schemas import DecisionRequest, RunRequest, approval_to_public
from crossborder.config import get_settings
from crossborder.db import create_approval_repository
from crossborder.guardrails import (
    ApprovalConflict,
    ApprovalNotFound,
    ApprovalRepository,
    ApprovalService,
    ApprovalStatus,
)
from crossborder.mcp.toolbox import MCPToolbox, Toolbox
from crossborder.llm import LLMClient, OpenAICompatibleLLM
from crossborder.orchestrator.graph import TaskStateLost, build_runner

# Windows 默认的 ProactorEventLoop 不被 psycopg 异步支持；
# 本项目已实测 SelectorEventLoop 下 MCP stdio 子进程与 HTTP 服务均正常。
if sys.platform == "win32":  # pragma: no cover - 平台兼容
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def create_app(
    *,
    toolbox: Toolbox | None = None,
    repository: ApprovalRepository | None = None,
    llm: LLMClient | None = None,
) -> FastAPI:
    """构造应用。

    ``toolbox`` / ``repository`` / ``llm`` 为空时使用真实实现（MCP 子进程、
    配置的存储后端、已配置的 LLM）；测试可注入假实现，避免外部依赖。
    注入 ``toolbox`` 时默认不启用真实 LLM，保证测试不联网。
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings = get_settings()
        async with AsyncExitStack() as stack:
            repo = repository
            if repo is None:
                repo = await create_approval_repository(settings)
                if hasattr(repo, "close"):
                    stack.push_async_callback(repo.close)

            active_toolbox = toolbox
            if active_toolbox is None:
                active_toolbox = await stack.enter_async_context(MCPToolbox())

            active_llm = llm
            if active_llm is None and toolbox is None and settings.llm_api_key:
                active_llm = OpenAICompatibleLLM(
                    api_key=settings.llm_api_key,
                    base_url=settings.llm_base_url,
                    model=settings.llm_model,
                    timeout=settings.llm_timeout,
                )

            checkpointer = None
            if settings.checkpointer_backend == "postgres":
                checkpointer = await stack.enter_async_context(
                    AsyncPostgresSaver.from_conn_string(settings.database_url)
                )
                await checkpointer.setup()

            approvals = ApprovalService(repo)
            app.state.settings = settings
            app.state.approvals = approvals
            app.state.toolbox = active_toolbox
            app.state.runner = build_runner(
                active_toolbox, approvals, checkpointer=checkpointer, llm=active_llm
            )
            yield

    app = FastAPI(
        title="Crossborder Agents",
        description="跨境电商多 Agent 骨架：编排 + MCP + 审批护栏",
        version=__version__,
        lifespan=lifespan,
    )

    # 仅放行本地演示页（docs/demo.html 由 8899 静态服务托管）
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:8899", "http://localhost:8899"],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.exception_handler(ApprovalNotFound)
    async def _not_found(_: Request, exc: ApprovalNotFound) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": f"审批记录不存在: {exc}"})

    @app.exception_handler(ApprovalConflict)
    async def _conflict(_: Request, exc: ApprovalConflict) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(TaskStateLost)
    async def _state_lost(_: Request, exc: TaskStateLost) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "detail": f"{exc}；审批记录已保留为待审，请在原进程内重新发起任务"
            },
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/tools")
    async def list_tools() -> dict:
        """列出各 MCP Server 暴露的工具，用于联调自检。"""

        active: Toolbox = app.state.toolbox
        if not isinstance(active, MCPToolbox):
            return {"note": ["当前为注入的工具箱实现，未连接真实 MCP Server"]}
        return {
            server: await active.list_tools(server)
            for server in ("market_data", "platform")
        }

    @app.post("/api/run")
    async def run_task(payload: RunRequest) -> dict:
        runner = app.state.runner
        return await runner.start(goal=payload.goal, market=payload.market)

    @app.get("/api/approvals")
    async def list_approvals() -> list[dict]:
        approvals: ApprovalService = app.state.approvals
        return [approval_to_public(record) for record in await approvals.pending()]

    @app.post("/api/approvals/{approval_id}/decision")
    async def decide(approval_id: str, payload: DecisionRequest) -> dict:
        approvals: ApprovalService = app.state.approvals
        runner = app.state.runner

        # 先校验，再恢复执行，最后落决议：
        # 恢复失败时审批记录保持 pending，避免「已批准但未执行」的脏状态
        record = await approvals.get(approval_id)
        if record.status is not ApprovalStatus.PENDING:
            raise ApprovalConflict(
                f"审批 {approval_id} 已处于 {record.status.value} 状态"
            )

        task = await runner.resume(
            task_id=record.task_id,
            approved=payload.approved,
            reason=payload.reason,
        )
        record = await approvals.decide(
            approval_id, approved=payload.approved, reason=payload.reason
        )
        return {"approval": approval_to_public(record), "task": task}

    return app


app = create_app()


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    settings = get_settings()
    # loop="none" 阻止 uvicorn 在 Windows 上强制使用 ProactorEventLoop，
    # 从而让上面设置的事件循环策略生效（psycopg 异步依赖 Selector）。
    uvicorn.run(app, host="127.0.0.1", port=settings.port, loop="none")

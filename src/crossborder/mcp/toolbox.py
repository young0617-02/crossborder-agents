"""MCP 客户端工具箱：统一通过 MCP 协议调用 Server 暴露的工具。

Agent 不直接 import 工具函数，而是经 ``MCPToolbox`` 走 stdio 协议调用，
这样新增 Agent 或新增工具时连接数从 N×M 降为 N+M。
"""

from __future__ import annotations

import json
import os
import sys
from contextlib import AsyncExitStack
from typing import Any, Protocol, runtime_checkable

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Server 名 -> 模块名，客户端据此拉起子进程
SERVER_MODULES: dict[str, str] = {
    "market_data": "crossborder.mcp.servers.market_data",
    "platform": "crossborder.mcp.servers.platform",
}


class MCPToolError(RuntimeError):
    """MCP 工具调用返回错误。"""


@runtime_checkable
class Toolbox(Protocol):
    """工具箱协议：Agent 只依赖这个接口，便于测试时替换为假实现。"""

    async def call(
        self, server: str, tool: str, arguments: dict[str, Any] | None = None
    ) -> Any: ...


def _extract_payload(result: Any) -> Any:
    """把 CallToolResult 归一化成 Python 对象。"""

    structured = getattr(result, "structured_content", None)
    if structured is not None:
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured

    texts = [block.text for block in result.content if getattr(block, "text", None)]
    if not texts:
        return None
    raw = texts[0] if len(texts) == 1 else "\n".join(texts)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def default_server_params() -> dict[str, StdioServerParameters]:
    """构造默认的 MCP Server 启动参数（stdio 传输）。"""

    env = dict(os.environ)
    return {
        name: StdioServerParameters(
            command=sys.executable,
            args=["-m", module],
            env=env,
        )
        for name, module in SERVER_MODULES.items()
    }


class MCPToolbox:
    """持有到各 MCP Server 的长连接会话。"""

    def __init__(self, servers: dict[str, StdioServerParameters] | None = None) -> None:
        self._servers = servers if servers is not None else default_server_params()
        self._stack: AsyncExitStack | None = None
        self._sessions: dict[str, ClientSession] = {}

    async def __aenter__(self) -> "MCPToolbox":
        stack = AsyncExitStack()
        try:
            for name, params in self._servers.items():
                read, write = await stack.enter_async_context(stdio_client(params))
                session = await stack.enter_async_context(
                    ClientSession(read, write, read_timeout_seconds=30)
                )
                await session.initialize()
                self._sessions[name] = session
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if self._stack is not None:
            await self._stack.aclose()
            self._stack = None
            self._sessions.clear()

    def session(self, server: str) -> ClientSession:
        """返回指定 Server 的已初始化会话。"""

        try:
            return self._sessions[server]
        except KeyError:
            raise KeyError(f"未连接的 MCP Server: {server}") from None

    async def list_tools(self, server: str) -> list[str]:
        """列出指定 Server 的工具名，用于联调与自检。"""

        result = await self.session(server).list_tools()
        return [tool.name for tool in result.tools]

    async def call(
        self, server: str, tool: str, arguments: dict[str, Any] | None = None
    ) -> Any:
        """通过 MCP 协议调用工具并返回归一化结果。"""

        result = await self.session(server).call_tool(tool, arguments or {})
        if getattr(result, "is_error", False):
            raise MCPToolError(f"{server}.{tool} 调用失败: {_extract_payload(result)}")
        return _extract_payload(result)

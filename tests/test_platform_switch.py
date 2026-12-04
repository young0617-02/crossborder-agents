"""平台接口切换测试：配置 base_url 后 MCP Server 转发到真实 HTTP 接口。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from crossborder.mcp.toolbox import MCPToolbox


class _CampaignHandler(BaseHTTPRequestHandler):
    records: list[dict[str, Any]] = []

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
        type(self).records.append(
            {"path": self.path, "auth": self.headers.get("Authorization")}
        )
        body = json.dumps(
            [{"campaign_id": "CMP-REAL", "name": "真实接口", "categories": [], "traffic_index": 1}]
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:  # 静默测试日志
        pass


async def test_mcp_server_forwards_to_platform_when_configured(monkeypatch) -> None:
    _CampaignHandler.records.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _CampaignHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv(
            "CB_PLATFORM_BASE_URL",
            f"http://127.0.0.1:{server.server_address[1]}",
        )
        monkeypatch.setenv("CB_PLATFORM_TOKEN", "test-token")
        async with MCPToolbox() as toolbox:
            campaigns = await toolbox.call(
                "platform", "list_campaigns", {"market": "US"}
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert campaigns == [
        {"campaign_id": "CMP-REAL", "name": "真实接口", "categories": [], "traffic_index": 1}
    ]
    assert _CampaignHandler.records[0]["path"].startswith("/campaigns")
    assert _CampaignHandler.records[0]["auth"] == "Bearer test-token"

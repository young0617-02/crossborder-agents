"""API 端到端测试：发起任务 → 待审 → 批准/拒绝。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from crossborder.api.main import create_app
from crossborder.guardrails import InMemoryApprovalRepository
from crossborder.orchestrator.graph import build_runner
from tests.conftest import FakeToolbox


@pytest.fixture
def client(market_toolbox: FakeToolbox):
    market_toolbox.set_response(
        "platform", "create_listing", lambda args: {**args, "status": "published"}
    )
    market_toolbox.set_response(
        "platform", "enroll_campaign", lambda args: {**args, "status": "enrolled"}
    )
    app = create_app(toolbox=market_toolbox, repository=InMemoryApprovalRepository())
    with TestClient(app) as test_client:
        yield test_client


def test_health(client: TestClient) -> None:
    body = client.get("/health").json()
    assert body["status"] == "ok"


def test_run_then_approve(client: TestClient) -> None:
    started = client.post(
        "/api/run", json={"goal": "帮我选品并上架", "market": "US"}
    )
    assert started.status_code == 200
    task = started.json()
    assert task["status"] == "awaiting_approval"

    pending = client.get("/api/approvals").json()
    assert [item["id"] for item in pending] == [task["approval_id"]]

    decided = client.post(
        f"/api/approvals/{task['approval_id']}/decision",
        json={"approved": True, "reason": "价格核对无误"},
    )
    assert decided.status_code == 200
    body = decided.json()
    assert body["approval"]["status"] == "approved"
    assert body["task"]["status"] == "completed"
    assert body["task"]["result"]["listing"]["status"] == "published"
    assert client.get("/api/approvals").json() == []


def test_reject_keeps_platform_untouched(client: TestClient) -> None:
    task = client.post("/api/run", json={"goal": "帮我选品并上架"}).json()

    decided = client.post(
        f"/api/approvals/{task['approval_id']}/decision",
        json={"approved": False, "reason": "定价过低"},
    )

    assert decided.status_code == 200
    assert decided.json()["task"]["status"] == "rejected"
    assert decided.json()["task"]["result"] is None


def test_unknown_approval_returns_404(client: TestClient) -> None:
    response = client.post("/api/approvals/not-exist/decision", json={"approved": True})
    assert response.status_code == 404


def test_double_decision_returns_409(client: TestClient) -> None:
    task = client.post("/api/run", json={"goal": "帮我选品并上架"}).json()
    url = f"/api/approvals/{task['approval_id']}/decision"

    client.post(url, json={"approved": True})
    second = client.post(url, json={"approved": False})

    assert second.status_code == 409


def test_full_flow_requires_two_approvals(client: TestClient) -> None:
    task = client.post(
        "/api/run", json={"goal": "帮我选品、分析数据并上架报活动", "market": "US"}
    ).json()
    assert task["interrupt"]["action"] == "上架商品"

    first = client.post(
        f"/api/approvals/{task['approval_id']}/decision", json={"approved": True}
    ).json()
    assert first["task"]["status"] == "awaiting_approval"
    assert first["task"]["interrupt"]["action"] == "报名活动"

    second = client.post(
        f"/api/approvals/{first['task']['approval_id']}/decision",
        json={"approved": True},
    ).json()
    assert second["task"]["status"] == "completed"
    assert second["task"]["result"]["campaign"]["status"] == "enrolled"
    assert client.get("/api/approvals").json() == []


def test_decision_after_restart_keeps_approval_pending(
    market_toolbox: FakeToolbox,
) -> None:
    market_toolbox.set_response(
        "platform", "create_listing", lambda args: {**args, "status": "published"}
    )
    app = create_app(toolbox=market_toolbox, repository=InMemoryApprovalRepository())

    with TestClient(app) as client:
        task = client.post("/api/run", json={"goal": "帮我选品并上架"}).json()

        # 模拟服务重启：图检查点（内存）丢失，审批记录（存储层）保留
        client.app.state.runner = build_runner(
            market_toolbox, client.app.state.approvals
        )

        response = client.post(
            f"/api/approvals/{task['approval_id']}/decision", json={"approved": True}
        )

        assert response.status_code == 409
        assert "状态已丢失" in response.json()["detail"]
        assert [item["id"] for item in client.get("/api/approvals").json()] == [
            task["approval_id"]
        ]

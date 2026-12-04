"""LangGraph 编排：只读并行扇出 → 写操作逐个审批 → 落地。

流程::

    plan ─┬─> read_agent(sourcing)   ─┐
          └─> read_agent(analytics)  ─┴─> prepare_writes
                                            ├─> propose_listing → 审批 → execute_listing
                                            │                       └─> propose_campaign → 审批 → execute_campaign
                                            └─> mark_completed（无需写操作时）
"""

from __future__ import annotations

import uuid
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from crossborder.agents.analytics import AnalyticsAgent
from crossborder.agents.campaign import CampaignAgent
from crossborder.agents.listing import ListingAgent
from crossborder.agents.sourcing import SourcingAgent
from crossborder.guardrails import ApprovalService
from crossborder.llm import LLMClient
from crossborder.mcp.toolbox import Toolbox
from crossborder.orchestrator.planner import LLMPlanner, Planner, RuleBasedPlanner
from crossborder.orchestrator.state import WorkflowState

# 可并行执行的只读 Agent
_READ_AGENTS = ("sourcing", "analytics")


class TaskStateLost(RuntimeError):
    """任务检查点不存在（多为服务重启后恢复进行中的任务）。"""

    def __init__(self, task_id: str) -> None:
        super().__init__(f"任务 {task_id} 的状态已丢失，无法恢复")
        self.task_id = task_id


class TaskRunner:
    """封装图调用：启动任务、审批后恢复任务。"""

    def __init__(self, graph: Any) -> None:
        self._graph = graph

    @staticmethod
    def _config(task_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": task_id}}

    async def start(self, *, goal: str, market: str = "US") -> dict[str, Any]:
        task_id = uuid.uuid4().hex
        initial: WorkflowState = {
            "task_id": task_id,
            "goal": goal,
            "market": market,
            "status": "running",
        }
        state = await self._graph.ainvoke(initial, config=self._config(task_id))
        return self._snapshot(task_id, state)

    async def resume(
        self, *, task_id: str, approved: bool, reason: str | None = None
    ) -> dict[str, Any]:
        snapshot = await self._graph.aget_state(self._config(task_id))
        if not snapshot.values:
            raise TaskStateLost(task_id)

        state = await self._graph.ainvoke(
            Command(resume={"approved": approved, "reason": reason}),
            config=self._config(task_id),
        )
        return self._snapshot(task_id, state)

    @staticmethod
    def _snapshot(task_id: str, state: dict[str, Any]) -> dict[str, Any]:
        interrupts = state.get("__interrupt__") or ()
        payload = interrupts[0].value if interrupts else None

        result: dict[str, Any] = {}
        if state.get("listing_result") is not None:
            result["listing"] = state["listing_result"]
        if state.get("campaign_result") is not None:
            result["campaign"] = state["campaign_result"]

        return {
            "task_id": task_id,
            "status": state.get("status"),
            "plan": state.get("plan", []),
            "approval_id": state.get("approval_id"),
            "sourcing": state.get("sourcing"),
            "analytics": state.get("analytics"),
            "draft": state.get("draft"),
            "campaign": state.get("campaign"),
            "result": result or None,
            "rejection_reason": state.get("rejection_reason"),
            "interrupt": payload,
        }


def build_runner(
    toolbox: Toolbox,
    approvals: ApprovalService,
    planner: Planner | None = None,
    checkpointer: Any | None = None,
    llm: LLMClient | None = None,
) -> TaskRunner:
    """组装并编译编排图。

    ``checkpointer`` 为空时使用进程内 ``MemorySaver``（重启即丢）；
    传入 ``AsyncPostgresSaver`` 即可让进行中的任务跨进程重启恢复。
    ``llm`` 为空时全部决策使用确定性策略；非空时各决策点优先调用 LLM，
    并在输出非法或调用失败时回退。
    """

    if planner is None:
        planner = LLMPlanner(llm) if llm is not None else RuleBasedPlanner()
    sourcing_agent = SourcingAgent(toolbox, llm=llm)
    analytics_agent = AnalyticsAgent(toolbox, llm=llm)
    listing_agent = ListingAgent(llm=llm)
    campaign_agent = CampaignAgent(toolbox, llm=llm)

    # ---------------- 拆解 ----------------

    async def plan_node(state: WorkflowState) -> dict[str, Any]:
        plan = await planner.plan(goal=state["goal"], market=state["market"])
        return {"plan": list(plan.steps), "status": "running"}

    # ---------------- 只读扇出 ----------------

    def dispatch_reads(state: WorkflowState) -> list[Send]:
        return [
            Send("read_agent", {"agent": name, "market": state["market"]})
            for name in state.get("plan", [])
            if name in _READ_AGENTS
        ]

    async def read_agent_node(payload: dict[str, Any]) -> dict[str, Any]:
        name = payload["agent"]
        market = payload["market"]
        if name == "sourcing":
            return {"sourcing": await sourcing_agent.run(market=market)}
        return {"analytics": await analytics_agent.run(market=market)}

    async def prepare_writes(state: WorkflowState) -> dict[str, Any]:
        if "sourcing" not in state:
            raise RuntimeError("缺少选品结果，无法继续写操作")
        if "listing" not in state.get("plan", []):
            return {"status": "completed"}
        return {}

    def after_prepare(state: WorkflowState) -> str:
        return "done" if state.get("status") == "completed" else "listing"

    # ---------------- 写操作一：上架 ----------------

    async def propose_listing(state: WorkflowState) -> dict[str, Any]:
        draft = await listing_agent.draft(
            sourcing=state["sourcing"], market=state["market"]
        )
        record = await approvals.register(
            task_id=state["task_id"],
            action="上架商品",
            server="platform",
            tool="create_listing",
            arguments=draft,
        )
        return {
            "draft": draft,
            "approval_id": record.id,
            "status": "awaiting_approval",
        }

    async def await_listing_approval(state: WorkflowState) -> dict[str, Any]:
        # 本节点无副作用，可安全重放
        decision = interrupt(
            {
                "approval_id": state["approval_id"],
                "action": "上架商品",
                "draft": state["draft"],
            }
        )
        return _decision_update(decision)

    def after_listing_approval(state: WorkflowState) -> str:
        return "approved" if state.get("status") == "approved" else "rejected"

    async def execute_listing(state: WorkflowState) -> dict[str, Any]:
        result = await toolbox.call("platform", "create_listing", state["draft"])
        await approvals.record_result(state["approval_id"], result)

        update: dict[str, Any] = {"listing_result": result}
        if "campaign" not in state.get("plan", []):
            update["status"] = "completed"
        return update

    def after_listing_execute(state: WorkflowState) -> str:
        return "campaign" if "campaign" in state.get("plan", []) else "done"

    # ---------------- 写操作二：报活动 ----------------

    async def propose_campaign(state: WorkflowState) -> dict[str, Any]:
        campaign = await campaign_agent.select(
            market=state["market"], category=state["sourcing"]["category"]
        )
        proposal = campaign_agent.proposal(
            sku=state["draft"]["sku"], campaign=campaign
        )
        record = await approvals.register(
            task_id=state["task_id"],
            action="报名活动",
            server="platform",
            tool="enroll_campaign",
            arguments=proposal,
        )
        return {
            "campaign": campaign,
            "campaign_proposal": proposal,
            "approval_id": record.id,
            "status": "awaiting_approval",
        }

    async def await_campaign_approval(state: WorkflowState) -> dict[str, Any]:
        decision = interrupt(
            {
                "approval_id": state["approval_id"],
                "action": "报名活动",
                "campaign": state["campaign"],
                "proposal": state["campaign_proposal"],
            }
        )
        return _decision_update(decision)

    def after_campaign_approval(state: WorkflowState) -> str:
        return "approved" if state.get("status") == "approved" else "rejected"

    async def execute_campaign(state: WorkflowState) -> dict[str, Any]:
        result = await toolbox.call(
            "platform", "enroll_campaign", state["campaign_proposal"]
        )
        await approvals.record_result(state["approval_id"], result)
        return {"campaign_result": result, "status": "completed"}

    async def mark_completed(state: WorkflowState) -> dict[str, Any]:
        return {"status": "completed"}

    # ---------------- 组图 ----------------

    builder = StateGraph(WorkflowState)
    builder.add_node("plan", plan_node)
    builder.add_node("read_agent", read_agent_node)
    builder.add_node("prepare_writes", prepare_writes)
    builder.add_node("propose_listing", propose_listing)
    builder.add_node("await_listing_approval", await_listing_approval)
    builder.add_node("execute_listing", execute_listing)
    builder.add_node("propose_campaign", propose_campaign)
    builder.add_node("await_campaign_approval", await_campaign_approval)
    builder.add_node("execute_campaign", execute_campaign)
    builder.add_node("mark_completed", mark_completed)

    builder.add_edge(START, "plan")
    builder.add_conditional_edges("plan", dispatch_reads)
    builder.add_edge("read_agent", "prepare_writes")
    builder.add_conditional_edges(
        "prepare_writes",
        after_prepare,
        {"listing": "propose_listing", "done": "mark_completed"},
    )
    builder.add_edge("propose_listing", "await_listing_approval")
    builder.add_conditional_edges(
        "await_listing_approval",
        after_listing_approval,
        {"approved": "execute_listing", "rejected": END},
    )
    builder.add_conditional_edges(
        "execute_listing",
        after_listing_execute,
        {"campaign": "propose_campaign", "done": END},
    )
    builder.add_edge("propose_campaign", "await_campaign_approval")
    builder.add_conditional_edges(
        "await_campaign_approval",
        after_campaign_approval,
        {"approved": "execute_campaign", "rejected": END},
    )
    builder.add_edge("execute_campaign", END)
    builder.add_edge("mark_completed", END)

    return TaskRunner(builder.compile(checkpointer=checkpointer or MemorySaver()))


def _decision_update(decision: Any) -> dict[str, Any]:
    """把审批恢复值转成状态更新。"""

    approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)
    reason = decision.get("reason") if isinstance(decision, dict) else None
    return {
        "status": "approved" if approved else "rejected",
        "rejection_reason": None if approved else reason,
    }

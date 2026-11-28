"""The incident analysis StateGraph.

START -> log_reader_agent -> retrieve_context -> remediation_agent -> cookbook_agent -> plan_actions
  plan_actions --(any external action to run)--> approval_gate --approved--> jira_agent
                                                  -> notification_agent -> finalize
                                                               \\--rejected--> skip_external -> finalize
  plan_actions --(nothing to do)--------------------------------> skip_external -> finalize -> END
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from backend.graph.nodes import WorkflowNodes
from backend.graph.state import IncidentState
from backend.schemas.common import ApprovalStatus

NODES: dict[str, str] = {
    "log_reader_agent": "log_reader",
    "retrieve_context": "retrieve_context",
    "remediation_agent": "remediation",
    "cookbook_agent": "cookbook",
    "plan_actions": "plan_actions",
    "approval_gate": "approval_gate",
    "jira_agent": "jira",
    "notification_agent": "notification",
    "skip_external": "skip_external",
    "finalize": "finalize",
}


def route_after_plan(state: IncidentState) -> str:
    actions = state.get("actions", {})
    return "approval_gate" if any(a.get("run") for a in actions.values()) else "skip_external"


def route_after_approval(state: IncidentState) -> str:
    return (
        "jira_agent"
        if state.get("approval_status") == ApprovalStatus.APPROVED.value
        else "skip_external"
    )


def build_workflow(nodes: WorkflowNodes, checkpointer: BaseCheckpointSaver[Any] | None) -> Any:
    graph = StateGraph(IncidentState)
    # Node names must differ from state keys (e.g. state "remediation" vs node "remediation_agent").
    for node, method in NODES.items():
        graph.add_node(node, getattr(nodes, method))
    graph.add_edge(START, "log_reader_agent")
    graph.add_edge("log_reader_agent", "retrieve_context")
    graph.add_edge("retrieve_context", "remediation_agent")
    graph.add_edge("remediation_agent", "cookbook_agent")
    graph.add_edge("cookbook_agent", "plan_actions")
    graph.add_conditional_edges(
        "plan_actions", route_after_plan, ["approval_gate", "skip_external"]
    )
    graph.add_conditional_edges(
        "approval_gate", route_after_approval, ["jira_agent", "skip_external"]
    )
    graph.add_edge("jira_agent", "notification_agent")
    graph.add_edge("notification_agent", "finalize")
    graph.add_edge("skip_external", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)

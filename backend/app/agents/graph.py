"""LangGraph wiring: the single "Super Agent" coordinator.

Routing is deterministic: the next node is chosen from persisted job state, never by an LLM.
Nodes live in pipeline.py. A run ends when the job stops, must wait for a provider, or the
next stage belongs to a different worker queue.
"""
from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.pipeline import QUEUES, Pipeline
from app.schemas.records import Job
from app.schemas.states import JobStatus


class GraphState(TypedDict):
    job_id: str
    queue: str
    delay: float | None


def build_graph(pipeline: Pipeline):
    graph = StateGraph(GraphState)

    def route(state: GraphState) -> str:
        if state.get("delay"):
            return END
        status = JobStatus(pipeline.ctx.repo.get(Job, state["job_id"]).status)
        if status not in pipeline.handlers or QUEUES[status] != state["queue"]:
            return END
        return status.value

    def node(state: GraphState) -> dict:
        return {"delay": pipeline.run_stage(state["job_id"])}

    targets = [status.value for status in pipeline.handlers] + [END]
    for status in pipeline.handlers:
        graph.add_node(status.value, node)
        graph.add_conditional_edges(status.value, route, targets)
    graph.add_conditional_edges(START, route, targets)
    return graph.compile()


def run_graph(pipeline: Pipeline, job_id: str) -> float | None:
    status = JobStatus(pipeline.ctx.repo.get(Job, job_id).status)
    if status not in pipeline.handlers:
        return None
    state = {"job_id": job_id, "queue": QUEUES[status], "delay": None}
    return build_graph(pipeline).invoke(state, {"recursion_limit": 50}).get("delay")

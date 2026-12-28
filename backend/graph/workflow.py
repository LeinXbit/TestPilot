"""LangGraph StateGraph wiring: Supervisor gateway + specialised agents + deterministic tools."""
from __future__ import annotations

import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from backend.config import Settings, get_settings
from backend.graph.nodes import (
    api_discovery_node,
    business_analysis_agent_node,
    defect_analysis_node,
    execute_tests_node,
    human_review_node,
    knowledge_agent_node,
    load_context_node,
    post_validate_node,
    report_generator_node,
    requirement_agent_node,
    review_agent_node,
    supervisor_gate_node,
    test_design_agent_node,
)
from backend.graph.state import TestState


# ----------------------------------------------------------- supervisor routing
def route_after_load(state: TestState) -> str:
    return END if state.get("error") else "api_discovery_agent"


def route_after_discovery(state: TestState) -> str:
    return END if state.get("error") else "requirement_agent"


def route_after_requirement(state: TestState) -> str:
    return END if state.get("error") else "knowledge_agent"


def route_after_knowledge(state: TestState) -> str:
    return END if state.get("error") else "business_analysis_agent"


def route_after_business(state: TestState) -> str:
    return END if state.get("error") else "test_design_agent"


def route_after_design(state: TestState) -> str:
    return END if state.get("error") else "post_validate"


def route_after_validate(state: TestState) -> str:
    if state.get("error"):
        return END
    if not state.get("test_cases"):
        return "test_design_agent"
    return "review_agent"


def route_after_review(state: TestState) -> str:
    return END if state.get("error") else "supervisor_gate"


def route_after_supervisor(state: TestState) -> str:
    if state.get("error"):
        return END
    action = state.get("supervisor_action")
    if action == "retry_design":
        return "test_design_agent"
    if action == "execute_tests":
        return "execute_tests"
    if action == "human_review":
        return "human_review"
    return END


def route_after_human_review(state: TestState) -> str:
    return END if state.get("error") else "execute_tests"


def route_after_execute(state: TestState) -> str:
    if state.get("error"):
        return END
    results = state.get("execution_results") or []
    if any(item.get("status") in {"failed", "error"} for item in results):
        return "defect_analysis_agent"
    return "report_generator"


def _make_checkpointer(settings: Settings) -> SqliteSaver:
    settings.ensure_dirs()
    conn = sqlite3.connect(str(settings.sqlite_path), check_same_thread=False, timeout=20)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return SqliteSaver(conn)


def build_graph(settings: Settings | None = None):
    settings = settings or get_settings()
    builder = StateGraph(TestState)

    builder.add_node("load_context", load_context_node)
    builder.add_node("api_discovery_agent", api_discovery_node)
    builder.add_node("requirement_agent", requirement_agent_node)
    builder.add_node("knowledge_agent", knowledge_agent_node)
    builder.add_node("business_analysis_agent", business_analysis_agent_node)
    builder.add_node("test_design_agent", test_design_agent_node)
    builder.add_node("post_validate", post_validate_node)
    builder.add_node("review_agent", review_agent_node)
    builder.add_node("supervisor_gate", supervisor_gate_node)
    builder.add_node("human_review", human_review_node)
    builder.add_node("execute_tests", execute_tests_node)
    builder.add_node("defect_analysis_agent", defect_analysis_node)
    builder.add_node("report_generator", report_generator_node)

    builder.add_edge(START, "load_context")
    builder.add_conditional_edges("load_context", route_after_load, {END: END, "api_discovery_agent": "api_discovery_agent"})
    builder.add_conditional_edges("api_discovery_agent", route_after_discovery, {END: END, "requirement_agent": "requirement_agent"})
    builder.add_conditional_edges("requirement_agent", route_after_requirement, {END: END, "knowledge_agent": "knowledge_agent"})
    builder.add_conditional_edges("knowledge_agent", route_after_knowledge, {END: END, "business_analysis_agent": "business_analysis_agent"})
    builder.add_conditional_edges("business_analysis_agent", route_after_business, {END: END, "test_design_agent": "test_design_agent"})
    builder.add_conditional_edges("test_design_agent", route_after_design, {END: END, "post_validate": "post_validate"})
    builder.add_conditional_edges(
        "post_validate",
        route_after_validate,
        {END: END, "test_design_agent": "test_design_agent", "review_agent": "review_agent"},
    )
    builder.add_conditional_edges("review_agent", route_after_review, {END: END, "supervisor_gate": "supervisor_gate"})
    builder.add_conditional_edges(
        "supervisor_gate",
        route_after_supervisor,
        {
            END: END,
            "test_design_agent": "test_design_agent",
            "execute_tests": "execute_tests",
            "human_review": "human_review",
        },
    )
    builder.add_conditional_edges(
        "human_review",
        route_after_human_review,
        {END: END, "execute_tests": "execute_tests"},
    )
    builder.add_conditional_edges(
        "execute_tests",
        route_after_execute,
        {END: END, "defect_analysis_agent": "defect_analysis_agent", "report_generator": "report_generator"},
    )
    builder.add_edge("defect_analysis_agent", "report_generator")
    builder.add_edge("report_generator", END)

    return builder.compile(checkpointer=_make_checkpointer(settings), interrupt_before=["human_review"])
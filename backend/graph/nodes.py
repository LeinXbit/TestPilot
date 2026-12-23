"""LangGraph nodes. Each node is wrapped with tracing that writes task_events and task state."""
from __future__ import annotations

import functools
import time
from typing import Any, Callable

from sqlalchemy import delete, select

from backend.agents.defect_analysis import analyze_defect
from backend.agents.llm import LLMClient
from backend.agents.requirement import analyze_requirement
from backend.agents.test_design import design_test_cases
from backend.agents.validation import validate_cases
from backend.config import get_settings
from backend.database.models import (
    DefectRecord,
    Execution,
    KbChunk,
    Requirement,
    Task,
    TestCaseRecord,
)
from backend.database.session import session_scope
from backend.executor.fixtures import allowed_placeholder_keys
from backend.executor.runner import run_suite
from backend.graph.state import TestState
from backend.rag.ingest import ensure_kb_indexed
from backend.rag.retriever import Retriever
from backend.reporting.generator import generate_report
from backend.schemas.defect import Defect, DefectEvidence
from backend.schemas.requirement import RequirementAnalysis
from backend.schemas.test_case import TestCase
from backend.services.events import log_event, update_task
from backend.services.tasks import list_requirements


def _summary_of(result: dict[str, Any]) -> str:
    if result.get("error"):
        return f"error: {result['error']}"
    parts = []
    if "requirement_analysis" in result:
        parts.append(f"requirements={len(result['requirement_analysis'].get('requirements', []))}")
    if "test_cases" in result:
        parts.append(f"cases={len(result['test_cases'])}")
    if "execution_results" in result:
        statuses = [r.get("status") for r in result["execution_results"]]
        parts.append(f"executed={len(statuses)} failed={sum(1 for s in statuses if s != 'passed')}")
    if "defects" in result:
        parts.append(f"defects={len(result['defects'])}")
    if "report_path" in result:
        parts.append("report=generated")
    return ", ".join(parts) or "done"


def traced(node_name: str) -> Callable:
    def decorator(func: Callable[[TestState], dict[str, Any]]) -> Callable[[TestState], dict[str, Any]]:
        @functools.wraps(func)
        def wrapper(state: TestState) -> dict[str, Any]:
            task_id = state["task_id"]
            started = time.perf_counter()
            update_task(task_id, current_node=node_name, status="running")
            log_event(task_id, node_name, "node_start")
            try:
                result = func(state) or {}
                if not isinstance(result, dict):
                    result = {}
            except Exception as exc:  # noqa: BLE001
                duration = round((time.perf_counter() - started) * 1000, 1)
                message = f"{type(exc).__name__}: {exc}"
                log_event(task_id, node_name, "error", {"error": message[:1200]}, duration)
                return {"error": message[:2000]}
            duration = round((time.perf_counter() - started) * 1000, 1)
            log_event(task_id, node_name, "node_end", {"summary": _summary_of(result)[:500]}, duration)
            return result

        return wrapper

    return decorator


# --------------------------------------------------------------------------- nodes
@traced("load_context")
def load_context_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            return {"error": f"task {task_id} not found"}
        payload = {
            "requirement_text": task.requirement_text,
            "target_base_url": task.target_base_url,
            "auto_approve": task.auto_approve,
            "title": task.title,
        }
    if not payload["requirement_text"].strip():
        payload["error"] = "需求文本为空"
        return payload
    try:
        ensure_kb_indexed(settings)
    except Exception as exc:  # noqa: BLE001 - RAG can still work with existing index / keyword fallback
        log_event(task_id, "load_context", "warning", {"error": f"KB indexing warning: {exc}"[:500]})
    payload["error"] = None
    return payload


@traced("requirement_agent")
def requirement_agent_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    llm = LLMClient(settings, task_id=task_id)
    result = analyze_requirement(llm, state["requirement_text"])
    analysis: RequirementAnalysis = result.data

    with session_scope() as session:
        session.execute(delete(Requirement).where(Requirement.task_id == task_id))
        for req in analysis.requirements:
            session.add(
                Requirement(
                    task_id=task_id,
                    req_key=req.id,
                    title=req.title,
                    description=req.description,
                    priority=req.priority,
                    rules_json=[r.model_dump() for r in req.rules],
                    acceptance_json=req.acceptance_criteria,
                    ambiguities_json=req.ambiguities,
                )
            )
    return {"requirement_analysis": analysis.model_dump(), "error": None}


@traced("test_design_agent")
def test_design_agent_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    analysis = RequirementAnalysis.model_validate(state["requirement_analysis"])

    chunks: list[dict[str, Any]] = []
    with session_scope() as session:
        retriever = Retriever(session, settings)
        seen: set[str] = set()
        for req in analysis.requirements:
            rule_text = "；".join(r.text for r in req.rules[:2])
            query = f"{req.title} {rule_text}".strip()
            for hit in retriever.search(query, top_k=settings.rag_top_k):
                if hit.chunk_key not in seen:
                    seen.add(hit.chunk_key)
                    chunks.append(hit.to_dict())
            if len(chunks) >= 8:
                break

    llm = LLMClient(settings, task_id=task_id)
    result = design_test_cases(
        llm,
        analysis.model_dump(),
        chunks,
        design_feedback=state.get("design_feedback", ""),
    )
    raw_cases = [case.model_dump(by_alias=True) for case in result.data.test_cases]
    return {"retrieved_chunks": chunks, "test_cases": raw_cases, "error": None}


@traced("post_validate")
def post_validate_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    raw_cases = []
    for item in state.get("test_cases") or []:
        try:
            raw_cases.append(TestCase.model_validate(item))
        except Exception:  # noqa: BLE001 - should not happen after schema validation
            continue

    analysis = RequirementAnalysis.model_validate(state["requirement_analysis"])
    requirement_ids = {req.id for req in analysis.requirements}
    with session_scope() as session:
        knowledge_keys = set(session.scalars(select(KbChunk.chunk_key)).all())

    valid, rejected = validate_cases(
        raw_cases,
        allowed_placeholders=allowed_placeholder_keys(),
        knowledge_keys=knowledge_keys,
        requirement_ids=requirement_ids,
    )
    log_event(
        task_id,
        "post_validate",
        "validation",
        {"valid": len(valid), "rejected": rejected[:10], "feedback": (state.get("design_feedback") or "")[:300]},
    )

    if valid:
        with session_scope() as session:
            session.execute(delete(TestCaseRecord).where(TestCaseRecord.task_id == task_id))
            for case in valid:
                session.add(
                    TestCaseRecord(
                        task_id=task_id,
                        case_key=case["case_key"],
                        requirement_ids_json=case.get("requirement_ids") or [],
                        title=case["title"],
                        category=case.get("category") or "positive",
                        priority=case.get("priority") or "P1",
                        request_json=case["request"],
                        expected_json=case["expected"],
                        rationale=case.get("rationale") or "",
                        knowledge_refs_json=case.get("knowledge_refs") or [],
                        status="proposed",
                    )
                )
        return {"test_cases": valid, "design_feedback": "", "error": None}

    repair_count = int(state.get("repair_count") or 0) + 1
    detail = "；".join(
        f"{item.get('case_key')}({' '.join(item.get('reasons', []))})" for item in rejected[:6]
    ) or "模型未返回任何用例"
    feedback = f"上一轮生成的用例全部未通过校验：{detail}"
    if repair_count > settings.max_repair:
        return {
            "test_cases": [],
            "repair_count": repair_count,
            "design_feedback": feedback,
            "error": f"test_design_agent 连续 {repair_count} 轮未产出合法用例：{detail[:600]}",
        }
    return {"test_cases": [], "repair_count": repair_count, "design_feedback": feedback, "error": None}


@traced("human_review")
def human_review_node(state: TestState) -> dict[str, Any]:
    approved = state.get("approved_case_ids")
    if approved is None:
        return {"error": "未收到人工审核结果（approved_case_ids 缺失）"}
    if len(approved) == 0:
        return {"error": "所有用例均被驳回，未执行测试"}
    return {"error": None}


@traced("execute_tests")
def execute_tests_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    all_cases: list[dict[str, Any]] = state.get("test_cases") or []
    approved_ids = state.get("approved_case_ids")

    if state.get("auto_approve") and approved_ids is None:
        selected = list(all_cases)
        approved_keys = [c["case_key"] for c in selected]
    else:
        approved_set = set(approved_ids or [])
        selected = [c for c in all_cases if c["case_key"] in approved_set]
        approved_keys = [c["case_key"] for c in selected]
    if not selected:
        return {"error": "没有可执行的已批准用例"}

    results = run_suite(task_id, selected, state["target_base_url"], settings)
    approved_set = set(approved_keys)

    with session_scope() as session:
        session.execute(delete(Execution).where(Execution.task_id == task_id))
        session.execute(delete(DefectRecord).where(DefectRecord.task_id == task_id))
        for record in session.scalars(select(TestCaseRecord).where(TestCaseRecord.task_id == task_id)).all():
            record.status = "approved" if record.case_key in approved_set else "rejected"
        for res in results:
            session.add(
                Execution(
                    task_id=task_id,
                    case_key=res.case_key,
                    status=res.status,
                    http_status=res.http_status,
                    duration_ms=res.duration_ms,
                    response_excerpt=res.response_excerpt,
                    assertion_message=res.assertion_message,
                )
            )
    return {
        "execution_results": [r.model_dump() for r in results],
        "approved_case_ids": approved_keys,
        "error": None,
    }


@traced("defect_analysis_agent")
def defect_analysis_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    cases_by_key = {c["case_key"]: c for c in state.get("test_cases") or []}
    results = state.get("execution_results") or []
    requirements = list_requirements(task_id)
    state_chunks = state.get("retrieved_chunks") or []
    defects: list[dict[str, Any]] = []

    for execution in results:
        if execution.get("status") == "passed":
            continue
        case_key = execution.get("case_key", "UNKNOWN")
        case = cases_by_key.get(case_key, {"case_key": case_key, "title": case_key})

        chunks = list(state_chunks)
        try:
            with session_scope() as session:
                extra = Retriever(session, settings).search(f"{case.get('title', '')} {execution.get('assertion_message') or ''}", top_k=3)
            if extra:
                chunks = [c.to_dict() for c in extra]
        except Exception:  # noqa: BLE001
            pass

        try:
            llm = LLMClient(settings, task_id=task_id)
            result = analyze_defect(llm, case, execution, requirements, chunks)
            defect = result.data.model_copy(update={"case_key": case_key})
        except Exception as exc:  # noqa: BLE001 - one failed analysis must not fail the task
            log_event(task_id, "defect_analysis_agent", "warning", {"case_key": case_key, "error": str(exc)[:600]})
            expected = (case.get("expected") or {}).get("status_code", "")
            actual = execution.get("response_excerpt") or execution.get("assertion_message") or ""
            defect = Defect(
                case_key=case_key,
                category="unknown",
                severity="low",
                title="缺陷归因失败，需人工复核",
                evidence=DefectEvidence(expected=f"HTTP {expected}".strip(), actual=str(actual)[:300], rule_ref=""),
                root_cause="",
                suggestion="检查 Defect Agent 输出或人工分析执行结果",
                confidence=0.0,
            )
        defects.append(defect.model_dump())

    with session_scope() as session:
        session.execute(delete(DefectRecord).where(DefectRecord.task_id == task_id))
        for item in defects:
            session.add(
                DefectRecord(
                    task_id=task_id,
                    case_key=item["case_key"],
                    category=item["category"],
                    severity=item["severity"],
                    title=item["title"],
                    evidence_json=item["evidence"],
                    root_cause=item["root_cause"],
                    suggestion=item["suggestion"],
                    confidence=item["confidence"],
                )
            )
    return {"defects": defects, "error": None}


@traced("report_generator")
def report_generator_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    generated = generate_report(state["task_id"], settings)
    return {"report_path": generated["md_path"], "error": None}
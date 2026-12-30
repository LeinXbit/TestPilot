"""LangGraph nodes. Every agent/tool node is traced into task_events for observability."""
from __future__ import annotations

import functools
import json
import time
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import delete, select

from backend.agents.business import (
    analyze_business,
    attach_scenarios_to_cases,
    heuristic_business_analysis,
    normalize_business_analysis,
)
from backend.agents.defect_analysis import analyze_defect, deterministic_defect, merge_preliminary
from backend.agents.failure_classifier import classify_failure, normalize_category
from backend.agents.knowledge import grade_evidence, heuristic_grade, heuristic_queries, plan_retrieval
from backend.agent_runtime import get_agent_client
from backend.agents.requirement import analyze_requirements
from backend.agents.review import deterministic_review, review_cases
from backend.agents.supervisor import SupervisorAgent
from backend.agents.test_design import DesignOutcome, design_test_cases
from backend.agents.validation import validate_cases
from backend.config import get_settings
from backend.database.models import (
    DefectRecord,
    Execution,
    KbChunk,
    Task,
    TestCaseRecord,
)
from backend.database.session import session_scope
from backend.executor.runner import run_suite
from backend.graph.state import TestState
from backend.observability import tracing
from backend.rag.ingest import ensure_kb_indexed
from backend.rag.retriever import Retriever
from backend.reporting.generator import generate_report
from backend.schemas.defect import Defect, DefectEvidence
from backend.schemas.knowledge import KnowledgeGrade, KnowledgePlan
from backend.schemas.requirement import RequirementAnalysis
from backend.schemas.review import ReviewIssue, ReviewResult
from backend.schemas.test_case import TestCase
from backend.services.business import get_business_analysis, save_business_analysis
from backend.services.project_artifacts import (
    load_cached_requirement_analysis,
    save_requirement_analysis,
)
from backend.services.defect_dedup import deduplicate_defects
from backend.services.events import log_event, update_task
from backend.services.tasks import list_requirements, replace_requirements
from backend.targets import get_adapter


def _summary_of(result: dict[str, Any]) -> str:
    if result.get("error"):
        return f"error: {result['error']}"
    parts = []
    if "requirement_analysis" in result:
        parts.append(f"requirements={len(result['requirement_analysis'].get('requirements', []))}")
    if "retrieved_chunks" in result:
        parts.append(f"evidence={len(result['retrieved_chunks'])}")
    if "business_analysis" in result:
        biz = result.get("business_analysis") or {}
        parts.append(
            "business="
            f"rules:{len(biz.get('rules') or [])} scenarios:{len(biz.get('scenarios') or [])} "
            f"transitions:{len(biz.get('transitions') or [])}"
        )
    if "test_cases" in result:
        parts.append(f"cases={len(result['test_cases'])}")
    if "review" in result:
        parts.append(f"review={result['review'].get('verdict')} score={result['review'].get('score')}")
    if "execution_results" in result:
        statuses = [r.get("status") for r in result["execution_results"]]
        parts.append(f"executed={len(statuses)} failed={sum(1 for s in statuses if s != 'passed')}")
    if "defects" in result:
        parts.append(f"defects={len(result['defects'])}")
    if "report_path" in result:
        parts.append("report=generated")
    return ", ".join(parts) or "done"


def _trace_input(state: TestState) -> dict[str, Any]:
    """Small, privacy-conscious node input for tracing (never the full requirement text)."""
    keys = (
        "title",
        "target_key",
        "model_override",
        "auto_approve",
        "repair_count",
        "review_repair_count",
        "approved_case_ids",
    )
    summary: dict[str, Any] = {key: state.get(key) for key in keys if state.get(key) not in (None, "", [])}
    if state.get("requirement_text"):
        summary["requirement_chars"] = len(str(state.get("requirement_text") or ""))
    if state.get("execution_results"):
        summary["execution_round"] = len(state.get("execution_results") or [])
    return summary


def traced(node_name: str) -> Callable:
    def decorator(func: Callable[[TestState], dict[str, Any]]) -> Callable[[TestState], dict[str, Any]]:
        @functools.wraps(func)
        def wrapper(state: TestState) -> dict[str, Any]:
            task_id = state["task_id"]
            settings = get_settings()
            tracer = tracing.get_tracer(settings)
            started = time.perf_counter()
            update_task(task_id, current_node=node_name, status="running")
            log_event(task_id, node_name, "node_start")
            with tracer.node_context(
                node_name,
                input=_trace_input(state),
                metadata={"task_id": task_id, "app_version": settings.app_version},
            ) as span:
                try:
                    result = func(state) or {}
                    if not isinstance(result, dict):
                        result = {}
                except Exception as exc:  # noqa: BLE001
                    duration = round((time.perf_counter() - started) * 1000, 1)
                    message = f"{type(exc).__name__}: {exc}"
                    span.update(
                        level="ERROR",
                        status_message=message[:500],
                        output={"status": "error", "error": message[:1200]},
                        metadata={"duration_ms": duration},
                    )
                    log_event(task_id, node_name, "error", {"error": message[:1200]}, duration)
                    return {"error": message[:2000]}
                duration = round((time.perf_counter() - started) * 1000, 1)
                summary = _summary_of(result)[:500]
                span.update(
                    output={"summary": summary, "status": "error" if result.get("error") else "ok", "error": result.get("error")},
                    level="ERROR" if result.get("error") else "DEFAULT",
                    status_message=str(result.get("error"))[:500] if result.get("error") else None,
                    metadata={"duration_ms": duration},
                )
                log_event(task_id, node_name, "node_end", {"summary": summary}, duration)
                return result

        return wrapper

    return decorator


def _requirements_list(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for req in analysis.get("requirements", []):
        rows.append(
            {
                "id": req.get("id"),
                "req_key": req.get("id"),
                "title": req.get("title", ""),
                "description": req.get("description", ""),
                "kind": req.get("kind", "functional"),
                "priority": req.get("priority", "P1"),
                "rules": req.get("rules", []),
                "acceptance_criteria": req.get("acceptance_criteria", []),
            }
        )
    return rows


def _required_min_cases(analysis: RequirementAnalysis, settings: Any) -> int:
    """Minimum valid case count: 2 per requirement capped at min_design_cases (default 8)."""
    count = len(analysis.requirements)
    if count == 0:
        return int(getattr(settings, "min_design_cases", 8))
    cap = int(getattr(settings, "min_design_cases", 8))
    return max(count, min(cap, 2 * count))


def _coverage(analysis: RequirementAnalysis, cases: list[dict[str, Any]], required_min_cases: int = 0) -> dict[str, Any]:
    covered: list[str] = []
    missing: list[str] = []
    per_counts: dict[str, int] = {}
    for req in analysis.requirements:
        related = [c for c in cases if req.id in (c.get("requirement_ids") or [])]
        per_counts[req.id] = len(related)
        if related:
            covered.append(req.id)
        else:
            missing.append(req.id)
    total = len(analysis.requirements)
    functional = [r for r in analysis.requirements if r.kind == "functional"]
    non_functional = [r for r in analysis.requirements if r.kind == "non_functional"]
    functional_covered = [r.id for r in functional if per_counts.get(r.id, 0) > 0]
    nfr_covered = [r.id for r in non_functional if per_counts.get(r.id, 0) > 0]
    return {
        "total": total,
        "covered": len(covered),
        "covered_requirement_ids": covered,
        "missing_requirement_ids": missing,
        "case_count": len(cases),
        "per_requirement_counts": per_counts,
        "required_min_cases": required_min_cases,
        "coverage_rate": round(len(covered) / total, 4) if total else 0.0,
        "functional_total": len(functional),
        "functional_covered": len(functional_covered),
        "functional_coverage_rate": round(len(functional_covered) / len(functional), 4) if functional else 0.0,
        "nfr_total": len(non_functional),
        "nfr_covered": len(nfr_covered),
        "nfr_coverage_rate": round(len(nfr_covered) / len(non_functional), 4) if non_functional else 0.0,
    }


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
            "target_key": getattr(task, "target_key", None) or "mock_shop",
            "model_name": getattr(task, "model_name", None) or settings.model_name,
            "auto_approve": task.auto_approve,
            "title": task.title,
        }
    if not payload["requirement_text"].strip():
        payload["error"] = "需求文本为空"
        return payload
    try:
        ensure_kb_indexed(settings)
    except Exception as exc:  # noqa: BLE001
        log_event(task_id, "load_context", "warning", {"error": f"KB indexing warning: {exc}"[:500]})
    payload["error"] = None
    return payload


@traced("api_discovery_agent")
def api_discovery_node(state: TestState) -> dict[str, Any]:
    """Target Profiler / API Discovery agent: load OpenAPI/Swagger + curated API catalogue."""
    settings = get_settings()
    task_id = state["task_id"]
    target_key = state.get("target_key") or "mock_shop"
    adapter = get_adapter(target_key, settings)
    profile = adapter.profile(settings)
    discovery = profile.get("discovery") or {}
    log_event(
        task_id,
        "api_discovery_agent",
        "tool_call",
        {
            "tool": "target_profile_discovery",
            "target": target_key,
            "mode": discovery.get("mode"),
            "operations": discovery.get("operations", len(profile.get("endpoints", []))),
            "selected": discovery.get("selected", []),
            "verified": discovery.get("verified", []),
            "missing": discovery.get("missing", []),
        },
    )
    if discovery.get("missing"):
        log_event(task_id, "api_discovery_agent", "warning", {"message": "some curated endpoints not found in swagger", "missing": discovery["missing"]})
    return {"target_profile": profile, "discovery_summary": discovery, "error": None}


@traced("requirement_agent")
def requirement_agent_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    requirement_text = state["requirement_text"]
    # Reuse a validated requirement analysis produced by an earlier standalone
    # analyze_requirements call (same requirement text) to avoid duplicate LLM work.
    cached = load_cached_requirement_analysis(settings, task_id, requirement_text)
    if cached:
        try:
            cached_analysis = RequirementAnalysis.model_validate(cached)
        except Exception as exc:  # noqa: BLE001 - ignore corrupt cache and re-run the agent
            log_event(task_id, "requirement_agent", "warning", {"fallback": "rerun", "cache_error": str(exc)[:300]})
        else:
            if cached_analysis.requirements:
                replace_requirements(task_id, cached_analysis.model_dump())
                log_event(
                    task_id,
                    "requirement_agent",
                    "requirement_cache_hit",
                    {"requirements": len(cached_analysis.requirements)},
                )
                return {"requirement_analysis": cached_analysis.model_dump(), "error": None}

    llm = get_agent_client("requirement", settings, task_id=task_id, model_override=state.get("model_override"))
    result = analyze_requirements(llm, requirement_text)
    analysis: RequirementAnalysis = result.data
    if not analysis.requirements:
        return {"error": "Requirement Agent 未能从需求文档中抽取到可测需求"}

    payload = analysis.model_dump()
    replace_requirements(task_id, payload)
    try:
        save_requirement_analysis(settings, task_id, requirement_text, payload)
    except OSError:
        pass
    return {"requirement_analysis": payload, "error": None}


@traced("knowledge_agent")
def knowledge_agent_node(state: TestState) -> dict[str, Any]:
    """Agentic RAG: plan queries -> hybrid retrieve -> grade evidence -> reformulate gaps."""
    settings = get_settings()
    task_id = state["task_id"]
    target_key = state.get("target_key") or "mock_shop"
    analysis = RequirementAnalysis.model_validate(state["requirement_analysis"])
    requirements = _requirements_list(analysis.model_dump())
    llm = get_agent_client("knowledge", settings, task_id=task_id, model_override=state.get("model_override"))
    max_rounds = max(1, settings.knowledge_max_rounds)

    try:
        plan_result = plan_retrieval(llm, requirements, target_key)
        plan: KnowledgePlan = plan_result.data
        plan_source = "llm"
    except Exception as exc:  # noqa: BLE001
        log_event(task_id, "knowledge_agent", "warning", {"stage": "plan", "fallback": "heuristic", "error": str(exc)[:400]})
        plan = heuristic_queries(requirements, target_key)
        plan_source = "heuristic_fallback"
    if not plan.queries:
        plan = heuristic_queries(requirements, target_key)
        plan_source = "heuristic_fallback"
    log_event(
        task_id,
        "knowledge_agent",
        "retrieval_plan",
        {"source": plan_source, "queries": [q.model_dump() for q in plan.queries]},
    )

    evidence_by_req: dict[str, list[dict[str, Any]]] = {r["id"]: [] for r in requirements}
    all_chunks: dict[str, dict[str, Any]] = {}
    rounds: list[dict[str, Any]] = []
    grade_summary = ""

    with session_scope() as session:
        retriever = Retriever(session, settings)
        for round_idx in range(1, max_rounds + 1):
            round_hits: list[dict[str, Any]] = []
            for query_item in plan.queries:
                rid = query_item.requirement_id
                if rid not in evidence_by_req:
                    continue
                hits = retriever.search(query_item.query, top_k=settings.rag_top_k, scope=target_key)
                hit_payloads = []
                for hit in hits:
                    payload = hit.to_dict()
                    payload["requirement_ids"] = [rid]
                    hit_payloads.append({"chunk_key": hit.chunk_key, "heading": hit.heading, "score": hit.score, "method": hit.method, "doc": hit.doc_name})
                    existing_refs = {c["chunk_key"] for c in evidence_by_req[rid]}
                    if hit.chunk_key not in existing_refs:
                        evidence_by_req[rid].append(payload)
                    if hit.chunk_key not in all_chunks:
                        merged = dict(payload)
                        merged["requirement_ids"] = [rid]
                        all_chunks[hit.chunk_key] = merged
                    else:
                        refs = all_chunks[hit.chunk_key].setdefault("requirement_ids", [])
                        if rid not in refs:
                            refs.append(rid)
                round_hits.append({"requirement_id": rid, "query": query_item.query, "hits": hit_payloads})
            rounds.append({"round": round_idx, "queries": len(plan.queries), "hits": round_hits})
            log_event(
                task_id,
                "knowledge_agent",
                "retrieval_round",
                {"round": round_idx, "queries": [q.model_dump() for q in plan.queries], "hits": round_hits},
            )

            # Grade evidence with the LLM; deterministic heuristic fallback only on model failure.
            try:
                grade_result = grade_evidence(llm, requirements, evidence_by_req, target_key)
                grade: KnowledgeGrade = grade_result.data
                grade_summary = grade.summary
            except Exception as exc:  # noqa: BLE001
                log_event(task_id, "knowledge_agent", "warning", {"stage": "grade", "fallback": "heuristic", "error": str(exc)[:400]})
                grade = heuristic_grade(requirements, evidence_by_req)
                grade_summary = grade.summary
            log_event(
                task_id,
                "knowledge_agent",
                "evidence_grade",
                {"round": round_idx, "sufficient": grade.sufficient, "gaps": [g.model_dump() for g in grade.gaps], "summary": grade_summary[:300]},
            )
            if grade.sufficient or not grade.gaps or round_idx >= max_rounds:
                break
            plan = KnowledgePlan(
                queries=[
                    {
                        "requirement_id": gap.requirement_id,
                        "query": gap.follow_up_query or gap.missing,
                        "rationale": "evidence gap follow-up",
                    }
                    for gap in grade.gaps
                    if gap.requirement_id in evidence_by_req and (gap.follow_up_query or gap.missing)
                ]
            )
            if not plan.queries:
                break

    chunks = list(all_chunks.values())
    return {
        "retrieval_plan": plan.model_dump(),
        "retrieval_rounds": rounds,
        "evidence_by_requirement": evidence_by_req,
        "retrieved_chunks": chunks,
        "error": None,
    }


@traced("business_analysis_agent")
def business_analysis_agent_node(state: TestState) -> dict[str, Any]:
    """Extract entities, business rules, state transitions and scenarios from requirements + contract."""
    settings = get_settings()
    task_id = state["task_id"]
    target_key = state.get("target_key") or "mock_shop"
    analysis = RequirementAnalysis.model_validate(state["requirement_analysis"])
    adapter = get_adapter(target_key, settings)
    profile = state.get("target_profile") or adapter.profile(settings)
    requirement_payload = analysis.model_dump()

    source = "llm"
    model_name = ""
    raw_payload: dict[str, Any]
    try:
        llm = get_agent_client("business", settings, task_id=task_id, model_override=state.get("model_override"))
        result = analyze_business(llm, requirement_payload, profile)
        model_name = str(getattr(result, "model", "") or llm.describe().get("model", "") or "")
        raw_payload = result.data.model_dump()
        if not raw_payload.get("entities") and not raw_payload.get("rules") and not raw_payload.get("scenarios"):
            raise ValueError("business agent returned an empty analysis")
        source = "llm"
    except Exception as exc:  # noqa: BLE001 - deterministic business model keeps design available offline
        raw_payload = heuristic_business_analysis(requirement_payload, profile).model_dump()
        source = "deterministic_fallback"
        model_name = ""
        log_event(task_id, "business_analysis_agent", "warning", {"fallback": "deterministic", "error": str(exc)[:500]})

    payload = normalize_business_analysis(raw_payload, requirement_payload, profile)
    save_business_analysis(task_id, payload, source=source, model=model_name)
    log_event(
        task_id,
        "business_analysis_agent",
        "business_result",
        {
            "source": source,
            "model": model_name,
            "entities": len(payload.get("entities") or []),
            "relations": len(payload.get("relations") or []),
            "rules": len(payload.get("rules") or []),
            "transitions": len(payload.get("transitions") or []),
            "actions": len(payload.get("actions") or []),
            "scenarios": len(payload.get("scenarios") or []),
            "unmapped_requirements": payload.get("unmapped_requirements") or [],
            "gaps": payload.get("gaps") or [],
        },
    )
    return {"business_analysis": payload, "business_source": source, "error": None}


@traced("test_design_agent")
def test_design_agent_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    target_key = state.get("target_key") or "mock_shop"
    analysis = RequirementAnalysis.model_validate(state["requirement_analysis"])
    adapter = get_adapter(target_key, settings)
    profile = state.get("target_profile") or adapter.profile(settings)

    chunks = list(state.get("retrieved_chunks") or [])
    subset = list(state.get("design_requirements_subset") or [])
    existing = list(state.get("accepted_cases") or []) if subset else []
    requirements_subset = None
    if subset:
        requirements_subset = [
            {
                "id": req.id,
                "req_key": req.id,
                "title": req.title,
                "description": req.description,
                "priority": req.priority,
                "rules": [r.model_dump() for r in req.rules],
                "acceptance_criteria": req.acceptance_criteria,
            }
            for req in analysis.requirements
            if req.id in set(subset)
        ]
    llm = get_agent_client("test_design", settings, task_id=task_id, model_override=state.get("model_override"))
    outcome: DesignOutcome = design_test_cases(
        llm,
        analysis.model_dump(),
        chunks,
        design_feedback=state.get("design_feedback", ""),
        adapter=adapter,
        requirements_subset=requirements_subset,
        business_analysis=state.get("business_analysis") or {},
        existing_cases=existing,
    )
    if outcome.errors:
        log_event(task_id, "test_design_agent", "warning", {"errors": outcome.errors[:5], "calls": outcome.calls})
    merged = [*existing, *outcome.cases]
    return {
        "test_cases": merged,
        "retrieved_chunks": chunks,
        "design_requirements_subset": [],
        "error": None,
    }


@traced("post_validate")
def post_validate_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    target_key = state.get("target_key") or "mock_shop"
    adapter = get_adapter(target_key, settings)
    profile = state.get("target_profile") or adapter.profile(settings)
    endpoints = [e for e in profile.get("endpoints", []) if not e.get("safe_mutating")]
    allowed_operations = {(e["method"], e["path"]) for e in endpoints}
    text_operations = {(e["method"], e["path"]) for e in endpoints if e.get("response_kind") == "text"}

    raw_cases: list[TestCase] = []
    schema_rejected: list[dict[str, Any]] = []
    for item in state.get("test_cases") or []:
        try:
            raw_cases.append(TestCase.model_validate(item))
        except Exception as exc:  # noqa: BLE001
            schema_rejected.append({"case_key": item.get("case_key", "TC-?"), "title": item.get("title", ""), "reasons": [f"schema invalid: {exc}"[:300]]})

    analysis = RequirementAnalysis.model_validate(state["requirement_analysis"])
    requirement_ids = {req.id for req in analysis.requirements}
    with session_scope() as session:
        knowledge_keys = set(session.scalars(select(KbChunk.chunk_key)).all())

    audit: dict[str, Any] = {}
    business_analysis = state.get("business_analysis") or {}
    scenario_ids = {
        str(s.get("id")) for s in (business_analysis.get("scenarios") or [])
        if isinstance(s, dict) and s.get("id")
    }
    valid, rejected = validate_cases(
        raw_cases,
        allowed_placeholders=adapter.allowed_placeholder_keys(settings),
        knowledge_keys=knowledge_keys,
        requirement_ids=requirement_ids,
        allowed_operations=allowed_operations,
        auth_header=adapter.auth_header,
        text_operations=text_operations,
        placeholder_aliases=adapter.placeholder_aliases(settings),
        endpoints=endpoints,
        error_codes=adapter.error_codes(settings),
        scenario_ids=scenario_ids if business_analysis else None,
        audit=audit,
        auth_scheme=str(getattr(adapter, "auth_scheme", "") or ""),
        auth_location=str(getattr(adapter, "auth_location", "") or ""),
        auth_name=str(getattr(adapter, "auth_name", "") or ""),
    )
    if business_analysis:
        attach_scenarios_to_cases(valid, business_analysis)
    rejected = [*schema_rejected, *rejected]
    audit["schema_rejected"] = schema_rejected
    audit["rejected_count"] = len(rejected)
    audit["valid_count"] = len(valid)
    audit["task_id"] = task_id
    audit["target"] = target_key
    audit_dir = Path(settings.runs_dir) / task_id
    audit_dir.mkdir(parents=True, exist_ok=True)
    audit_path = audit_dir / "design_audit.json"
    try:
        audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    except OSError:
        audit_path = None

    validation_report = {
        "raw_count": audit.get("raw_count", len(raw_cases)),
        "valid_count": len(valid),
        "rejected_count": len(rejected),
        "deduplicated_count": len(audit.get("duplicates") or []),
        "rejected": rejected[:20],
        "duplicates": (audit.get("duplicates") or [])[:20],
        "normalizations": (audit.get("normalizations") or [])[:30],
        "audit_path": str(audit_path) if audit_path else "",
    }
    log_event(
        task_id,
        "post_validate",
        "validation",
        {
            "raw_count": validation_report["raw_count"],
            "valid": len(valid),
            "rejected_count": len(rejected),
            "rejected": rejected[:10],
            "deduplicated_count": validation_report["deduplicated_count"],
            "duplicates": validation_report["duplicates"][:10],
            "normalization_count": len(validation_report["normalizations"]),
            "audit_path": validation_report["audit_path"],
            "target": target_key,
            "feedback": (state.get("design_feedback") or "")[:300],
        },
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
                        request_json=case.get("request") or {},
                        expected_json=case.get("expected") or {},
                        steps_json=case.get("steps") or [],
                        rationale=case.get("rationale") or "",
                        preconditions_json=case.get("preconditions") or [],
                        knowledge_refs_json=case.get("knowledge_refs") or [],
                        business_scenario_ids_json=case.get("business_scenario_ids") or [],
                        review_json={},
                        status="proposed",
                    )
                )
        return {"test_cases": valid, "accepted_cases": valid, "validation_report": validation_report, "design_feedback": "", "error": None}

    existing = list(state.get("accepted_cases") or [])
    if existing:
        # A targeted review-retry produced nothing extra: keep already-valid cases.
        log_event(task_id, "post_validate", "warning", {"message": "targeted design retry produced no valid cases; keeping previous valid cases"})
        return {"test_cases": existing, "accepted_cases": existing, "validation_report": validation_report, "design_feedback": "", "error": None}

    repair_count = int(state.get("repair_count") or 0) + 1
    detail = "；".join(f"{item.get('case_key')}({' '.join(item.get('reasons', []))})" for item in rejected[:6]) or "模型未返回任何用例"
    feedback = (
        f"上一轮生成的用例全部未通过校验：{detail}。"
        f"只能使用这些接口：{sorted(allowed_operations)}；只能使用这些占位符：{sorted(adapter.allowed_placeholder_keys(settings))}。"
    )
    if repair_count > settings.max_repair:
        return {
            "test_cases": [],
            "accepted_cases": [],
            "validation_report": validation_report,
            "repair_count": repair_count,
            "design_feedback": feedback,
            "error": f"test_design_agent 连续 {repair_count} 轮未产出合法用例：{detail[:600]}",
        }
    return {"test_cases": [], "accepted_cases": [], "validation_report": validation_report, "repair_count": repair_count, "design_feedback": feedback, "error": None}


@traced("review_agent")
def review_agent_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    target_key = state.get("target_key") or "mock_shop"
    analysis = RequirementAnalysis.model_validate(state["requirement_analysis"])
    requirements = _requirements_list(analysis.model_dump())
    cases = list(state.get("test_cases") or [])
    validation_report = dict(state.get("validation_report") or {})
    required_min_cases = _required_min_cases(analysis, settings)
    coverage = _coverage(analysis, cases, required_min_cases)
    business_payload: dict[str, Any] = {}
    try:
        loaded_business = get_business_analysis(task_id, settings)
        if loaded_business.get("available"):
            business_payload = loaded_business
    except Exception as exc:  # noqa: BLE001 - missing business analysis must not block review
        log_event(task_id, "review_agent", "warning", {"business_analysis_unavailable": str(exc)[:200]})
        business_payload = {}
    deterministic = deterministic_review(
        requirements,
        coverage,
        required_min_cases,
        validation_report,
        business_analysis=business_payload or None,
        cases=cases,
    )
    llm = get_agent_client("review", settings, task_id=task_id, model_override=state.get("model_override"))
    llm_review: ReviewResult | None = None
    try:
        result = review_cases(
            llm,
            requirements,
            cases,
            coverage,
            target_key,
            state.get("design_feedback", ""),
            validation_report=validation_report,
            required_min_cases=required_min_cases,
        )
        llm_review = result.data
        source = "deterministic+llm_advisory"
    except Exception as exc:  # noqa: BLE001
        log_event(task_id, "review_agent", "warning", {"fallback": "deterministic", "error": str(exc)[:500]})
        source = "deterministic_fallback"

    # Deterministic quality gate is authoritative.  The LLM critic adds advisory
    # findings for humans, but subjective or hallucinated duplicates must not
    # veto an already validated/deduplicated suite or trigger endless repair loops.
    missing = list(coverage["missing_requirement_ids"])
    merged_issues: list[ReviewIssue] = [i.model_copy(update={"advisory": False}) for i in deterministic.issues]
    existing_issue_texts = {f"{i.case_key}|{i.issue}" for i in merged_issues}
    if llm_review is not None:
        for issue in llm_review.issues:
            key = f"{issue.case_key}|{issue.issue}"
            if key in existing_issue_texts:
                continue
            merged_issues.append(issue.model_copy(update={"advisory": True}))
            existing_issue_texts.add(key)
    verdict = deterministic.verdict
    score = deterministic.score
    summary = deterministic.summary
    if llm_review is not None and llm_review.summary:
        summary = f"{summary}；Agent 评审建议：{llm_review.summary}"
    review = deterministic.model_copy(
        update={
            "verdict": verdict,
            "score": score,
            "summary": summary,
            "issues": merged_issues,
            "missing_requirement_ids": missing,
        }
    )
    review_payload = review.model_dump()
    review_payload["source"] = source
    review_payload["coverage"] = coverage
    review_payload["required_min_cases"] = required_min_cases
    review_payload["deterministic_issues"] = [i.model_dump() for i in deterministic.issues]
    review_payload["agent_review"] = (
        llm_review.model_dump() if llm_review is not None else {"verdict": "unavailable", "score": 0, "summary": "LLM review unavailable; deterministic gate only", "issues": []}
    )
    review_payload["validation"] = {
        "raw_count": validation_report.get("raw_count"),
        "valid_count": validation_report.get("valid_count"),
        "rejected_count": validation_report.get("rejected_count"),
        "deduplicated_count": validation_report.get("deduplicated_count"),
        "audit_path": validation_report.get("audit_path", ""),
    }
    review_payload["scenario_gaps"] = [
        issue.model_dump() for issue in deterministic.issues if issue.scenario_ids
    ]
    if business_payload:
        review_payload["business_coverage"] = business_payload.get("coverage", {}).get("summary") or {}
        review_payload["business_confirmation"] = business_payload.get("confirmation_summary") or {}
    log_event(task_id, "review_agent", "review_result", review_payload)

    with session_scope() as session:
        records = session.scalars(select(TestCaseRecord).where(TestCaseRecord.task_id == task_id)).all()
        for record in records:
            issues = [i.model_dump() for i in review.issues if i.case_key == record.case_key]
            record.review_json = {"score": review.score, "verdict": review.verdict, "issues": issues}
    return {"review": review_payload, "accepted_cases": cases, "error": None}


@traced("supervisor_gate")
def supervisor_gate_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    analysis = RequirementAnalysis.model_validate(state["requirement_analysis"])
    cases = list(state.get("test_cases") or [])
    required_min_cases = _required_min_cases(analysis, settings)
    coverage = _coverage(analysis, cases, required_min_cases)
    review = state.get("review") or {}
    validation_report = state.get("validation_report") or {}
    missing = sorted(set(review.get("missing_requirement_ids") or []) | set(coverage["missing_requirement_ids"]))
    review_repair_count = int(state.get("review_repair_count") or 0)
    blocking_issues: list[str] = []
    scenario_requirement_ids: list[str] = []
    for issue in review.get("issues") or []:
        if isinstance(issue, dict) and not issue.get("advisory") and str(issue.get("severity")) in {"critical", "high"}:
            text = str(issue.get("issue") or "").strip()
            if text:
                blocking_issues.append(text)
            for rid in issue.get("requirement_ids") or []:
                if str(rid) and str(rid) not in scenario_requirement_ids:
                    scenario_requirement_ids.append(str(rid))
    supervisor = SupervisorAgent(max_design_repair=settings.max_repair, max_review_repair=settings.review_max_repair)
    decision = supervisor.after_review(
        total_cases=len(cases),
        missing_requirement_ids=missing,
        review_repair_count=review_repair_count,
        review_verdict=str(review.get("verdict") or "unknown"),
        required_min_cases=required_min_cases,
        blocking_issues=blocking_issues,
    )
    log_event(task_id, "supervisor_gate", "supervisor_decision", decision.to_dict())
    if decision.action == "retry_design":
        counts = coverage.get("per_requirement_counts") or {}
        all_ids = [req.id for req in analysis.requirements]
        under_two = sorted([rid for rid, count in counts.items() if int(count) < 2])
        if missing:
            subset = missing
        elif scenario_requirement_ids:
            subset = scenario_requirement_ids
        elif len(cases) < required_min_cases:
            subset = all_ids
        elif under_two:
            subset = under_two
        else:
            subset = all_ids
        feedback_parts: list[str] = []
        if missing:
            feedback_parts.append(f"Missing requirements: {', '.join(missing)}.")
        scenario_gaps = [i for i in (review.get("issues") or []) if isinstance(i, dict) and i.get("scenario_ids")]
        if scenario_gaps:
            gap_text = "；".join(
                f"{','.join(i.get('scenario_ids') or [])}: {i.get('issue')}" for i in scenario_gaps[:4]
            )
            feedback_parts.append(
                "Uncovered critical business scenarios (generate missing cases with documented 4xx status and error_code; for positive-integer constraints include quantity=-1 and quantity=0): "
                + gap_text
            )
        if len(cases) < required_min_cases:
            feedback_parts.append(f"Need at least {required_min_cases} valid cases, currently {len(cases)}; add distinct scenarios for requirements: {', '.join(subset)}.")
        if under_two:
            feedback_parts.append(f"Requirements with fewer than 2 cases need additional distinct cases: {', '.join(under_two)}.")
        rejected = validation_report.get("rejected") or []
        if rejected:
            sample = "；".join(f"{r.get('case_key')}: {' '.join(r.get('reasons', [])[:2])}" for r in rejected[:3])
            feedback_parts.append(f"Rejected previously: {sample}.")
        review_issues = [str(i.get("issue") or "") for i in (review.get("issues") or []) if isinstance(i, dict) and i.get("issue")]
        if review_issues:
            feedback_parts.append("Reviewer issues: " + "；".join(review_issues[:4]) + ".")
        existing_titles = [str(c.get("title") or "") for c in cases if c.get("title")]
        if existing_titles:
            feedback_parts.append("Do NOT duplicate existing cases: " + "；".join(existing_titles[:10]) + ".")
        feedback_parts.append("Keep existing valid cases; output new additional distinct cases only, following path_params/error_code/fixture rules.")
        return {
            "supervisor_action": "retry_design",
            "design_requirements_subset": subset,
            "design_feedback": " ".join(feedback_parts)[:1200],
            "review_repair_count": review_repair_count + 1,
            "error": None,
        }
    if decision.action == "fail":
        return {"supervisor_action": "fail", "error": decision.reason}

    if state.get("auto_approve"):
        gate = supervisor.after_human_gate(approved=len(cases), rejected=0, auto_approve=True)
        log_event(task_id, "supervisor_gate", "supervisor_decision", {**gate.to_dict(), "stage": "human_gate"})
        return {"supervisor_action": "execute_tests" if gate.action == "execute" else "fail", "error": None if gate.action == "execute" else gate.reason}
    return {"supervisor_action": "human_review", "error": None}


@traced("human_review")
def human_review_node(state: TestState) -> dict[str, Any]:
    approved = state.get("approved_case_ids")
    if approved is None:
        return {"error": "未收到人工审核结果（approved_case_ids 缺失）"}
    if len(approved) == 0:
        return {"error": "所有用例均被驳回，未执行测试"}
    log_event(
        state["task_id"],
        "supervisor_gate",
        "supervisor_decision",
        SupervisorAgent().after_human_gate(approved=len(approved), rejected=max(0, len(state.get("test_cases") or []) - len(approved)), auto_approve=False).to_dict(),
    )
    return {"error": None}


@traced("execute_tests")
def execute_tests_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    all_cases: list[dict[str, Any]] = state.get("test_cases") or []
    approved_ids = state.get("approved_case_ids")
    target_key = state.get("target_key") or "mock_shop"

    if state.get("auto_approve") and approved_ids is None:
        selected = list(all_cases)
        approved_keys = [c["case_key"] for c in selected]
    else:
        approved_set = set(approved_ids or [])
        selected = [c for c in all_cases if c["case_key"] in approved_set]
        approved_keys = [c["case_key"] for c in selected]
    if not selected:
        return {"error": "没有可执行的已批准用例"}

    from backend.services.jobs import get_current_job_id, is_cancel_requested

    job_id = get_current_job_id()
    cancel_check = (lambda: is_cancel_requested(job_id)) if job_id else None
    results = run_suite(
        task_id,
        selected,
        state["target_base_url"],
        settings,
        target_key=target_key,
        cancel_check=cancel_check,
    )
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
                    attempt=res.attempt,
                    request_state=res.request_state,
                    result_unknown=res.result_unknown,
                    idempotency_key=res.idempotency_key,
                    request_excerpt=res.request_excerpt,
                    response_excerpt=res.response_excerpt,
                    assertion_message=res.assertion_message,
                    steps_json=[step.model_dump() for step in res.steps],
                )
            )
    # Authorization/scope failures are environment gates, not product defects: fail fast
    # instead of running defect analysis/report over synthetic per-case errors.
    access_error = next(
        (
            str(r.assertion_message)
            for r in results
            if r.status == "error" and str(r.assertion_message or "").startswith("ENV_TARGET_NOT_ALLOWED")
        ),
        None,
    )
    return {
        "execution_results": [r.model_dump() for r in results],
        "approved_case_ids": approved_keys,
        "error": access_error[:1200] if access_error else None,
    }


@traced("defect_analysis_agent")
def defect_analysis_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    task_id = state["task_id"]
    target_key = state.get("target_key") or "mock_shop"
    try:
        profile = state.get("target_profile") or get_adapter(target_key, settings).profile(settings)
    except Exception:  # noqa: BLE001
        profile = {}
    endpoints = profile.get("endpoints") or []
    cases_by_key = {c["case_key"]: c for c in state.get("test_cases") or []}
    results = state.get("execution_results") or []
    requirements = list_requirements(task_id)
    state_chunks = state.get("retrieved_chunks") or []
    defects: list[dict[str, Any]] = []

    def _find_endpoint(case: dict[str, Any]) -> dict[str, Any] | None:
        request = case.get("request") or {}
        method = str(request.get("method") or "").upper()
        path = str(request.get("path") or "")
        for endpoint in endpoints:
            if str(endpoint.get("method") or "").upper() == method and str(endpoint.get("path") or "") == path:
                return endpoint
        return None

    for execution in results:
        if execution.get("status") == "passed":
            continue
        case_key = execution.get("case_key", "UNKNOWN")
        case = cases_by_key.get(case_key, {"case_key": case_key, "title": case_key})
        # Multi-step failures are diagnosed against the first failing/error step request.
        if case.get("steps") and execution.get("steps"):
            failed_step = next(
                (item for item in execution["steps"] if item.get("status") in {"failed", "error"}),
                None,
            )
            if failed_step:
                step_def = next(
                    (item for item in case["steps"] if item.get("step_id") == failed_step.get("step_id")),
                    None,
                )
                if step_def:
                    case = {
                        **case,
                        "title": f"{case.get('title', '')} / {step_def.get('title') or step_def.get('step_id')}".strip(" /"),
                        "request": step_def.get("request") or {},
                        "expected": step_def.get("expected") or {},
                        "steps": [],
                    }
        endpoint = _find_endpoint(case)

        # 1) Deterministic pre-classification from actual request/response evidence.
        preliminary = classify_failure(case, execution, endpoint=endpoint, requirements=requirements)
        log_event(
            task_id,
            "defect_analysis_agent",
            "pre_classification",
            {
                "case_key": case_key,
                "category": preliminary.get("category"),
                "severity": preliminary.get("severity"),
                "confidence": preliminary.get("confidence"),
                "basis": preliminary.get("classification_basis"),
                "requirement_id": preliminary.get("requirement_id"),
            },
        )

        chunks = list(state_chunks)
        try:
            with session_scope() as session:
                extra = Retriever(session, settings).search(
                    f"{case.get('title', '')} {execution.get('assertion_message') or ''}",
                    top_k=3,
                    scope=target_key,
                )
            if extra:
                chunks = [c.to_dict() for c in extra]
        except Exception:  # noqa: BLE001
            pass

        # 2) Defect Analysis Agent explains the failure; deterministic category/evidence stays authoritative.
        try:
            llm = get_agent_client("defect", settings, task_id=task_id, model_override=state.get("model_override"))
            result = analyze_defect(llm, case, execution, requirements, chunks, preliminary=preliminary, endpoint=endpoint)
            defect = merge_preliminary(result.data.model_copy(update={"case_key": case_key}), preliminary)
        except Exception as exc:  # noqa: BLE001
            log_event(task_id, "defect_analysis_agent", "warning", {"case_key": case_key, "error": str(exc)[:600], "fallback": "deterministic"})
            defect = deterministic_defect(preliminary).model_copy(update={"case_key": case_key})
        defects.append(defect.model_dump())

    raw_defect_count = len(defects)
    defects = deduplicate_defects(defects)
    if len(defects) != raw_defect_count:
        log_event(
            task_id,
            "defect_analysis_agent",
            "defects_deduplicated",
            {"raw_count": raw_defect_count, "unique_count": len(defects)},
        )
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
                    fingerprint=item.get("fingerprint") or "",
                    related_case_keys_json=item.get("related_case_keys") or [item["case_key"]],
                    occurrence_count=int(item.get("occurrence_count") or 1),
                )
            )
    return {"defects": defects, "error": None}


@traced("report_generator")
def report_generator_node(state: TestState) -> dict[str, Any]:
    settings = get_settings()
    generated = generate_report(state["task_id"], settings)
    return {"report_path": generated["md_path"], "error": None}
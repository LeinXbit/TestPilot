from __future__ import annotations

from typing import Any

from backend.agents.llm import LLMClient, LLMResult
from backend.agents.prompts import load_prompt
from backend.schemas.knowledge import EvidenceGap, KnowledgeGrade, KnowledgePlan, RetrievalQuery


def _stub_plan(requirements: list[dict[str, Any]], target_key: str) -> dict[str, Any]:
    queries = []
    for req in requirements:
        title = req.get("title", "")
        rules = " ".join(rule.get("text", "") for rule in (req.get("rules") or [])[:2])
        basis = f"{title} {rules}".strip() or title
        queries.append({"requirement_id": req.get("req_key") or req.get("id"), "query": basis[:180], "rationale": "deterministic stub query"})
    return {"queries": queries}


def _stub_grade(requirements: list[dict[str, Any]], evidence: list[dict[str, Any]]) -> dict[str, Any]:
    return {"sufficient": True, "gaps": [], "summary": f"{len(evidence)} evidence chunks collected for {len(requirements)} requirements"}


def plan_retrieval(llm: LLMClient, requirements: list[dict[str, Any]], target_key: str) -> LLMResult:
    compact = [
        {"id": r.get("req_key") or r.get("id"), "title": r.get("title"), "keyword": str(r.get("description") or "")[:90]}
        for r in requirements
    ]
    return llm.structured(
        node="knowledge_agent",
        schema_cls=KnowledgePlan,
        system_prompt=load_prompt("knowledge_plan_v1.md"),
        prompt_name="knowledge_plan_v1.md",
        context={"requirements": compact},
        num_predict=220,
    )


def grade_evidence(
    llm: LLMClient,
    requirements: list[dict[str, Any]],
    evidence_by_req: dict[str, list[dict[str, Any]]],
    target_key: str,
) -> LLMResult:
    compact_reqs = [{"id": r.get("req_key") or r.get("id"), "title": r.get("title")} for r in requirements]
    compact_evidence = {
        rid: [str(c.get("heading") or c.get("doc_name") or "")[:40] for c in chunks[:2]]
        for rid, chunks in evidence_by_req.items()
    }
    return llm.structured(
        node="knowledge_agent",
        schema_cls=KnowledgeGrade,
        system_prompt=load_prompt("knowledge_grade_v1.md"),
        prompt_name="knowledge_grade_v1.md",
        context={"requirements": compact_reqs, "evidence_headings": compact_evidence},
        num_predict=220,
    )


def heuristic_grade(requirements: list[dict[str, Any]], evidence_by_req: dict[str, list[dict[str, Any]]]) -> KnowledgeGrade:
    """Deterministic fallback when the local model cannot grade evidence."""
    gaps: list[EvidenceGap] = []
    for req in requirements:
        rid = req.get("req_key") or req.get("id") or ""
        if not evidence_by_req.get(rid):
            title = req.get("title", rid)
            gaps.append(EvidenceGap(requirement_id=rid, missing="无检索证据", follow_up_query=str(title)[:120]))
    return KnowledgeGrade(sufficient=not gaps, gaps=gaps, summary="heuristic evidence coverage check")


def heuristic_queries(requirements: list[dict[str, Any]], target_key: str) -> KnowledgePlan:
    return KnowledgePlan.model_validate(_stub_plan(requirements, target_key))
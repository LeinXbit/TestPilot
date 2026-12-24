from __future__ import annotations

from typing import Any

from backend.agents.llm import LLMClient, LLMResult
from backend.agents.prompts import load_prompt
from backend.schemas.defect import Defect


def analyze_defect(
    llm: LLMClient,
    case: dict[str, Any],
    execution: dict[str, Any],
    requirements: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
) -> LLMResult:
    ids = set(case.get("requirement_ids") or [])
    related_requirements = [
        r for r in requirements if not ids or r.get("req_key") in ids or r.get("id") in ids
    ] or requirements
    context = {
        "case": {
            "case_key": case.get("case_key"),
            "title": case.get("title"),
            "requirement_ids": case.get("requirement_ids"),
            "request": case.get("request"),
            "expected": case.get("expected"),
            "rationale": case.get("rationale", ""),
        },
        "execution": {
            "status": execution.get("status"),
            "http_status": execution.get("http_status"),
            "response_excerpt": (execution.get("response_excerpt") or "")[:1000],
            "assertion_message": execution.get("assertion_message"),
        },
        "requirements": related_requirements,
        "knowledge_chunks": [
            {"chunk_id": c["chunk_key"], "heading": c.get("heading", ""), "content": c["content"]}
            for c in chunks
        ],
    }
    return llm.structured(
        node="defect_analysis_agent",
        schema_cls=Defect,
        system_prompt=load_prompt("defect_v1.md"),
        context=context,
        num_predict=300,
    )
from __future__ import annotations

from typing import Any

from backend.agents.llm import LLMClient, LLMResult
from backend.agents.prompts import load_prompt
from backend.executor.api_catalog import API_OPERATIONS, ERROR_CODES
from backend.executor.fixtures import placeholder_catalog
from backend.schemas.test_case import TestCaseList


def design_test_cases(
    llm: LLMClient,
    requirement_analysis: dict[str, Any],
    chunks: list[dict[str, Any]],
    design_feedback: str = "",
) -> LLMResult:
    context = {
        "requirements": requirement_analysis,
        "knowledge_chunks": [
            {"chunk_id": c["chunk_key"], "heading": c.get("heading", ""), "content": c["content"]}
            for c in chunks
        ],
        "api_summary": API_OPERATIONS,
        "error_codes": ERROR_CODES,
        "fixtures": placeholder_catalog(),
        "design_feedback": design_feedback,
    }
    return llm.structured(
        node="test_design_agent",
        schema_cls=TestCaseList,
        system_prompt=load_prompt("test_design_v1.md"),
        context=context,
    )
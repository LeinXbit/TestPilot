from __future__ import annotations

from backend.agents.llm import LLMClient, LLMResult
from backend.agents.prompts import load_prompt
from backend.schemas.requirement import RequirementAnalysis


def analyze_requirement(llm: LLMClient, requirement_text: str) -> LLMResult:
    return llm.structured(
        node="requirement_agent",
        schema_cls=RequirementAnalysis,
        system_prompt=load_prompt("requirement_v1.md"),
        context={"requirement_text": requirement_text},
    )
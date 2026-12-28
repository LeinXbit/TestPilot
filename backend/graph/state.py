from __future__ import annotations

from typing import Any, TypedDict


class TestState(TypedDict, total=False):
    task_id: str
    title: str
    requirement_text: str
    target_key: str
    target_base_url: str
    auto_approve: bool
    model_name: str
    model_override: str | None

    target_profile: dict[str, Any]
    discovery_summary: dict[str, Any]
    requirement_analysis: dict[str, Any]
    retrieval_plan: dict[str, Any]
    retrieval_rounds: list[dict[str, Any]]
    evidence_by_requirement: dict[str, list[dict[str, Any]]]
    retrieved_chunks: list[dict[str, Any]]
    business_analysis: dict[str, Any]
    business_source: str
    test_cases: list[dict[str, Any]]
    accepted_cases: list[dict[str, Any]]
    validation_report: dict[str, Any]
    design_feedback: str
    repair_count: int
    review: dict[str, Any]
    review_repair_count: int
    design_requirements_subset: list[str]
    supervisor_action: str
    approved_case_ids: list[str] | None

    execution_results: list[dict[str, Any]]
    defects: list[dict[str, Any]]
    report_path: str
    error: str | None
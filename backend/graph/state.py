from __future__ import annotations

from typing import Any, TypedDict


class TestState(TypedDict, total=False):
    task_id: str
    title: str
    requirement_text: str
    target_base_url: str
    auto_approve: bool

    requirement_analysis: dict[str, Any]
    retrieved_chunks: list[dict[str, Any]]
    test_cases: list[dict[str, Any]]
    design_feedback: str
    repair_count: int
    approved_case_ids: list[str] | None

    execution_results: list[dict[str, Any]]
    defects: list[dict[str, Any]]
    report_path: str
    error: str | None
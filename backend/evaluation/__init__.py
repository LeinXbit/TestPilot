"""Golden-dataset evaluation package for TestPilot (Stage 3: repeatable system evaluation)."""
from backend.evaluation.dataset import DatasetError, get_scenario, list_datasets, load_dataset, load_requirement_text
from backend.evaluation.metrics import (
    aggregate_metrics,
    compare_metrics,
    compute_scenario_metrics,
    evaluate_defects,
    evaluate_thresholds,
    extract_request_method_path,
    extract_statuses,
    match_expected_defect,
)
from backend.evaluation.runner import (
    EvaluationError,
    compare_evaluations,
    load_evaluation_result,
    prompt_bundle_metadata,
    run_evaluation,
)
from backend.evaluation.store import EvaluationStore

__all__ = [
    "DatasetError",
    "EvaluationError",
    "EvaluationStore",
    "aggregate_metrics",
    "compare_evaluations",
    "compare_metrics",
    "compute_scenario_metrics",
    "evaluate_defects",
    "evaluate_thresholds",
    "extract_request_method_path",
    "extract_statuses",
    "get_scenario",
    "list_datasets",
    "load_dataset",
    "load_evaluation_result",
    "load_requirement_text",
    "match_expected_defect",
    "prompt_bundle_metadata",
    "run_evaluation",
]
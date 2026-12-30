"""Deterministic evaluation metrics for golden-dataset runs.

All metrics are computed from persisted workflow artifacts (cases, executions, defects,
design audit, task accounting) so results are auditable and never require the LLM.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
_TARGET_BUG_CATEGORIES = {"target_bug", "product_defect"}

_BETTER_HIGHER = {
    "valid_case_rate",
    "raw_acceptance_rate",
    "requirement_coverage",
    "requirement_extraction_recall",
    "defect_detection_rate",
    "pass_rate",
    "business_rule_recall",
    "business_scenario_recall",
    "business_transition_recall",
    "api_operation_coverage",
    "api_mapping_coverage",
}
_BETTER_LOWER = {
    "dedup_rate",
    "false_positives",
    "other_defects_reported",
    "tokens_in",
    "tokens_out",
    "tokens_total",
    "estimated_cost",
    "duration_ms",
}
INFO_METRICS = {
    "cases_total",
    "cases_executed",
    "passed",
    "failed",
    "error",
    "raw_cases",
    "valid_cases",
    "rejected_cases",
    "deduplicated_cases",
    "requirements_total",
    "requirements_covered",
    "expected_requirements_total",
    "expected_requirements_matched",
    "business_rules_expected",
    "business_rules_matched",
    "business_scenarios_expected",
    "business_scenarios_matched",
    "business_transitions_expected",
    "business_transitions_matched",
    "api_operations_expected",
    "api_operations_matched",
    "api_mapping_expected",
    "api_mapping_matched",
    "expected_defects_total",
    "detected_defects_total",
    "target_bug_reported",
    "total_defects_reported",
}


def normalize_path(raw: str | None) -> str:
    """Normalize a request target to a slash-prefixed path without query/trailing slash."""
    text = str(raw or "").strip()
    if not text:
        return ""
    if text.lower().startswith(("http://", "https://")):
        text = urlsplit(text).path or "/"
    else:
        text = text.split("?", 1)[0].split("#", 1)[0]
    if not text.startswith("/"):
        text = "/" + text
    if len(text) > 1:
        text = text.rstrip("/") or "/"
    return text


def extract_request_method_path(evidence: dict[str, Any]) -> tuple[str, str]:
    """Extract (METHOD, normalized path) from new or legacy defect evidence shapes."""
    if not isinstance(evidence, dict):
        return "", ""
    method = str(evidence.get("request_method") or "").strip().upper()
    path = normalize_path(evidence.get("request_url"))
    if method and path:
        return method, path

    # Legacy/v0.4 evidence: request is a text block whose first line is "METHOD /path".
    text = str(evidence.get("request") or "").strip()
    if text:
        first = text.splitlines()[0].strip()
        parts = first.split()
        if len(parts) >= 2 and parts[0].upper() in _HTTP_METHODS:
            return parts[0].upper(), normalize_path(parts[1])
        if parts and parts[0].upper() in _HTTP_METHODS:
            return parts[0].upper(), ""

    endpoint = str(evidence.get("endpoint") or "").strip()
    if endpoint:
        parts = endpoint.split()
        if len(parts) >= 2 and parts[0].upper() in _HTTP_METHODS:
            return (method or parts[0].upper()), (path or normalize_path(parts[1]))
        if len(parts) == 1 and parts[0].upper() in _HTTP_METHODS:
            return method or parts[0].upper(), path
    return method, path


def _status_value(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    match = re.search(r"\b(\d{3})\b", str(value))
    return int(match.group(1)) if match else None


def extract_statuses(evidence: dict[str, Any]) -> tuple[int | None, int | None]:
    """Return (expected_status, actual_status) from new or legacy evidence."""
    if not isinstance(evidence, dict):
        return None, None
    expected = _status_value(evidence.get("expected_status"))
    actual = _status_value(evidence.get("response_status"))
    if expected is None:
        for key in ("expected", "classification_basis"):
            match = re.search(r"HTTP\s*(\d{3})", str(evidence.get(key) or ""))
            if match:
                expected = int(match.group(1))
                break
    if actual is None:
        for key in ("response", "actual"):
            match = re.search(r"HTTP\s*(\d{3})", str(evidence.get(key) or ""))
            if match:
                actual = int(match.group(1))
                break
    return expected, actual


def is_target_bug(defect: dict[str, Any]) -> bool:
    return str(defect.get("category") or "").strip().lower() in _TARGET_BUG_CATEGORIES


def match_expected_defect(defect: dict[str, Any], expected: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Check whether one reported defect matches one expected (seeded) defect."""
    evidence = defect.get("evidence") or {}
    method, path = extract_request_method_path(evidence)
    expected_status, actual_status = extract_statuses(evidence)
    reasons: list[str] = []

    if not is_target_bug(defect):
        reasons.append(f"category={defect.get('category')} is not target_bug")
    want_category = str(expected.get("category") or "target_bug").lower()
    if want_category == "target_bug" and not is_target_bug(defect):
        reasons.append("category mismatch")
    want_method = str(expected.get("method") or "").upper()
    if want_method and method != want_method:
        reasons.append(f"method {method or '∅'} != {want_method}")
    pattern = str(expected.get("path_regex") or "")
    if pattern and (not path or re.fullmatch(pattern, path) is None):
        reasons.append(f"path {path or '∅'} does not match {pattern}")
    want_expected_status = _status_value(expected.get("expected_status"))
    if want_expected_status is not None and expected_status != want_expected_status:
        reasons.append(f"expected_status {expected_status} != {want_expected_status}")
    want_actual_status = _status_value(expected.get("actual_status"))
    if want_actual_status is not None and actual_status != want_actual_status:
        reasons.append(f"actual_status {actual_status} != {want_actual_status}")

    return (not reasons), {
        "defect_id": str(expected.get("id") or ""),
        "method": method,
        "path": path,
        "expected_status": expected_status,
        "actual_status": actual_status,
        "reasons": reasons,
    }


def evaluate_defects(defects: list[dict[str, Any]], expected_defects: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute defect detection, seeded-defect hits and false positives."""
    hits: list[dict[str, Any]] = []
    expected_matched_by_defect: dict[int, str] = {}
    for expected in expected_defects:
        matched_cases: list[str] = []
        matched_titles: list[str] = []
        matched_details: list[dict[str, Any]] = []
        for idx, defect in enumerate(defects):
            ok, detail = match_expected_defect(defect, expected)
            if not ok:
                continue
            case_key = str(defect.get("case_key") or "")
            related_keys = [str(key) for key in (defect.get("related_case_keys") or []) if str(key)]
            for key in [case_key, *related_keys]:
                if key and key not in matched_cases:
                    matched_cases.append(key)
            title = str(defect.get("title") or "")
            if title and title not in matched_titles:
                matched_titles.append(title)
            expected_matched_by_defect[idx] = str(expected.get("id") or "")
            matched_details.append(detail)
        hits.append(
            {
                "defect_id": str(expected.get("id") or ""),
                "title": str(expected.get("title") or ""),
                "detected": bool(matched_cases),
                "matched_case_keys": matched_cases,
                "matched_defect_titles": matched_titles,
                "matches": matched_details,
            }
        )

    target_bug_defects = [d for d in defects if is_target_bug(d)]
    false_positive_defects: list[dict[str, Any]] = []
    for idx, defect in enumerate(defects):
        if idx in expected_matched_by_defect:
            continue
        if is_target_bug(defect):
            evidence = defect.get("evidence") or {}
            method, path = extract_request_method_path(evidence)
            expected_status, actual_status = extract_statuses(evidence)
            false_positive_defects.append(
                {
                    "case_key": str(defect.get("case_key") or ""),
                    "title": str(defect.get("title") or ""),
                    "method": method,
                    "path": path,
                    "expected_status": expected_status,
                    "actual_status": actual_status,
                    "category": defect.get("category"),
                }
            )

    expected_total = len(expected_defects)
    detected_total = sum(1 for hit in hits if hit["detected"])
    return {
        "expected_defects_total": expected_total,
        "detected_defects_total": detected_total,
        "defect_detection_rate": (detected_total / expected_total) if expected_total else 1.0,
        "defect_hits": hits,
        "target_bug_reported": len(target_bug_defects),
        "false_positives": len(false_positive_defects),
        "false_positive_defects": false_positive_defects,
        "other_defects_reported": len(defects) - len(target_bug_defects),
        "total_defects_reported": len(defects),
    }


def _ratio(numerator: int | float, denominator: int | float, default: float = 0.0) -> float:
    if not denominator:
        return default
    return float(numerator) / float(denominator)


def _normalize_operation(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    parts = text.split()
    if len(parts) >= 2 and parts[0].upper() in _HTTP_METHODS:
        return f"{parts[0].upper()} {normalize_path(' '.join(parts[1:]))}"
    return text


def _lower_text(value: Any) -> str:
    if isinstance(value, (list, tuple, set)):
        return " ".join(_lower_text(item) for item in value).lower()
    if isinstance(value, dict):
        return " ".join(_lower_text(item) for item in value.values()).lower()
    return str(value or "").lower()


def _matches_expected_text(text: str, expected: dict[str, Any]) -> bool:
    all_keywords = [str(k).lower() for k in (expected.get("all_keywords") or []) if str(k).strip()]
    any_keywords = [str(k).lower() for k in (expected.get("any_keywords") or []) if str(k).strip()]
    groups = expected.get("all_keyword_groups") or []
    if not all_keywords and not any_keywords:
        # Fall back to generic "keywords" as ALL terms when present.
        all_keywords = [str(k).lower() for k in (expected.get("keywords") or []) if str(k).strip()]
    if not all_keywords and not any_keywords and not groups:
        return False
    if all_keywords and not all(keyword in text for keyword in all_keywords):
        return False
    if any_keywords and not any(keyword in text for keyword in any_keywords):
        return False
    for group in groups:
        alternatives = [str(k).lower() for k in (group or []) if str(k).strip()]
        if alternatives and not any(alt in text for alt in alternatives):
            return False
    return True


def _has_text_matcher(expected: dict[str, Any]) -> bool:
    return any(
        expected.get(key)
        for key in ("all_keywords", "any_keywords", "all_keyword_groups", "keywords")
    )


def _match_expected_items(
    expected_items: list[dict[str, Any]],
    actual_items: list[dict[str, Any]],
    text_builder,
    predicate=None,
    collection: bool = False,
) -> tuple[int, list[dict[str, Any]]]:
    """Match expected business-model specs against actual items (ALL/ANY/keyword-group rules)."""
    hits: list[dict[str, Any]] = []
    matched = 0
    collection_text = ""
    if collection:
        collection_text = "\n".join(text_builder(actual) for actual in actual_items if isinstance(actual, dict))
    for expected in expected_items:
        if not isinstance(expected, dict):
            continue
        found_id = ""
        if collection:
            if _matches_expected_text(collection_text, expected):
                found_id = "collection"
        else:
            for actual in actual_items:
                if not isinstance(actual, dict):
                    continue
                if predicate is not None and not predicate(expected, actual):
                    continue
                if _has_text_matcher(expected):
                    if not _matches_expected_text(text_builder(actual), expected):
                        continue
                elif predicate is None:
                    if not _matches_expected_text(text_builder(actual), expected):
                        continue
                found_id = str(actual.get("id") or actual.get("api_operation") or "")
                break
        if found_id:
            matched += 1
        hits.append(
            {
                "id": str(expected.get("id") or ""),
                "title": str(expected.get("title") or expected.get("operation") or expected.get("requirement_id") or ""),
                "matched": bool(found_id),
                "actual_id": found_id,
            }
        )
    return matched, hits


def evaluate_requirement_extraction(
    requirements: list[dict[str, Any]] | None,
    expected_specs: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Measure recall of a fixed expected requirement list in extracted requirements.

    Expected specs use semantic keyword groups (not IDs) because different LLMs assign
    different requirement IDs; each expected item is matched to at most one extracted item.
    """
    specs = [item for item in (expected_specs or []) if isinstance(item, dict)]
    actual = [item for item in (requirements or []) if isinstance(item, dict)]
    used: set[int] = set()
    hits: list[dict[str, Any]] = []
    text_builder = lambda req: _lower_text(
        [
            req.get("title"),
            req.get("description"),
            req.get("statement"),
            req.get("acceptance_criteria"),
            req.get("rules"),
        ]
    )
    for spec in specs:
        matched_index: int | None = None
        for idx, req in enumerate(actual):
            if idx in used:
                continue
            if _matches_expected_text(text_builder(req), spec):
                matched_index = idx
                break
        if matched_index is not None:
            used.add(matched_index)
            actual_req = actual[matched_index]
            actual_id = str(actual_req.get("id") or actual_req.get("req_key") or f"requirement[{matched_index}]")
            title = str(actual_req.get("title") or "")
        else:
            actual_id, title = "", ""
        hits.append(
            {
                "id": str(spec.get("id") or ""),
                "title": str(spec.get("title") or ""),
                "matched": matched_index is not None,
                "actual_id": actual_id,
                "actual_title": title,
            }
        )
    matched = sum(1 for hit in hits if hit["matched"])
    return {
        "expected_requirements_total": len(specs),
        "expected_requirements_matched": matched,
        "requirement_extraction_recall": round(_ratio(matched, len(specs), 1.0), 4),
        "requirement_extraction_hits": hits,
    }


def _transition_matches_spec(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    if expected.get("transition_kind") and str(expected.get("transition_kind")).lower() != str(
        actual.get("transition_kind") or ""
    ).lower():
        return False
    for field in ("from_state", "to_state"):
        if expected.get(field) and str(actual.get(field) or "").strip().lower() != str(expected[field]).strip().lower():
            return False
    text = _lower_text(
        [
            actual.get("entity"),
            actual.get("from_state"),
            actual.get("action"),
            actual.get("to_state"),
            actual.get("guard"),
            actual.get("expected_outcome"),
            actual.get("api_operation"),
        ]
    )
    if expected.get("error_code") and str(expected["error_code"]).lower() not in text:
        return False
    if expected.get("api_operation_contains"):
        actual_op = _normalize_operation(actual.get("api_operation")).lower()
        if str(expected["api_operation_contains"]).lower() not in actual_op:
            return False
    action_keywords = [str(k).lower() for k in (expected.get("action_any") or []) if str(k).strip()]
    if action_keywords:
        action_text = _lower_text(
            [actual.get("action"), actual.get("expected_outcome"), actual.get("guard"), actual.get("title")]
        )
        if not any(keyword in action_text for keyword in action_keywords):
            return False
    return True


def evaluate_business_analysis(
    business: dict[str, Any] | None,
    expected_business: dict[str, Any] | None,
    requirements: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare persisted business analysis with golden expected rules/scenarios/transitions/API mappings."""
    expected_business = expected_business or {}
    actual = business or {}
    rules = list(actual.get("rules") or []) if isinstance(actual, dict) else []
    scenarios = list(actual.get("scenarios") or []) if isinstance(actual, dict) else []
    transitions = list(actual.get("transitions") or []) if isinstance(actual, dict) else []
    actions = list(actual.get("actions") or []) if isinstance(actual, dict) else []
    requirements = list(requirements or [])
    requirement_text_by_id = {
        str(req.get("req_key") or req.get("id") or req.get("requirement_id") or ""): _lower_text(
            [
                req.get("title"),
                req.get("description"),
                req.get("statement"),
                req.get("acceptance_criteria"),
            ]
        )
        for req in requirements
        if isinstance(req, dict)
    }

    expected_rules = [item for item in (expected_business.get("rules") or []) if isinstance(item, dict)]
    expected_scenarios = [item for item in (expected_business.get("scenarios") or []) if isinstance(item, dict)]
    expected_transitions = [item for item in (expected_business.get("transitions") or []) if isinstance(item, dict)]
    expected_operations = [
        item for item in (expected_business.get("api_operations") or []) if isinstance(item, dict) and item.get("operation")
    ]
    expected_mapping = [
        item
        for item in (expected_business.get("api_mapping") or [])
        if isinstance(item, dict) and item.get("requirement_id") and item.get("operation")
    ]

    rule_text = lambda item: _lower_text(
        [item.get("statement"), item.get("preconditions"), item.get("postconditions")]
    )
    scenario_text = lambda item: _lower_text(
        [
            item.get("title"),
            item.get("description"),
            item.get("expected_outcomes"),
            item.get("api_operations"),
            item.get("steps"),
            item.get("kind"),
        ]
    )
    transition_text = lambda item: _lower_text(
        [
            item.get("entity"),
            item.get("from_state"),
            item.get("action"),
            item.get("to_state"),
            item.get("guard"),
            item.get("expected_outcome"),
            item.get("api_operation"),
        ]
    )

    rules_matched, rule_hits = _match_expected_items(expected_rules, rules, rule_text, collection=True)
    scenarios_matched, scenario_hits = _match_expected_items(
        expected_scenarios, scenarios, scenario_text, collection=True
    )
    transitions_matched, transition_hits = _match_expected_items(
        expected_transitions,
        transitions,
        transition_text,
        predicate=_transition_matches_spec,
    )

    actual_operations = {
        _normalize_operation(item.get("api_operation"))
        for item in actions
        if isinstance(item, dict) and str(item.get("api_operation") or "").strip()
    }
    for scenario in scenarios:
        if isinstance(scenario, dict):
            for op in scenario.get("api_operations") or []:
                normalized = _normalize_operation(op)
                if normalized:
                    actual_operations.add(normalized)
    actual_operations.discard("")

    operations_matched = 0
    operation_hits: list[dict[str, Any]] = []
    for expected in expected_operations:
        op = _normalize_operation(expected.get("operation"))
        matched = bool(op and op in actual_operations)
        operations_matched += int(matched)
        operation_hits.append(
            {
                "id": str(expected.get("id") or op),
                "title": str(expected.get("operation") or ""),
                "matched": matched,
                "actual_id": str(expected.get("operation") or "") if matched else "",
            }
        )

    mapping_matched = 0
    mapping_hits: list[dict[str, Any]] = []
    for expected in expected_mapping:
        req_id = str(expected.get("requirement_id") or "")
        op = _normalize_operation(expected.get("operation"))
        req_keywords = [str(k).lower() for k in (expected.get("requirement_keywords") or []) if str(k).strip()]
        action_keywords = [str(k).lower() for k in (expected.get("action_keywords") or []) if str(k).strip()]
        matched = False
        for action in actions:
            if not isinstance(action, dict):
                continue
            action_op = _normalize_operation(action.get("api_operation"))
            if action_op != op:
                continue
            req_ids = {str(rid) for rid in (action.get("requirement_ids") or [])}
            action_text = _lower_text(
                [action.get("name"), action.get("description"), action.get("api_operation")]
            )
            if req_id and req_id in req_ids:
                matched = True
                break
            if action_keywords and any(keyword in action_text for keyword in action_keywords):
                matched = True
                break
            if req_keywords:
                if any(keyword in action_text for keyword in req_keywords):
                    matched = True
                    break
                linked_text = " ".join(requirement_text_by_id.get(rid, "") for rid in req_ids)
                if linked_text and any(keyword in linked_text for keyword in req_keywords):
                    matched = True
                    break
        mapping_matched += int(matched)
        mapping_hits.append(
            {
                "id": str(expected.get("id") or f"{req_id}->{op}"),
                "title": f"{req_id} -> {expected.get('operation')}",
                "matched": matched,
                "actual_id": str(expected.get("operation") or "") if matched else "",
            }
        )

    return {
        "business_rules_expected": len(expected_rules),
        "business_rules_matched": rules_matched,
        "business_rule_recall": round(_ratio(rules_matched, len(expected_rules), 1.0), 4),
        "business_scenarios_expected": len(expected_scenarios),
        "business_scenarios_matched": scenarios_matched,
        "business_scenario_recall": round(_ratio(scenarios_matched, len(expected_scenarios), 1.0), 4),
        "business_transitions_expected": len(expected_transitions),
        "business_transitions_matched": transitions_matched,
        "business_transition_recall": round(_ratio(transitions_matched, len(expected_transitions), 1.0), 4),
        "api_operations_expected": len(expected_operations),
        "api_operations_matched": operations_matched,
        "api_operation_coverage": round(_ratio(operations_matched, len(expected_operations), 1.0), 4),
        "api_mapping_expected": len(expected_mapping),
        "api_mapping_matched": mapping_matched,
        "api_mapping_coverage": round(_ratio(mapping_matched, len(expected_mapping), 1.0), 4),
        "business_rule_hits": rule_hits,
        "business_scenario_hits": scenario_hits,
        "business_transition_hits": transition_hits,
        "api_operation_hits": operation_hits,
        "api_mapping_hits": mapping_hits,
    }


def compute_scenario_metrics(
    *,
    cases: list[dict[str, Any]],
    executions: list[dict[str, Any]],
    defects: list[dict[str, Any]],
    requirements: list[dict[str, Any]],
    audit: dict[str, Any] | None,
    expected_defects: list[dict[str, Any]],
    business: dict[str, Any] | None = None,
    expected_business: dict[str, Any] | None = None,
    expected_requirement_specs: list[dict[str, Any]] | None = None,
    token_in: int = 0,
    token_out: int = 0,
    duration_ms: float = 0.0,
    input_cost_per_1k: float = 0.0,
    output_cost_per_1k: float = 0.0,
    currency: str = "USD",
) -> dict[str, Any]:
    """Compute the full metric bundle for one scenario."""
    cases_total = len(cases)
    executed = len(executions)
    statuses = [str(e.get("status") or "").lower() for e in executions]
    passed = sum(1 for s in statuses if s == "passed")
    failed = sum(1 for s in statuses if s == "failed")
    errors = sum(1 for s in statuses if s == "error")

    if audit and isinstance(audit, dict):
        raw_cases = int(audit.get("raw_count") or 0)
        valid_cases = int(audit.get("valid_count") or 0)
        rejected_cases = int(audit.get("rejected_count") or 0)
        deduplicated_cases = int(audit.get("deduplicated_count") or 0)
        if raw_cases <= 0:
            raw_cases = max(cases_total, valid_cases + rejected_cases + deduplicated_cases)
    else:
        raw_cases = cases_total
        valid_cases = cases_total
        rejected_cases = 0
        deduplicated_cases = 0
    # Validation quality: accepted vs hard-rejected submissions (semantic duplicates are
    # reported separately as dedup_rate so duplicate suppression never masks schema bugs).
    submitted = valid_cases + rejected_cases
    valid_case_rate = _ratio(valid_cases, submitted, default=_ratio(valid_cases, raw_cases, default=0.0))
    raw_acceptance_rate = _ratio(valid_cases, raw_cases, default=0.0)
    dedup_rate = _ratio(deduplicated_cases, raw_cases, default=0.0)

    req_keys = {str(r.get("req_key") or r.get("id") or "") for r in requirements}
    req_keys.discard("")
    covered: set[str] = set()
    for case in cases:
        for rid in case.get("requirement_ids") or []:
            if str(rid) in req_keys:
                covered.add(str(rid))
    requirements_total = len(req_keys)
    requirement_coverage = _ratio(len(covered), requirements_total, default=0.0)

    defect_metrics = evaluate_defects(defects, expected_defects)
    requirement_extraction = evaluate_requirement_extraction(requirements, expected_requirement_specs)
    business_metrics = evaluate_business_analysis(business, expected_business, requirements=requirements)
    tokens_total = int(token_in or 0) + int(token_out or 0)
    estimated_cost = (
        (int(token_in or 0) / 1000.0) * float(input_cost_per_1k or 0.0)
        + (int(token_out or 0) / 1000.0) * float(output_cost_per_1k or 0.0)
    )

    metrics: dict[str, Any] = {
        "cases_total": cases_total,
        "cases_executed": executed,
        "passed": passed,
        "failed": failed,
        "error": errors,
        "pass_rate": round(_ratio(passed, executed, default=0.0), 4),
        "raw_cases": raw_cases,
        "valid_cases": valid_cases,
        "rejected_cases": rejected_cases,
        "deduplicated_cases": deduplicated_cases,
        "valid_case_rate": round(valid_case_rate, 4),
        "raw_acceptance_rate": round(raw_acceptance_rate, 4),
        "dedup_rate": round(dedup_rate, 4),
        "requirements_total": requirements_total,
        "requirements_covered": len(covered),
        "covered_requirement_ids": sorted(covered),
        "requirement_coverage": round(requirement_coverage, 4),
        "expected_requirements_total": requirement_extraction["expected_requirements_total"],
        "expected_requirements_matched": requirement_extraction["expected_requirements_matched"],
        "requirement_extraction_recall": requirement_extraction["requirement_extraction_recall"],
        "requirement_extraction_hits": requirement_extraction["requirement_extraction_hits"],
        "business_rules_expected": business_metrics["business_rules_expected"],
        "business_rules_matched": business_metrics["business_rules_matched"],
        "business_rule_recall": business_metrics["business_rule_recall"],
        "business_scenarios_expected": business_metrics["business_scenarios_expected"],
        "business_scenarios_matched": business_metrics["business_scenarios_matched"],
        "business_scenario_recall": business_metrics["business_scenario_recall"],
        "business_transitions_expected": business_metrics["business_transitions_expected"],
        "business_transitions_matched": business_metrics["business_transitions_matched"],
        "business_transition_recall": business_metrics["business_transition_recall"],
        "api_operations_expected": business_metrics["api_operations_expected"],
        "api_operations_matched": business_metrics["api_operations_matched"],
        "api_operation_coverage": business_metrics["api_operation_coverage"],
        "api_mapping_expected": business_metrics["api_mapping_expected"],
        "api_mapping_matched": business_metrics["api_mapping_matched"],
        "api_mapping_coverage": business_metrics["api_mapping_coverage"],
        "business_rule_hits": business_metrics["business_rule_hits"],
        "business_scenario_hits": business_metrics["business_scenario_hits"],
        "business_transition_hits": business_metrics["business_transition_hits"],
        "api_operation_hits": business_metrics["api_operation_hits"],
        "api_mapping_hits": business_metrics["api_mapping_hits"],
        "expected_defects_total": defect_metrics["expected_defects_total"],
        "detected_defects_total": defect_metrics["detected_defects_total"],
        "defect_detection_rate": round(defect_metrics["defect_detection_rate"], 4),
        "defect_hits": defect_metrics["defect_hits"],
        "false_positives": defect_metrics["false_positives"],
        "false_positive_defects": defect_metrics["false_positive_defects"],
        "target_bug_reported": defect_metrics["target_bug_reported"],
        "other_defects_reported": defect_metrics["other_defects_reported"],
        "total_defects_reported": defect_metrics["total_defects_reported"],
        "tokens_in": int(token_in or 0),
        "tokens_out": int(token_out or 0),
        "tokens_total": tokens_total,
        "estimated_cost": round(estimated_cost, 6),
        "currency": currency.upper(),
        "duration_ms": round(float(duration_ms or 0.0), 1),
    }
    return metrics


def aggregate_metrics(scenario_metrics: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate counts (not averages of ratios), then re-derive every rate."""
    totals = {
        "cases_total": 0,
        "cases_executed": 0,
        "passed": 0,
        "failed": 0,
        "error": 0,
        "raw_cases": 0,
        "valid_cases": 0,
        "rejected_cases": 0,
        "deduplicated_cases": 0,
        "requirements_total": 0,
        "requirements_covered": 0,
        "expected_requirements_total": 0,
        "expected_requirements_matched": 0,
        "business_rules_expected": 0,
        "business_rules_matched": 0,
        "business_scenarios_expected": 0,
        "business_scenarios_matched": 0,
        "business_transitions_expected": 0,
        "business_transitions_matched": 0,
        "api_operations_expected": 0,
        "api_operations_matched": 0,
        "api_mapping_expected": 0,
        "api_mapping_matched": 0,
        "expected_defects_total": 0,
        "detected_defects_total": 0,
        "false_positives": 0,
        "target_bug_reported": 0,
        "other_defects_reported": 0,
        "total_defects_reported": 0,
        "tokens_in": 0,
        "tokens_out": 0,
        "tokens_total": 0,
        "duration_ms": 0.0,
        "estimated_cost": 0.0,
    }
    currencies: set[str] = set()
    for m in scenario_metrics:
        for key in totals:
            if key in {"duration_ms", "estimated_cost"}:
                totals[key] += float(m.get(key) or 0.0)
            else:
                totals[key] += int(m.get(key) or 0)
        currencies.add(str(m.get("currency") or "USD"))
    currency = sorted(currencies)[0] if currencies else "USD"
    return {
        "cases_total": totals["cases_total"],
        "cases_executed": totals["cases_executed"],
        "passed": totals["passed"],
        "failed": totals["failed"],
        "error": totals["error"],
        "pass_rate": round(_ratio(totals["passed"], totals["cases_executed"], 0.0), 4),
        "raw_cases": totals["raw_cases"],
        "valid_cases": totals["valid_cases"],
        "rejected_cases": totals["rejected_cases"],
        "deduplicated_cases": totals["deduplicated_cases"],
        "valid_case_rate": round(
            _ratio(totals["valid_cases"], totals["valid_cases"] + totals["rejected_cases"], 0.0), 4
        ),
        "raw_acceptance_rate": round(_ratio(totals["valid_cases"], totals["raw_cases"], 0.0), 4),
        "dedup_rate": round(_ratio(totals["deduplicated_cases"], totals["raw_cases"], 0.0), 4),
        "requirements_total": totals["requirements_total"],
        "requirements_covered": totals["requirements_covered"],
        "requirement_coverage": round(_ratio(totals["requirements_covered"], totals["requirements_total"], 0.0), 4),
        "expected_requirements_total": totals["expected_requirements_total"],
        "expected_requirements_matched": totals["expected_requirements_matched"],
        "requirement_extraction_recall": round(
            _ratio(
                totals["expected_requirements_matched"],
                totals["expected_requirements_total"],
                1.0,
            ),
            4,
        ),
        "business_rules_expected": totals["business_rules_expected"],
        "business_rules_matched": totals["business_rules_matched"],
        "business_rule_recall": round(
            _ratio(totals["business_rules_matched"], totals["business_rules_expected"], 1.0), 4
        ),
        "business_scenarios_expected": totals["business_scenarios_expected"],
        "business_scenarios_matched": totals["business_scenarios_matched"],
        "business_scenario_recall": round(
            _ratio(totals["business_scenarios_matched"], totals["business_scenarios_expected"], 1.0), 4
        ),
        "business_transitions_expected": totals["business_transitions_expected"],
        "business_transitions_matched": totals["business_transitions_matched"],
        "business_transition_recall": round(
            _ratio(totals["business_transitions_matched"], totals["business_transitions_expected"], 1.0), 4
        ),
        "api_operations_expected": totals["api_operations_expected"],
        "api_operations_matched": totals["api_operations_matched"],
        "api_operation_coverage": round(
            _ratio(totals["api_operations_matched"], totals["api_operations_expected"], 1.0), 4
        ),
        "api_mapping_expected": totals["api_mapping_expected"],
        "api_mapping_matched": totals["api_mapping_matched"],
        "api_mapping_coverage": round(
            _ratio(totals["api_mapping_matched"], totals["api_mapping_expected"], 1.0), 4
        ),
        "expected_defects_total": totals["expected_defects_total"],
        "detected_defects_total": totals["detected_defects_total"],
        "defect_detection_rate": round(
            _ratio(totals["detected_defects_total"], totals["expected_defects_total"], 1.0), 4
        ),
        "false_positives": totals["false_positives"],
        "target_bug_reported": totals["target_bug_reported"],
        "other_defects_reported": totals["other_defects_reported"],
        "total_defects_reported": totals["total_defects_reported"],
        "tokens_in": totals["tokens_in"],
        "tokens_out": totals["tokens_out"],
        "tokens_total": totals["tokens_total"],
        "estimated_cost": round(totals["estimated_cost"], 6),
        "currency": currency,
        "duration_ms": round(totals["duration_ms"], 1),
    }


_THRESHOLD_SPECS: dict[str, tuple[str, str]] = {
    # threshold key -> (metric name, comparator)
    "min_valid_case_rate": ("valid_case_rate", ">="),
    "min_requirement_coverage": ("requirement_coverage", ">="),
    "min_requirement_extraction_recall": ("requirement_extraction_recall", ">="),
    "min_business_rule_recall": ("business_rule_recall", ">="),
    "min_business_scenario_recall": ("business_scenario_recall", ">="),
    "min_business_transition_recall": ("business_transition_recall", ">="),
    "min_api_operation_coverage": ("api_operation_coverage", ">="),
    "min_api_mapping_coverage": ("api_mapping_coverage", ">="),
    "min_defect_detection_rate": ("defect_detection_rate", ">="),
    "min_pass_rate": ("pass_rate", ">="),
    "max_false_positives": ("false_positives", "<="),
    "max_other_defects": ("other_defects_reported", "<="),
    "max_rejected_cases": ("rejected_cases", "<="),
    "max_dedup_rate": ("dedup_rate", "<="),
}


def evaluate_thresholds(metrics: dict[str, Any], thresholds: dict[str, Any], *, scope: str) -> list[dict[str, Any]]:
    """Turn dataset thresholds into auditable, ordered checks."""
    checks: list[dict[str, Any]] = []
    for key, threshold in thresholds.items():
        if key not in _THRESHOLD_SPECS:
            continue
        metric_name, comparator = _THRESHOLD_SPECS[key]
        actual = metrics.get(metric_name)
        if actual is None:
            passed = False
        elif comparator == ">=":
            passed = float(actual) >= float(threshold)
        else:
            passed = float(actual) <= float(threshold)
        checks.append(
            {
                "scope": scope,
                "threshold": key,
                "metric": metric_name,
                "comparator": comparator,
                "value": threshold,
                "actual": actual,
                "passed": bool(passed),
            }
        )
    return checks


def compare_metrics(old_metrics: dict[str, Any], new_metrics: dict[str, Any]) -> dict[str, Any]:
    """Compare two metric bundles without assuming equal test-case counts."""
    delta: dict[str, Any] = {}
    improved: list[dict[str, Any]] = []
    regressions: list[dict[str, Any]] = []
    for key in sorted(set(old_metrics) & set(new_metrics)):
        old_v = old_metrics.get(key)
        new_v = new_metrics.get(key)
        if isinstance(old_v, bool) or isinstance(new_v, bool):
            continue
        if not isinstance(old_v, (int, float)) or not isinstance(new_v, (int, float)):
            continue
        change = round(new_v - old_v, 6)
        direction = "neutral"
        if key in _BETTER_HIGHER and change != 0:
            direction = "higher_is_better"
        elif key in _BETTER_LOWER and change != 0:
            direction = "lower_is_better"
        entry = {"old": old_v, "new": new_v, "delta": change, "direction": direction}
        delta[key] = entry
        if key in INFO_METRICS or direction == "neutral":
            continue
        better = (direction == "higher_is_better" and change > 0) or (
            direction == "lower_is_better" and change < 0
        )
        target = improved if better else regressions
        target.append({"metric": key, "old": old_v, "new": new_v, "delta": change})
    return {"metrics": delta, "improved": improved, "regressions": regressions}
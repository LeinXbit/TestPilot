from __future__ import annotations

import re
from typing import Any

from backend.agents.llm import LLMClient, LLMResult
from backend.agents.prompts import load_prompt
from backend.schemas.review import ReviewIssue, ReviewResult

_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
_REJECTION_4XX_RE = re.compile(r"(?:返回|returns?|must\s+return)\s*(?:HTTP\s*)?4\d\d|error_code|INVALID_[A-Z_]+|<=|>=|负数|negative|非法|invalid|reject", re.I)
_NEGATIVE_VALUE_RE = re.compile(r"负数|negative|小于\s*0|<\s*0", re.I)


def _normalize_op_path(path: str) -> str:
    value = str(path or "").strip().split("?", 1)[0].split("#", 1)[0]
    if value.lower().startswith(("http://", "https://")):
        rest = value.split("://", 1)[1]
        value = "/" + rest.split("/", 1)[1] if "/" in rest else "/"
    value = re.sub(r"\{\{[^{}]+\}\}", "{id}", value)
    value = re.sub(r"\{[^{}]+\}", "{id}", value)
    value = re.sub(r"/\d+(?=/|$)", "/{id}", value)
    if not value.startswith("/"):
        value = "/" + value
    if len(value) > 1:
        value = value.rstrip("/") or "/"
    return value


def _case_operations(case: dict[str, Any]) -> set[str]:
    ops: set[str] = set()
    requests = [case.get("request") or {}]
    for step in case.get("steps") or []:
        if isinstance(step, dict):
            requests.append(step.get("request") or {})
    for request in requests:
        if not isinstance(request, dict):
            continue
        method = str(request.get("method") or "").upper()
        path = str(request.get("path") or "").strip()
        if not path:
            continue
        path = _normalize_op_path(path).upper()
        if method:
            ops.add(f"{method} {path}")
        else:
            ops.add(path)
    return ops


def _scenario_operations(scenario: dict[str, Any]) -> set[str]:
    ops: set[str] = set()
    for raw in scenario.get("api_operations") or []:
        text = str(raw or "").strip()
        if not text:
            continue
        parts = text.split()
        if parts[0].upper() in _HTTP_METHODS and len(parts) >= 2:
            ops.add(f"{parts[0].upper()} {_normalize_op_path(parts[1]).upper()}")
        else:
            ops.add(_normalize_op_path(parts[-1]).upper())
    return ops


def _ops_overlap(case_ops: set[str], scenario_ops: set[str]) -> bool:
    if not scenario_ops:
        return True
    for expected in scenario_ops:
        for actual in case_ops:
            if actual == expected:
                return True
            if " " not in expected and actual.endswith(" " + expected):
                return True
    return False


def _contains_negative_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value < 0
    if isinstance(value, dict):
        return any(_contains_negative_number(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_negative_number(v) for v in value)
    return False


def _case_has_negative_value(case: dict[str, Any]) -> bool:
    requests = [case.get("request") or {}]
    for step in case.get("steps") or []:
        if isinstance(step, dict):
            requests.append(step.get("request") or {})
    for request in requests:
        if not isinstance(request, dict):
            continue
        for key in ("json", "form"):
            if _contains_negative_number(request.get(key)):
                return True
    return False


def _case_effective_status(case: dict[str, Any]) -> int:
    """Return the case's rejection status, including assertions made inside multi-step cases.

    Multi-step cases carry no top-level ``expected``; their status codes live on each
    step. The first 4xx/5xx step is the rejection signal used by scenario coverage.
    """
    statuses: list[int] = []
    expected = case.get("expected") or {}
    if isinstance(expected, dict) and expected.get("status_code"):
        statuses.append(int(expected.get("status_code") or 0))
    for step in case.get("steps") or []:
        if not isinstance(step, dict):
            continue
        step_expected = step.get("expected") or {}
        if isinstance(step_expected, dict) and step_expected.get("status_code"):
            statuses.append(int(step_expected.get("status_code") or 0))
    for status in statuses:
        if status >= 400:
            return status
    return statuses[-1] if statuses else 0


def critical_scenario_gaps(
    business_analysis: dict[str, Any] | None,
    cases: list[dict[str, Any]],
    requirements: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Deterministically detect uncovered rejection/negative business scenarios.

    Normal/happy-path coverage is already handled by requirement coverage; this gate
    focuses on high-risk scenarios (exception/auth/permission/security/illegal state
    transitions and numeric rejection boundaries) so a suite cannot pass review with
    only happy-path cases.

    Scenarios inferred from unstated behavior (``provenance == "inferred"``), or attached
    to endpoints outside a requirement's actual case scope, are advisory only: they must
    not veto an otherwise valid suite for a real third-party contract.
    """
    if not isinstance(business_analysis, dict):
        return []
    scenarios = [s for s in (business_analysis.get("scenarios") or []) if isinstance(s, dict) and s.get("id")]
    if not scenarios:
        return []
    rule_by_id = {
        str(r.get("id")): {
            "statement": str(r.get("statement") or ""),
            "provenance": str(r.get("provenance") or "").lower(),
        }
        for r in (business_analysis.get("rules") or [])
        if isinstance(r, dict) and r.get("id")
    }
    transition_by_id = {
        str(t.get("id")): t
        for t in (business_analysis.get("transitions") or [])
        if isinstance(t, dict) and t.get("id")
    }
    known_req_ids: set[str] | None = None
    if requirements is not None:
        known_req_ids = {
            str(r.get("req_key") or r.get("id") or "")
            for r in requirements
            if isinstance(r, dict) and (r.get("req_key") or r.get("id"))
        }
    prepared_cases = []
    for case in cases:
        if not isinstance(case, dict):
            continue
        prepared_cases.append(
            {
                "raw": case,
                "requirements": {str(x) for x in (case.get("requirement_ids") or [])},
                "ops": _case_operations(case),
                "category": str(case.get("category") or "positive").lower(),
                "status": _case_effective_status(case),
                "has_negative": _case_has_negative_value(case),
            }
        )
    case_ops_by_requirement: dict[str, set[str]] = {}
    for item in prepared_cases:
        for rid in item["requirements"]:
            case_ops_by_requirement.setdefault(rid, set()).update(item["ops"])

    allowed_categories = {
        "exception": {"negative", "boundary"},
        "boundary": {"negative", "boundary"},
        "authentication": {"auth", "security", "negative", "boundary"},
        "permission": {"permission", "security", "negative", "boundary"},
        "security": {"security", "auth", "permission", "negative", "boundary"},
        "state_transition": {"negative", "boundary"},
        "normal": {"positive", "negative", "boundary", "auth", "permission", "security"},
    }
    gaps: list[dict[str, Any]] = []
    for scenario in scenarios:
        kind = str(scenario.get("kind") or "normal").lower()
        if kind == "normal":
            continue
        req_ids = {str(x) for x in (scenario.get("requirement_ids") or []) if str(x)}
        if requirements is not None:
            # Scenarios that cannot be tied to an input requirement are out of scope
            # (the business prompt records those in gaps/unmapped_requirements).
            if not req_ids or not (req_ids & (known_req_ids or set())):
                continue
        rule_ids = [str(x) for x in (scenario.get("rule_ids") or [])]
        linked_rules = [rule_by_id[rid] for rid in rule_ids if rid in rule_by_id]
        if linked_rules and all(rule["provenance"] == "inferred" for rule in linked_rules):
            # Purely inferred rules (e.g. an assumed rollback-forbidden 409) must not
            # become blocking coverage requirements.
            continue
        scenario_ops = _scenario_operations(scenario)
        if requirements is not None and scenario_ops:
            scoped_case_ops: set[str] = set()
            for rid in req_ids:
                scoped_case_ops.update(case_ops_by_requirement.get(rid, set()))
            # If this requirement is exercised on other operations only (for example a
            # single-endpoint smoke requirement), auto-derived scenarios on unrelated
            # endpoints are advisory, not blocking.
            if scoped_case_ops and not _ops_overlap(scoped_case_ops, scenario_ops):
                continue
        own_text_parts = [
            str(scenario.get("title") or ""),
            str(scenario.get("description") or ""),
            " ".join(str(x) for x in (scenario.get("expected_outcomes") or [])),
        ]
        for step in scenario.get("steps") or []:
            if isinstance(step, dict):
                own_text_parts.extend(
                    [str(step.get("action") or ""), str(step.get("expected_outcome") or "")]
                )
        own_text = " ".join(own_text_parts)
        text_parts = list(own_text_parts)
        for rid in rule_ids:
            text_parts.append(rule_by_id.get(rid, {}).get("statement", ""))
        base_text = " ".join(text_parts)
        for tid in scenario.get("transition_ids") or []:
            transition = transition_by_id.get(str(tid)) or {}
            text_parts.extend(
                str(transition.get(k) or "") for k in ("expected_outcome", "guard", "from_state", "to_state", "action")
            )
        text = " ".join(text_parts)
        is_high_risk = kind in {"exception", "authentication", "permission", "security"}
        if kind == "state_transition":
            # NFR/persistence scenarios are sometimes tagged as state_transition. Judge
            # rejection risk by this scenario's own wording/outcomes, not unrelated rules
            # or linked transitions that may describe other error branches.
            is_high_risk = bool(_REJECTION_4XX_RE.search(own_text))
        if kind == "boundary":
            is_high_risk = bool(_REJECTION_4XX_RE.search(own_text))
        if not is_high_risk:
            continue
        sc_ops = scenario_ops
        matched = []
        for item in prepared_cases:
            if req_ids and not (item["requirements"] & req_ids):
                continue
            if not _ops_overlap(item["ops"], sc_ops):
                continue
            if item["status"] < 400:
                continue
            if item["category"] not in allowed_categories.get(kind, {"negative", "boundary"}):
                continue
            matched.append(item)
        reason = "" if matched else "没有覆盖该场景的 4xx 有效用例（类别/接口/需求需匹配）"
        if not reason and _NEGATIVE_VALUE_RE.search(base_text):
            if not any(item["has_negative"] for item in matched):
                reason = "缺少负数边界取值用例（例如 quantity=-1）"
        if not reason:
            continue
        gaps.append(
            {
                "scenario_id": str(scenario.get("id") or ""),
                "title": str(scenario.get("title") or "")[:160],
                "kind": kind,
                "requirement_ids": sorted(req_ids),
                "reason": reason,
                "expected": "；".join(str(x) for x in (scenario.get("expected_outcomes") or [])[:2])[:200],
            }
        )
    return gaps


def review_cases(
    llm: LLMClient,
    requirements: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    coverage: dict[str, Any],
    target_key: str,
    review_feedback: str = "",
    validation_report: dict[str, Any] | None = None,
    required_min_cases: int = 0,
) -> LLMResult:
    compact_cases = []
    for c in cases:
        req = c.get("request") or {}
        exp = c.get("expected") or {}
        steps = c.get("steps") or []
        compact_case = {
            "case_key": c.get("case_key"),
            "title": c.get("title"),
            "requirement_ids": c.get("requirement_ids"),
            "category": c.get("category"),
            "method": req.get("method") if not steps else "MULTI_STEP",
            "path": req.get("path") if not steps else " -> ".join(
                f"{str((s.get('request') or {}).get('method') or '').upper()} {str((s.get('request') or {}).get('path') or '')}".strip()
                for s in steps
            ),
            "path_params": req.get("path_params"),
            "headers": req.get("headers"),
            "body": req.get("json"),
            "expected": exp,
            "knowledge_refs": c.get("knowledge_refs"),
        }
        if steps:
            compact_case["steps"] = [
                {
                    "step_id": s.get("step_id"),
                    "depends_on": s.get("depends_on"),
                    "method": (s.get("request") or {}).get("method"),
                    "path": (s.get("request") or {}).get("path"),
                    "extract": s.get("extract") or [],
                    "expected": s.get("expected") or {},
                }
                for s in steps
            ]
        compact_cases.append(compact_case)
    validation_summary = {}
    if validation_report:
        validation_summary = {
            "raw_count": validation_report.get("raw_count"),
            "valid_count": validation_report.get("valid_count"),
            "rejected": validation_report.get("rejected", [])[:8],
            "deduplicated": validation_report.get("duplicates", [])[:8],
        }
    context = {
        "target_key": target_key,
        "requirements": [{"id": r.get("req_key") or r.get("id"), "title": r.get("title"), "kind": r.get("kind", "functional")} for r in requirements],
        "cases": compact_cases,
        "coverage": coverage,
        "required_min_cases": required_min_cases,
        "validation": validation_summary,
        "review_feedback": review_feedback,
    }
    return llm.structured(
        node="review_agent",
        schema_cls=ReviewResult,
        system_prompt=load_prompt("review_v1.md"),
        prompt_name="review_v1.md",
        context=context,
        num_predict=520,
    )


def deterministic_review(
    requirements: list[dict[str, Any]],
    coverage: dict[str, Any],
    required_min_cases: int = 0,
    validation_report: dict[str, Any] | None = None,
    business_analysis: dict[str, Any] | None = None,
    cases: list[dict[str, Any]] | None = None,
) -> ReviewResult:
    """Purely deterministic quality gate; no LLM. Issues block approval/execution."""
    missing = list(coverage.get("missing_requirement_ids") or [])
    case_count = int(coverage.get("case_count") or 0)
    issues: list[ReviewIssue] = []
    for req_id in missing:
        issues.append(
            ReviewIssue(
                case_key="",
                severity="critical",
                issue=f"需求 {req_id} 没有被任何有效用例覆盖",
                suggestion="为该需求生成至少一条有效用例",
            )
        )
    if required_min_cases and case_count < required_min_cases:
        issues.append(
            ReviewIssue(
                case_key="",
                severity="high",
                issue=f"有效用例数 {case_count} 低于最低要求 {required_min_cases}",
                suggestion="为覆盖不足的需求补充不同场景用例",
            )
        )
    for req_id, count in (coverage.get("per_requirement_counts") or {}).items():
        if count < 2:
            issues.append(
                ReviewIssue(
                    case_key="",
                    severity="medium",
                    issue=f"需求 {req_id} 仅有 {count} 条用例",
                    suggestion="补充正向/异常或权限场景（若契约允许）",
                )
            )
    if validation_report:
        rejected = validation_report.get("rejected") or []
        if rejected:
            issues.append(
                ReviewIssue(
                    case_key="",
                    severity="medium",
                    issue=f"校验阶段拒绝了 {len(rejected)} 条无效用例",
                    suggestion="修复被拒绝用例的路径/断言/占位符问题",
                )
            )
    gaps = critical_scenario_gaps(business_analysis, cases or [], requirements=requirements) if business_analysis else []
    for gap in gaps[:6]:
        expected = f"，期望：{gap['expected']}" if gap.get("expected") else ""
        issues.append(
            ReviewIssue(
                case_key="",
                severity="high",
                issue=(
                    f"关键业务场景 {gap['scenario_id']}（{gap['title']}）覆盖不足：{gap['reason']}{expected}"
                ),
                suggestion="为该需求/接口补充覆盖该业务场景的有效 4xx 用例，并显式关联 business_scenario_ids",
                requirement_ids=list(gap.get("requirement_ids") or []),
                scenario_ids=[str(gap.get("scenario_id") or "")],
            )
        )
    blocking = any(i.severity in {"critical", "high"} for i in issues)
    verdict = "revise" if blocking or missing else "approve"
    score = max(0, min(100, 86 - 15 * len([i for i in issues if i.severity == "critical"]) - 8 * len([i for i in issues if i.severity == "high"]) - 3 * len([i for i in issues if i.severity == "medium"])))
    if blocking:
        summary = "确定性质量门未通过：覆盖、用例数量或关键业务场景不足"
    elif issues:
        summary = "确定性质量门通过：有非阻断提示"
    else:
        summary = "确定性覆盖率复核：全部需求已覆盖"
    return ReviewResult(
        verdict=verdict,
        score=score,
        summary=summary,
        issues=issues,
        rejected_case_keys=[],
        missing_requirement_ids=missing,
        coverage_comment=f"covered {coverage.get('covered', 0)}/{coverage.get('total', 0)} requirements",
    )
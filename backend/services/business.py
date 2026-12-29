"""Persistence, human confirmation and traceability coverage for business understanding."""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database.models import (
    BusinessAnalysisRecord,
    Execution,
    Requirement,
    TestCaseRecord,
    utcnow,
)
from backend.database.session import session_scope
from backend.services.events import log_event


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def save_business_analysis(
    task_id: str,
    payload: dict[str, Any],
    *,
    source: str = "llm",
    model: str = "",
) -> dict[str, Any]:
    with session_scope() as session:
        record = session.get(BusinessAnalysisRecord, task_id)
        if record is None:
            record = BusinessAnalysisRecord(
                task_id=task_id,
                summary=str(payload.get("summary") or "")[:500],
                source=source,
                model=model[:160],
                payload_json=copy.deepcopy(payload),
            )
            session.add(record)
        else:
            record.summary = str(payload.get("summary") or "")[:500]
            record.source = source
            record.model = model[:160]
            record.payload_json = copy.deepcopy(payload)
        session.flush()
        return {
            "task_id": task_id,
            "source": record.source,
            "model": record.model,
            "summary": record.summary,
            "updated_at": _iso(record.updated_at),
        }


def _req_dict(row: Requirement) -> dict[str, Any]:
    return {
        "id": row.req_key,
        "req_key": row.req_key,
        "title": row.title,
        "description": row.description,
        "kind": getattr(row, "kind", None) or "functional",
    }


def _case_dict(row: TestCaseRecord) -> dict[str, Any]:
    return {
        "case_key": row.case_key,
        "title": row.title,
        "category": row.category,
        "requirement_ids": row.requirement_ids_json or [],
        "business_scenario_ids": getattr(row, "business_scenario_ids_json", None) or [],
        "status": row.status,
        "request": row.request_json or {},
        "expected": row.expected_json or {},
    }


def _exec_dict(row: Execution) -> dict[str, Any]:
    return {"case_key": row.case_key, "status": row.status}


def _op_for_case(case: dict[str, Any]) -> str:
    request = case.get("request") or {}
    return f"{str(request.get('method') or '').upper()} {str(request.get('path') or '')}".strip()


def _ops_for_case(case: dict[str, Any]) -> set[str]:
    ops: set[str] = set()
    for step in case.get("steps") or []:
        request = (step or {}).get("request") or {}
        op = f"{str(request.get('method') or '').upper()} {str(request.get('path') or '')}".strip()
        if op:
            ops.add(op.upper())
    if not ops:
        op = _op_for_case(case)
        if op:
            ops.add(op.upper())
    return ops


def _stage_flags(cases: list[dict[str, Any]], exec_by_case: dict[str, list[dict[str, Any]]]) -> dict[str, bool]:
    case_keys = [str(c.get("case_key") or "") for c in cases if c.get("case_key")]
    linked_execs = [e for key in case_keys for e in exec_by_case.get(key, [])]
    return {
        "generated": bool(cases),
        "approved": any(str(c.get("status") or "") == "approved" for c in cases),
        "executed": bool(linked_execs),
        "verified": any(str(e.get("status") or "") == "passed" for e in linked_execs),
    }


def _stage_name(flags: dict[str, bool]) -> str:
    for stage in ("verified", "executed", "approved", "generated"):
        if flags.get(stage):
            return stage
    return "uncovered"


def _item(item_id: str, title: str, cases: list[dict[str, Any]], exec_by_case: dict[str, list[dict[str, Any]]], **extra: Any) -> dict[str, Any]:
    flags = _stage_flags(cases, exec_by_case)
    return {
        "id": item_id,
        "title": title,
        **extra,
        **flags,
        "status": _stage_name(flags),
        "case_keys": [str(c.get("case_key") or "") for c in cases if c.get("case_key")],
    }


def _dimension(items: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(items)
    totals = {}
    for stage in ("generated", "approved", "executed", "verified"):
        count = sum(1 for item in items if item.get(stage))
        totals[stage] = count
        totals[f"{stage}_rate"] = round(count / total, 4) if total else 0.0
    return {"total": total, **totals, "items": items}


def compute_coverage(
    payload: dict[str, Any],
    requirements: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    executions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute generated/approved/executed/verified coverage for every business dimension."""
    exec_by_case: dict[str, list[dict[str, Any]]] = {}
    for execution in executions:
        exec_by_case.setdefault(str(execution.get("case_key") or ""), []).append(execution)
    scenarios = [s for s in (payload.get("scenarios") or []) if isinstance(s, dict)]
    rules = [r for r in (payload.get("rules") or []) if isinstance(r, dict)]
    transitions = [t for t in (payload.get("transitions") or []) if isinstance(t, dict)]
    actions = [a for a in (payload.get("actions") or []) if isinstance(a, dict)]

    def scenario_cases(sc: dict[str, Any]) -> list[dict[str, Any]]:
        sc_id = str(sc.get("id") or "")
        explicit = [c for c in cases if sc_id and sc_id in [str(x) for x in (c.get("business_scenario_ids") or [])]]
        if explicit:
            return explicit
        # Fallback for cases generated before scenario links existed.
        sc_reqs = {str(x) for x in (sc.get("requirement_ids") or [])}
        sc_ops = {str(x).upper() for x in (sc.get("api_operations") or [])}
        matched: list[dict[str, Any]] = []
        for case in cases:
            req_overlap = bool(sc_reqs & {str(x) for x in (case.get("requirement_ids") or [])})
            op_match = bool(_ops_for_case(case) & sc_ops) if sc_ops else False
            if (sc_ops and op_match and (req_overlap or not sc_reqs)) or (not sc_ops and req_overlap):
                matched.append(case)
        return matched

    scenario_case_map: dict[str, list[dict[str, Any]]] = {}
    scenario_items: list[dict[str, Any]] = []
    for sc in scenarios:
        sid = str(sc.get("id") or "")
        linked = scenario_cases(sc)
        scenario_case_map[sid] = linked
        scenario_items.append(
            _item(
                sid, str(sc.get("title") or sid), linked, exec_by_case,
                kind=sc.get("kind") or "normal",
                requirement_ids=sc.get("requirement_ids") or [],
                rule_ids=sc.get("rule_ids") or [],
                transition_ids=sc.get("transition_ids") or [],
                api_operations=sc.get("api_operations") or [],
                source=sc.get("source") or "",
                confidence=sc.get("confidence"),
                confirmed=bool(sc.get("confirmed")),
            )
        )

    def cases_for_scenario_ref(item_id: str, referenced_field: str) -> list[dict[str, Any]]:
        linked: list[dict[str, Any]] = []
        seen: set[str] = set()
        for sc in scenarios:
            if item_id in [str(x) for x in (sc.get(referenced_field) or [])]:
                for case in scenario_case_map.get(str(sc.get("id") or ""), []):
                    key = str(case.get("case_key") or "")
                    if key and key not in seen:
                        seen.add(key)
                        linked.append(case)
        return linked

    rule_items: list[dict[str, Any]] = []
    for rule in rules:
        rid = str(rule.get("id") or "")
        linked = cases_for_scenario_ref(rid, "rule_ids")
        if not linked:
            req_ids = {str(x) for x in (rule.get("requirement_ids") or [])}
            linked = [c for c in cases if req_ids & {str(x) for x in (c.get("requirement_ids") or [])}]
        rule_items.append(
            _item(
                rid, str(rule.get("statement") or rid)[:220], linked, exec_by_case,
                kind=rule.get("kind") or "business_rule",
                requirement_ids=rule.get("requirement_ids") or [],
                provenance=rule.get("provenance") or "requirement",
                source_ref=rule.get("source_ref") or "",
                confidence=rule.get("confidence"),
                confirmed=bool(rule.get("confirmed")),
                preconditions=rule.get("preconditions") or [],
                postconditions=rule.get("postconditions") or [],
            )
        )

    transition_items: list[dict[str, Any]] = []
    for tr in transitions:
        tid = str(tr.get("id") or "")
        linked = cases_for_scenario_ref(tid, "transition_ids")
        if not linked:
            req_ids = {str(x) for x in (tr.get("requirement_ids") or [])}
            op = str(tr.get("api_operation") or "").upper()
            linked = [
                c for c in cases
                if req_ids & {str(x) for x in (c.get("requirement_ids") or [])} and (not op or op in _ops_for_case(c))
            ]
        transition_items.append(
            _item(
                tid,
                f"{tr.get('entity') or 'Entity'}: {tr.get('from_state')} → {tr.get('to_state')} ({tr.get('action')})",
                linked, exec_by_case,
                entity=tr.get("entity") or "",
                from_state=tr.get("from_state") or "",
                action=tr.get("action") or "",
                to_state=tr.get("to_state") or "",
                transition_kind=tr.get("transition_kind") or "normal",
                expected_outcome=tr.get("expected_outcome") or "",
                api_operation=tr.get("api_operation") or "",
                requirement_ids=tr.get("requirement_ids") or [],
                rule_ids=tr.get("rule_ids") or [],
                confidence=tr.get("confidence"),
                confirmed=bool(tr.get("confirmed")),
            )
        )

    scenario_refs_by_req: dict[str, list[dict[str, Any]]] = {}
    for req in requirements:
        req_id = str(req.get("id") or req.get("req_key") or "")
        linked = [c for c in cases if req_id in [str(x) for x in (c.get("requirement_ids") or [])]]
        req_case_map = linked
        scenario_refs_by_req[req_id] = req_case_map

    requirement_items: list[dict[str, Any]] = []
    for req in requirements:
        req_id = str(req.get("id") or req.get("req_key") or "")
        requirement_items.append(
            _item(
                req_id, str(req.get("title") or req_id), scenario_refs_by_req.get(req_id, []), exec_by_case,
                kind=req.get("kind") or "functional",
            )
        )

    # API inventory: every contract operation mapped by actions/transitions/scenarios.
    api_ops: list[str] = []
    for action in actions:
        op = str(action.get("api_operation") or "").strip()
        if op and op not in api_ops:
            api_ops.append(op)
    for tr in transitions:
        op = str(tr.get("api_operation") or "").strip()
        if op and op not in api_ops:
            api_ops.append(op)
    for sc in scenarios:
        for op in sc.get("api_operations") or []:
            op = str(op or "").strip()
            if op and op not in api_ops:
                api_ops.append(op)
    api_items: list[dict[str, Any]] = []
    for op in api_ops:
        matched = [c for c in cases if op.upper() in _ops_for_case(c)]
        api_items.append(_item(op, op, matched, exec_by_case))

    dimensions = {
        "requirements": _dimension(requirement_items),
        "rules": _dimension(rule_items),
        "transitions": _dimension(transition_items),
        "scenarios": _dimension(scenario_items),
        "apis": _dimension(api_items),
    }
    return {
        "computed_at": _iso(utcnow()),
        "dimensions": dimensions,
        "summary": {name: {k: v for k, v in dim.items() if k != "items"} for name, dim in dimensions.items()},
    }


def _empty_coverage() -> dict[str, Any]:
    def _dim() -> dict[str, Any]:
        return {"total": 0, "generated": 0, "approved": 0, "executed": 0, "verified": 0,
                "generated_rate": 0.0, "approved_rate": 0.0, "executed_rate": 0.0, "verified_rate": 0.0, "items": []}
    dims = {name: _dim() for name in ("requirements", "rules", "transitions", "scenarios", "apis")}
    return {"computed_at": _iso(utcnow()), "dimensions": dims, "summary": {k: {kk: vv for kk, vv in v.items() if kk != "items"} for k, v in dims.items()}}


def _confirmation_summary(payload: dict[str, Any]) -> dict[str, Any]:
    def _count(key: str) -> tuple[int, int]:
        items = [x for x in (payload.get(key) or []) if isinstance(x, dict)]
        return sum(1 for x in items if x.get("confirmed")), len(items)

    rules_confirmed, rules_total = _count("rules")
    tr_confirmed, tr_total = _count("transitions")
    sc_confirmed, sc_total = _count("scenarios")
    return {
        "rules_confirmed": rules_confirmed,
        "rules_total": rules_total,
        "transitions_confirmed": tr_confirmed,
        "transitions_total": tr_total,
        "scenarios_confirmed": sc_confirmed,
        "scenarios_total": sc_total,
        "all_confirmed": bool(rules_total or tr_total or sc_total)
        and rules_confirmed == rules_total
        and tr_confirmed == tr_total
        and sc_confirmed == sc_total,
    }


def _load_task_material(session: Session, task_id: str) -> tuple[BusinessAnalysisRecord | None, list[Requirement], list[TestCaseRecord], list[Execution]]:
    record = session.get(BusinessAnalysisRecord, task_id)
    requirements = list(session.scalars(select(Requirement).where(Requirement.task_id == task_id).order_by(Requirement.id)).all())
    cases = list(session.scalars(select(TestCaseRecord).where(TestCaseRecord.task_id == task_id).order_by(TestCaseRecord.id)).all())
    executions = list(session.scalars(select(Execution).where(Execution.task_id == task_id).order_by(Execution.id)).all())
    return record, requirements, cases, executions


def business_stats_for_task(session: Session, task_id: str) -> dict[str, Any]:
    """Compact business coverage fields embedded in task stats (REST/MCP/Web consistent)."""
    record, requirements, cases, executions = _load_task_material(session, task_id)
    if record is None:
        return {
            "business_analysis_available": False,
            "business_rules_total": 0,
            "business_rules_verified": 0,
            "business_scenarios_total": 0,
            "business_scenarios_verified": 0,
            "business_transitions_total": 0,
            "business_transitions_verified": 0,
            "business_apis_total": 0,
            "business_apis_verified": 0,
        }
    payload = record.payload_json or {}
    coverage = compute_coverage(
        payload,
        [_req_dict(r) for r in requirements],
        [_case_dict(c) for c in cases],
        [_exec_dict(e) for e in executions],
    )
    dims = coverage["dimensions"]
    return {
        "business_analysis_available": True,
        "business_rules_total": dims["rules"]["total"],
        "business_rules_verified": dims["rules"]["verified"],
        "business_scenarios_total": dims["scenarios"]["total"],
        "business_scenarios_verified": dims["scenarios"]["verified"],
        "business_transitions_total": dims["transitions"]["total"],
        "business_transitions_verified": dims["transitions"]["verified"],
        "business_apis_total": dims["apis"]["total"],
        "business_apis_verified": dims["apis"]["verified"],
        "business_scenario_coverage": dims["scenarios"]["verified_rate"],
        "business_rule_coverage": dims["rules"]["verified_rate"],
    }


def get_business_analysis(task_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    with session_scope() as session:
        record, requirements, cases, executions = _load_task_material(session, task_id)
        if record is None:
            return {
                "available": False,
                "task_id": task_id,
                "summary": "",
                "entities": [],
                "relations": [],
                "rules": [],
                "transitions": [],
                "actions": [],
                "scenarios": [],
                "unmapped_requirements": [],
                "gaps": [],
                "coverage": _empty_coverage(),
                "confirmation_summary": _confirmation_summary({}),
                "next_actions": ["Run generate_test_cases(project_id) to build the business understanding artifact."],
            }
        payload = copy.deepcopy(record.payload_json or {})
        coverage = compute_coverage(
            payload,
            [_req_dict(r) for r in requirements],
            [_case_dict(c) for c in cases],
            [_exec_dict(e) for e in executions],
        )
        return {
            "available": True,
            "task_id": task_id,
            "summary": payload.get("summary") or record.summary,
            "source": record.source,
            "model": record.model,
            "created_at": _iso(record.created_at),
            "updated_at": _iso(record.updated_at),
            "entities": payload.get("entities") or [],
            "relations": payload.get("relations") or [],
            "rules": payload.get("rules") or [],
            "transitions": payload.get("transitions") or [],
            "actions": payload.get("actions") or [],
            "scenarios": payload.get("scenarios") or [],
            "unmapped_requirements": payload.get("unmapped_requirements") or [],
            "gaps": payload.get("gaps") or [],
            "coverage": coverage,
            "confirmation_summary": _confirmation_summary(payload),
            "next_actions": [
                "Review extracted rules/scenarios and confirm low-confidence items via confirm_business_items / Web.",
                "Call get_generated_cases(project_id) to inspect generated test cases and coverage after design.",
            ],
        }


def confirm_business_items(
    task_id: str,
    *,
    rule_ids: list[str] | None = None,
    transition_ids: list[str] | None = None,
    scenario_ids: list[str] | None = None,
    confirm_all: bool = False,
    confirmed: bool = True,
    note: str = "",
    confirmed_by: str = "web",
    settings: Settings | None = None,
) -> dict[str, Any]:
    requested_rules = list(dict.fromkeys(rule_ids or []))
    requested_transitions = list(dict.fromkeys(transition_ids or []))
    requested_scenarios = list(dict.fromkeys(scenario_ids or []))
    if not confirm_all and not (requested_rules or requested_transitions or requested_scenarios):
        raise ValueError("provide rule_ids, transition_ids, scenario_ids or set confirm_all=true")
    now = _iso(utcnow())
    with session_scope() as session:
        record = session.get(BusinessAnalysisRecord, task_id)
        if record is None:
            raise ValueError(f"business analysis for task {task_id} is not available")
        payload = copy.deepcopy(record.payload_json or {})
        groups = [
            ("rules", requested_rules),
            ("transitions", requested_transitions),
            ("scenarios", requested_scenarios),
        ]
        updated = 0
        for key, requested in groups:
            items = [x for x in (payload.get(key) or []) if isinstance(x, dict)]
            if confirm_all:
                target_items = items
            else:
                known = {str(item.get("id") or "") for item in items}
                unknown = [rid for rid in requested if rid not in known]
                if unknown:
                    raise ValueError(f"unknown {key} ids: {', '.join(unknown)}")
                target_items = [item for item in items if str(item.get("id") or "") in set(requested)]
            for item in target_items:
                item["confirmed"] = bool(confirmed)
                item["confirmed_at"] = now if confirmed else None
                item["confirmed_by"] = str(confirmed_by or "web") if confirmed else ""
                if confirmed:
                    item["provenance"] = "human_confirmed" if key == "rules" else item.get("provenance")
                updated += 1
        payload["last_confirmation_note"] = str(note or "")[:500]
        record.payload_json = payload
        record.updated_at = utcnow()
    try:
        log_event(
            task_id,
            "business_analysis",
            "business_items_confirmed",
            {
                "confirmed": bool(confirmed),
                "rule_ids": requested_rules,
                "transition_ids": requested_transitions,
                "scenario_ids": requested_scenarios,
                "confirm_all": bool(confirm_all),
                "confirmed_by": confirmed_by,
                "updated": updated,
                "note": str(note or "")[:200],
            },
        )
    except Exception:  # noqa: BLE001 - event logging is best-effort
        pass
    result = get_business_analysis(task_id, settings)
    result["confirmation"] = {
        "updated": updated,
        "confirmed": bool(confirmed),
        "confirmed_by": confirmed_by,
        "note": str(note or ""),
    }
    return result
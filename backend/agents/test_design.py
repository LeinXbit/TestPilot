from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.agents.llm import LLMClient
from backend.agents.prompts import load_prompt
from backend.schemas.test_case import TestCaseList
from backend.targets import TargetAdapter


@dataclass
class DesignOutcome:
    cases: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    attempts: int = 0
    latency_ms: float = 0.0
    raw_responses: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _scenarios_for_requirement(business_analysis: dict[str, Any], req_id: str) -> list[dict[str, Any]]:
    scenarios = business_analysis.get("scenarios") if isinstance(business_analysis, dict) else None
    if not isinstance(scenarios, list):
        return []
    selected: list[dict[str, Any]] = []
    for sc in scenarios:
        if not isinstance(sc, dict):
            continue
        if req_id not in (sc.get("requirement_ids") or []):
            continue
        selected.append(
            {
                "id": sc.get("id"),
                "title": str(sc.get("title") or "")[:120],
                "kind": sc.get("kind") or "normal",
                "rule_ids": sc.get("rule_ids") or [],
                "transition_ids": sc.get("transition_ids") or [],
                "api_operations": sc.get("api_operations") or [],
                "preconditions": (sc.get("preconditions") or [])[:4],
                "expected_outcomes": [str(x)[:120] for x in (sc.get("expected_outcomes") or [])[:3]],
            }
        )
    return selected[:8]


def _catalog_slice(profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "target": profile["key"],
        "auth_header": profile.get("auth_header"),
        "auth_scheme": profile.get("auth_scheme"),
        "auth_location": profile.get("auth_location"),
        "auth_name": profile.get("auth_name"),
        "endpoints": [
            {
                "method": e["method"],
                "path": e["path"],
                "auth": e.get("auth"),
                "safe_mutating": e.get("safe_mutating", False),
                "request_body": e.get("request_body"),
                "request_body_required": e.get("request_body_required"),
                "request_body_schema": e.get("request_body_schema"),
                "request_content_type": e.get("request_content_type"),
                "request_form_schema": e.get("request_form_schema"),
                "parameters": e.get("parameters"),
                "query_params": e.get("query_params"),
                "success": e.get("success"),
                "response_schema": e.get("response_schema"),
                "errors": e.get("errors"),
                "idempotency_header": e.get("idempotency_header"),
            }
            for e in profile.get("endpoints", [])
        ],
        "fixtures": [f["placeholder"] + " = " + f["meaning"] for f in profile.get("fixtures", [])],
        "error_codes": profile.get("error_codes", []),
    }


def design_test_cases(
    llm: LLMClient,
    requirement_analysis: dict[str, Any],
    chunks: list[dict[str, Any]],
    design_feedback: str = "",
    adapter: TargetAdapter | None = None,
    requirements_subset: list[dict[str, Any]] | None = None,
    business_analysis: dict[str, Any] | None = None,
    existing_cases: list[dict[str, Any]] | None = None,
) -> DesignOutcome:
    """Design cases per requirement so small local models keep prompts/outputs compact."""
    from backend.targets import get_adapter
    from backend.executor.api_catalog import API_OPERATIONS, ERROR_CODES
    from backend.executor.fixtures import placeholder_catalog

    settings = llm.settings
    adapter = adapter or get_adapter("mock_shop", settings)
    profile = adapter.profile(settings)

    if settings.effective_llm_mode == "stub":
        legacy_context = {
            "requirements": requirement_analysis,
            "knowledge_chunks": [
                {"chunk_id": c["chunk_key"], "heading": c.get("heading", ""), "content": c["content"]}
                for c in chunks
            ],
            "api_summary": API_OPERATIONS if adapter.key == "mock_shop" else _catalog_slice(profile)["endpoints"],
            "error_codes": ERROR_CODES if adapter.key == "mock_shop" else profile.get("error_codes", []),
            "fixtures": placeholder_catalog() if adapter.key == "mock_shop" else _catalog_slice(profile)["fixtures"],
            "design_feedback": design_feedback,
            "business_analysis": business_analysis or {},
        }
        result = llm.structured(
            node="test_design_agent",
            schema_cls=TestCaseList,
            system_prompt=load_prompt("test_design_v1.md"),
            prompt_name="test_design_v1.md",
            context=legacy_context,
        )
        return DesignOutcome(
            cases=[c.model_dump(by_alias=True) for c in result.data.test_cases],
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            calls=1,
            attempts=result.attempts,
            latency_ms=result.latency_ms,
            raw_responses=[result.raw],
        )

    requirements = requirements_subset or requirement_analysis.get("requirements") or []
    outcome = DesignOutcome()
    # Endpoints marked safe_mutating (e.g. configured target with allow_write=false) are not executable.
    all_endpoints = [ep for ep in _catalog_slice(profile)["endpoints"] if not ep.get("safe_mutating")]
    all_fixture_names = [item["placeholder"] for item in profile.get("fixtures", [])]
    all_req_titles = {str(r.get("title", "")).strip() for r in requirement_analysis.get("requirements", [])}
    placeholder_titles = {"中文标题", "简短中文标题", "标题", "title", "test case", "测试用例"}
    endpoint_hints = {
        "/health": ["health", "健康"],
        "/base/captcha": ["captcha", "验证码"],
        "/base/login": ["login", "登录"],
        "/user/getuserinfo": ["userinfo", "用户信息", "管理员信息", "当前登录"],
        "/user/getuserlist": ["userlist", "用户列表", "分页"],
        "/api/login": ["login", "登录"],
    }

    def _pick_endpoints(req_text: str) -> list[dict[str, Any]]:
        lower = req_text.lower()
        wants_unauth = any(word in lower for word in ("未登录", "未携带", "未认证", "无token", "无 token", "无效token", "无效 token"))
        cleaned = lower.replace("未登录", "").replace("无token", "").replace("无效token", "")
        if adapter.key == "gin_vue_admin" and wants_unauth and not cleaned.strip():
            protected = [ep for ep in all_endpoints if str(ep.get("auth") or "none") not in {"none", ""}]
            return protected[:2] or all_endpoints
        scored: list[tuple[int, dict[str, Any]]] = []
        for ep in all_endpoints:
            path = str(ep.get("path", ""))
            hints = endpoint_hints.get(path.lower()) or [part for part in path.lower().strip("/").split("/") if part][-1:]
            score = sum(3 for hint in hints if hint in cleaned)
            scored.append((score, ep))
        scored.sort(key=lambda item: (-item[0], str(item[1].get("path"))))
        top = [ep for score, ep in scored if score > 0][:1]
        if top:
            return top
        if adapter.key == "gin_vue_admin" and wants_unauth:
            protected = [ep for ep in all_endpoints if str(ep.get("auth") or "none") not in {"none", ""}]
            return protected[:2] or all_endpoints
        return all_endpoints[:2]

    def _pick_fixtures(endpoints: list[dict[str, Any]]) -> list[str]:
        if adapter.key != "gin_vue_admin":
            return all_fixture_names
        paths = {str(ep.get("path", "")).lower() for ep in endpoints}
        needs_login = "/base/login" in paths
        needs_auth = any(str(ep.get("auth") or "none") not in {"none", ""} for ep in endpoints)
        if needs_login:
            wanted = ["gva:username", "gva:password", "gva:wrong_password", "captcha:valid1", "captcha_id:valid1", "captcha:valid2", "captcha_id:valid2", "captcha:wrong", "captcha_id:invalid"]
        elif needs_auth:
            wanted = ["token:admin", "token:invalid"]
        else:
            wanted = []
        if not wanted:
            return []
        return [name for name in all_fixture_names if any(f"{{{w}}}" in name for w in wanted)]

    # Keep per-call context bounded: split requirements one by one.
    def _digest_case(case: dict[str, Any]) -> str:
        request = case.get("request") or {}
        expected = case.get("expected") or {}
        method = str(request.get("method") or "")
        path = str(request.get("path") or "")
        if not method and case.get("steps"):
            first = (case.get("steps") or [{}])[0]
            request = first.get("request") or {}
            expected = first.get("expected") or {}
            method, path = str(request.get("method") or ""), str(request.get("path") or "")
        return (
            f"{str(case.get('category') or 'positive')} {method.upper()} {path} "
            f"-> {expected.get('status_code', '?')} | {str(case.get('title') or '')[:70]}"
        )

    seen_case_digests = [_digest_case(c) for c in (existing_cases or []) if isinstance(c, dict)]
    for req in requirements:
        req_id = req.get("req_key") or req.get("id") or "REQ"
        req_title = str(req.get("title") or "").strip()
        related_chunks = [c for c in chunks if req_id in (c.get("requirement_ids") or [req_id])]
        if not related_chunks:
            related_chunks = chunks[:1]
        compact_chunks = [
            {"chunk_id": c.get("chunk_key"), "content": str(c.get("content", ""))[:240]}
            for c in related_chunks[:1]
        ]
        req_text = " ".join(
            [req_title, str(req.get("description") or "")]
            + [str(r.get("text") or "") for r in (req.get("rules") or [])]
            + [str(x) for x in (req.get("acceptance_criteria") or [])]
        )
        selected_endpoints = _pick_endpoints(req_text)
        compact_endpoints = []
        for ep in selected_endpoints:
            errors = ep.get("errors") or []
            err_text = "; ".join(
                f"HTTP{e.get('http_status', e.get('status'))} code={e.get('code', e.get('error_code'))} {e.get('message', '')}".strip()
                for e in errors
            )[:220]
            compact_endpoints.append(
                {
                    "method": ep.get("method"),
                    "path": ep.get("path"),
                    "auth_header": profile.get("auth_header") if str(ep.get("auth") or "none") not in {"none", ""} else None,
                    "request_body": ep.get("request_body"),
                    "request_body_schema": ep.get("request_body_schema"),
                    "request_body_required": ep.get("request_body_required") or [],
                    "query_params": ep.get("query_params") or [],
                    "success": str(ep.get("success") or "")[:180],
                    "response_schema": ep.get("response_schema"),
                    "errors": err_text,
                    "error_details": [
                        {
                            "http_status": e.get("http_status", e.get("status")),
                            "error_code": e.get("error_code", e.get("code")),
                        }
                        for e in errors[:12]
                    ],
                    "idempotency_header": ep.get("idempotency_header") or "",
                    "path_params_required": True if "{" in str(ep.get("path") or "") else False,
                }
            )
        compact_req = {
            "id": req_id,
            "title": req_title,
            "description": str(req.get("description") or "")[:160],
            "kind": req.get("kind") or "functional",
            "rules": [str(r.get("text", ""))[:120] for r in (req.get("rules") or [])[:2]],
            "acceptance_criteria": [str(x)[:120] for x in (req.get("acceptance_criteria") or [])[:2]],
        }
        scenario_slice = _scenarios_for_requirement(business_analysis or {}, req_id)
        context = {
            "requirement": compact_req,
            "target": profile.get("key"),
            "catalog": compact_endpoints,
            "business_scenarios": scenario_slice,
            "existing_cases_avoid_duplicates": seen_case_digests[-16:],
            "fixtures": _pick_fixtures(selected_endpoints),
            "knowledge": compact_chunks,
            "feedback": design_feedback[:600] if design_feedback else "",
            "min_cases_for_this_requirement": 2,
        }
        try:
            result = llm.structured(
                node="test_design_agent",
                schema_cls=TestCaseList,
                system_prompt=load_prompt("test_design_v1.md"),
            prompt_name="test_design_v1.md",
                context=context,
                num_predict=1400,
            )
        except Exception as exc:  # noqa: BLE001 - record and continue with remaining requirements
            outcome.errors.append(f"{req_id}: {exc}")
            continue
        outcome.calls += 1
        outcome.attempts += result.attempts
        outcome.prompt_tokens += result.prompt_tokens
        outcome.completion_tokens += result.completion_tokens
        outcome.latency_ms += result.latency_ms
        outcome.raw_responses.append(result.raw)
        for case in result.data.test_cases:
            dumped = case.model_dump(by_alias=True)
            # Force association with the current requirement if the model omitted it.
            req_ids = dumped.get("requirement_ids") or []
            if req_id not in req_ids:
                dumped["requirement_ids"] = [req_id, *req_ids]
            title = str(dumped.get("title") or "").strip()
            if not title or title in placeholder_titles or (title in all_req_titles and title != req_title):
                dumped["title"] = f"{req_title}验证" if req_title else f"{req_id} 验证用例"
            elif title == req_title:
                dumped["title"] = f"{title}验证"
            outcome.cases.append(dumped)
            seen_case_digests.append(_digest_case(dumped))
    if not outcome.cases and outcome.errors:
        raise RuntimeError("test design failed for all requirements: " + "; ".join(outcome.errors)[:500])
    return outcome
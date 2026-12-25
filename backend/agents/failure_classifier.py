"""Deterministic failure pre-classification for Defect Analysis.

LLMs explain *why* a failure happened, but they must not be the first line of
defence for deciding *what kind* of failure it is.  This module inspects the
actual request/response evidence recorded by the executor and assigns one of:

    test_case_issue | executor_issue | environment_issue | target_bug | unknown

The Defect Analysis Agent then explains the failure in natural language using
this preliminary category as grounding.  The category is authoritative when a
deterministic rule matches, so a real target defect can never be silently
turned into ``test_case_issue`` just because an LLM guessed so.
"""
from __future__ import annotations

import json
import re
from typing import Any

FAILURE_CATEGORIES = ("test_case_issue", "executor_issue", "environment_issue", "target_bug", "unknown")
_CATEGORY_ALIASES = {
    "product_defect": "target_bug",
    "env_issue": "environment_issue",
    "test_issue": "test_case_issue",
    "case_issue": "test_case_issue",
}


def normalize_category(category: str | None) -> str:
    value = str(category or "").strip().lower()
    value = _CATEGORY_ALIASES.get(value, value)
    return value if value in FAILURE_CATEGORIES else "unknown"


def _parse_request(execution: dict[str, Any]) -> dict[str, Any]:
    raw = execution.get("request_excerpt")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def _response_json(execution: dict[str, Any]) -> Any:
    raw = execution.get("response_excerpt") or ""
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


def _compact(value: Any, limit: int = 800) -> str:
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value or "")
    return text[:limit]


def _assertions_summary(case: dict[str, Any]) -> str:
    expected = case.get("expected") or {}
    parts = [f"HTTP {expected.get('status_code')}"]
    for assertion in expected.get("json_assertions") or []:
        path = assertion.get("path")
        op = assertion.get("op")
        value = assertion.get("value")
        if op in {"exists", "not_exists"}:
            parts.append(f"{path} {op}")
        else:
            parts.append(f"{path} {op} {value!r}")
    return "; ".join(parts)


def _requirement_text(requirement_ids: list[str], requirements: Any) -> tuple[str, str]:
    if not requirement_ids:
        return "", ""
    first = requirement_ids[0]
    items: list[dict[str, Any]] = []
    if isinstance(requirements, dict):
        values = requirements.get("requirements") if isinstance(requirements.get("requirements"), list) else None
        items = values or []
    elif isinstance(requirements, list):
        items = requirements
    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("req_key") or item.get("id") or "")
        if key == first:
            return first, f"{item.get('title', '')}: {item.get('description', '')}".strip()
    return first, ""


def _baseline(case: dict[str, Any], execution: dict[str, Any], endpoint: dict[str, Any] | None, requirement_ref: str) -> dict[str, Any]:
    request = _parse_request(execution)
    case_request = case.get("request") or {}
    case_expected = case.get("expected") or {}
    method = str(request.get("method") or case_request.get("method") or "").upper()
    path = str(request.get("path") or case_request.get("path") or "")
    return {
        "case_key": str(case.get("case_key") or execution.get("case_key") or ""),
        "category": "unknown",
        "severity": "medium",
        "confidence": 0.5,
        "title": "用例失败原因待确认",
        "root_cause": "",
        "suggestion": "请结合请求与响应人工复核该失败用例。",
        "classification_basis": "",
        "requirement_id": requirement_ref,
        "evidence": {
            "expected": _assertions_summary(case),
            "actual": f"HTTP {execution.get('http_status')} {str(execution.get('assertion_message') or '')[:300]}",
            "request_method": method,
            "request_url": path,
            "request_headers": request.get("headers") or {},
            "request_body": request.get("json"),
            "response_status": execution.get("http_status"),
            "response_body": str(execution.get("response_excerpt") or "")[:1500],
            "expected_status": case_expected.get("status_code"),
            "requirement_id": requirement_ref,
            "classification_basis": "",
            "endpoint": f"{method} {endpoint.get('path') if endpoint else case_request.get('path', '')}",
        },
    }


def _result(base: dict[str, Any], *, category: str, severity: str, confidence: float, title: str, root_cause: str, suggestion: str, basis: str) -> dict[str, Any]:
    base.update(
        {
            "category": category,
            "severity": severity,
            "confidence": round(float(confidence), 2),
            "title": title,
            "root_cause": root_cause,
            "suggestion": suggestion,
            "classification_basis": basis,
        }
    )
    base["evidence"]["classification_basis"] = basis
    base["evidence"]["failure_type"] = category
    return base


def _endpoint_error_field(endpoint: dict[str, Any] | None) -> str | None:
    if not endpoint:
        return None
    errors = [e for e in (endpoint.get("errors") or []) if isinstance(e, dict)]
    if any("code" in e and e.get("code") is not None for e in errors):
        return "code"
    if any("error_code" in e and e.get("error_code") is not None for e in errors):
        return "error_code"
    return None


def _known_success_fields(endpoint: dict[str, Any] | None) -> set[str]:
    if not endpoint:
        return set()
    fields: set[str] = set()
    schema = endpoint.get("response_schema")
    if isinstance(schema, dict):
        for key in ("fields", "item_fields"):
            for name in schema.get(key) or []:
                if isinstance(name, str) and name:
                    fields.add(name)
    text = str(endpoint.get("success") or "")
    fields.update(set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text)))
    return fields


def _missing_field_name(assertion_path: str) -> tuple[str, bool]:
    """Return (field_name, is_array_item_field) for a failed JSONPath assertion."""
    path = assertion_path.strip()
    item_match = re.match(r"^\$\[[^\]]*\]\.([A-Za-z_][A-Za-z0-9_-]*)", path)
    if item_match:
        return item_match.group(1), True
    if path.startswith("$."):
        root = path[2:].split(".", 1)[0].split("[", 1)[0]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_-]*$", root):
            return root, False
    return "", False


def classify_failure(
    case: dict[str, Any],
    execution: dict[str, Any],
    endpoint: dict[str, Any] | None = None,
    requirements: Any = None,
) -> dict[str, Any]:
    """Return a preliminary classification with structured evidence."""
    case = case or {}
    execution = execution or {}
    request_ids = [str(x) for x in (case.get("requirement_ids") or [])]
    req_id, req_text = _requirement_text(request_ids, requirements)
    base = _baseline(case, execution, endpoint, req_id)
    evidence = base["evidence"]

    message = str(execution.get("assertion_message") or "")
    status = str(execution.get("status") or "")
    http_status = execution.get("http_status")
    expected = case.get("expected") or {}
    expected_status = int(expected.get("status_code") or 0)
    expected_error_code = ""
    for assertion in expected.get("json_assertions") or []:
        if str(assertion.get("path") or "") in {"$.error_code", "$.code"} and assertion.get("op") == "eq":
            expected_error_code = str(assertion.get("value") or "")
            break
    request_excerpt = _parse_request(execution)
    method = str(request_excerpt.get("method") or (case.get("request") or {}).get("method") or "").upper()
    path = str(request_excerpt.get("path") or (case.get("request") or {}).get("path") or "")
    headers = {str(k).lower(): str(v) for k, v in (request_excerpt.get("headers") or {}).items()}
    auth_header = ""
    for candidate in ("authorization", "x-token", "api-key", "x-api-key"):
        if candidate in headers:
            auth_header = headers[candidate]
            break
    response_json = _response_json(execution)
    error_code = ""
    if isinstance(response_json, dict):
        error_code = str(response_json.get("error_code") or response_json.get("code") or "")
    impl_error_code = ""
    if http_status == 200 and isinstance(response_json, dict) and response_json.get("error_code"):
        impl_error_code = str(response_json.get("error_code"))

    # ---------------------------------------------------------------- transport / executor errors
    if status == "error" or message.startswith(("EXECUTOR_", "ENV_")):
        upper = message.upper()
        if upper.startswith("EXECUTOR_REQUEST_BUILD") or upper.startswith("EXECUTOR_") or "UNRESOLVED PATH PARAMETER" in upper or "UNRESOLVED FIXTURE PLACEHOLDER" in upper:
            category = "executor_issue"
            if "UNRESOLVED PATH" in upper or "UNRESOLVED FIXTURE PLACEHOLDER" in upper:
                root = "用例请求中的路径参数/变量未在确定性请求构建阶段解析，请求未被发送（路径参数缺失）。"
                suggestion = "补齐 request.path_params 并确保模板参数完整；Validator 应在上游拒绝此类用例。"
            else:
                root = f"执行器在构建请求时拒绝或未能完成该请求：{message[:200]}"
                suggestion = "检查用例请求结构、执行器请求构建与目标只读策略。"
            return _result(
                base,
                category=category,
                severity="medium",
                confidence=0.95,
                title=f"执行器无法构建或执行请求：{message[:60]}",
                root_cause=root,
                suggestion=suggestion,
                basis=f"执行阶段返回确定性错误标记：{message[:160]}",
            )
        if upper.startswith("ENV_RESET"):
            return _result(
                base,
                category="environment_issue",
                severity="medium",
                confidence=0.9,
                title="测试目标状态复位失败",
                root_cause=f"每用例隔离复位失败：{message[:180]}",
                suggestion="检查目标重置接口或测试环境。",
                basis="环境复位步骤失败，请求未执行。",
            )
        if upper.startswith("ENV_NETWORK") or upper.startswith("ENV_TIMEOUT") or upper.startswith("ENV_PREPARE") or upper.startswith("ENV_TARGET"):
            return _result(
                base,
                category="environment_issue",
                severity="high",
                confidence=0.95,
                title="测试环境网络或连接异常",
                root_cause=f"请求未能获得目标响应：{message[:180]}",
                suggestion="检查目标服务可达性、超时配置与允许主机白名单。",
                basis="连接超时/网络错误/环境准备失败，属于环境问题而非产品缺陷。",
            )
        return _result(
            base,
            category="environment_issue",
            severity="medium",
            confidence=0.6,
            title="执行环境未返回有效结果",
            root_cause=f"执行结果缺失或异常：{message[:180]}",
            suggestion="检查执行器日志与测试环境。",
            basis="执行器未获取到可判定的响应。",
        )

    # ---------------------------------------------------------------- status mismatch
    if http_status is not None and expected_status and int(http_status) != expected_status:
        actual = int(http_status)
        # Token missing / invalid leading to 401 on a success expectation: authentication fixture/environment issue.
        if expected_status < 400 and actual in {401, 403}:
            auth_invalid = (not auth_header.strip()) or ("invalid" in auth_header.lower()) or "{{token:invalid}}" in auth_header
            if auth_invalid or actual == 401:
                return _result(
                    base,
                    category="environment_issue",
                    severity="medium",
                    confidence=0.85,
                    title="认证令牌缺失或无效导致请求被拒绝",
                    root_cause="期望成功的请求未携带有效令牌（Token 缺失/过期或认证夹具未正确注入）。",
                    suggestion="检查认证请求头注入、测试夹具令牌或目标认证配置。",
                    basis=f"用例预期 HTTP {expected_status}，实际 HTTP {actual}，请求认证头缺失或无效。",
                )
        # A rejection scenario unexpectedly succeeded -> real target bug candidate.
        if expected_status >= 400 and 200 <= actual < 300:
            is_authz = expected_status in {401, 403}
            is_state = expected_status in {400, 409, 422}
            severity = "critical" if is_authz else ("high" if is_state else "medium")
            if is_authz:
                title = (
                    f"接口未拒绝越权访问（应返回 403 {expected_error_code or 'FORBIDDEN'}）"
                    if expected_status == 403
                    else f"接口未拒绝未认证访问（应返回 401 {expected_error_code or 'UNAUTHORIZED'}）"
                )
                root = (
                    f"用例以明确身份访问受保护资源，预期 HTTP {expected_status} 拒绝，但目标返回 HTTP {actual} 并成功返回业务数据；"
                    "请求参数与认证夹具均有效，属于目标系统鉴权缺陷（越权或认证缺失）。"
                )
            elif is_state:
                if expected_error_code == "ORDER_NOT_CANCELABLE":
                    title = "已发货订单仍可被取消（应返回 409 ORDER_NOT_CANCELABLE）"
                else:
                    title = f"目标接口允许了被业务规则禁止的状态变更（应返回 {expected_status} {expected_error_code or '业务错误'}）"
                root = (
                    f"用例预期业务规则拒绝（HTTP {expected_status}），目标却返回 HTTP {actual} 成功；"
                    "请求合法且状态夹具明确，属于目标系统业务规则/状态机缺陷。"
                )
            else:
                title = "目标接口未按需求拒绝非法请求"
                root = f"用例预期 HTTP {expected_status} 拒绝，目标返回 HTTP {actual} 成功，行为与契约不一致。"
            return _result(
                base,
                category="target_bug",
                severity=severity,
                confidence=0.95,
                title=title,
                root_cause=root,
                suggestion="修复目标接口的鉴权/业务规则校验；该缺陷由有效请求触发，不应视为用例问题。",
                basis=(
                    f"Validated case expects HTTP {expected_status} rejection for {method} {path}, "
                    f"actual HTTP {actual} success (body code={error_code or '0'}); requirement={req_id or 'n/a'}."
                ),
            )
        # Expected success but got state conflict / duplicate-action error: test precondition/isolation issue.
        if expected_status < 400 and actual in {409, 422} and any(token in error_code.upper() for token in ("ALREADY", "CONFLICT", "DUPLICATE")):
            return _result(
                base,
                category="test_case_issue",
                severity="low",
                confidence=0.8,
                title="用例前置状态不满足导致冲突响应",
                root_cause=f"期望成功，但目标返回 {actual} {error_code or ''}，通常是用例复用了已被改变的状态或前置条件不成立。",
                suggestion="为该用例准备独立前置状态（测试夹具复位或使用独立订单夹具）。",
                basis=f"预期 HTTP {expected_status}，实际 HTTP {actual}，响应错误码显示状态已变更/冲突。",
            )
        # Expected a specific 4xx but got a different 4xx.
        if expected_status >= 400 and actual >= 400:
            if actual in {401, 403} and ((not auth_header.strip()) or ("invalid" in auth_header.lower())):
                return _result(
                    base,
                    category="environment_issue",
                    severity="medium",
                    confidence=0.8,
                    title="认证令牌无效导致响应码与预期不符",
                    root_cause="请求未携带有效认证信息，目标返回认证错误而非用例预期的业务错误。",
                    suggestion="检查认证夹具或用例令牌配置。",
                    basis=f"预期 HTTP {expected_status}，实际 HTTP {actual}，请求认证凭证缺失或无效。",
                )
            return _result(
                base,
                category="target_bug",
                severity="high" if expected_status in {401, 403} else "medium",
                confidence=0.75,
                title="接口返回状态码与契约不一致",
                root_cause=f"用例预期 HTTP {expected_status}，实际返回 HTTP {actual}，响应行为与需求/接口契约不一致。",
                suggestion="核对接口契约与实现逻辑，确认是否为目标缺陷。",
                basis=f"Expected HTTP {expected_status}, actual HTTP {actual}, error_code={error_code or 'n/a'}.",
            )
        return _result(
            base,
            category="environment_issue" if actual >= 500 else "target_bug",
            severity="high" if actual >= 500 else "medium",
            confidence=0.7,
            title="接口返回状态码与契约不一致",
            root_cause=f"预期 HTTP {expected_status}，实际 HTTP {actual}。",
            suggestion="结合响应体检查目标服务或契约实现。",
            basis=f"Expected HTTP {expected_status}, actual HTTP {actual}; response={_compact(execution.get('response_excerpt'))}",
        )

    # ---------------------------------------------------------------- assertion failure with expected status
    if status == "failed" or message:
        success_fields = _known_success_fields(endpoint)
        error_field = _endpoint_error_field(endpoint)
        missing_path = re.search(r"path (\$[^\s]+) not found", message)
        if not missing_path:
            # ``exists`` assertions report ``assertion failed: $.field expected to exist``;
            # treat them like a missing path so undocumented fields are test-case issues.
            missing_path = re.search(r"assertion failed: (\$[^\s]+) expected to exist", message)
        if missing_path:
            failed_path = missing_path.group(1)
            field, is_item_field = _missing_field_name(failed_path)
            field = field or failed_path
            if error_field and failed_path == f"$.{error_field}":
                # Error field documented by the contract is missing from an error response.
                title = f"错误响应缺少契约字段 {error_field}"
                root = f"目标返回 HTTP {http_status}，但响应缺少契约要求的 $.{field} 字段。"
                return _result(
                    base,
                    category="target_bug",
                    severity="medium",
                    confidence=0.85,
                    title=title,
                    root_cause=root,
                    suggestion=f"按接口契约在错误响应中返回 $.{field}。",
                    basis=f"HTTP {http_status} 符合预期，但响应契约字段 $.{field} 缺失；response={_compact(execution.get('response_excerpt'), 300)}",
                )
            if field in success_fields:
                # Contract-required field (object property or array item property) is missing.
                where = "数组元素" if is_item_field else "响应对象"
                return _result(
                    base,
                    category="target_bug",
                    severity="medium",
                    confidence=0.8,
                    title=f"响应缺少契约字段 {field}",
                    root_cause=f"目标返回 HTTP {http_status}，但{where}未包含契约要求的字段 {failed_path}。",
                    suggestion=f"核对接口实现是否按 OpenAPI 契约返回 {field}。",
                    basis=f"HTTP {http_status} 符合预期，但断言字段 {failed_path} 不在响应中（该字段属于文档化响应 schema）。",
                )
            return _result(
                base,
                category="test_case_issue",
                severity="low",
                confidence=0.9,
                title="断言的 JSONPath 字段不在接口契约中",
                root_cause=f"用例断言 {failed_path}，但该字段既不是接口成功响应字段也不是错误码字段。",
                suggestion="按接口契约修正断言字段（例如错误响应使用 $.error_code；OpenAPI 文档可补充响应 schema）。",
                basis=f"HTTP {http_status} 已符合预期状态码，断言字段 {failed_path} 与接口契约不符。",
            )
        # Assertion value/operation mismatch on the documented error code field.
        if error_field and error_field in message:
            documented_codes = {
                str(e.get(error_field)) for e in ((endpoint or {}).get("errors") or [])
                if isinstance(e, dict) and e.get(error_field) is not None
            }
            expected_values = [
                str(a.get("value")) for a in (expected.get("json_assertions") or [])
                if str(a.get("path") or "") == f"$.{error_field}" and a.get("value") is not None
            ]
            if expected_values and documented_codes and all(v in documented_codes for v in expected_values):
                return _result(
                    base,
                    category="target_bug",
                    severity="medium",
                    confidence=0.8,
                    title=f"错误响应 {error_field} 与接口契约不一致",
                    root_cause=f"HTTP {http_status} 符合预期，但目标返回的 {error_field} 与契约规定的错误码不一致：{message[:180]}",
                    suggestion=f"核对接口实现是否按契约返回 {error_field}。",
                    basis=f"状态码符合预期，期望错误码 {expected_values} 属于文档化契约，实际响应不匹配。",
                )
            return _result(
                base,
                category="test_case_issue",
                severity="low",
                confidence=0.8,
                title="错误码断言期望值不在接口契约中",
                root_cause=f"HTTP {http_status} 已符合预期，但断言使用/期望了契约未定义的错误码：{message[:180]}",
                suggestion="按接口契约中的错误码修正断言；不要放宽断言来掩盖真实缺陷。",
                basis=f"状态码符合预期；断言失败详情：{message[:180]}",
            )
        # If the asserted value appears in the requirement/contract, a mismatch is likely a real defect.
        expected_text = _assertions_summary(case)
        contract_text = f"{endpoint or {}} {req_text}"
        if any(str(a.get("value")) and str(a.get("value")) in contract_text for a in (expected.get("json_assertions") or [])):
            return _result(
                base,
                category="target_bug",
                severity="medium",
                confidence=0.7,
                title="响应字段取值与需求/契约不一致",
                root_cause=f"HTTP {http_status} 符合预期，但目标响应字段取值与需求/契约不一致：{message[:180]}",
                suggestion="核对实现是否违反需求中的字段取值约束。",
                basis=f"断言期望值可在需求/接口契约中找到依据，实际响应不一致：{expected_text}",
            )
        return _result(
            base,
            category="test_case_issue",
            severity="low",
            confidence=0.8,
            title="用例断言与目标响应不一致",
            root_cause=f"请求已按预期返回 HTTP {http_status}，但断言失败：{message[:180]}",
            suggestion="按接口实际契约修正断言期望值或路径；不要放宽断言来掩盖真实缺陷。",
            basis=f"状态码符合预期，断言失败：{message[:180]}",
        )

    return _result(
        base,
        category="unknown",
        severity="medium",
        confidence=0.3,
        title="未识别的失败类型",
        root_cause="执行结果未包含可判定失败的信息。",
        suggestion="人工复核请求、响应与断言。",
        basis="无明确状态码差异或断言失败信息。",
    )


__all__ = ["classify_failure", "normalize_category", "FAILURE_CATEGORIES"]
"""Deterministic offline responses used ONLY for tests/demo when LLM_MODE=offline.

This is a test double, not an AI implementation: it keeps the whole pipeline runnable
without an API key while real mode (LLM_MODE=api) calls the configured LLM.
"""
from __future__ import annotations

from typing import Any


def _pick_ref(chunks: list[dict[str, Any]], *keywords: str) -> list[str]:
    if not chunks:
        return []
    for chunk in chunks:
        text = f"{chunk.get('heading', '')}\n{chunk.get('content', '')}"
        if any(keyword in text for keyword in keywords):
            return [chunk.get("chunk_key") or chunk["chunk_id"]]
    first = chunks[0]
    return [first.get("chunk_key") or first["chunk_id"]]


def requirement_response(context: dict[str, Any]) -> dict[str, Any]:
    text = context.get("requirement_text", "")
    if any(word in text for word in ("订单", "下单", "取消")):
        return {
            "summary": "订单服务的用户登录、订单查询、订单取消与认证授权规则",
            "requirements": [
                {
                    "id": "REQ-001",
                    "title": "用户登录",
                    "description": "用户使用用户名和密码登录，成功返回令牌，失败返回 401",
                    "priority": "P0",
                    "rules": [{"id": "BR-001", "text": "用户名或密码错误时，登录接口返回 401 INVALID_CREDENTIALS"}],
                    "acceptance_criteria": ["POST /api/login 正确凭据返回 200 且包含 token", "错误密码返回 401 INVALID_CREDENTIALS"],
                    "ambiguities": [],
                },
                {
                    "id": "REQ-002",
                    "title": "查询自己的订单",
                    "description": "登录用户只能查询自己的订单，查询他人订单返回 403，订单不存在返回 404",
                    "priority": "P0",
                    "rules": [
                        {"id": "BR-002", "text": "用户查询本人订单返回 200 和订单详情"},
                        {"id": "BR-003", "text": "用户查询他人订单必须返回 403 FORBIDDEN 且不返回订单内容"},
                        {"id": "BR-004", "text": "查询不存在的订单返回 404 ORDER_NOT_FOUND"},
                    ],
                    "acceptance_criteria": ["GET /api/orders/{order_id} 本人订单 200", "他人订单 403 FORBIDDEN", "不存在订单 404 ORDER_NOT_FOUND"],
                    "ambiguities": [],
                },
                {
                    "id": "REQ-003",
                    "title": "订单取消状态规则",
                    "description": "PAID 可取消；SHIPPED 不可取消；CANCELLED 不可重复取消",
                    "priority": "P0",
                    "rules": [
                        {"id": "BR-005", "text": "状态为 PAID 的本人订单可以取消，返回 200 且状态变为 CANCELLED"},
                        {"id": "BR-006", "text": "状态为 SHIPPED 的已发货订单不允许取消，必须返回 409 ORDER_NOT_CANCELABLE"},
                        {"id": "BR-007", "text": "状态为 CANCELLED 的订单不能重复取消，必须返回 409 ORDER_ALREADY_CANCELLED"},
                    ],
                    "acceptance_criteria": ["取消 PAID 订单返回 200 CANCELLED", "取消 SHIPPED 订单返回 409 ORDER_NOT_CANCELABLE", "重复取消返回 409 ORDER_ALREADY_CANCELLED"],
                    "ambiguities": [],
                },
                {
                    "id": "REQ-004",
                    "title": "认证与越权保护",
                    "description": "订单接口必须登录，未认证返回 401；不能访问或操作他人订单，否则返回 403",
                    "priority": "P1",
                    "rules": [
                        {"id": "BR-008", "text": "未携带令牌或令牌无效访问订单接口返回 401 UNAUTHORIZED"},
                        {"id": "BR-009", "text": "用户不能查询或取消他人订单，返回 403 FORBIDDEN"},
                    ],
                    "acceptance_criteria": ["未认证查询/取消返回 401 UNAUTHORIZED", "取消他人订单返回 403 FORBIDDEN"],
                    "ambiguities": [],
                },
            ],
        }
    lines = [line.strip("- ").strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
    items = lines[:4] or ["需求文档未提供可解析内容"]
    return {
        "summary": "根据需求文档抽取的结构化需求",
        "requirements": [
            {
                "id": f"REQ-{index:03d}",
                "title": line[:40],
                "description": line,
                "priority": "P1",
                "rules": [{"id": f"BR-{index:03d}", "text": line}],
                "acceptance_criteria": [line],
                "ambiguities": [],
            }
            for index, line in enumerate(items, start=1)
        ],
    }


def _err_assertion(code: str) -> list[dict[str, Any]]:
    return [{"path": "$.error_code", "op": "eq", "value": code}]


def test_design_response(context: dict[str, Any]) -> dict[str, Any]:
    chunks = context.get("knowledge_chunks", [])

    def headers(token_key: str | None) -> dict[str, str]:
        return {"Authorization": f"Bearer {{{{token:{token_key}}}}}"} if token_key else {}

    cases = [
        {
            "case_key": "TC-001", "requirement_ids": ["REQ-001"], "title": "正确凭据登录成功",
            "category": "positive", "priority": "P0",
            "request": {"method": "POST", "path": "/api/login", "headers": {}, "json": {"username": "{{username:alice}}", "password": "{{password:alice}}"}},
            "expected": {"status_code": 200, "json_assertions": [{"path": "$.token", "op": "exists"}]},
            "rationale": "验证正常登录返回令牌", "knowledge_refs": _pick_ref(chunks, "INVALID_CREDENTIALS", "登录"),
        },
        {
            "case_key": "TC-002", "requirement_ids": ["REQ-001"], "title": "错误密码登录被拒绝",
            "category": "negative", "priority": "P0",
            "request": {"method": "POST", "path": "/api/login", "headers": {}, "json": {"username": "{{username:alice}}", "password": "{{password:wrong}}"}},
            "expected": {"status_code": 401, "json_assertions": _err_assertion("INVALID_CREDENTIALS")},
            "rationale": "验证错误凭据返回 401", "knowledge_refs": _pick_ref(chunks, "INVALID_CREDENTIALS", "用户名或密码错误"),
        },
        {
            "case_key": "TC-003", "requirement_ids": ["REQ-002"], "title": "查询本人在库订单成功",
            "category": "positive", "priority": "P0",
            "request": {"method": "GET", "path": "/api/orders/{{order:alice_cancelled}}", "headers": headers("alice")},
            "expected": {"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "CANCELLED"}]},
            "rationale": "验证查询本人订单返回 200 及订单状态", "knowledge_refs": _pick_ref(chunks, "查询本人订单返回 200", "查询订单详情"),
        },
        {
            "case_key": "TC-004", "requirement_ids": ["REQ-002", "REQ-004"], "title": "alice 查询 bob 的订单被拒绝",
            "category": "security", "priority": "P0",
            "request": {"method": "GET", "path": "/api/orders/{{order:bob_paid}}", "headers": headers("alice")},
            "expected": {"status_code": 403, "json_assertions": _err_assertion("FORBIDDEN")},
            "rationale": "验证水平越权查询返回 403 且不泄露数据", "knowledge_refs": _pick_ref(chunks, "查询他人订单", "FORBIDDEN"),
        },
        {
            "case_key": "TC-005", "requirement_ids": ["REQ-002"], "title": "查询不存在的订单返回 404",
            "category": "negative", "priority": "P1",
            "request": {"method": "GET", "path": "/api/orders/{{order:not_exist}}", "headers": headers("alice")},
            "expected": {"status_code": 404, "json_assertions": _err_assertion("ORDER_NOT_FOUND")},
            "rationale": "验证不存在订单返回 404", "knowledge_refs": _pick_ref(chunks, "ORDER_NOT_FOUND", "订单不存在"),
        },
        {
            "case_key": "TC-006", "requirement_ids": ["REQ-003"], "title": "取消已发货订单被拒绝",
            "category": "negative", "priority": "P0",
            "request": {"method": "POST", "path": "/api/orders/{{order:alice_shipped}}/cancel", "headers": headers("alice")},
            "expected": {"status_code": 409, "json_assertions": _err_assertion("ORDER_NOT_CANCELABLE")},
            "rationale": "验证已发货订单不允许取消", "knowledge_refs": _pick_ref(chunks, "已发货", "ORDER_NOT_CANCELABLE"),
        },
        {
            "case_key": "TC-007", "requirement_ids": ["REQ-003"], "title": "取消已取消订单被拒绝",
            "category": "negative", "priority": "P1",
            "request": {"method": "POST", "path": "/api/orders/{{order:alice_cancelled}}/cancel", "headers": headers("alice")},
            "expected": {"status_code": 409, "json_assertions": _err_assertion("ORDER_ALREADY_CANCELLED")},
            "rationale": "验证已取消订单不能重复取消", "knowledge_refs": _pick_ref(chunks, "不能重复取消", "ORDER_ALREADY_CANCELLED"),
        },
        {
            "case_key": "TC-008", "requirement_ids": ["REQ-003"], "title": "取消本人已支付订单成功",
            "category": "positive", "priority": "P0",
            "request": {"method": "POST", "path": "/api/orders/{{order:alice_paid}}/cancel", "headers": headers("alice")},
            "expected": {"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "CANCELLED"}]},
            "rationale": "验证 PAID 订单可取消且状态变为 CANCELLED", "knowledge_refs": _pick_ref(chunks, "PAID", "可以取消"),
        },
        {
            "case_key": "TC-009", "requirement_ids": ["REQ-004"], "title": "未携带令牌查询订单返回 401",
            "category": "auth", "priority": "P0",
            "request": {"method": "GET", "path": "/api/orders/{{order:alice_cancelled}}", "headers": {}},
            "expected": {"status_code": 401, "json_assertions": _err_assertion("UNAUTHORIZED")},
            "rationale": "验证未认证访问被拒绝", "knowledge_refs": _pick_ref(chunks, "UNAUTHORIZED", "未携带"),
        },
        {
            "case_key": "TC-010", "requirement_ids": ["REQ-003", "REQ-004"], "title": "alice 取消 bob 的订单被拒绝",
            "category": "security", "priority": "P0",
            "request": {"method": "POST", "path": "/api/orders/{{order:bob_paid}}/cancel", "headers": headers("alice")},
            "expected": {"status_code": 403, "json_assertions": _err_assertion("FORBIDDEN")},
            "rationale": "验证取消他人订单返回 403", "knowledge_refs": _pick_ref(chunks, "取消他人订单", "FORBIDDEN"),
        },
        {
            "case_key": "TC-011", "requirement_ids": ["REQ-004"], "title": "无效令牌查询订单返回 401",
            "category": "auth", "priority": "P0",
            "request": {"method": "GET", "path": "/api/orders/{{order:alice_cancelled}}", "headers": headers("invalid")},
            "expected": {"status_code": 401, "json_assertions": _err_assertion("UNAUTHORIZED")},
            "rationale": "验证无效令牌返回 401", "knowledge_refs": _pick_ref(chunks, "无效令牌", "UNAUTHORIZED"),
        },
    ]
    return {"test_cases": cases}


def defect_response(context: dict[str, Any]) -> dict[str, Any]:
    case = context.get("case", {})
    execution = context.get("execution", {})
    requirements = context.get("requirements", [])
    case_key = case.get("case_key") or execution.get("case_key") or "UNKNOWN"
    expected = case.get("expected", {}) or {}
    expected_status = expected.get("status_code")
    error_code = ""
    for assertion in expected.get("json_assertions", []) or []:
        if assertion.get("path") == "$.error_code":
            error_code = str(assertion.get("value") or "")
    expected_text = f"HTTP {expected_status} {error_code}".strip()

    status = execution.get("status")
    http_status = execution.get("http_status")
    excerpt = (execution.get("response_excerpt") or "").strip()
    message = execution.get("assertion_message") or ""
    actual_text = f"HTTP {http_status} {excerpt[:240]}".strip() if http_status is not None else (message or "无响应")

    rule_ref = _find_rule_ref(requirements, case, expected_status, error_code)

    if status == "error" or http_status is None or (isinstance(http_status, int) and http_status >= 500):
        return {
            "case_key": case_key, "category": "env_issue", "severity": "medium",
            "title": "执行环境异常导致用例未完成",
            "evidence": {"expected": expected_text, "actual": actual_text, "rule_ref": rule_ref},
            "root_cause": "被测服务不可达、请求超时或返回 5xx",
            "suggestion": "检查被测服务状态、网络连通性与超时配置后重试",
            "confidence": 0.8,
        }

    if http_status != expected_status:
        request_path = (case.get("request") or {}).get("path", "")
        if expected_status == 403:
            title = "越权访问他人订单未被拒绝" if "GET" in (case.get("request") or {}).get("method", "") else "越权取消他人订单未被拒绝"
            root_cause = "接口缺少订单归属校验，未拒绝访问他人资源的请求"
            suggestion = "在处理请求前校验 order.user_id == 当前登录用户 user_id，不一致时返回 403 FORBIDDEN"
            severity = "critical" if http_status == 200 else "high"
        elif expected_status == 409 and request_path.endswith("/cancel"):
            title = "已发货订单仍可被取消" if error_code == "ORDER_NOT_CANCELABLE" else "已取消订单仍可重复取消"
            root_cause = "取消接口未严格校验订单当前状态，违反了订单状态迁移规则"
            suggestion = "在取消逻辑中校验订单状态：SHIPPED 返回 409 ORDER_NOT_CANCELABLE，CANCELLED 返回 409 ORDER_ALREADY_CANCELLED，且不修改订单"
            severity = "high"
        else:
            title = "接口返回状态码与需求预期不一致"
            root_cause = "接口实现与需求或错误码约定不一致"
            suggestion = "对照需求与接口说明核对状态码及错误码处理逻辑"
            severity = "medium"
        return {
            "case_key": case_key, "category": "product_defect", "severity": severity,
            "title": title,
            "evidence": {"expected": expected_text, "actual": actual_text, "rule_ref": rule_ref},
            "root_cause": root_cause, "suggestion": suggestion, "confidence": 0.92,
        }

    if status == "failed":
        return {
            "case_key": case_key, "category": "test_case_issue", "severity": "low",
            "title": "状态码符合预期但响应断言未通过",
            "evidence": {"expected": expected_text, "actual": actual_text, "rule_ref": rule_ref},
            "root_cause": "可能是用例断言路径/期望值有误，或响应字段不符合约定",
            "suggestion": "核对接口响应结构与用例断言定义",
            "confidence": 0.55,
        }

    return {
        "case_key": case_key, "category": "unknown", "severity": "low",
        "title": "失败原因不明确",
        "evidence": {"expected": expected_text, "actual": actual_text, "rule_ref": rule_ref},
        "root_cause": "", "suggestion": "人工复核用例与执行结果", "confidence": 0.2,
    }


def _find_rule_ref(requirements: list[dict[str, Any]], case: dict[str, Any], expected_status: Any, error_code: str) -> str:
    ids = set(case.get("requirement_ids") or [])
    candidates: list[dict[str, Any]] = []
    for requirement in requirements:
        if not ids or requirement.get("req_key") in ids or requirement.get("id") in ids:
            candidates.extend(requirement.get("rules") or [])
    if not candidates:
        for requirement in requirements:
            candidates.extend(requirement.get("rules") or [])
    keywords = [k for k in (error_code, "已发货" if error_code == "ORDER_NOT_CANCELABLE" else "", "他人" if expected_status == 403 else "") if k]
    for rule in candidates:
        text = str(rule.get("text", ""))
        if any(keyword in text for keyword in keywords):
            return f"{rule.get('id', '')}：{text}".strip("：")
    if candidates:
        return f"{candidates[0].get('id', '')}：{candidates[0].get('text', '')}".strip("：")
    return ""


def knowledge_response(context: dict[str, Any]) -> dict[str, Any]:
    requirements = context.get("requirements") or []
    target_key = context.get("target_key") or "mock_shop"
    if context.get("stage") == "grade":
        evidence = context.get("evidence") or {}
        return {
            "sufficient": True,
            "gaps": [],
            "summary": f"{len(evidence)} evidence groups collected for {len(requirements)} requirements",
        }
    return {
        "queries": [
            {
                "requirement_id": req.get("req_key") or req.get("id") or f"REQ-{idx:03d}",
                "query": str(req.get("title") or "")[:160],
                "rationale": f"stub query for {target_key}",
            }
            for idx, req in enumerate(requirements, start=1)
        ]
    }


def review_response(context: dict[str, Any]) -> dict[str, Any]:
    coverage = context.get("coverage") or {}
    missing = list(coverage.get("missing_requirement_ids") or [])
    return {
        "verdict": "revise" if missing else "approve",
        "score": 72 if missing else 90,
        "summary": "离线桩复核：存在未覆盖需求" if missing else "离线桩复核：用例可执行且覆盖全部需求",
        "issues": [],
        "rejected_case_keys": [],
        "missing_requirement_ids": missing,
        "coverage_comment": f"covered {coverage.get('covered', 0)}/{coverage.get('total', 0)}",
    }


def respond(node: str, context: dict[str, Any]) -> dict[str, Any]:
    if node == "requirement_agent":
        return requirement_response(context)
    if node == "knowledge_agent":
        return knowledge_response(context)
    if node == "test_design_agent":
        return test_design_response(context)
    if node == "review_agent":
        return review_response(context)
    if node == "defect_analysis_agent":
        return defect_response(context)
    raise ValueError(f"offline stub has no response for node {node!r}")
"""Deterministic offline responses used ONLY for tests/demo when LLM_MODE=offline.

This is a test double, not an AI implementation: it keeps the whole pipeline runnable
without an API key while real mode (LLM_MODE=api) calls the configured LLM.
"""
from __future__ import annotations

import re
from typing import Any


def _extract_nfr_lines(text: str) -> list[str]:
    """Extract bullet/numbered statements under a non-functional requirements heading."""
    items: list[str] = []
    in_nfr = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            heading = line.lstrip("#").strip().lower()
            in_nfr = "非功能" in heading or "non-functional" in heading or "nonfunctional" in heading or "nfr" in heading
            continue
        if not in_nfr:
            continue
        cleaned = re.sub(r"^[-*•]\s*", "", line).strip()
        cleaned = re.sub(r"^\d+[.)、]\s*", "", cleaned).strip()
        if len(cleaned) >= 4:
            items.append(cleaned)
    return items


def _offline_nfr_requirements(text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, line in enumerate(_extract_nfr_lines(text), start=1):
        title = re.split(r"[，。；;：:]", line, maxsplit=1)[0].strip()[:18] or f"非功能要求{index}"
        rows.append(
            {
                "id": f"NFR-{index:03d}",
                "kind": "non_functional",
                "title": title,
                "description": line[:140],
                "priority": "P1",
                "rules": [{"id": f"NFR-RULE-{index:03d}", "text": line[:120]}],
                "acceptance_criteria": [line[:120]],
                "ambiguities": [],
            }
        )
    return rows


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
    if any(word in text for word in ("管理员", "购物车", "商品列表")):
        return _acceptance_requirement_response(text)
    if any(word in text for word in ("订单", "下单", "取消")):
        functional = [
                {
                    "id": "REQ-001",
                    "kind": "functional",
                    "title": "用户登录",
                    "description": "用户使用用户名和密码登录，成功返回令牌，失败返回 401",
                    "priority": "P0",
                    "rules": [{"id": "BR-001", "text": "用户名或密码错误时，登录接口返回 401 INVALID_CREDENTIALS"}],
                    "acceptance_criteria": ["POST /api/login 正确凭据返回 200 且包含 token", "错误密码返回 401 INVALID_CREDENTIALS"],
                    "ambiguities": [],
                },
                {
                    "id": "REQ-002",
                    "kind": "functional",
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
                    "kind": "functional",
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
                    "kind": "functional",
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
        ]
        return {
            "summary": "订单服务的用户登录、订单查询、订单取消、认证授权与非功能约束",
            "requirements": [*functional, *_offline_nfr_requirements(text)],
        }
    lines = [line.strip("- ").strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
    items = lines[:4] or ["需求文档未提供可解析内容"]
    rows = [
        {
            "id": f"REQ-{index:03d}",
            "kind": "functional",
            "title": line[:40],
            "description": line,
            "priority": "P1",
            "rules": [{"id": f"BR-{index:03d}", "text": line}],
            "acceptance_criteria": [line],
            "ambiguities": [],
        }
        for index, line in enumerate(items, start=1)
    ]
    return {
        "summary": "根据需求文档抽取的结构化需求",
        "requirements": [*rows, *_offline_nfr_requirements(text)],
    }


def _err_assertion(code: str) -> list[dict[str, Any]]:
    return [
        {"path": "$.error_code", "op": "eq", "value": code},
        {"path": "$.message", "op": "exists"},
    ]


def _acceptance_test_cases(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def headers(token_key: str | None) -> dict[str, str]:
        return {"Authorization": f"Bearer {{{{token:{token_key}}}}}"} if token_key else {}

    def case(
        key: str,
        req_ids: list[str],
        title: str,
        category: str,
        priority: str,
        request: dict[str, Any],
        expected: dict[str, Any],
        rationale: str,
        precondition: str,
        ref_keyword: str,
    ) -> dict[str, Any]:
        return {
            "case_key": key,
            "requirement_ids": req_ids,
            "title": title,
            "category": category,
            "priority": priority,
            "request": request,
            "expected": expected,
            "rationale": rationale,
            "preconditions": [precondition],
            "knowledge_refs": _pick_ref(chunks, ref_keyword),
        }

    ok_list = [
        {"path": "$.items", "op": "type", "value": "array"},
        {"path": "$.items", "op": "min_length", "value": 1},
    ]
    return [
        case(
            "TC-A01", ["REQ-001"], "登录用户查看商品列表", "positive", "P1",
            {"method": "GET", "path": "/api/products", "headers": headers("alice")},
            {"status_code": 200, "json_assertions": ok_list, "max_duration_ms": 1000},
            "验证登录用户可以查看非空商品列表", "Mock Shop 已重置；alice 已获得有效令牌", "商品",
        ),
        case(
            "TC-A02", ["REQ-002"], "登录用户创建购物车", "positive", "P1",
            {"method": "POST", "path": "/api/cart", "headers": headers("alice"),
             "json": {"product_id": "{{product:keyboard}}", "quantity": 1}},
            {"status_code": 201, "json_assertions": [
                {"path": "$.cart_id", "op": "exists"},
                {"path": "$.status", "op": "eq", "value": "OPEN"},
            ]},
            "验证创建购物车成功且状态为 OPEN", "alice 已登录；商品 keyboard 存在", "购物车",
        ),
        case(
            "TC-A03", ["REQ-002"], "创建购物车数量为零被拒绝", "boundary", "P1",
            {"method": "POST", "path": "/api/cart", "headers": headers("alice"),
             "json": {"product_id": "{{product:keyboard}}", "quantity": 0}},
            {"status_code": 400, "json_assertions": _err_assertion("INVALID_QUANTITY")},
            "验证购物车数量必须为正整数", "alice 已登录；商品 keyboard 存在", "INVALID_QUANTITY",
        ),
        case(
            "TC-A04", ["REQ-003"], "登录用户提交订单成功", "positive", "P0",
            {"method": "POST", "path": "/api/orders", "headers": headers("alice"),
             "json": {"product_id": "{{product:keyboard}}", "quantity": 2}},
            {"status_code": 201, "json_assertions": [
                {"path": "$.order_id", "op": "exists"},
                {"path": "$.status", "op": "eq", "value": "PAID"},
                {"path": "$.quantity", "op": "eq", "value": 2},
            ]},
            "验证正整数数量可以成功下单", "alice 已登录；商品 keyboard 存在", "提交订单",
        ),
        case(
            "TC-A05", ["REQ-003"], "提交负数数量订单被拒绝", "boundary", "P0",
            {"method": "POST", "path": "/api/orders", "headers": headers("alice"),
             "json": {"product_id": "{{product:keyboard}}", "quantity": -1}},
            {"status_code": 400, "json_assertions": _err_assertion("INVALID_QUANTITY")},
            "验证下单数量为负数时必须返回 400", "alice 已登录；商品 keyboard 存在", "INVALID_QUANTITY",
        ),
        case(
            "TC-A06", ["REQ-004"], "查询本人订单成功", "positive", "P0",
            {"method": "GET", "path": "/api/orders/{{order:alice_cancelled}}", "headers": headers("alice")},
            {"status_code": 200, "json_assertions": [
                {"path": "$.order_id", "op": "exists"},
                {"path": "$.status", "op": "eq", "value": "CANCELLED"},
            ]},
            "验证本人订单可查询且状态持久化可见", "alice 已登录；订单 alice_cancelled 已存在", "查询本人订单",
        ),
        case(
            "TC-A07", ["REQ-004"], "查询他人订单被拒绝", "security", "P0",
            {"method": "GET", "path": "/api/orders/{{order:bob_paid}}", "headers": headers("alice")},
            {"status_code": 403, "json_assertions": _err_assertion("FORBIDDEN")},
            "验证水平越权查询被拒绝", "alice 与 bob 夹具已初始化；bob_paid 属于 bob", "查询他人订单",
        ),
        case(
            "TC-A08", ["REQ-006"], "未认证查询订单返回 401", "auth", "P0",
            {"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": {}},
            {"status_code": 401, "json_assertions": _err_assertion("UNAUTHORIZED")},
            "验证未认证读取订单被拒绝", "请求不携带认证令牌", "UNAUTHORIZED",
        ),
        case(
            "TC-A09", ["REQ-006"], "无效令牌查询订单返回 401", "auth", "P0",
            {"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": headers("invalid")},
            {"status_code": 401, "json_assertions": _err_assertion("UNAUTHORIZED")},
            "验证无效令牌读取订单被拒绝", "请求携带无效令牌", "UNAUTHORIZED",
        ),
        case(
            "TC-A10", ["REQ-005"], "取消本人已支付订单成功", "positive", "P0",
            {"method": "POST", "path": "/api/orders/{{order:alice_paid}}/cancel", "headers": headers("alice")},
            {"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "CANCELLED"}]},
            "验证 PAID 订单可取消且状态变为 CANCELLED", "alice 已登录；alice_paid 状态为 PAID", "可以取消",
        ),
        case(
            "TC-A11", ["REQ-005"], "取消已发货订单被拒绝", "negative", "P0",
            {"method": "POST", "path": "/api/orders/{{order:alice_shipped}}/cancel", "headers": headers("alice")},
            {"status_code": 409, "json_assertions": _err_assertion("ORDER_NOT_CANCELABLE")},
            "验证已发货订单不能取消", "alice 已登录；alice_shipped 状态为 SHIPPED", "已发货订单不能取消",
        ),
        case(
            "TC-A12", ["REQ-005"], "取消已取消订单被拒绝", "negative", "P1",
            {"method": "POST", "path": "/api/orders/{{order:alice_cancelled}}/cancel", "headers": headers("alice")},
            {"status_code": 409, "json_assertions": _err_assertion("ORDER_ALREADY_CANCELLED")},
            "验证已取消订单不能重复取消", "alice 已登录；alice_cancelled 状态为 CANCELLED", "不能重复取消",
        ),
        case(
            "TC-A13", ["REQ-005", "REQ-004"], "取消他人订单被拒绝", "security", "P0",
            {"method": "POST", "path": "/api/orders/{{order:bob_paid}}/cancel", "headers": headers("alice")},
            {"status_code": 403, "json_assertions": _err_assertion("FORBIDDEN")},
            "验证取消他人订单被拒绝", "alice 已登录；bob_paid 属于 bob", "取消他人订单",
        ),
        case(
            "TC-A14", ["REQ-006"], "未认证取消订单返回 401", "auth", "P0",
            {"method": "POST", "path": "/api/orders/{{order:alice_paid}}/cancel", "headers": {}},
            {"status_code": 401, "json_assertions": _err_assertion("UNAUTHORIZED")},
            "验证未认证取消订单被拒绝", "请求不携带认证令牌", "UNAUTHORIZED",
        ),
        case(
            "TC-A15", ["REQ-006"], "无效令牌取消订单返回 401", "auth", "P0",
            {"method": "POST", "path": "/api/orders/{{order:alice_paid}}/cancel", "headers": headers("invalid")},
            {"status_code": 401, "json_assertions": _err_assertion("UNAUTHORIZED")},
            "验证无效令牌取消订单被拒绝", "请求携带无效令牌", "UNAUTHORIZED",
        ),
        case(
            "TC-A16", ["REQ-007"], "普通用户访问管理员接口被拒绝", "permission", "P0",
            {"method": "GET", "path": "/api/admin/users", "headers": headers("alice")},
            {"status_code": 403, "json_assertions": _err_assertion("FORBIDDEN")},
            "验证普通用户不能访问管理员接口", "alice 已登录且角色为普通用户", "管理员",
        ),
        case(
            "TC-A17", ["REQ-007"], "管理员访问管理员接口成功", "permission", "P0",
            {"method": "GET", "path": "/api/admin/users", "headers": headers("admin")},
            {"status_code": 200, "json_assertions": ok_list},
            "验证管理员可以查看用户列表", "admin 已登录且角色为管理员", "管理员",
        ),
        case(
            "TC-A18", ["REQ-006", "REQ-007"], "未认证访问管理员接口返回 401", "auth", "P0",
            {"method": "GET", "path": "/api/admin/users", "headers": {}},
            {"status_code": 401, "json_assertions": _err_assertion("UNAUTHORIZED")},
            "验证未认证访问管理员接口被拒绝", "请求不携带认证令牌", "UNAUTHORIZED",
        ),
    ]


def _acceptance_requirement_response(text: str) -> dict[str, Any]:
    functional = [
        {
            "id": "REQ-001", "kind": "functional", "title": "查看商品",
            "description": "登录用户可以查看商品列表，返回 200 与非空 items",
            "priority": "P1",
            "rules": [{"id": "BR-001", "text": "GET /api/products 返回 200 且 items 为非空数组"}],
            "acceptance_criteria": ["携带有效令牌请求 GET /api/products 返回 200"],
            "ambiguities": [],
        },
        {
            "id": "REQ-002", "kind": "functional", "title": "创建购物车",
            "description": "登录用户创建购物车，数量必须为正整数，成功返回 201 OPEN",
            "priority": "P1",
            "rules": [
                {"id": "BR-002", "text": "POST /api/cart 正整数数量成功返回 201 和 cart_id"},
                {"id": "BR-003", "text": "POST /api/cart 数量非正返回 400 INVALID_QUANTITY"},
            ],
            "acceptance_criteria": ["创建购物车返回 201 OPEN", "数量为 0 返回 400 INVALID_QUANTITY"],
            "ambiguities": [],
        },
        {
            "id": "REQ-003", "kind": "functional", "title": "提交订单",
            "description": "登录用户提交订单，下单数量必须为正整数，成功返回 201 PAID",
            "priority": "P0",
            "rules": [
                {"id": "BR-004", "text": "POST /api/orders 正整数数量成功返回 201 和 order_id"},
                {"id": "BR-005", "text": "下单数量为负数或 0 必须返回 400 INVALID_QUANTITY"},
                {"id": "BR-006", "text": "商品不存在返回 404 PRODUCT_NOT_FOUND"},
            ],
            "acceptance_criteria": ["正整数下单返回 201", "负数数量返回 400 INVALID_QUANTITY"],
            "ambiguities": [],
        },
        {
            "id": "REQ-004", "kind": "functional", "title": "查询订单与越权保护",
            "description": "用户只能查询自己的订单，查询他人订单返回 403，不存在返回 404",
            "priority": "P0",
            "rules": [
                {"id": "BR-007", "text": "查询本人订单返回 200 和订单详情"},
                {"id": "BR-008", "text": "查询他人订单必须返回 403 FORBIDDEN"},
                {"id": "BR-009", "text": "查询不存在订单返回 404 ORDER_NOT_FOUND"},
            ],
            "acceptance_criteria": ["alice 查询自己的订单返回 200", "alice 查询 bob 的订单返回 403 FORBIDDEN"],
            "ambiguities": [],
        },
        {
            "id": "REQ-005", "kind": "functional", "title": "取消订单规则",
            "description": "PAID 可取消；SHIPPED 不可取消；CANCELLED 不可重复取消",
            "priority": "P0",
            "rules": [
                {"id": "BR-010", "text": "状态为 PAID 的本人订单可以取消，返回 200 且状态变为 CANCELLED"},
                {"id": "BR-011", "text": "状态为 SHIPPED 的已发货订单不允许取消，返回 409 ORDER_NOT_CANCELABLE"},
                {"id": "BR-012", "text": "状态为 CANCELLED 的订单不能重复取消，返回 409 ORDER_ALREADY_CANCELLED"},
                {"id": "BR-013", "text": "取消他人订单返回 403 FORBIDDEN"},
            ],
            "acceptance_criteria": ["取消 PAID 订单返回 200 CANCELLED", "取消 SHIPPED 订单返回 409 ORDER_NOT_CANCELABLE"],
            "ambiguities": [],
        },
        {
            "id": "REQ-006", "kind": "functional", "title": "认证保护",
            "description": "所有业务接口必须认证，缺少或无效令牌返回 401 UNAUTHORIZED",
            "priority": "P0",
            "rules": [
                {"id": "BR-014", "text": "未携带认证令牌访问受保护接口返回 401 UNAUTHORIZED"},
                {"id": "BR-015", "text": "无效令牌访问受保护接口返回 401 UNAUTHORIZED"},
            ],
            "acceptance_criteria": ["未认证查询/取消订单返回 401 UNAUTHORIZED"],
            "ambiguities": [],
        },
        {
            "id": "REQ-007", "kind": "functional", "title": "管理员权限",
            "description": "管理员接口仅管理员可访问，普通用户访问返回 403 FORBIDDEN",
            "priority": "P0",
            "rules": [
                {"id": "BR-016", "text": "admin 访问 GET /api/admin/users 返回 200 和用户列表"},
                {"id": "BR-017", "text": "普通用户访问 GET /api/admin/users 返回 403 FORBIDDEN"},
            ],
            "acceptance_criteria": ["admin 访问管理员接口返回 200", "alice 访问管理员接口返回 403"],
            "ambiguities": [],
        },
    ]
    return {
        "summary": "电商验收夹具的商品、购物车、订单、管理员与认证规则",
        "requirements": [*functional, *_offline_nfr_requirements(text)],
    }


def _annotate_offline_cases(cases: list[dict[str, Any]], context: dict[str, Any]) -> list[dict[str, Any]]:
    raw_requirements = context.get("requirements")
    if isinstance(raw_requirements, dict):
        req_items = raw_requirements.get("requirements") or []
    elif isinstance(raw_requirements, list):
        req_items = raw_requirements
    else:
        req_items = []
    nfrs = [r for r in req_items if isinstance(r, dict) and r.get("kind") == "non_functional"]

    def _match_nfr(*keywords: str) -> str | None:
        for req in nfrs:
            text = " ".join(
                [str(req.get("title") or ""), str(req.get("description") or "")]
                + [str(rule.get("text") or "") for rule in (req.get("rules") or []) if isinstance(rule, dict)]
                + [str(x) for x in (req.get("acceptance_criteria") or [])]
            ).lower()
            if any(keyword.lower() in text for keyword in keywords):
                return str(req.get("id") or "") or None
        return None

    nfr_error_fields = _match_nfr("错误响应", "error_code", "message", "错误字段")
    nfr_latency = _match_nfr("响应时间", "延迟", "latency", "毫秒", "ms", "秒")
    nfr_persistence = _match_nfr("持久化", "状态变更", "查询接口", "persistence")

    def _link(case: dict[str, Any], req_id: str | None) -> None:
        if req_id and req_id not in case["requirement_ids"]:
            case["requirement_ids"].append(req_id)

    for case in cases:
        expected = case.get("expected") or {}
        has_error_assertion = any(
            isinstance(a, dict) and a.get("path") == "$.error_code" for a in (expected.get("json_assertions") or [])
        )
        if has_error_assertion:
            _link(case, nfr_error_fields)
        if case["case_key"] in {"TC-003", "TC-008", "TC-A06", "TC-A10"}:
            _link(case, nfr_persistence)
    if nfr_latency:
        latency_case = next((c for c in cases if c["case_key"] in {"TC-003", "TC-A01"}), cases[0])
        _link(latency_case, nfr_latency)
        latency_case.setdefault("expected", {})["max_duration_ms"] = 1000
    return cases


def test_design_response(context: dict[str, Any]) -> dict[str, Any]:
    chunks = context.get("knowledge_chunks", [])

    def headers(token_key: str | None) -> dict[str, str]:
        return {"Authorization": f"Bearer {{{{token:{token_key}}}}}"} if token_key else {}

    raw_requirement_context = context.get("requirements")
    if isinstance(raw_requirement_context, dict):
        requirement_items = raw_requirement_context.get("requirements") or []
    elif isinstance(raw_requirement_context, list):
        requirement_items = raw_requirement_context
    else:
        requirement_items = []
    if any(
        isinstance(item, dict)
        and (item.get("id") == "REQ-007" or item.get("title") == "管理员权限")
        for item in requirement_items
    ):
        return {"test_cases": _annotate_offline_cases(_acceptance_test_cases(chunks), context)}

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
    preconditions = {
        "TC-001": "Mock Shop 已启动并完成夹具重置；alice 账号存在且密码正确",
        "TC-002": "Mock Shop 已启动并完成夹具重置；alice 账号存在",
        "TC-003": "alice 已通过登录获得有效令牌；订单 alice_cancelled 已存在",
        "TC-004": "alice 与 bob 均已初始化；订单 bob_paid 属于 bob",
        "TC-005": "alice 已获得有效令牌；订单夹具已加载",
        "TC-006": "alice 已获得有效令牌；订单 alice_shipped 状态为 SHIPPED",
        "TC-007": "alice 已获得有效令牌；订单 alice_cancelled 状态为 CANCELLED",
        "TC-008": "alice 已获得有效令牌；订单 alice_paid 状态为 PAID",
        "TC-009": "Mock Shop 已启动并完成夹具重置；请求不携带令牌",
        "TC-010": "alice 已获得有效令牌；订单 bob_paid 属于 bob 且状态为 PAID",
        "TC-011": "Mock Shop 已启动并完成夹具重置；请求携带无效令牌",
    }
    for case in cases:
        if not case.get("preconditions") and case["case_key"] in preconditions:
            case["preconditions"] = [preconditions[case["case_key"]]]

    raw_requirements = context.get("requirements")
    if isinstance(raw_requirements, dict):
        req_items = raw_requirements.get("requirements") or []
    elif isinstance(raw_requirements, list):
        req_items = raw_requirements
    else:
        req_items = []
    nfrs = [r for r in req_items if isinstance(r, dict) and r.get("kind") == "non_functional"]

    def _match_nfr(*keywords: str) -> str | None:
        for req in nfrs:
            text = " ".join(
                [str(req.get("title") or ""), str(req.get("description") or "")]
                + [str(rule.get("text") or "") for rule in (req.get("rules") or []) if isinstance(rule, dict)]
                + [str(x) for x in (req.get("acceptance_criteria") or [])]
            ).lower()
            if any(keyword.lower() in text for keyword in keywords):
                return str(req.get("id") or "") or None
        return None

    nfr_error_fields = _match_nfr("错误响应", "error_code", "message", "错误字段")
    nfr_latency = _match_nfr("响应时间", "延迟", "latency", "毫秒", "ms", "秒")
    nfr_persistence = _match_nfr("持久化", "状态变更", "查询接口", "persistence")

    def _link(case: dict[str, Any], req_id: str | None) -> None:
        if req_id and req_id not in case["requirement_ids"]:
            case["requirement_ids"].append(req_id)

    for case in cases:
        expected = case.get("expected") or {}
        has_error_assertion = any(
            isinstance(a, dict) and a.get("path") == "$.error_code" for a in (expected.get("json_assertions") or [])
        )
        if has_error_assertion:
            _link(case, nfr_error_fields)
        if case["case_key"] in {"TC-003", "TC-008"}:
            _link(case, nfr_persistence)
    if nfr_latency:
        latency_case = next((c for c in cases if c["case_key"] == "TC-003"), cases[0])
        _link(latency_case, nfr_latency)
        latency_case["expected"]["max_duration_ms"] = 1000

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
        request_method = str((case.get("request") or {}).get("method") or "").upper()
        request_path = (case.get("request") or {}).get("path", "")
        if request_path.startswith("/api/admin/"):
            title = "普通用户可访问管理员接口" if expected_status == 403 else "管理员接口权限校验异常"
            root_cause = "管理员接口未校验当前用户是否具备管理员角色"
            suggestion = "在处理请求前校验用户角色 role == admin，否则返回 403 FORBIDDEN"
            severity = "critical" if http_status == 200 else "high"
        elif expected_status == 401 and 200 <= int(http_status or 0) < 300:
            title = "未认证或无效令牌仍可访问受保护接口"
            root_cause = "受保护接口未严格校验认证令牌，缺失或无效令牌被当作有效身份处理"
            suggestion = "缺少或无效令牌时立即返回 401 UNAUTHORIZED，不得继续读取业务数据"
            severity = "critical"
        elif expected_status == 400 and "/api/orders" in request_path and error_code == "INVALID_QUANTITY":
            title = "下单接口允许非法数量"
            root_cause = "下单接口未校验 quantity 为正整数，允许负数或 0 创建订单"
            suggestion = "在创建订单前校验 quantity > 0，否则返回 400 INVALID_QUANTITY"
            severity = "high"
        elif expected_status == 403:
            title = "越权访问他人订单未被拒绝" if request_method == "GET" else "越权取消他人订单未被拒绝"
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


def business_response(context: dict[str, Any]) -> dict[str, Any]:
    from backend.agents.business import heuristic_business_analysis

    requirements = list(context.get("requirements") or [])
    target = context.get("target") or {}
    endpoints: list[dict[str, Any]] = []
    for op in target.get("operations") or []:
        raw = str(op.get("operation") or "")
        if " " not in raw:
            continue
        method, path = raw.split(" ", 1)
        endpoints.append(
            {
                "method": method.upper(),
                "path": path.strip(),
                "description": op.get("description") or "",
                "auth": op.get("auth") or "none",
                "request_body": op.get("request_body"),
                "query_params": op.get("query_params") or [],
                "response_schema": op.get("response_schema"),
                "errors": op.get("errors") or [],
                "idempotency_header": op.get("idempotency_header") or "",
            }
        )
    return heuristic_business_analysis({"requirements": requirements}, {"endpoints": endpoints}).model_dump()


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
    if node == "business_agent":
        return business_response(context)
    if node == "test_design_agent":
        return test_design_response(context)
    if node == "review_agent":
        return review_response(context)
    if node == "defect_analysis_agent":
        return defect_response(context)
    raise ValueError(f"offline stub has no response for node {node!r}")
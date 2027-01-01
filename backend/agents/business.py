"""Business scenario understanding agent and deterministic fallback.

Turns structured requirements + API contract into a business model:
entities, relations, rules with provenance/confidence, state transitions
(normal + illegal), actions mapped to API operations, and normal/exception
business scenarios linked back to requirements/rules/transitions.

The deterministic fallback is used when an LLM is unavailable or returns an
unusable payload, and also fills structural gaps (unmapped endpoints,
requirements/rules without a scenario) so coverage evidence stays meaningful.
"""
from __future__ import annotations

import re
from typing import Any

from backend.agents.llm import LLMClient
from backend.agents.prompts import load_prompt
from backend.schemas.business import (
    BusinessAction,
    BusinessAnalysis,
    BusinessEntity,
    BusinessRule,
    BusinessScenario,
    EntityRelation,
    ScenarioStep,
    StateTransition,
)

_ENTITY_LEXICON: list[tuple[str, list[str], list[str]]] = [
    ("Order", ["订单"], ["orders", "order"]),
    ("Cart", ["购物车"], ["cart", "carts"]),
    ("Product", ["商品"], ["products", "product"]),
    ("User", ["用户", "管理员", "账号"], ["users", "user", "admin", "login"]),
    ("Payment", ["支付", "付款"], ["payment", "payments", "pay"]),
]
_STATE_WORDS = ("状态", "已发货", "待发货", "已取消", "已支付", "取消", "发货", "支付", "PAID", "SHIPPED", "CANCELLED")
_AUTH_WORDS = ("权限", "认证", "未登录", "未认证", "未携带", "管理员", "普通用户", "只能", "越权", "无权", "401", "403", "forbidden", "unauthorized")
_VALIDATION_WORDS = ("正整数", "边界", "数量", "非法", "格式", "字段", "错误码", "error_code", "必须为正", "校验", "400", "422")
_NEGATIVE_WORDS = ("不能", "不可", "禁止", "不得", "拒绝", "失败", "非法", "未认证", "只能", "不允许", "should not", "must not")


def _req_id(req: dict[str, Any]) -> str:
    return str(req.get("id") or req.get("req_key") or "")


def _req_text(req: dict[str, Any]) -> str:
    parts = [str(req.get("title") or ""), str(req.get("description") or "")]
    parts.extend(str((r or {}).get("text") or "") for r in (req.get("rules") or []) if isinstance(r, dict))
    parts.extend(str(x) for x in (req.get("acceptance_criteria") or []))
    return " ".join(parts)


def _op(method: str, path: str) -> str:
    return f"{str(method or '').upper()} {str(path or '')}"


def _endpoint_tokens(ep: dict[str, Any]) -> list[str]:
    path = str(ep.get("path") or "")
    tokens: list[str] = []
    for part in re.split(r"[/{}]+", path):
        part = part.strip().lower()
        if not part or part in {"api", "v1", "v2", "v3"} or part.startswith("id") or part.endswith("_id"):
            continue
        tokens.append(part)
    return tokens


def _endpoint_hints(ep: dict[str, Any]) -> list[str]:
    hints: list[str] = []
    for token in _endpoint_tokens(ep):
        hints.append(token)
        for _name, zh, en in _ENTITY_LEXICON:
            if token in en:
                hints.extend(zh)
    return list(dict.fromkeys(hints))


def _entity_for_text(text: str, entities: list[BusinessEntity]) -> list[str]:
    matched: list[str] = []
    lower = text.lower()
    for ent in entities:
        name = ent.name.lower()
        zh_hits: list[str] = []
        for e_name, zh, en in _ENTITY_LEXICON:
            if e_name.lower() == name:
                zh_hits = zh
        if name in lower or any(word in text for word in zh_hits):
            matched.append(ent.id)
    return matched


def _classify_rule(text: str) -> str:
    if any(word in text for word in _AUTH_WORDS):
        return "authorization"
    if any(word in text for word in _STATE_WORDS) and any(word in text for word in ("状态", "发货", "取消", "支付", "PAID", "SHIPPED", "CANCELLED", "转换")):
        return "state_transition"
    if any(word in text for word in _VALIDATION_WORDS):
        return "validation"
    if any(word in text for word in ("耗时", "响应时间", "性能", "持久化", "响应必须", "响应格式", "错误")):
        return "constraint"
    return "business_rule"


def _requirement_action_matches(requirements: list[dict[str, Any]], endpoints: list[dict[str, Any]]) -> dict[str, list[str]]:
    mapping: dict[str, list[str]] = {}
    all_ops = [_op(ep.get("method", ""), ep.get("path", "")) for ep in endpoints]
    protected_ops = [_op(ep.get("method", ""), ep.get("path", "")) for ep in endpoints if str(ep.get("auth") or "none") not in {"none", ""}]
    for req in requirements:
        rid = _req_id(req)
        text = _req_text(req)
        lower = text.lower()
        ranked: list[tuple[int, str]] = []
        for ep in endpoints:
            op = _op(ep.get("method", ""), ep.get("path", ""))
            score = 0
            path_lower = str(ep.get("path") or "").lower()
            if path_lower and path_lower in lower:
                score += 8
            if f"{str(ep.get('method') or '').lower()} {path_lower}" in lower:
                score += 6
            for hint in _endpoint_hints(ep):
                if hint and hint in lower:
                    score += 2
            desc = str(ep.get("description") or "").lower()
            for term in re.findall(r"[\u4e00-\u9fff]{2,}", desc):
                if term in text:
                    score += 1
            if score > 0:
                ranked.append((score, op))
        ranked.sort(key=lambda x: (-x[0], x[1]))
        chosen = [op for _score, op in ranked[:3]]
        if not chosen and str(req.get("kind") or "functional") == "non_functional":
            if any(word in text for word in ("错误", "响应", "字段", "格式", "状态码")):
                chosen = protected_ops or all_ops
            elif any(word in text for word in ("耗时", "性能", "响应时间")):
                chosen = [op for op in all_ops if op.startswith("GET ")] or all_ops
            elif any(word in text for word in ("持久化", "查询", "落库", "保存")):
                chosen = [op for op in all_ops if op.startswith("GET ")] or all_ops
            else:
                chosen = all_ops
        mapping[rid] = chosen
    return mapping


def _entity_from_profile(requirements: list[dict[str, Any]], endpoints: list[dict[str, Any]]) -> list[BusinessEntity]:
    combined = " ".join(_req_text(req) for req in requirements)
    paths = " ".join(str(ep.get("path") or "") for ep in endpoints).lower()
    specs: list[tuple[str, str, list[str], str]] = []
    for name, zh, en in _ENTITY_LEXICON:
        found_text = any(word in combined for word in zh)
        found_path = any(token in paths.split("/") or token in re.split(r"[/{}]+", paths) for token in en)
        if not (found_text or found_path):
            continue
        if name == "User" and not (found_text or any(token in paths for token in ("users", "admin", "login"))):
            continue
        description = f"业务实体 {name}（{'/'.join(zh)}）"
        specs.append((name, description, zh, "requirements+api_contract"))
    if not specs:
        seen: set[str] = set()
        for ep in endpoints:
            for token in _endpoint_tokens(ep):
                if token in seen:
                    continue
                seen.add(token)
                name = token[:-1] if token.endswith("s") and len(token) > 3 else token
                name = name.replace("-", "_").capitalize()
                if not name or name in {"Cancel", "Login", "Reset"}:
                    continue
                specs.append((name, f"由接口路径 {ep.get('path')} 识别的业务实体", [token], "api_contract"))
                break
    entities: list[BusinessEntity] = []
    for idx, (name, desc, keywords, source_ref) in enumerate(specs[:8], start=1):
        attrs: list[str] = []
        for ep in endpoints:
            if not any(token in str(ep.get("path") or "").lower() or any(k in str(ep.get("description") or "") for k in keywords) for token in keywords):
                continue
            schema = ep.get("response_schema") if isinstance(ep.get("response_schema"), dict) else {}
            props: dict[str, Any] = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            for field_name, child in props.items():
                if child.get("type") == "array" and isinstance(child.get("items"), dict):
                    attrs.extend((child["items"].get("fields") or [])[:12])
                elif field_name not in {"items", "total", "token"}:
                    attrs.append(str(field_name))
        entities.append(
            BusinessEntity(
                id=f"ENT-{idx:03d}",
                name=name,
                description=desc,
                key_attributes=list(dict.fromkeys(attrs))[:12],
                source_ref=source_ref,
                confidence=0.8 if "requirements" in source_ref else 0.65,
            )
        )
    return entities


def _relations(entities: list[BusinessEntity]) -> list[EntityRelation]:
    by_name = {e.name.lower(): e.id for e in entities}

    def _rel(source: str, target: str, kind: str, desc: str) -> EntityRelation | None:
        if source.lower() not in by_name or target.lower() not in by_name:
            return None
        return EntityRelation(
            id="", source=by_name[source.lower()], target=by_name[target.lower()],
            kind=kind, description=desc, source_ref="inferred_from_requirements", confidence=0.75,
        )

    candidates = [
        _rel("User", "Order", "has_many", "用户可以拥有多个订单，订单归属用户"),
        _rel("User", "Cart", "has_many", "用户可以拥有多个购物车项"),
        _rel("Order", "Product", "references", "订单包含商品信息"),
        _rel("Cart", "Product", "references", "购物车项引用商品"),
    ]
    result = [r for r in candidates if r is not None]
    if not result and len(entities) >= 2:
        for target in entities[1:3]:
            result.append(
                EntityRelation(
                    id="", source=entities[0].id, target=target.id,
                    kind="association", description=f"{entities[0].name} 与 {target.name} 存在业务关联",
                    source_ref="inferred_from_contract", confidence=0.55,
                )
            )
    for idx, rel in enumerate(result, start=1):
        rel.id = f"REL-{idx:03d}"
    return result


def _rules(requirements: list[dict[str, Any]], entities: list[BusinessEntity], mapping: dict[str, list[str]]) -> list[BusinessRule]:
    rules: list[BusinessRule] = []
    counter = 1
    for req in requirements:
        rid = _req_id(req)
        req_rules = [r for r in (req.get("rules") or []) if isinstance(r, dict) and str(r.get("text") or "").strip()]
        if not req_rules:
            fallback = ""
            if req.get("acceptance_criteria"):
                fallback = str(req["acceptance_criteria"][0])
            if not fallback:
                fallback = str(req.get("description") or req.get("title") or "")
            req_rules = [{"id": "", "text": fallback}] if fallback.strip() else []
        for idx, item in enumerate(req_rules, start=1):
            statement = str(item.get("text") or "").strip()
            if not statement:
                continue
            kind = _classify_rule(statement)
            entity_ids = _entity_for_text(f"{statement} {req.get('title', '')}", entities)
            preconditions = ["测试目标已授权且服务可用"]
            if kind == "authorization":
                preconditions = ["准备未认证请求、普通用户与管理员身份凭证"]
            elif kind == "state_transition":
                preconditions = ["准备处于前置状态的业务资源与对应用户凭证"]
            elif kind == "validation":
                preconditions = ["准备有效认证信息与可构造边界/非法输入的请求数据"]
            postconditions = [f"满足约束：{statement[:160]}"]
            if req.get("acceptance_criteria"):
                postconditions = [str(x)[:160] for x in (req.get("acceptance_criteria") or [])[:2]]
            rules.append(
                BusinessRule(
                    id=f"BRULE-{counter:03d}",
                    statement=statement[:300],
                    kind=kind,
                    requirement_ids=[rid],
                    entity_ids=entity_ids,
                    preconditions=preconditions,
                    postconditions=postconditions,
                    source_ref=f"{rid}#rule{idx}",
                    provenance="requirement",
                    confidence=0.9 if req_rules and req.get("rules") else 0.75,
                    confirmed=False,
                )
            )
            counter += 1
    return rules


def _transitions(
    endpoints: list[dict[str, Any]],
    requirements: list[dict[str, Any]],
    rules: list[BusinessRule],
    mapping: dict[str, list[str]],
) -> list[StateTransition]:
    ops = {_op(ep.get("method", ""), ep.get("path", "")): ep for ep in endpoints}
    create_op = next((op for op in ops if op.startswith("POST ") and op.rstrip("/").endswith("/orders")), "")
    cancel_op = next((op for op in ops if op.startswith("POST ") and op.rstrip("/").endswith("/cancel")), "")
    transitions: list[StateTransition] = []
    if create_op or cancel_op:
        cancel_reqs = [rid for rid, req_ops in mapping.items() if cancel_op and cancel_op in req_ops]
        create_reqs = [rid for rid, req_ops in mapping.items() if create_op and create_op in req_ops]
        cancel_rules = [r.id for r in rules if "取消" in r.statement or "发货" in r.statement or r.kind == "state_transition"]
        create_rules = [r.id for r in rules if any(rid in r.requirement_ids for rid in create_reqs) and r.kind in {"validation", "business_rule", "constraint"}]
        if create_op:
            transitions.append(
                StateTransition(
                    id="TR-001", entity="Order", from_state="(new)", action="创建订单", to_state="PAID",
                    transition_kind="normal", guard="认证用户、商品存在且数量为正整数",
                    expected_outcome="201 创建成功，订单初始状态为 PAID",
                    api_operation=create_op, requirement_ids=create_reqs or [_req_id(r) for r in requirements[:1]],
                    rule_ids=create_rules[:4], source_ref=create_op, confidence=0.9,
                )
            )
        if cancel_op:
            base = len(transitions) + 1
            transitions.extend(
                [
                    StateTransition(
                        id=f"TR-{base:03d}", entity="Order", from_state="PAID", action="取消订单", to_state="CANCELLED",
                        transition_kind="normal", guard="订单归属当前用户且状态为 PAID", expected_outcome="200 状态变为 CANCELLED",
                        api_operation=cancel_op, requirement_ids=cancel_reqs, rule_ids=cancel_rules[:6],
                        source_ref=cancel_op, confidence=0.9,
                    ),
                    StateTransition(
                        id=f"TR-{base + 1:03d}", entity="Order", from_state="SHIPPED", action="取消已发货订单", to_state="CANCELLED",
                        transition_kind="illegal", guard="订单已发货，不允许取消", expected_outcome="409 ORDER_NOT_CANCELABLE，状态保持不变",
                        api_operation=cancel_op, requirement_ids=cancel_reqs, rule_ids=cancel_rules[:6],
                        source_ref=cancel_op, confidence=0.9,
                    ),
                    StateTransition(
                        id=f"TR-{base + 2:03d}", entity="Order", from_state="CANCELLED", action="重复取消订单", to_state="CANCELLED",
                        transition_kind="illegal", guard="订单已取消，不可重复取消", expected_outcome="409 ORDER_ALREADY_CANCELLED，状态保持不变",
                        api_operation=cancel_op, requirement_ids=cancel_reqs, rule_ids=cancel_rules[:6],
                        source_ref=cancel_op, confidence=0.85,
                    ),
                ]
            )
        return transitions

    # Generic fallback: derive state transitions from mutating operations and state-like rules.
    mutating = [op for op in ops if not op.startswith("GET ")]
    first_entity = "Entity"
    for op in mutating or list(ops):
        ep = ops[op]
        method, path = op.split(" ", 1)
        name = str(ep.get("description") or op)[:80]
        rule_ids = [
            r.id for r in rules
            if r.kind == "state_transition" and (op in mapping.get(r.requirement_ids[0] if r.requirement_ids else "", []) or not r.requirement_ids)
        ]
        req_ids = [rid for rid, req_ops in mapping.items() if op in req_ops]
        illegal = any(word in name for word in _NEGATIVE_WORDS) or "取消" in name and any("不能" in r.statement or "不可" in r.statement for r in rules)
        transitions.append(
            StateTransition(
                id=f"TR-{len(transitions) + 1:03d}", entity=first_entity, from_state="*", action=name,
                to_state="REJECTED" if illegal else "UPDATED", transition_kind="illegal" if illegal else "normal",
                guard="满足需求前置条件", expected_outcome=name, api_operation=op,
                requirement_ids=req_ids, rule_ids=rule_ids[:6], source_ref=op, confidence=0.6,
            )
        )
        if len(transitions) >= 6:
            break
    if not transitions and rules:
        transitions.append(
            StateTransition(
                id="TR-001", entity=first_entity, from_state="*", action="业务操作", to_state="UPDATED",
                transition_kind="normal", guard="满足业务规则", expected_outcome=rules[0].statement[:120],
                api_operation=next(iter(ops), ""), requirement_ids=rules[0].requirement_ids, rule_ids=[rules[0].id],
                source_ref=rules[0].source_ref, confidence=0.5,
            )
        )
    return transitions


def _scenario_kind_for_rule(rule: BusinessRule) -> str:
    statement = str(rule.statement or "").strip()
    # Multi-step/test-authoring constraints such as "must extract IDs from the
    # previous step" or "do not use unconfigured var:project_id" are positive
    # flow composition rules, not API rejection scenarios.
    if any(marker in statement for marker in ("steps.", "var:project_id", "var:task_id", "上一步", "引用格式")):
        return "normal"
    if (
        "401" in statement
        or any(
            word in statement
            for word in (
                "未登录", "未认证", "未授权", "缺少 Authorization", "缺少Authorization",
                "无效令牌", "token:invalid", "password:wrong", "错误密码", "密码错误",
            )
        )
    ):
        return "authentication"
    if "403" in statement or any(
        word in statement for word in ("无权", "越权", "非本人", "不能访问其他用户", "无法访问非本人", "不能访问非本人", "不能在用户")
    ):
        return "permission"
    if any(word in statement for word in ("正整数", "负数", "边界", "小于0", "< 0")):
        return "boundary"
    if re.search(
        r"(?:返回|returns?|HTTP)\s*(?:状态码\s*)?(?:为\s*)?(?:HTTP\s*)?4\d\d\b",
        statement,
        re.I,
    ) or any(
        word in statement
        for word in ("非法", "无效", "过短", "重复注册", "必填", "不存在", "不允许", "拒绝")
    ):
        return "exception"
    return "normal"


def _build_scenarios(
    requirements: list[dict[str, Any]],
    entities: list[BusinessEntity],
    rules: list[BusinessRule],
    transitions: list[StateTransition],
    endpoints: list[dict[str, Any]],
    mapping: dict[str, list[str]],
    source: str,
    start_index: int = 1,
) -> list[BusinessScenario]:
    all_ops = [_op(ep.get("method", ""), ep.get("path", "")) for ep in endpoints]
    protected = [_op(ep.get("method", ""), ep.get("path", "")) for ep in endpoints if str(ep.get("auth") or "none") not in {"none", ""}]
    by_req: dict[str, list[str]] = mapping
    entity_by_name = {e.name.lower(): e.id for e in entities}
    scenarios: list[BusinessScenario] = []
    counter = start_index

    def add(title: str, kind: str, req_ids: list[str], rule_ids: list[str], tr_ids: list[str], ops: list[str], pre: list[str], outcomes: list[str], confidence: float = 0.85) -> BusinessScenario:
        nonlocal counter
        clean_ops = [op for op in dict.fromkeys(ops) if op in all_ops]
        steps = [
            ScenarioStep(order=i + 1, action=title[:80], api_operation=op, expected_outcome=(outcomes[0] if outcomes else "满足预期"))
            for i, op in enumerate(clean_ops[:4])
        ] or [ScenarioStep(order=1, action=title[:80], api_operation="", expected_outcome=(outcomes[0] if outcomes else "满足预期"))]
        scenario = BusinessScenario(
            id=f"SC-{counter:03d}", title=title[:180], kind=kind,  # type: ignore[arg-type]
            description="; ".join(outcomes)[:300],
            requirement_ids=list(dict.fromkeys(req_ids)), rule_ids=list(dict.fromkeys(rule_ids)),
            transition_ids=list(dict.fromkeys(tr_ids)), api_operations=clean_ops,
            preconditions=pre[:4], steps=steps, expected_outcomes=outcomes[:4],
            source_ref=req_ids[0] if req_ids else "", source=source, confidence=confidence,
            confirmed=False,
        )
        counter += 1
        scenarios.append(scenario)
        return scenario

    # One normal scenario per functional requirement (or one constraint scenario per NFR).
    for req in requirements:
        rid = _req_id(req)
        title = str(req.get("title") or rid)
        req_rules = [r for r in rules if rid in r.requirement_ids]
        req_ops = by_req.get(rid, []) or all_ops[:2]
        outcomes = [str(x)[:140] for x in (req.get("acceptance_criteria") or [])[:2]] or [str(req.get("description") or title)[:140]]
        if str(req.get("kind") or "functional") == "non_functional":
            kind = "exception" if any(word in _req_text(req) for word in ("错误", "400", "异常", "拒绝")) else "normal"
            add(
                f"{title}（非功能约束）", kind, [rid], [r.id for r in req_rules], [], req_ops,
                ["测试目标已授权且服务可用"], outcomes, 0.8,
            )
        else:
            normal_rules = [r.id for r in req_rules if r.kind in {"business_rule", "constraint"}]
            add(
                f"{title}：正常业务路径", "normal", [rid], normal_rules, [], req_ops,
                ["测试目标已授权且服务可用", "准备满足需求前置条件的测试数据"], outcomes, 0.85,
            )

    # One scenario per rule, linked to relevant transition(s) when present.
    for rule in rules:
        req_ids = rule.requirement_ids or [_req_id(requirements[0])] if requirements else rule.requirement_ids
        ops = []
        for rid in req_ids:
            ops.extend(by_req.get(rid, []))
        if rule.kind == "authorization" and not ops:
            ops = protected or all_ops
        if not ops:
            ops = all_ops[:3]
        linked_tr = [tr.id for tr in transitions if rule.id in tr.rule_ids]
        kind = _scenario_kind_for_rule(rule)
        outcomes = rule.postconditions or [rule.statement[:160]]
        add(
            f"{rule.statement[:70]}", kind, req_ids, [rule.id], linked_tr, ops,
            rule.preconditions or ["测试目标已授权且服务可用"], outcomes,
            0.85 if rule.provenance == "requirement" else 0.7,
        )

    # Ensure every transition has at least one state-transition scenario.
    linked_transition_ids = {tid for sc in scenarios for tid in sc.transition_ids}
    for tr in transitions:
        if tr.id in linked_transition_ids:
            continue
        add(
            f"{tr.entity}：{tr.from_state} → {tr.to_state}（{tr.action}）", "state_transition",
            tr.requirement_ids, tr.rule_ids, [tr.id], [tr.api_operation] if tr.api_operation else all_ops[:2],
            [tr.guard or "准备满足前置状态的业务资源"], [tr.expected_outcome or tr.action], tr.confidence,
        )
    return scenarios


def heuristic_business_analysis(requirement_analysis: dict[str, Any], profile: dict[str, Any]) -> BusinessAnalysis:
    requirements = [r for r in (requirement_analysis.get("requirements") or []) if isinstance(r, dict)]
    endpoints = [
        ep for ep in (profile.get("endpoints") or [])
        if isinstance(ep, dict) and not ep.get("safe_mutating")
    ]
    mapping = _requirement_action_matches(requirements, endpoints)
    entities = _entity_from_profile(requirements, endpoints)
    relations = _relations(entities)
    rules = _rules(requirements, entities, mapping)
    transitions = _transitions(endpoints, requirements, rules, mapping)
    actions: list[BusinessAction] = []
    for idx, ep in enumerate(endpoints, start=1):
        op = _op(ep.get("method", ""), ep.get("path", ""))
        req_ids = [rid for rid, ops in mapping.items() if op in ops]
        rule_ids = [r.id for r in rules if any(rid in r.requirement_ids for rid in req_ids)]
        entity_name = ""
        lower = f"{op} {ep.get('description', '')}".lower()
        for ent in entities:
            if ent.name.lower() in lower or any(word in str(ep.get("description") or "") for e_name, zh, _en in _ENTITY_LEXICON if e_name.lower() == ent.name.lower() for word in zh):
                entity_name = ent.id
                break
        actions.append(
            BusinessAction(
                id=f"ACT-{idx:03d}", name=str(ep.get("description") or op)[:120],
                entity=entity_name, api_operation=op,
                description=str(ep.get("description") or "")[:240],
                requirement_ids=req_ids, rule_ids=rule_ids[:12],
                source_ref=op, confidence=0.9,
            )
        )
    scenarios = _build_scenarios(requirements, entities, rules, transitions, endpoints, mapping, source="deterministic")
    req_ids = {_req_id(r) for r in requirements}
    mapped_reqs = {rid for a in actions for rid in a.requirement_ids}
    unmapped = sorted(req_ids - mapped_reqs)
    gaps: list[str] = []
    if unmapped:
        gaps.append(f"存在未映射到 API 操作的需求：{', '.join(unmapped)}")
    covered_reqs = {rid for s in scenarios for rid in s.requirement_ids}
    missing_scenario = sorted(req_ids - covered_reqs)
    if missing_scenario:
        gaps.append(f"存在未覆盖业务场景的需求：{', '.join(missing_scenario)}")
    summary = (
        f"识别 {len(entities)} 个业务实体、{len(relations)} 条关系、{len(rules)} 条业务规则、"
        f"{len(transitions)} 个状态转换（含非法转换）、{len(actions)} 个业务动作、{len(scenarios)} 个业务场景。"
    )
    return BusinessAnalysis(
        summary=summary, entities=entities, relations=relations, rules=rules,
        transitions=transitions, actions=actions, scenarios=scenarios,
        unmapped_requirements=unmapped, gaps=gaps,
    )


def _new_id(prefix: str, used: set[str]) -> str:
    n = 1
    while True:
        candidate = f"{prefix}-{n:03d}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        n += 1


def _dedupe_ids(items: list[Any], prefix: str) -> None:
    used: set[str] = set()
    for item in items:
        current = str(getattr(item, "id", "") or "").strip()
        if not current or current in used:
            current = _new_id(prefix, used)
        else:
            used.add(current)
        item.id = current


def normalize_business_analysis(
    raw: BusinessAnalysis | dict[str, Any],
    requirement_analysis: dict[str, Any],
    profile: dict[str, Any],
) -> dict[str, Any]:
    """Validate LLM output and fill structural gaps deterministically."""
    requirements = [r for r in (requirement_analysis.get("requirements") or []) if isinstance(r, dict)]
    req_ids = {_req_id(r) for r in requirements}
    endpoints = [ep for ep in (profile.get("endpoints") or []) if isinstance(ep, dict) and not ep.get("safe_mutating")]
    ops_map = {_op(ep.get("method", ""), ep.get("path", "")).upper(): _op(ep.get("method", ""), ep.get("path", "")) for ep in endpoints}
    heuristic = heuristic_business_analysis(requirement_analysis, profile)

    try:
        analysis = raw if isinstance(raw, BusinessAnalysis) else BusinessAnalysis.model_validate(raw or {})
    except Exception:  # noqa: BLE001 - malformed LLM payload falls back to deterministic model
        analysis = heuristic

    # Entities / relations.
    _dedupe_ids(analysis.entities, "ENT")
    if not analysis.entities:
        analysis.entities = heuristic.entities
    existing_entity_names = {e.name.lower() for e in analysis.entities}
    for ent in heuristic.entities:
        if ent.name.lower() not in existing_entity_names:
            analysis.entities.append(ent.model_copy(update={"id": ""}))
            existing_entity_names.add(ent.name.lower())
    _dedupe_ids(analysis.entities, "ENT")
    _dedupe_ids(analysis.relations, "REL")
    if not analysis.relations:
        analysis.relations = heuristic.relations

    # Actions: keep only contract-grounded operations, ensure every endpoint is mapped.
    clean_actions: list[BusinessAction] = []
    seen_ops: set[str] = set()
    for action in analysis.actions:
        canonical = ops_map.get(str(action.api_operation or "").strip().upper())
        if not canonical or canonical.upper() in seen_ops:
            continue
        action.api_operation = canonical
        action.requirement_ids = [rid for rid in action.requirement_ids if rid in req_ids]
        seen_ops.add(canonical.upper())
        clean_actions.append(action)
    for h_action in heuristic.actions:
        if h_action.api_operation.upper() not in seen_ops:
            clean_actions.append(h_action)
            seen_ops.add(h_action.api_operation.upper())
    analysis.actions = clean_actions
    _dedupe_ids(analysis.actions, "ACT")

    # Rules: must reference known requirements; ensure every requirement has >=1 rule.
    clean_rules: list[BusinessRule] = []
    for rule in analysis.rules:
        rule.requirement_ids = [rid for rid in rule.requirement_ids if rid in req_ids]
        rule.confirmed = False
        rule.confirmed_at = None
        rule.confirmed_by = ""
        if not rule.statement.strip():
            continue
        clean_rules.append(rule)
    if not clean_rules:
        clean_rules = heuristic.rules
    covered_rule_reqs = {rid for rule in clean_rules for rid in rule.requirement_ids}
    for req in requirements:
        rid = _req_id(req)
        if rid not in covered_rule_reqs:
            clean_rules.extend([r for r in heuristic.rules if rid in r.requirement_ids])
    analysis.rules = clean_rules
    _dedupe_ids(analysis.rules, "BRULE")
    rule_ids = {r.id for r in analysis.rules}
    for rule in analysis.rules:
        rule.entity_ids = [eid for eid in rule.entity_ids if eid in {e.id for e in analysis.entities}]

    # Transitions: canonicalize api operation and references; guarantee a state model exists.
    clean_transitions: list[StateTransition] = []
    for tr in analysis.transitions:
        canonical = ops_map.get(str(tr.api_operation or "").strip().upper())
        if canonical:
            tr.api_operation = canonical
        tr.requirement_ids = [rid for rid in tr.requirement_ids if rid in req_ids]
        tr.rule_ids = [rid for rid in tr.rule_ids if rid in rule_ids]
        tr.confirmed = False
        tr.confirmed_at = None
        tr.confirmed_by = ""
        if tr.from_state or tr.to_state or tr.action:
            clean_transitions.append(tr)
    if not clean_transitions:
        clean_transitions = heuristic.transitions
    analysis.transitions = clean_transitions
    _dedupe_ids(analysis.transitions, "TR")
    transition_ids = {t.id for t in analysis.transitions}

    # Actions get rule links based on overlapping requirements.
    for action in analysis.actions:
        related = [r.id for r in analysis.rules if set(r.requirement_ids) & set(action.requirement_ids)]
        for rid in related:
            if rid not in action.rule_ids:
                action.rule_ids.append(rid)
        action.rule_ids = [rid for rid in action.rule_ids if rid in rule_ids]

    # Clean LLM scenarios first, then deterministically add any missing structure coverage.
    clean_scenarios: list[BusinessScenario] = []
    for sc in analysis.scenarios:
        sc.requirement_ids = [rid for rid in sc.requirement_ids if rid in req_ids]
        sc.rule_ids = [rid for rid in sc.rule_ids if rid in rule_ids]
        sc.transition_ids = [tid for tid in sc.transition_ids if tid in transition_ids]
        sc.api_operations = [ops_map[op.strip().upper()] for op in sc.api_operations if op.strip().upper() in ops_map]
        sc.confirmed = False
        sc.confirmed_at = None
        sc.confirmed_by = ""
        clean_scenarios.append(sc)
    analysis.scenarios = clean_scenarios
    _dedupe_ids(analysis.scenarios, "SC")
    max_index = len(analysis.scenarios) + 1
    if not analysis.scenarios:
        # Build scenarios for the existing (possibly LLM-authored) rules/transitions rather than heuristic IDs.
        mapping: dict[str, list[str]] = {_req_id(r): [a.api_operation for a in analysis.actions if _req_id(r) in a.requirement_ids] for r in requirements}
        analysis.scenarios = _build_scenarios(
            requirements, analysis.entities, analysis.rules, analysis.transitions, endpoints, mapping,
            source="deterministic", start_index=1,
        )
        max_index = len(analysis.scenarios) + 1
    else:
        existing_scenario_ids = {s.id for s in analysis.scenarios}
        covered_req = {rid for s in analysis.scenarios for rid in s.requirement_ids}
        covered_rule = {rid for s in analysis.scenarios for rid in s.rule_ids}
        covered_tr = {tid for s in analysis.scenarios for tid in s.transition_ids}
        mapping = {_req_id(r): [a.api_operation for a in analysis.actions if _req_id(r) in a.requirement_ids] for r in requirements}
        extras: list[BusinessScenario] = []
        # generate candidates using existing objects, then append only those that fill a gap
        candidates = _build_scenarios(
            requirements, analysis.entities, analysis.rules, analysis.transitions, endpoints, mapping,
            source="deterministic", start_index=max_index,
        )
        next_index = max_index + len(candidates) + 5
        for cand in candidates:
            need = (
                any(rid not in covered_req for rid in cand.requirement_ids)
                or any(rid not in covered_rule for rid in cand.rule_ids)
                or any(tid not in covered_tr for tid in cand.transition_ids)
            )
            if not need:
                continue
            if cand.rule_ids and all(rid in covered_rule for rid in cand.rule_ids) and any(rid in covered_req for rid in cand.requirement_ids) and not cand.transition_ids:
                continue
            cand.id = ""
            extras.append(cand)
            covered_req.update(cand.requirement_ids)
            covered_rule.update(cand.rule_ids)
            covered_tr.update(cand.transition_ids)
        if extras:
            _dedupe_ids(analysis.scenarios + extras, "SC")
            analysis.scenarios.extend(extras)
        # Hard guarantee: no requirement/rule/transition left without a scenario.
        covered_req = {rid for s in analysis.scenarios for rid in s.requirement_ids}
        covered_rule = {rid for s in analysis.scenarios for rid in s.rule_ids}
        covered_tr = {tid for s in analysis.scenarios for tid in s.transition_ids}
        all_ops = [_op(ep.get("method", ""), ep.get("path", "")) for ep in endpoints]
        for tr in analysis.transitions:
            if tr.id in covered_tr:
                continue
            analysis.scenarios.append(
                BusinessScenario(
                    id=f"SC-{max_index:03d}", title=f"{tr.entity}：{tr.from_state} → {tr.to_state}（{tr.action}）",
                    kind="state_transition", requirement_ids=tr.requirement_ids, rule_ids=tr.rule_ids,
                    transition_ids=[tr.id], api_operations=[tr.api_operation] if tr.api_operation else all_ops[:2],
                    preconditions=[tr.guard or "准备满足前置状态的业务资源"], expected_outcomes=[tr.expected_outcome or tr.action],
                    source="deterministic", confidence=0.8,
                )
            )
            max_index += 1
        for rule in analysis.rules:
            if rule.id in covered_rule:
                continue
            ops = [a.api_operation for a in analysis.actions if set(a.requirement_ids) & set(rule.requirement_ids)] or all_ops[:3]
            analysis.scenarios.append(
                BusinessScenario(
                    id=f"SC-{max_index:03d}", title=rule.statement[:90], kind=_scenario_kind_for_rule(rule),
                    requirement_ids=rule.requirement_ids, rule_ids=[rule.id],
                    transition_ids=[t.id for t in analysis.transitions if rule.id in t.rule_ids],
                    api_operations=ops, preconditions=rule.preconditions or ["测试目标已授权且服务可用"],
                    expected_outcomes=rule.postconditions or [rule.statement[:160]],
                    source="deterministic", confidence=0.8,
                )
            )
            max_index += 1
        for req in requirements:
            rid = _req_id(req)
            if rid in covered_req:
                continue
            ops = mapping.get(rid) or all_ops[:2]
            analysis.scenarios.append(
                BusinessScenario(
                    id=f"SC-{max_index:03d}", title=f"{req.get('title') or rid}：业务场景",
                    kind="normal", requirement_ids=[rid],
                    rule_ids=[r.id for r in analysis.rules if rid in r.requirement_ids],
                    api_operations=ops, preconditions=["测试目标已授权且服务可用"],
                    expected_outcomes=[str(x)[:140] for x in (req.get("acceptance_criteria") or [])[:2]] or [str(req.get("description") or req.get("title") or "")[:140]],
                    source="deterministic", confidence=0.8,
                )
            )
            max_index += 1
        _dedupe_ids(analysis.scenarios, "SC")
        _ = existing_scenario_ids

    # Final references, gaps and summary.
    req_action_map = {rid: [a.api_operation for a in analysis.actions if rid in a.requirement_ids] for rid in req_ids}
    unmapped = sorted(rid for rid in req_ids if not req_action_map.get(rid))
    scenario_reqs = {rid for s in analysis.scenarios for rid in s.requirement_ids}
    missing_scenario = sorted(req_ids - scenario_reqs)
    gaps = list(analysis.gaps or [])
    if unmapped:
        gap = f"存在未映射到 API 操作的需求：{', '.join(unmapped)}"
        if gap not in gaps:
            gaps.append(gap)
    if missing_scenario:
        gap = f"存在未覆盖业务场景的需求：{', '.join(missing_scenario)}"
        if gap not in gaps:
            gaps.append(gap)
    analysis.unmapped_requirements = unmapped
    analysis.gaps = gaps[:30]
    analysis.summary = (
        f"识别 {len(analysis.entities)} 个业务实体、{len(analysis.relations)} 条关系、{len(analysis.rules)} 条业务规则、"
        f"{len(analysis.transitions)} 个状态转换、{len(analysis.actions)} 个业务动作、{len(analysis.scenarios)} 个业务场景。"
    )
    return analysis.model_dump()


def analyze_business(
    llm: LLMClient,
    requirement_analysis: dict[str, Any],
    profile: dict[str, Any],
) -> Any:
    """Call the Business Understanding Agent; caller normalizes/falls back on failure."""
    requirements = [
        {
            "id": _req_id(r), "title": r.get("title"), "description": str(r.get("description") or "")[:500],
            "kind": r.get("kind") or "functional",
            "rules": [{"text": str((x or {}).get("text") or "")[:260]} for x in (r.get("rules") or []) if isinstance(x, dict)][:8],
            "acceptance_criteria": [str(x)[:220] for x in (r.get("acceptance_criteria") or [])[:5]],
        }
        for r in (requirement_analysis.get("requirements") or []) if isinstance(r, dict)
    ]
    endpoints = []
    for ep in (profile.get("endpoints") or []):
        if not isinstance(ep, dict) or ep.get("safe_mutating"):
            continue
        endpoints.append(
            {
                "operation": _op(ep.get("method", ""), ep.get("path", "")),
                "description": str(ep.get("description") or "")[:220],
                "auth": ep.get("auth") or "none",
                "request_body": ep.get("request_body"),
                "query_params": ep.get("query_params") or [],
                "response_schema": ep.get("response_schema"),
                "errors": ep.get("errors") or [],
                "idempotency_header": ep.get("idempotency_header") or "",
            }
        )
    context = {
        "target": {"key": profile.get("key"), "name": profile.get("name"), "operations": endpoints[:30]},
        "requirements": requirements,
    }
    return llm.structured(
        node="business_agent",
        schema_cls=BusinessAnalysis,
        system_prompt=load_prompt("business_v1.md"),
        prompt_name="business_v1.md",
        context=context,
        num_predict=3400,
    )


def attach_scenarios_to_cases(cases: list[dict[str, Any]], business_analysis: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Attach business scenario links to cases that omitted them, using deterministic matching."""
    if not isinstance(business_analysis, dict):
        return cases
    scenarios = [s for s in (business_analysis.get("scenarios") or []) if isinstance(s, dict) and s.get("id")]
    if not scenarios:
        return cases
    known_ids = {str(s["id"]) for s in scenarios}
    kind_to_categories = {
        "authentication": {"auth", "security"},
        "permission": {"permission", "security"},
        "boundary": {"boundary", "negative"},
        "exception": {"negative"},
        "state_transition": {"positive", "negative", "boundary"},
        "normal": {"positive"},
        "security": {"security", "auth", "permission"},
    }
    for case in cases:
        existing = [str(sid) for sid in (case.get("business_scenario_ids") or []) if str(sid) in known_ids]
        if existing:
            case["business_scenario_ids"] = existing
            continue
        req_ids = {str(r) for r in (case.get("requirement_ids") or [])}
        request = case.get("request") or {}
        op = _op(request.get("method", ""), request.get("path", ""))
        category = str(case.get("category") or "positive")
        expected_status = int(((case.get("expected") or {}).get("status_code")) or 0)
        scored: list[tuple[int, str]] = []
        for sc in scenarios:
            score = 0
            sc_reqs = {str(r) for r in (sc.get("requirement_ids") or [])}
            sc_ops = {str(x).upper() for x in (sc.get("api_operations") or [])}
            if req_ids & sc_reqs:
                score += 2
            if op.upper() in sc_ops:
                score += 3
            sc_kind = str(sc.get("kind") or "normal")
            if category in kind_to_categories.get(sc_kind, set()):
                score += 1
            if expected_status >= 400 and sc_kind in {"exception", "permission", "authentication", "state_transition"}:
                score += 1
            if expected_status < 400 and sc_kind == "normal":
                score += 1
            if score >= 3:
                scored.append((score, str(sc["id"])))
        scored.sort(key=lambda item: (-item[0], item[1]))
        case["business_scenario_ids"] = [sid for _score, sid in scored[:3]]
    return cases
"""Read-only analytics & observability projections for the product console."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select

from backend.config import Settings, get_settings
from backend.database.models import (
    DefectRecord,
    Execution,
    KbChunk,
    KbDocument,
    Requirement,
    Task,
    TaskEvent,
    TestCaseRecord,
)
from backend.database.session import session_scope
from backend.executor.assertions import evaluate_assertions  # noqa: F401 - re-exported evaluator contract
from backend.rag.embedding import EmbeddingClient
from backend.services.tasks import _stats, serialize_task
from backend.targets import get_adapter, list_adapters
from backend.llm import ModelRegistry, describe_models
from backend.services.targets import list_targets

AGENT_CATALOG: list[dict[str, Any]] = [
    {
        "id": "supervisor_gate", "name": "Supervisor", "kind": "agent", "role": "编排与门禁",
        "responsibility": "阶段路由、修复预算、覆盖率与质量门禁，记录可审计的 supervisor_decision 事件",
        "inputs": ["validation", "review", "execution metrics"], "outputs": ["route decision", "retry budget"],
    },
    {
        "id": "requirement_agent", "name": "Requirement Analyst", "kind": "agent", "role": "需求分析",
        "responsibility": "按 Markdown 分块抽取可测需求、业务规则、优先级与歧义（小模型 map-reduce）",
        "inputs": ["requirement_text"], "outputs": ["RequirementAnalysis", "requirements table"],
    },
    {
        "id": "knowledge_agent", "name": "Knowledge Agent", "kind": "agent", "role": "Agentic RAG",
        "responsibility": "规划检索查询 → 混合检索（词法+向量）→ 证据充分性评分 → 生成追问查询迭代补检",
        "inputs": ["requirements", "knowledge_base"], "outputs": ["evidence_by_requirement", "citations"],
    },
    {
        "id": "business_analysis_agent", "name": "Business Analyst", "kind": "agent", "role": "业务理解",
        "responsibility": "抽取业务实体、关系、带来源与置信度的规则、正常/非法状态转换、动作到 API 映射及正常/异常业务场景",
        "inputs": ["requirements", "api contract"], "outputs": ["BusinessAnalysis"],
    },
    {
        "id": "test_design_agent", "name": "Test Designer", "kind": "agent", "role": "测试用例设计",
        "responsibility": "逐需求生成可执行 API 用例，严格绑定目标接口目录、鉴权头与夹具占位符",
        "inputs": ["requirement", "evidence", "target catalogue", "fixtures"], "outputs": ["TestCaseList"],
    },
    {
        "id": "review_agent", "name": "Test Reviewer", "kind": "agent", "role": "用例评审",
        "responsibility": "评审覆盖度、接口合法性、断言有效性与重复/风险，输出 verdict、score 与缺口",
        "inputs": ["requirements", "cases", "coverage"], "outputs": ["ReviewResult"],
    },
    {
        "id": "api_discovery_agent", "name": "API Discovery", "kind": "agent", "role": "目标分析",
        "responsibility": "解析 Swagger/OpenAPI 与目标适配器接口目录，核对白名单操作并输出目标画像",
        "inputs": ["target_key", "swagger.json"], "outputs": ["TargetProfile", "discovery_summary"],
    },
    {
        "id": "defect_analysis_agent", "name": "Defect Analyst", "kind": "agent", "role": "缺陷分析",
        "responsibility": "对比预期/实际响应与规则证据，分类 product_defect / test_case_issue / env_issue 并定级",
        "inputs": ["case", "execution", "requirements", "evidence"], "outputs": ["Defect"],
    },
    {
        "id": "report_generator", "name": "Report Agent", "kind": "tool", "role": "报告生成",
        "responsibility": "使用确定性模板汇总需求覆盖、用例结果、缺陷与时间线，保证数字与事实一致",
        "inputs": ["task artefacts"], "outputs": ["report.md", "report.html"],
    },
    {
        "id": "post_validate", "name": "Guardrail Validator", "kind": "tool", "role": "确定性护栏",
        "responsibility": "校验接口方法/路径、占位符白名单、断言路径、重复编号并归一化鉴权头",
        "inputs": ["raw cases"], "outputs": ["valid cases", "rejected reasons"],
    },
    {
        "id": "execute_tests", "name": "Pytest Executor", "kind": "tool", "role": "执行引擎",
        "responsibility": "目标适配器准备真实夹具、解析占位符、子进程 pytest 执行并采集 HTTP 观测",
        "inputs": ["approved cases", "target adapter"], "outputs": ["Execution observations"],
    },
]

_NODE_CATALOG: list[dict[str, str]] = [
    {"id": "load_context", "name": "Context Loader", "kind": "tool", "role": "上下文加载",
     "description": "加载任务、目标适配器配置并刷新知识库索引"},
    {"id": "api_discovery_agent", "name": "API Discovery", "kind": "agent", "role": "接口发现",
     "description": "解析 Swagger/OpenAPI 并核对目标接口目录与白名单"},
    {"id": "requirement_agent", "name": "Requirement Analyst", "kind": "agent", "role": "需求分析",
     "description": "分块抽取需求、规则、优先级与验收标准"},
    {"id": "knowledge_agent", "name": "Knowledge Agent", "kind": "agent", "role": "Agentic RAG",
     "description": "规划检索、混合召回、证据评分与追问补检"},
    {"id": "business_analysis_agent", "name": "Business Analyst", "kind": "agent", "role": "业务理解",
     "description": "抽取实体、业务规则、状态机与正常/异常业务场景并映射 API"},
    {"id": "test_design_agent", "name": "Test Designer", "kind": "agent", "role": "用例设计",
     "description": "按需求生成严格可执行的 API 测试用例"},
    {"id": "post_validate", "name": "Guardrail Validator", "kind": "tool", "role": "后置校验",
     "description": "接口、占位符、断言白名单校验与反馈修复"},
    {"id": "review_agent", "name": "Test Reviewer", "kind": "agent", "role": "用例评审",
     "description": "覆盖度、可执行性与风险评审"},
    {"id": "supervisor_gate", "name": "Supervisor", "kind": "agent", "role": "工作流门禁",
     "description": "路由决策、修复预算与质量门禁"},
    {"id": "human_review", "name": "Human Approval", "kind": "gate", "role": "人工审批",
     "description": "审核、裁剪或驳回用例集"},
    {"id": "execute_tests", "name": "Pytest Executor", "kind": "tool", "role": "测试执行",
     "description": "准备夹具、解析占位符、执行套件并采集观测"},
    {"id": "defect_analysis_agent", "name": "Defect Analyst", "kind": "agent", "role": "缺陷分析",
     "description": "结合证据与规则进行缺陷分类、定级与建议"},
    {"id": "report_generator", "name": "Report Agent", "kind": "tool", "role": "报告生成",
     "description": "确定性生成 Markdown/HTML 质量报告"},
]

_NODE_ORDER = [n["id"] for n in _NODE_CATALOG]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def get_overview(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    with session_scope() as session:
        tasks = session.scalars(select(Task).order_by(Task.created_at.desc())).all()
        total_tasks = len(tasks)
        status_counts: dict[str, int] = defaultdict(int)
        for task in tasks:
            status_counts[task.status] += 1

        total_cases = session.scalar(select(func.count()).select_from(TestCaseRecord)) or 0
        exec_rows = session.execute(select(Execution.status, func.count()).group_by(Execution.status)).all()
        exec_counts = {status: int(count) for status, count in exec_rows}
        executed = sum(exec_counts.values())
        passed = exec_counts.get("passed", 0)
        failed = exec_counts.get("failed", 0)
        errors = exec_counts.get("error", 0)
        defect_total = session.scalar(select(func.count()).select_from(DefectRecord)) or 0
        severity_rows = session.execute(select(DefectRecord.severity, func.count()).group_by(DefectRecord.severity)).all()
        severity_counts = {sev: int(count) for sev, count in severity_rows}
        category_rows = session.execute(select(DefectRecord.category, func.count()).group_by(DefectRecord.category)).all()
        category_counts = {cat: int(count) for cat, count in category_rows}

        req_total = session.scalar(select(func.count()).select_from(Requirement)) or 0
        req_by_task: dict[str, set[str]] = defaultdict(set)
        for task_id, req_key in session.execute(select(Requirement.task_id, Requirement.req_key)).all():
            req_by_task[task_id].add(req_key)
        covered_by_task: dict[str, set[str]] = defaultdict(set)
        for task_id, req_ids in session.execute(select(TestCaseRecord.task_id, TestCaseRecord.requirement_ids_json)).all():
            for rid in req_ids or []:
                covered_by_task[task_id].add(rid)
        # Only completed/executed tasks contribute to coverage rate as well (all tasks shown separately).
        covered_total = sum(len(req_by_task[t] & covered_by_task[t]) for t in req_by_task)
        coverage_rate = round(covered_total / req_total, 4) if req_total else 0.0

        # Daily execution trend for the last 7 days (UTC date buckets).
        today = datetime.now(timezone.utc).date()
        days = [today - timedelta(days=i) for i in range(6, -1, -1)]
        trend_map = {d.isoformat(): {"date": d.strftime("%m-%d"), "passed": 0, "failed": 0, "error": 0, "defects": 0, "tasks": 0} for d in days}
        for task in tasks:
            created = task.created_at.date().isoformat() if task.created_at else None
            if created in trend_map:
                trend_map[created]["tasks"] += 1
        for created_at, status in session.execute(select(Execution.created_at, Execution.status)).all():
            day = created_at.date().isoformat() if created_at else None
            if day in trend_map and status in {"passed", "failed", "error"}:
                trend_map[day][status] += 1
        for created_at in session.execute(select(DefectRecord.created_at)).all():
            dt = created_at[0]
            day = dt.date().isoformat() if dt else None
            if day in trend_map:
                trend_map[day]["defects"] += 1
        trend = list(trend_map.values())

        recent_runs = []
        total_duration_ms = 0.0
        for task in tasks[:8]:
            stats = _stats(session, task.id)
            created = task.created_at
            finished = task.finished_at
            duration_ms = (finished - created).total_seconds() * 1000 if created and finished else None
            if duration_ms:
                total_duration_ms += duration_ms
            try:
                target_key = getattr(task, "target_key", None) or ""
                target_name = get_adapter(target_key).name if target_key else "未指定目标"
            except Exception:  # noqa: BLE001
                target_name = getattr(task, "target_key", None) or "未指定目标"
            recent_runs.append(
                {
                    "id": task.id,
                    "title": task.title,
                    "status": task.status,
                    "current_node": task.current_node,
                    "target_key": getattr(task, "target_key", None) or "",
                    "target_name": target_name,
                    "model_name": getattr(task, "model_name", None) or settings.model_name,
                    "created_at": _iso(created),
                    "finished_at": _iso(finished),
                    "duration_ms": round(duration_ms, 1) if duration_ms else None,
                    "token_in": task.token_in or 0,
                    "token_out": task.token_out or 0,
                    "stats": stats,
                }
            )

        # Agent-level observability from task events.
        llm_events = session.scalars(select(TaskEvent).where(TaskEvent.event_type == "llm_call")).all()
        node_events = session.scalars(select(TaskEvent).where(TaskEvent.event_type.in_(["node_end", "error", "tool_call"]))).all()
        agent_stats_map: dict[str, dict[str, Any]] = {}
        for node in _NODE_ORDER:
            agent_stats_map[node] = {
                "node": node, "calls": 0, "failures": 0, "tokens_in": 0, "tokens_out": 0,
                "latency_ms": 0.0, "invocations": 0, "errors": 0,
            }
        for ev in llm_events:
            payload = ev.payload_json or {}
            entry = agent_stats_map.setdefault(ev.node, {"node": ev.node, "calls": 0, "failures": 0, "tokens_in": 0, "tokens_out": 0, "latency_ms": 0.0, "invocations": 0, "errors": 0})
            entry["calls"] += 1
            entry["failures"] += 0 if payload.get("ok") else 1
            entry["tokens_in"] += int(payload.get("tokens_in") or 0)
            entry["tokens_out"] += int(payload.get("tokens_out") or 0)
            entry["latency_ms"] += float(payload.get("latency_ms") or ev.duration_ms or 0)
        for ev in node_events:
            entry = agent_stats_map.setdefault(ev.node, {"node": ev.node, "calls": 0, "failures": 0, "tokens_in": 0, "tokens_out": 0, "latency_ms": 0.0, "invocations": 0, "errors": 0})
            if ev.event_type == "node_end":
                entry["invocations"] += 1
            elif ev.event_type == "error":
                entry["errors"] += 1
        agent_stats = sorted(agent_stats_map.values(), key=lambda x: (-x["calls"], -x["invocations"], x["node"]))

        duration_values = [r["duration_ms"] for r in recent_runs if r["duration_ms"]]
        model_events = [e.payload_json or {} for e in llm_events if (e.payload_json or {}).get("mode") != "offline"]
        modes = sorted({str(p.get("mode")) for p in model_events if p.get("mode")}) or ([settings.effective_llm_mode] if total_tasks == 0 else [settings.effective_llm_mode])

        kb_docs = session.scalar(select(func.count()).select_from(KbDocument)) or 0
        kb_chunks = session.scalar(select(func.count()).select_from(KbChunk)) or 0

    default_model = ModelRegistry(settings).resolve("default")
    default_public = default_model.public()
    return {
        "generated_at": _iso(datetime.now(timezone.utc)),
        "kpis": {
            "total_tasks": total_tasks,
            "completed_tasks": status_counts.get("completed", 0),
            "waiting_review": status_counts.get("waiting_review", 0),
            "running_tasks": status_counts.get("running", 0),
            "failed_tasks": status_counts.get("failed", 0),
            "total_cases": int(total_cases),
            "executed": int(executed),
            "passed": int(passed),
            "failed": int(failed),
            "error": int(errors),
            "defects": int(defect_total),
            "pass_rate": round(passed / executed, 4) if executed else 0.0,
            "requirement_total": int(req_total),
            "requirement_covered": int(covered_total),
            "requirement_coverage": coverage_rate,
            "avg_duration_ms": round(sum(duration_values) / len(duration_values), 1) if duration_values else 0.0,
            "total_tokens": sum((t.token_in or 0) + (t.token_out or 0) for t in tasks),
        },
        "status_distribution": {
            "passed": int(passed), "failed": int(failed), "error": int(errors),
            "pending": max(0, int(total_cases) - int(executed)),
        },
        "severity_distribution": {"critical": severity_counts.get("critical", 0), "high": severity_counts.get("high", 0), "medium": severity_counts.get("medium", 0), "low": severity_counts.get("low", 0)},
        "defect_categories": category_counts,
        "task_status": dict(status_counts),
        "trend": trend,
        "recent_runs": recent_runs,
        "agent_stats": agent_stats,
        "runtime": {
            "llm_mode": settings.llm_mode,
            "llm_provider": default_model.provider,
            "model": default_model.model,
            "llm_configured": bool(default_public.get("configured")),
            "observed_modes": modes,
            "embedding_provider": settings.embedding_provider,
            "embedding_dim": settings.embedding_dim,
            "vector_backend": settings.vector_backend,
            "knowledge_documents": int(kb_docs),
            "knowledge_chunks": int(kb_chunks),
            "max_repair": settings.max_repair,
        },
    }


def get_task_graph(task_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            raise ValueError(f"task {task_id} not found")
        events = session.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id).order_by(TaskEvent.seq)).all()
        stats = _stats(session, task_id)
        cases = session.scalars(select(TestCaseRecord).where(TestCaseRecord.task_id == task_id).order_by(TestCaseRecord.id)).all()
        review_payload: dict[str, Any] = {}
        for case in cases:
            review = getattr(case, "review_json", None) or {}
            if review:
                review_payload = {**review_payload, "score": review.get("score"), "verdict": review.get("verdict")}
                break
        task_payload = serialize_task(task, settings)

    events_by_node: dict[str, list[TaskEvent]] = defaultdict(list)
    for ev in events:
        events_by_node[ev.node].append(ev)

    has_defect_stage = any(ev.node == "defect_analysis_agent" for ev in events) or stats.get("defects", 0) > 0
    nodes: list[dict[str, Any]] = []
    for meta in _NODE_CATALOG:
        nid = meta["id"]
        node_events = events_by_node.get(nid, [])
        starts = [e for e in node_events if e.event_type == "node_start"]
        ends = [e for e in node_events if e.event_type == "node_end"]
        errs = [e for e in node_events if e.event_type == "error"]
        llm_events = [e for e in node_events if e.event_type == "llm_call"]
        tool_events = [e for e in node_events if e.event_type == "tool_call"]
        decisions = [e for e in node_events if e.event_type == "supervisor_decision"]
        status = "pending"
        if errs:
            status = "error"
        elif ends:
            status = "done"
        elif starts and task.status == "running" and task.current_node == nid:
            status = "running"
        elif nid == "human_review" and task.status == "waiting_review":
            status = "waiting"
        elif nid == "human_review" and task.status == "completed" and not ends:
            status = "skipped"
        elif nid == "defect_analysis_agent" and task.status == "completed" and not ends and not has_defect_stage:
            status = "skipped"
        elif nid in {"defect_analysis_agent"} and task.status in {"completed", "failed"} and not ends:
            status = "skipped"
        elif task.status == "completed":
            status = "done" if ends else "skipped"
        elif task.status == "failed" and nid in _NODE_ORDER and task.current_node != nid and not starts:
            status = "skipped"

        duration_ms = round(sum(float(e.duration_ms or 0) for e in ends), 1)
        tokens_in = sum(int((e.payload_json or {}).get("tokens_in") or 0) for e in llm_events)
        tokens_out = sum(int((e.payload_json or {}).get("tokens_out") or 0) for e in llm_events)
        last_summary = ""
        if ends:
            last_summary = str((ends[-1].payload_json or {}).get("summary") or "")
        error_text = str((errs[-1].payload_json or {}).get("error") or "") if errs else ""
        node_info: dict[str, Any] = {
            "id": nid,
            "name": meta["name"],
            "kind": meta["kind"],
            "role": meta["role"],
            "description": meta["description"],
            "status": status,
            "duration_ms": duration_ms,
            "calls": len(llm_events),
            "tool_calls": len(tool_events),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "attempts": len(starts) or (1 if ends else 0),
            "summary": last_summary,
            "error": error_text,
        }
        if nid == "supervisor_gate" and decisions:
            node_info["decisions"] = [
                {"seq": e.seq, "payload": e.payload_json or {}, "created_at": _iso(e.created_at)}
                for e in decisions
            ]
        if nid == "knowledge_agent":
            plan_events = [e for e in node_events if e.event_type == "retrieval_plan"]
            round_events = [e for e in node_events if e.event_type == "retrieval_round"]
            grade_events = [e for e in node_events if e.event_type == "evidence_grade"]
            node_info["retrieval"] = {
                "plan": plan_events[-1].payload_json if plan_events else None,
                "rounds": [e.payload_json for e in round_events],
                "grades": [e.payload_json for e in grade_events],
            }
        if nid == "api_discovery_agent" and tool_events:
            node_info["discovery"] = tool_events[-1].payload_json
        nodes.append(node_info)

    edges = [{"from": _NODE_ORDER[i], "to": _NODE_ORDER[i + 1], "type": "main"} for i in range(len(_NODE_ORDER) - 1)]
    edges.extend(
        [
            {"from": "post_validate", "to": "test_design_agent", "type": "repair"},
            {"from": "supervisor_gate", "to": "test_design_agent", "type": "repair"},
            {"from": "supervisor_gate", "to": "execute_tests", "type": "policy"},
        ]
    )
    return {
        "task": task_payload,
        "stats": stats,
        "nodes": nodes,
        "edges": edges,
        "review": review_payload,
        "tasks": {"total_events": len(events)},
    }


def get_knowledge_overview(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    with session_scope() as session:
        docs = session.scalars(select(KbDocument).order_by(KbDocument.id)).all()
        chunks = session.scalars(select(KbChunk).order_by(KbChunk.id)).all()
        chunk_count_by_doc: dict[int, int] = defaultdict(int)
        embedded = 0
        for c in chunks:
            chunk_count_by_doc[c.doc_id] += 1
            if c.embedding is not None:
                embedded += 1
        doc_rows = [
            {
                "id": d.id,
                "name": d.name,
                "title": Path(d.name).name.removesuffix(".md") if str(d.name).startswith("custom/") else Path(d.name).stem,
                "source": d.name,
                "origin": "custom" if str(d.name).startswith("custom/") else "bundled",
                "editable": str(d.name).startswith("custom/"),
                "chars": len(d.content or "") if hasattr(d, "content") else None,
                "chunks": chunk_count_by_doc.get(d.id, 0),
                "sha256": (d.sha256 or "")[:12],
            }
            for d in docs
        ]
        chunk_rows = [
            {
                "chunk_key": c.chunk_key,
                "heading": c.heading,
                "content": (c.content or "")[:420],
                "dim": c.dim,
                "embedded": c.embedding is not None,
                "doc_id": c.doc_id,
            }
            for c in chunks[:120]
        ]
    return {
        "documents": doc_rows,
        "chunks": chunk_rows,
        "stats": {
            "documents": len(doc_rows),
            "chunks": len(chunks),
            "embedded_chunks": embedded,
            "embedding_provider": settings.embedding_provider,
            "embedding_dim": settings.embedding_dim,
            "vector_backend": settings.vector_backend,
            "retriever": "hybrid (0.6 lexical + 0.4 vector)",
            "top_k": settings.rag_top_k,
            "min_score": settings.rag_min_score,
            "max_rounds": settings.knowledge_max_rounds,
        },
    }


def search_knowledge(query: str, target_key: str | None = None, top_k: int | None = None, settings: Settings | None = None) -> dict[str, Any]:
    from backend.rag.ingest import ensure_kb_indexed
    from backend.rag.retriever import Retriever

    settings = settings or get_settings()
    ensure_kb_indexed(settings)
    with session_scope() as session:
        retriever = Retriever(session, settings)
        hits = retriever.search(query, top_k=top_k or settings.rag_top_k, scope=target_key or None)
    return {"query": query, "target_key": target_key, "hits": [h.to_dict() for h in hits]}


def _probe(url: str, timeout: float = 2.0) -> tuple[bool, Any]:
    try:
        response = httpx.get(url, timeout=timeout)
        return response.status_code < 500, response.text[:300]
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:200]


def get_system_status(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    from backend.services.system_config import effective_allowed_hosts
    from backend.services.targets import list_targets as configured_targets_list

    registry = ModelRegistry(settings)
    default_model = registry.resolve("default")
    model_public = default_model.public()
    active_provider = default_model.provider
    ollama_info: dict[str, Any] = {
        "url": default_model.base_url if active_provider == "ollama" else settings.ollama_base_url,
        "model": default_model.model if active_provider == "ollama" else settings.ollama_model,
        "reachable": None,
        "models": [],
        "model_available": None,
        "enabled": active_provider == "ollama",
        "optional": active_provider != "ollama",
        "detail": "",
    }
    if active_provider == "ollama":
        try:
            response = httpx.get(f"{ollama_info['url'].rstrip('/')}/api/tags", timeout=2.0)
            if response.status_code == 200:
                models = [str(m.get("name")) for m in (response.json().get("models") or [])]
                ollama_info.update(
                    {
                        "reachable": True,
                        "models": models,
                        "model_available": any(
                            m == ollama_info["model"]
                            or m == f"{ollama_info['model']}:latest"
                            or m.removesuffix(":latest") == str(ollama_info["model"]).removesuffix(":latest")
                            for m in models
                        ),
                        "detail": "当前启用的 Provider",
                    }
                )
            else:
                ollama_info.update(reachable=False, model_available=False, detail=f"HTTP {response.status_code}")
        except Exception as exc:  # noqa: BLE001
            ollama_info.update(reachable=False, model_available=False, error=str(exc)[:200], detail="连接失败")
    else:
        ollama_info["detail"] = "未启用，作为可选 Provider 保留"

    # Health only probes explicitly configured targets; builtin adapters are optional fixtures.
    target_checks = []
    for target in configured_targets_list(settings):
        ok, detail = _probe(str(target.get("base_url") or ""), timeout=2.0) if target.get("authorized") else (False, "目标尚未授权")
        target_checks.append(
            {
                "key": target.get("adapter_key") or f"tgt:{target.get('id')}",
                "id": target.get("id"),
                "name": target.get("name") or "",
                "base_url": target.get("base_url") or "",
                "authorized": bool(target.get("authorized")),
                "reachable": ok,
                "detail": str(detail)[:160],
            }
        )

    middleware = []
    qdrant_enabled = settings.vector_backend == "qdrant"
    if qdrant_enabled:
        qdrant_ok, qdrant_detail = _probe(f"{settings.qdrant_url.rstrip('/')}/readyz", timeout=1.5)
    else:
        qdrant_ok, qdrant_detail = False, "可选依赖，未启用"
    middleware.append({"name": "Qdrant（可选向量库）", "url": settings.qdrant_url, "reachable": qdrant_ok, "detail": str(qdrant_detail)[:160], "enabled": qdrant_enabled})
    redis_url = settings.redis_url
    middleware.append({"name": "Redis（可选缓存/事件总线）", "url": redis_url, "reachable": False, "detail": "可选依赖，未启用", "enabled": False})

    with session_scope() as session:
        kb_docs = session.scalar(select(func.count()).select_from(KbDocument)) or 0
        kb_chunks = session.scalar(select(func.count()).select_from(KbChunk)) or 0
        embedded = session.scalar(select(func.count()).select_from(KbChunk).where(KbChunk.embedding.is_not(None))) or 0

    fallback_note = ""
    if settings.effective_llm_mode == "stub":
        fallback_note = "当前离线桩仅用于自动化测试；真实工作流请配置 OpenAI-compatible API 或可选本地模型"
    elif not model_public.get("configured"):
        fallback_note = "当前默认模型尚未完成配置，请前往 Agent 运行时配置 Provider 与连接测试"
    return {
        "app": {"name": settings.app_name, "version": settings.app_version},
        "llm": {
            "mode": settings.llm_mode,
            "provider": active_provider,
            "model": default_model.model,
            "configured": bool(model_public.get("configured")),
            "profile": default_model.profile,
            "source": default_model.source,
            "ollama": ollama_info,
            "required_ready": bool(model_public.get("configured")),
            "fallback_note": fallback_note,
        },
        "embedding": {"provider": settings.embedding_provider, "dim": settings.embedding_dim, "configured": settings.embedding_configured},
        "vector": {"backend": settings.vector_backend, "qdrant_url": settings.qdrant_url, "collection": settings.qdrant_collection, "enabled": qdrant_enabled},
        "middleware": middleware,
        "targets": target_checks,
        "targets_configured": len(target_checks),
        "builtin_examples": list_adapters(settings),
        "knowledge": {"documents": int(kb_docs), "chunks": int(kb_chunks), "embedded_chunks": int(embedded)},
        "guardrails": {
            "allowed_target_hosts": sorted(effective_allowed_hosts(settings)),
            "max_repair": settings.max_repair,
            "requirement_chunk_chars": settings.requirement_chunk_chars,
            "rag_top_k": settings.rag_top_k,
            "knowledge_max_rounds": settings.knowledge_max_rounds,
            "review_max_repair": settings.review_max_repair,
            "request_timeout_s": settings.request_timeout_s,
        },
        "targets_catalog": list_adapters(settings),
        "model_layer": describe_models(settings),
        "configured_targets": list_targets(settings),
    }
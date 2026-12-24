from __future__ import annotations

from backend.agents import offline
from backend.agents.validation import validate_cases
from backend.executor.assertions import evaluate_assertions, get_json_path
from backend.executor.fixtures import allowed_placeholder_keys
from backend.executor.runner import _host_allowed
from backend.rag.loader import chunk_markdown
from backend.schemas.test_case import TestCase as CaseSchema


def test_chunk_markdown_keeps_heading_path():
    text = "# 文档\n\n## 第一节\n\n内容一\n\n## 第二节\n\n" + ("很长内容" * 200)
    chunks = chunk_markdown(text, max_chars=100, overlap=20)
    assert chunks
    assert any(c.heading == "文档 / 第一节" for c in chunks)
    long_chunks = [c for c in chunks if c.heading == "文档 / 第二节"]
    assert len(long_chunks) > 1
    assert all(len(c.content) <= 100 for c in long_chunks)


def test_keyword_retrieval_finds_shipped_rule(isolated_env):
    from sqlalchemy import select

    from backend.database.models import KbChunk
    from backend.database.session import session_scope
    from backend.rag.ingest import ingest_knowledge
    from backend.rag.retriever import Retriever

    with session_scope() as session:
        stats = ingest_knowledge(session, settings=isolated_env)
        assert stats["documents"] >= 3
        assert stats["chunks"] > 0
        # local hash embedding is written for every chunk; retrieval combines lexical + vector
        chunk = session.scalars(select(KbChunk).limit(1)).first()
        assert chunk is not None
        assert chunk.embedding is not None and len(chunk.embedding) == isolated_env.embedding_dim * 4

    with session_scope() as session:
        retriever = Retriever(session, isolated_env)
        hits = retriever.search("已发货订单可以取消吗", top_k=3)
        assert hits
        assert any("已发货" in h.content and ("不允许取消" in h.content or "ORDER_NOT_CANCELABLE" in h.content) for h in hits), hits


def test_validate_cases_filters_bad_items():
    cases = [CaseSchema.model_validate(c) for c in offline.test_design_response({})["test_cases"]]
    valid, rejected = validate_cases(cases, allowed_placeholder_keys(), knowledge_keys=set(), requirement_ids={"REQ-001", "REQ-002", "REQ-003", "REQ-004"})
    assert not rejected
    assert len(valid) == len(cases) == 11
    assert all(c["knowledge_refs"] == [] for c in valid)

    bad = CaseSchema.model_validate(
        {
            "case_key": "TC-900",
            "requirement_ids": ["REQ-002"],
            "title": "bad case",
            "request": {"method": "DELETE", "path": "/api/orders/{{order:alice_paid}}", "headers": {}},
            "expected": {"status_code": 200, "json_assertions": []},
            "knowledge_refs": ["does-not-exist"],
        }
    )
    unknown_placeholder = CaseSchema.model_validate(
        {
            "case_key": "TC-901",
            "requirement_ids": ["REQ-001"],
            "title": "unknown placeholder",
            "request": {"method": "GET", "path": "/api/orders/{{order:nope}}", "headers": {"Authorization": "Bearer {{token:alice}}"}},
            "expected": {"status_code": 200, "json_assertions": [{"path": "error_code", "op": "eq", "value": "X"}]},
            "knowledge_refs": ["does-not-exist"],
        }
    )
    valid2, rejected2 = validate_cases([bad, unknown_placeholder], allowed_placeholder_keys(), knowledge_keys=set())
    assert valid2 == []
    assert len(rejected2) == 2
    reasons = " ".join(" ".join(item["reasons"]) for item in rejected2)
    assert "interface not allowed" in reasons
    assert "unknown placeholders" in reasons

    # JSON assertion paths without the "$" prefix are normalised deterministically.
    normalised = CaseSchema.model_validate(
        {
            "case_key": "TC-902",
            "requirement_ids": ["REQ-001"],
            "title": "normalised path",
            "request": {
                "method": "POST",
                "path": "/api/login",
                "headers": {},
                "json": {"username": "{{username:alice}}", "password": "{{password:wrong}}"},
            },
            "expected": {
                "status_code": 401,
                "json_assertions": [{"path": "error_code", "op": "eq", "value": "INVALID_CREDENTIALS"}],
            },
            "knowledge_refs": [],
        }
    )
    valid3, rejected3 = validate_cases([normalised], allowed_placeholder_keys())
    assert not rejected3, rejected3
    assert valid3[0]["expected"]["json_assertions"][0]["path"] == "$.error_code"


def test_validate_cases_deduplicates_keys():
    raw = CaseSchema.model_validate(offline.test_design_response({})["test_cases"][0])
    audit: dict = {}
    valid, rejected = validate_cases([raw, raw], allowed_placeholder_keys(), audit=audit)
    assert not rejected
    assert [c["case_key"] for c in valid] == ["TC-001"]
    assert audit["raw_count"] == 2
    assert audit["deduplicated_count"] == 1
    assert audit["duplicates"][0]["duplicate_of"] == "TC-001"
    assert audit["duplicates"][0]["case_key"] == "TC-001"
    assert any(i["status"] == "deduplicated" for i in audit["items"])

    # Same method + path but different scenario semantics must NOT be merged.
    second = CaseSchema.model_validate(offline.test_design_response({})["test_cases"][0])
    payload = second.model_dump()
    payload["case_key"] = "TC-001B"
    payload["title"] = "different login scenario"
    payload["request"]["json"] = {"username": "{{username:alice}}", "password": "{{password:wrong}}"}
    payload["expected"] = {
        "status_code": 401,
        "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "INVALID_CREDENTIALS"}],
    }
    valid2, rejected2 = validate_cases([raw, CaseSchema.model_validate(payload)], allowed_placeholder_keys())
    assert not rejected2
    assert len(valid2) == 2


def test_assertions_operators():
    payload = {"status": "CANCELLED", "items": [{"price": 10}], "msg": "hello world"}
    assert get_json_path(payload, "$.items[0].price") == (True, 10)
    assert get_json_path(payload, "$.missing") == (False, None)
    assert evaluate_assertions(payload, [{"path": "$.status", "op": "eq", "value": "CANCELLED"}]) is None
    assert evaluate_assertions(payload, [{"path": "$.status", "op": "ne", "value": "PAID"}]) is None
    assert evaluate_assertions(payload, [{"path": "$.status", "op": "in", "value": ["PAID", "CANCELLED"]}]) is None
    assert evaluate_assertions(payload, [{"path": "$.msg", "op": "contains", "value": "world"}]) is None
    assert evaluate_assertions(payload, [{"path": "$.items[0].price", "op": "gte", "value": 10}]) is None
    assert evaluate_assertions(payload, [{"path": "$.items[0].price", "op": "lte", "value": 9}]) is not None
    assert evaluate_assertions(payload, [{"path": "$.token", "op": "exists"}]) is not None
    assert evaluate_assertions(payload, [{"path": "$.token", "op": "not_exists"}]) is None
    assert evaluate_assertions(payload, [{"path": "$.status", "op": "eq", "value": "PAID"}]) is not None
    assert evaluate_assertions(payload, [{"path": "$.x", "op": "bogus"}]) is not None
    # bool/int strictness for eq
    assert evaluate_assertions({"code": 1}, [{"path": "$.code", "op": "eq", "value": True}]) is not None


def test_host_allowlist(isolated_env):
    assert _host_allowed("http://127.0.0.1:8001", isolated_env)
    assert _host_allowed("http://localhost:8001", isolated_env)
    assert not _host_allowed("http://evil.example.com", isolated_env)
    assert not _host_allowed("file:///etc/passwd", isolated_env)
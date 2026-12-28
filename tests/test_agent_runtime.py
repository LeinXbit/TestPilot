from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

from backend.agent_runtime import (
    RuntimeConfigurationError,
    describe_runtimes,
    get_agent_client,
    resolve_runtime,
)
from backend.agents.llm import LLMError, StructuredOutputError
from backend.config import PROJECT_ROOT
from backend.rag.ingest import ensure_kb_indexed
from backend.schemas.requirement import RequirementAnalysis
from backend.schemas.task import TaskCreate
from backend.services.tasks import create_task, get_task, list_events, list_requirements

SAMPLE_REQUIREMENT = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")


def _write_agent_script(tmp_path: Path, *, mode: str, log_path: Path) -> Path:
    script = tmp_path / f"external_agent_{mode}.py"
    script.write_text(
        textwrap.dedent(
            f"""
            import json
            import sys
            import time
            from pathlib import Path

            MODE = {mode!r}
            LOG_PATH = {str(log_path)!r}

            if MODE == "sleep":
                time.sleep(5)

            task_file = Path(sys.argv[-1])
            envelope = json.loads(task_file.read_text(encoding="utf-8"))
            task = envelope["task"]
            context = envelope["context"]
            with open(LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({{
                    "protocol": envelope["protocol"],
                    "role": task["role"],
                    "node": task["node"],
                    "schema": task["schema_name"],
                    "attempt": context["attempt"],
                    "previous_error": context.get("previous_error"),
                    "has_json_schema": bool(task.get("json_schema")),
                    "role_env": __import__("os").environ.get("TESTPILOT_AGENT_ROLE"),
                }}, ensure_ascii=False) + "\\n")

            if MODE == "exit_error":
                print("boom from external agent", file=sys.stderr)
                sys.exit(3)
            if MODE == "invalid_always":
                print(json.dumps({{"summary": "bad", "requirements": "not-a-list"}}))
                sys.exit(0)
            if MODE == "repair_once" and context["attempt"] == 1:
                print(json.dumps({{"summary": "bad", "requirements": "not-a-list"}}))
                sys.exit(0)
            if MODE == "not_json":
                print("this is not json")
                sys.exit(0)
            from backend.agents.offline import requirement_response
            print(json.dumps(requirement_response(task["context"]), ensure_ascii=False))
            """
        ),
        encoding="utf-8",
    )
    return script


def _command_config(script: Path, **extra) -> dict:
    cfg = {
        "type": "command",
        "command": [sys.executable, str(script)],
        "timeout_s": 30,
        "working_dir": str(PROJECT_ROOT),
        "env": {"PYTHONPATH": str(PROJECT_ROOT)},
    }
    cfg.update(extra)
    return cfg


def test_default_runtime_is_builtin_and_config_validation(isolated_env):
    settings = isolated_env
    info = describe_runtimes(settings)
    assert info["override_env"] == "AGENT_RUNTIMES_JSON"
    assert info["contract"] == "testpilot.agent.v1"
    assert set(info["roles"]) == {"requirement", "knowledge", "business", "test_design", "review", "defect"}
    assert all(role["type"] == "builtin" for role in info["roles"].values())
    assert "validator" in info["deterministic_components"]
    assert resolve_runtime("test_design_agent", settings).kind == "builtin"

    for bad in (
        '{"not_a_role": {"type": "builtin"}}',
        '{"test_design": {"type": "magic"}}',
        '{"test_design": {"type": "command"}}',
        "not-json",
        '["test_design"]',
    ):
        settings.agent_runtimes_json = bad
        with pytest.raises(RuntimeConfigurationError):
            resolve_runtime("test_design", settings)
        described = describe_runtimes(settings)
        assert "config_error" in described


def test_command_runtime_envelope_and_schema_validation(isolated_env, tmp_path):
    settings = isolated_env
    log_path = tmp_path / "calls.jsonl"
    script = _write_agent_script(tmp_path, mode="valid", log_path=log_path)
    settings.agent_runtimes_json = json.dumps(
        {"requirement": _command_config(script, env={"PYTHONPATH": str(PROJECT_ROOT), "SECRET_TOKEN": "super-secret"})}
    )
    resolved = resolve_runtime("requirement", settings)
    assert resolved.kind == "command"
    described = describe_runtimes(settings)
    role_info = described["roles"]["requirement"]
    assert role_info["configured"] is True and role_info["type"] == "command"
    assert role_info["env_keys"] == ["PYTHONPATH", "SECRET_TOKEN"]
    assert "super-secret" not in json.dumps(described)
    assert described["roles"]["test_design"]["type"] == "builtin"

    client = get_agent_client("requirement", settings)
    result = client.structured(
        node="requirement_agent",
        schema_cls=RequirementAnalysis,
        system_prompt="extract requirements",
        context={"requirement_text": SAMPLE_REQUIREMENT},
        prompt_name="requirement_v1.md",
    )
    assert result.mode == "command"
    assert result.attempts == 1
    assert isinstance(result.data, RequirementAnalysis)
    assert len(result.data.requirements) == 7
    assert sum(1 for r in result.data.requirements if getattr(r, "kind", "functional") == "non_functional") == 3
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1
    assert lines[0]["protocol"] == "testpilot.agent.v1"
    assert lines[0]["role"] == "requirement"
    assert lines[0]["schema"] == "RequirementAnalysis"
    assert lines[0]["role_env"] == "requirement"
    assert lines[0]["has_json_schema"] is True


def test_command_runtime_bounded_repair_sends_previous_error(isolated_env, tmp_path):
    settings = isolated_env
    settings.max_repair = 1
    log_path = tmp_path / "calls.jsonl"
    script = _write_agent_script(tmp_path, mode="repair_once", log_path=log_path)
    settings.agent_runtimes_json = json.dumps({"requirement": _command_config(script)})
    client = get_agent_client("requirement", settings)
    result = client.structured(
        node="requirement_agent",
        schema_cls=RequirementAnalysis,
        system_prompt="extract requirements",
        context={"requirement_text": SAMPLE_REQUIREMENT},
    )
    assert result.attempts == 2
    assert len(result.data.requirements) == 7
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert [line["attempt"] for line in lines] == [1, 2]
    assert lines[0]["previous_error"] is None
    assert lines[1]["previous_error"]
    assert "requirements" in lines[1]["previous_error"]


def test_command_runtime_invalid_output_exhausts_repair_budget(isolated_env, tmp_path):
    settings = isolated_env
    settings.max_repair = 1
    log_path = tmp_path / "calls.jsonl"
    script = _write_agent_script(tmp_path, mode="invalid_always", log_path=log_path)
    settings.agent_runtimes_json = json.dumps({"requirement": _command_config(script)})
    client = get_agent_client("requirement", settings)
    with pytest.raises(StructuredOutputError) as exc_info:
        client.structured(
            node="requirement_agent",
            schema_cls=RequirementAnalysis,
            system_prompt="extract requirements",
            context={"requirement_text": "x"},
        )
    assert exc_info.value.attempts == 2
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 2


def test_command_runtime_failures_are_surfaced(isolated_env, tmp_path):
    settings = isolated_env
    log_path = tmp_path / "calls.jsonl"
    for mode, expected in (("exit_error", "boom from external agent"), ("not_json", "not valid JSON")):
        script = _write_agent_script(tmp_path, mode=mode, log_path=log_path)
        settings.agent_runtimes_json = json.dumps({"requirement": _command_config(script)})
        client = get_agent_client("requirement", settings)
        with pytest.raises(LLMError) as exc_info:
            client.structured(
                node="requirement_agent",
                schema_cls=RequirementAnalysis,
                system_prompt="extract requirements",
                context={"requirement_text": "x"},
            )
        assert expected in str(exc_info.value)

    sleep_script = _write_agent_script(tmp_path, mode="sleep", log_path=log_path)
    settings.agent_runtimes_json = json.dumps({"requirement": _command_config(sleep_script, timeout_s=1)})
    client = get_agent_client("requirement", settings)
    with pytest.raises(LLMError) as exc_info:
        client.structured(
            node="requirement_agent",
            schema_cls=RequirementAnalysis,
            system_prompt="extract requirements",
            context={"requirement_text": "x"},
        )
    assert "timed out" in str(exc_info.value)


def test_workflow_uses_external_runtime_for_requirement_role(isolated_env, mock_server, tmp_path, monkeypatch):
    settings = isolated_env
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    ensure_kb_indexed(settings)
    log_path = tmp_path / "workflow_runtime_calls.jsonl"
    script = _write_agent_script(tmp_path, mode="valid", log_path=log_path)
    settings.agent_runtimes_json = json.dumps({"requirement": _command_config(script)})
    task = create_task(
        TaskCreate(title="Runtime override workflow", requirement_text=SAMPLE_REQUIREMENT, target_base_url=settings.mock_api_base_url, auto_approve=False),
        settings=settings,
    )
    from backend.graph.runner import run_task

    result = run_task(task["id"], settings=settings)
    assert result["status"] == "waiting_review", result
    reqs = list_requirements(task["id"])
    assert len(reqs) == 7
    assert sum(1 for r in reqs if r.get("kind") == "non_functional") == 3
    events = list_events(task["id"])
    runtime_events = [e for e in events if e["event_type"] == "runtime_call"]
    assert runtime_events, "expected runtime_call audit events"
    assert runtime_events[0]["payload"]["runtime_kind"] == "command"
    assert runtime_events[0]["payload"]["role"] == "requirement"
    assert runtime_events[0]["payload"]["ok"] is True
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1 and lines[0]["role"] == "requirement"
    detail = get_task(task["id"])
    assert detail["stats"]["cases_total"] == 11
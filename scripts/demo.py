"""One-command end-to-end demo: normal mode (18/18 pass) + bug mode (5 seeded defects found).

Usage:
  .venv\\Scripts\\python.exe scripts\\demo.py            # both scenarios, auto approve
  .venv\\Scripts\\python.exe scripts\\demo.py --hitl     # also demo pause/approve workflow

If .env is in api mode but no valid key is configured, the demo automatically falls back
to LLM_MODE=offline (deterministic stub) so it still runs everywhere.
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import uvicorn  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_mock_server() -> tuple[uvicorn.Server, threading.Thread, str]:
    port = _free_port()
    os.environ["MOCK_BUG_MODE"] = "0"
    config = uvicorn.Config("mock_api.main:app", host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=0.5).status_code == 200:
                return server, thread, base_url
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError("mock API did not start")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hitl", action="store_true", help="demo manual review pause + approve")
    args = parser.parse_args()

    server, thread, mock_url = _start_mock_server()
    os.environ["MOCK_API_BASE_URL"] = mock_url
    os.environ["MOCK_BUG_MODE"] = "0"
    os.environ.setdefault("EMBEDDING_API_KEY", "")
    # Keep the one-command demo isolated from the user's real control-plane database/config.
    demo_data = ROOT / "data"
    demo_data.mkdir(parents=True, exist_ok=True)
    os.environ["DATABASE_URL"] = f"sqlite:///{(demo_data / 'demo.db').as_posix()}"
    os.environ["RUNS_DIR"] = str(ROOT / "runs" / "demo")
    os.environ["REPORTS_DIR"] = str(ROOT / "reports" / "demo")

    from backend.config import get_settings, reset_settings_cache

    reset_settings_cache()
    settings = get_settings()
    if settings.llm_mode == "api" and (not settings.llm_api_key or settings.llm_api_key == "sk-xxx"):
        print("[demo] 未检测到有效 LLM_API_KEY，自动切换 LLM_MODE=offline（确定性演示桩）")
        os.environ["LLM_MODE"] = "offline"
        reset_settings_cache()
        settings = get_settings()

    from backend.config import PROJECT_ROOT
    from backend.database.session import init_db
    from backend.graph.runner import approve_task, run_task
    from backend.rag.ingest import ensure_kb_indexed
    from backend.schemas.task import TaskCreate
    from backend.services.events import update_task
    from backend.services.tasks import create_task, get_task, list_cases, list_results

    settings.ensure_dirs()
    init_db()
    ensure_kb_indexed(settings)
    requirement = (PROJECT_ROOT / "sample_docs" / "acceptance_mock_shop.md").read_text(encoding="utf-8")
    print(f"[demo] LLM_MODE={settings.llm_mode}  mock={mock_url}  db={settings.sqlite_path}")

    # ---------------------------------------------------------------- normal run
    print("\n==================== 场景 1：正常模式（预期全部通过） ====================")
    os.environ["MOCK_BUG_MODE"] = "0"
    normal_task = create_task(
        TaskCreate(title="Demo · 正常模式", requirement_text=requirement, target_base_url=mock_url, auto_approve=True),
        settings=settings,
    )
    normal_result = run_task(normal_task["id"], settings=settings)
    normal_detail = get_task(normal_task["id"])
    print(f"status={normal_result['status']} stats={normal_detail['stats']}")
    print(f"report={normal_detail['report_path']}")

    # ------------------------------------------------------------------- bug run
    print("\n==================== 场景 2：Bug 模式（预埋 5 个缺陷，按指纹去重） ====================")
    os.environ["MOCK_BUG_MODE"] = "1"
    bug_task = create_task(
        TaskCreate(title="Demo · Bug 模式", requirement_text=requirement, target_base_url=mock_url, auto_approve=True),
        settings=settings,
    )
    bug_result = run_task(bug_task["id"], settings=settings)
    bug_detail = get_task(bug_task["id"])
    print(f"status={bug_result['status']} stats={bug_detail['stats']}")
    for defect in list_results(bug_task["id"])["defects"]:
        print(f"  [{defect['severity'].upper()}] {defect['case_key']} {defect['category']}: {defect['title']}")
        related = defect.get("related_case_keys") or []
        print(f"      fingerprint={defect.get('fingerprint', '')} occurrences={defect.get('occurrence_count', 1)} related={related}")
        print(f"      evidence: {defect['evidence']}")
        print(f"      suggestion: {defect['suggestion']}")
    print(f"report={bug_detail['report_path']}")

    ok = (
        normal_result["status"] == "completed"
        and normal_detail["stats"]["failed"] == 0
        and normal_detail["stats"]["passed"] == normal_detail["stats"]["executed"] > 0
        and bug_result["status"] == "completed"
        and bug_detail["stats"]["failed"] == 6
        and bug_detail["stats"]["defects"] == 5
    )

    if args.hitl:
        print("\n==================== 场景 3：人工审核（暂停 → 剔除 1 条 → 恢复） ====================")
        os.environ["MOCK_BUG_MODE"] = "0"
        hitl_task = create_task(
            TaskCreate(title="Demo · 人工审核", requirement_text=requirement, target_base_url=mock_url, auto_approve=False),
            settings=settings,
        )
        first = run_task(hitl_task["id"], settings=settings)
        print(f"第一次运行停在: {first['status']}")
        cases = list_cases(hitl_task["id"])
        approved = [c["case_key"] for c in cases if c["case_key"] != "TC-A01"]
        print(f"审核剔除 TC-A01，批准 {len(approved)}/{len(cases)} 条")
        approve_task(hitl_task["id"], approved_case_ids=approved, settings=settings)
        update_task(hitl_task["id"], status="running")
        second = run_task(hitl_task["id"], resume=True, settings=settings)
        hitl_detail = get_task(hitl_task["id"])
        print(f"恢复后 status={second['status']} stats={hitl_detail['stats']}")
        ok = ok and first["status"] == "waiting_review" and second["status"] == "completed" and hitl_detail["stats"]["executed"] == 17

    os.environ["MOCK_BUG_MODE"] = "0"
    server.should_exit = True
    thread.join(timeout=5)
    print("\n[demo] 结果:", "PASS ✅" if ok else "FAIL ❌")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
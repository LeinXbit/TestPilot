"""Command line entry: ``python -m backend.cli run --doc sample_docs/order_requirement.md --auto-approve``."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backend.config import get_settings
from backend.database.session import init_db
from backend.graph.runner import approve_task, run_task
from backend.rag.ingest import ensure_kb_indexed
from backend.schemas.task import TaskCreate
from backend.services.events import update_task
from backend.services.tasks import create_task, get_task, list_cases, list_results


def _setup() -> None:
    settings = get_settings()
    settings.ensure_dirs()
    init_db()
    ensure_kb_indexed(settings)


def _print_cases(cases: list[dict]) -> None:
    print(f"\n共生成 {len(cases)} 条用例：")
    for case in cases:
        request = case.get("request") or {}
        expected = case.get("expected") or {}
        print(f"  {case['case_key']:<8} [{case['category']:<8}] {case['title']}  ->  {request.get('method')} {request.get('path')}  expect {expected.get('status_code')}")


def _print_summary(task_id: str) -> int:
    task = get_task(task_id)
    if task is None:
        print(f"task {task_id} not found")
        return 1
    stats = task.get("stats") or {}
    print("\n========== TestPilot 结果 ==========")
    print(f"任务: {task['title']}  ({task_id})")
    print(f"状态: {task['status']}  当前/最后节点: {task.get('current_node')}")
    if task.get("error"):
        print(f"错误: {task['error']}")
    if stats:
        print(
            f"用例: 总 {stats.get('cases_total', 0)} / 批准 {stats.get('cases_approved', 0)}；"
            f"执行 {stats.get('executed', 0)}，通过 {stats.get('passed', 0)}，失败 {stats.get('failed', 0)}，错误 {stats.get('error', 0)}"
        )
    results = list_results(task_id)
    if results["defects"]:
        print("\n缺陷：")
        for defect in results["defects"]:
            print(f"  [{defect['severity'].upper():<8}] {defect['case_key']} {defect['category']}: {defect['title']}")
            evidence = defect.get("evidence") or {}
            print(f"           证据: 预期={evidence.get('expected')} 实际={evidence.get('actual')}")
            print(f"           建议: {defect.get('suggestion')}")
    if task.get("report_path"):
        print(f"\n报告: {task['report_path']}")
        html_path = Path(task["report_path"]).with_suffix(".html")
        if html_path.exists():
            print(f"HTML: {html_path}")
    print("====================================")
    return 0 if task["status"] == "completed" else 2


def cmd_run(args: argparse.Namespace) -> int:
    _setup()
    if args.doc:
        path = Path(args.doc)
        if not path.exists():
            print(f"文档不存在: {path}")
            return 1
        requirement_text = path.read_text(encoding="utf-8")
        title = args.title or f"测试任务 · {path.stem}"
    else:
        requirement_text = args.text or ""
        title = args.title or "测试任务 · 文本需求"
    try:
        payload = TaskCreate(
            title=title,
            requirement_text=requirement_text,
            target_key=args.target or None,
            target_base_url=args.target_url or None,
            auto_approve=args.auto_approve,
        )
        task = create_task(payload)
    except Exception as exc:  # noqa: BLE001
        print(f"创建任务失败: {exc}")
        return 1

    print(f"任务已创建: {task['id']}  目标环境: {task['target_base_url']}  auto_approve={task['auto_approve']}")
    result = run_task(task["id"])
    print(f"工作流返回: {result['status']}")

    if result["status"] == "waiting_review":
        _print_cases(list_cases(task["id"]))
        proceed = False
        if sys.stdin.isatty():
            answer = input("\n批准全部用例并继续执行? [y/N]: ").strip().lower()
            proceed = answer in {"y", "yes"}
        if proceed:
            approved_task(task["id"], approve_all=True)
        else:
            print(f"任务等待人工审核。批准命令：python -m backend.cli approve --task-id {task['id']} --all")
            return 0
    return _print_summary(task["id"])


def approved_task(task_id: str, *, approve_all: bool = False, approved_case_ids: list[str] | None = None) -> dict:
    approved = approve_task(task_id, approved_case_ids=approved_case_ids, approve_all=approve_all)
    update_task(task_id, status="running", error=None)
    print(f"已批准 {len(approved)} 条用例: {', '.join(approved)}")
    return run_task(task_id, resume=True)


def cmd_approve(args: argparse.Namespace) -> int:
    _setup()
    try:
        cases = None
        if not args.all:
            cases = [item.strip() for item in (args.cases or "").split(",") if item.strip()]
            if not cases:
                print("请使用 --all 或 --cases TC-001,TC-002")
                return 1
        result = approved_task(args.task_id, approve_all=args.all, approved_case_ids=cases)
        print(f"工作流返回: {result['status']}")
    except ValueError as exc:
        print(f"审批失败: {exc}")
        return 1
    return _print_summary(args.task_id)


def cmd_status(args: argparse.Namespace) -> int:
    _setup()
    task = get_task(args.task_id)
    if task is None:
        print("task not found")
        return 1
    print(json.dumps(task, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="testpilot", description="TestPilot CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="创建任务并运行工作流")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--doc", help="需求文档路径 (.md/.txt)")
    source.add_argument("--text", help="直接传入需求文本")
    run.add_argument("--title", default=None)
    run.add_argument("--target", default=None, help="目标适配器键，如 mock_shop / gin_vue_admin；默认使用 MOCK_API_BASE_URL 对应的 mock_shop")
    run.add_argument("--target-url", default=None, help="覆盖目标 base URL，例如 http://127.0.0.1:8888")
    run.add_argument("--auto-approve", action="store_true", help="跳过人工审核直接执行")
    run.set_defaults(func=cmd_run)

    approve = sub.add_parser("approve", help="批准等待审核的任务并恢复执行")
    approve.add_argument("--task-id", required=True)
    approve.add_argument("--all", action="store_true")
    approve.add_argument("--cases", default="")
    approve.set_defaults(func=cmd_approve)

    status = sub.add_parser("status", help="查看任务状态")
    status.add_argument("--task-id", required=True)
    status.set_defaults(func=cmd_status)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
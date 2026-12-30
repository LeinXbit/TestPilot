"""CLI for golden-dataset evaluation: run, compare, list, list-datasets."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from backend.config import get_settings
from backend.evaluation.dataset import DatasetError, list_datasets
from backend.evaluation.runner import compare_evaluations, run_evaluation
from backend.evaluation.store import EvaluationStore


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _fmt_num(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        if value == int(value) and abs(value) < 1e9:
            return f"{value:.2f}" if abs(value) >= 100 else f"{value:.4f}".rstrip("0").rstrip(".")
        return f"{value:.4f}"
    return str(value)


def _parse_scenarios(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [part.strip() for part in value.split(",") if part.strip()]


def _parse_overrides(args: argparse.Namespace) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for item in args.base_url or []:
        if "=" not in item:
            raise SystemExit(f"invalid --base-url '{item}', expected scenario=url")
        scenario, url = item.split("=", 1)
        if scenario.strip() and url.strip():
            overrides[scenario.strip()] = url.strip()
    if args.normal_url:
        overrides["normal"] = args.normal_url
    if args.bug_url:
        overrides["bug"] = args.bug_url
    return overrides


def _print_run_result(result: dict[str, Any], saved_path: str | None) -> None:
    m = result["metrics"]
    model = result.get("model") or {}
    dataset = result.get("dataset") or {}
    status = "PASSED" if result.get("passed") else "FAILED"
    print(f"Evaluation: {result['evaluation_id']}  [{status}]")
    print(f"  dataset : {dataset.get('id')}@{dataset.get('version')}  requirement_sha256={str(dataset.get('requirement_sha256') or '')[:12]}...")
    print(f"  model   : {model.get('name')} (provider={model.get('provider')}, mode={model.get('mode')}, override={model.get('model_override') or '-'})")
    print(f"  prompts : {str((result.get('prompts') or {}).get('prompt_bundle_hash') or '')[:16]}...")
    print(
        "  aggregate: "
        f"cases={m.get('cases_total')} executed={m.get('cases_executed')} "
        f"valid_case_rate={_fmt_num(m.get('valid_case_rate'))} "
        f"raw_accept={_fmt_num(m.get('raw_acceptance_rate'))} "
        f"dedup_rate={_fmt_num(m.get('dedup_rate'))} "
        f"coverage={_fmt_num(m.get('requirement_coverage'))} "
        f"req_extraction={_fmt_num(m.get('requirement_extraction_recall'))} "
        f"business_rules={_fmt_num(m.get('business_rule_recall'))} "
        f"business_scenarios={_fmt_num(m.get('business_scenario_recall'))} "
        f"business_transitions={_fmt_num(m.get('business_transition_recall'))} "
        f"api_mapping={_fmt_num(m.get('api_mapping_coverage'))} "
        f"detection={_fmt_num(m.get('defect_detection_rate'))} "
        f"false_positives={m.get('false_positives')} "
        f"pass_rate={_fmt_num(m.get('pass_rate'))} "
        f"tokens={m.get('tokens_total')} cost={_fmt_num(m.get('estimated_cost'))} {m.get('currency')} "
        f"duration={m.get('duration_ms')}ms"
    )
    for scenario in result.get("scenarios") or []:
        sm = scenario.get("metrics") or {}
        sc_status = "PASS" if scenario.get("passed") else "FAIL"
        print(
            f"  - scenario {scenario.get('id')} [{sc_status}] task={scenario.get('task_id')} "
            f"cases={sm.get('cases_total')} passed={sm.get('passed')} failed={sm.get('failed')} "
            f"valid_rate={_fmt_num(sm.get('valid_case_rate'))} raw_accept={_fmt_num(sm.get('raw_acceptance_rate'))} "
            f"dedup_rate={_fmt_num(sm.get('dedup_rate'))} coverage={_fmt_num(sm.get('requirement_coverage'))} "
            f"business={_fmt_num(sm.get('business_rule_recall'))}/{_fmt_num(sm.get('business_scenario_recall'))}/"
            f"{_fmt_num(sm.get('business_transition_recall'))} api_map={_fmt_num(sm.get('api_mapping_coverage'))} "
            f"req_extract={_fmt_num(sm.get('requirement_extraction_recall'))} "
            f"detected={sm.get('detected_defects_total')}/{sm.get('expected_defects_total')} "
            f"false_positives={sm.get('false_positives')}"
        )
        for hit in sm.get("defect_hits") or []:
            mark = "detected" if hit.get("detected") else "MISSED"
            print(f"      {hit.get('defect_id')} [{mark}] cases={','.join(hit.get('matched_case_keys') or []) or '-'}")
        if scenario.get("task_error"):
            print(f"      error: {scenario.get('task_error')}")
    failed = result.get("failed_checks") or []
    if failed:
        print("  failed checks:")
        for check in failed:
            print(
                f"      [{check.get('scope')}] {check.get('threshold')}: "
                f"actual={check.get('actual')} must be {check.get('comparator')} {check.get('value')}"
            )
    if saved_path:
        print(f"  saved   : {saved_path}")


def _cmd_run(args: argparse.Namespace) -> int:
    overrides = _parse_overrides(args)
    settings = get_settings()
    try:
        result = run_evaluation(
            args.dataset,
            settings=settings,
            scenario_ids=_parse_scenarios(args.scenarios),
            base_url_overrides=overrides,
            model_override=args.model_override,
            label=args.label or "",
            input_cost_per_1k=args.input_cost_per_1k,
            output_cost_per_1k=args.output_cost_per_1k,
            currency=args.currency,
            save=not args.no_save,
        )
    except DatasetError as exc:
        if args.json:
            _print_json({"error": str(exc)})
        else:
            print(f"Dataset error: {exc}", file=sys.stderr)
        return 2
    saved_path = None
    if not args.no_save:
        saved_path = str(EvaluationStore(settings).path_for(result["evaluation_id"]))
    if args.json:
        _print_json(result)
    else:
        _print_run_result(result, saved_path)
    if args.fail_on_threshold and not result.get("passed"):
        return 1
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    store = EvaluationStore(get_settings())
    try:
        old = store.load(args.old)
        if args.new:
            new = store.load(args.new)
        else:
            latest = store.latest()
            if latest is None:
                raise FileNotFoundError("no saved evaluations to compare against")
            new = latest
        comparison = compare_evaluations(old, new)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        if args.json:
            _print_json({"error": str(exc)})
        else:
            print(f"Compare error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        _print_json(comparison)
        return 0
    print(f"Compare: {comparison['old']['evaluation_id']} -> {comparison['new']['evaluation_id']}")
    print(f"  cases_total: {comparison['cases_total']['old']} -> {comparison['cases_total']['new']} (test case counts may differ)")
    for key in (
        "valid_case_rate",
        "raw_acceptance_rate",
        "dedup_rate",
        "requirement_coverage",
        "requirement_extraction_recall",
        "business_rule_recall",
        "business_scenario_recall",
        "business_transition_recall",
        "api_operation_coverage",
        "api_mapping_coverage",
        "defect_detection_rate",
        "false_positives",
        "pass_rate",
        "tokens_total",
        "estimated_cost",
        "duration_ms",
    ):
        entry = (comparison.get("metrics") or {}).get(key)
        if not entry:
            continue
        sign = "+" if entry["delta"] > 0 else ""
        print(f"  {key}: {_fmt_num(entry['old'])} -> {_fmt_num(entry['new'])} ({sign}{_fmt_num(entry['delta'])})")
    print(f"  improved   : {[i['metric'] for i in comparison.get('improved') or []]}")
    print(f"  regressions: {[r['metric'] for r in comparison.get('regressions') or []]}")
    for sid, item in (comparison.get("scenarios") or {}).items():
        if "only_in" in item:
            print(f"  scenario {sid}: only in {item['only_in']}")
            continue
        print(
            f"  scenario {sid}: old_passed={item.get('old_passed')} new_passed={item.get('new_passed')} "
            f"regressions={[r['metric'] for r in item.get('regressions') or []]}"
        )
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    items = EvaluationStore(get_settings()).list(limit=args.limit)
    if args.json:
        _print_json(items)
        return 0
    if not items:
        print("No saved evaluations.")
        return 0
    for item in items:
        m = item.get("metrics") or {}
        mark = "PASS" if item.get("passed") else "FAIL"
        print(
            f"{item.get('evaluation_id')}  [{mark}]  {item.get('generated_at')}  "
            f"model={(item.get('model') or {}).get('name')}  cases={m.get('cases_total')}  "
            f"detection={_fmt_num(m.get('defect_detection_rate'))}  false_positives={m.get('false_positives')}  "
            f"cost={_fmt_num(m.get('estimated_cost'))} {m.get('currency')}"
        )
    return 0


def _cmd_list_datasets(args: argparse.Namespace) -> int:
    items = list_datasets()
    if args.json:
        _print_json(items)
        return 0
    if not items:
        print("No golden datasets found.")
        return 0
    for item in items:
        print(
            f"{item['id']}@{item['version']}  {item['name']}  target={item['target_key']}  "
            f"scenarios={','.join(item['scenarios'])}  requirement_sha256={item['requirement_sha256'][:12]}..."
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.evaluation",
        description="TestPilot golden-dataset evaluation (deterministic metrics from real workflow runs)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Run a golden dataset evaluation")
    run.add_argument("--dataset", "-d", default="mock_shop_v2", help="Dataset id (default: mock_shop_v2)")
    run.add_argument("--scenarios", help="Comma-separated scenario ids (default: all in dataset)")
    run.add_argument("--normal-url", help="Override base URL for the normal scenario")
    run.add_argument("--bug-url", help="Override base URL for the bug scenario")
    run.add_argument("--base-url", action="append", metavar="SCENARIO=URL", help="Override base URL for any scenario")
    run.add_argument("--model-override", help="Per-run model override, e.g. local:qwen2.5:3b or cloud:model")
    run.add_argument("--label", default="", help="Human-readable label stored with the evaluation")
    run.add_argument("--input-cost-per-1k", type=float, default=0.0, help="Optional price per 1K input tokens")
    run.add_argument("--output-cost-per-1k", type=float, default=0.0, help="Optional price per 1K output tokens")
    run.add_argument("--currency", default="USD", help="Currency label for estimated cost (default: USD)")
    run.add_argument("--no-save", action="store_true", help="Do not persist the result JSON")
    run.add_argument("--fail-on-threshold", action="store_true", help="Exit with code 1 when any threshold check fails")
    run.add_argument("--json", action="store_true", help="Print the full result as JSON")
    run.set_defaults(func=_cmd_run)

    compare = sub.add_parser("compare", help="Compare two saved evaluations")
    compare.add_argument("--old", required=True, help="Older evaluation id or JSON path")
    compare.add_argument("--new", help="Newer evaluation id or JSON path (default: latest saved)")
    compare.add_argument("--json", action="store_true", help="Print comparison as JSON")
    compare.set_defaults(func=_cmd_compare)

    ls = sub.add_parser("list", help="List saved evaluations")
    ls.add_argument("--limit", type=int, default=20)
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(func=_cmd_list)

    ls_ds = sub.add_parser("list-datasets", help="List golden datasets")
    ls_ds.add_argument("--json", action="store_true")
    ls_ds.set_defaults(func=_cmd_list_datasets)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
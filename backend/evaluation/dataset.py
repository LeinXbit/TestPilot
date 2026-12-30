"""Versioned golden-dataset loading and integrity checks."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

DATASETS_DIR = Path(__file__).resolve().parent / "datasets"


class DatasetError(ValueError):
    """Raised when a golden dataset is missing, malformed or fails integrity checks."""


def _root(dataset_dir: str | Path | None = None) -> Path:
    return Path(dataset_dir) if dataset_dir else DATASETS_DIR


def list_datasets(dataset_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """List golden dataset descriptors (id, version, name, scenarios, threshold keys)."""
    root = _root(dataset_dir)
    items: list[dict[str, Any]] = []
    if not root.exists():
        return items
    for path in sorted(root.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or "id" not in data or "scenarios" not in data:
            continue
        items.append(
            {
                "id": str(data.get("id")),
                "version": str(data.get("version") or "0.0.0"),
                "name": str(data.get("name") or data.get("id")),
                "description": str(data.get("description") or ""),
                "target_key": str(data.get("target_key") or "mock_shop"),
                "scenarios": [str(s.get("id")) for s in data.get("scenarios") or [] if isinstance(s, dict)],
                "expected_defects": {
                    str(s.get("id")): len(s.get("expected_defects") or [])
                    for s in data.get("scenarios") or []
                    if isinstance(s, dict)
                },
                "requirement_sha256": str(data.get("requirement_sha256") or ""),
            }
        )
    return items


def _validate_expected_requirement_specs(specs: Any) -> None:
    """Validate optional fixed requirement-extraction specs (golden dataset v2+)."""
    if specs is None:
        return
    if not isinstance(specs, list):
        raise DatasetError("dataset 'expected_requirement_specs' must be a list")
    seen: set[str] = set()
    for item in specs:
        if not isinstance(item, dict) or not item.get("id"):
            raise DatasetError("expected_requirement_specs items need an id")
        item_id = str(item["id"])
        if item_id in seen:
            raise DatasetError(f"duplicate expected_requirement_specs id '{item_id}'")
        seen.add(item_id)
        for key in ("all_keywords", "any_keywords", "all_keyword_groups", "keywords"):
            if key in item and not isinstance(item[key], list):
                raise DatasetError(f"expected_requirement_specs.{item_id} '{key}' must be a list")
        groups = item.get("all_keyword_groups") or []
        if any(not isinstance(group, list) for group in groups):
            raise DatasetError(
                f"expected_requirement_specs.{item_id} all_keyword_groups must be a list of lists"
            )
        if not any(item.get(key) for key in ("all_keywords", "any_keywords", "all_keyword_groups", "keywords")):
            raise DatasetError(
                f"expected_requirement_specs.{item_id} needs at least one keyword matcher"
            )


def _validate_expected_business(business: Any) -> None:
    """Validate optional expected business-model coverage specs (golden dataset v2+)."""
    if business is None:
        return
    if not isinstance(business, dict):
        raise DatasetError("dataset 'expected_business' must be an object")
    for section in ("rules", "scenarios", "transitions", "api_operations", "api_mapping"):
        if section in business and not isinstance(business[section], list):
            raise DatasetError(f"expected_business '{section}' must be a list")
    for section in ("rules", "scenarios", "transitions"):
        seen: set[str] = set()
        for item in business.get(section) or []:
            if not isinstance(item, dict) or not item.get("id"):
                raise DatasetError(f"expected_business.{section} items need an id")
            item_id = str(item["id"])
            if item_id in seen:
                raise DatasetError(f"duplicate expected_business.{section} id '{item_id}'")
            seen.add(item_id)
            for key in ("title", "all_keywords", "any_keywords", "all_keyword_groups"):
                if key in item and key != "title" and not isinstance(item[key], list):
                    raise DatasetError(f"expected_business.{section}.{item_id} '{key}' must be a list")
            groups = item.get("all_keyword_groups") or []
            if any(not isinstance(group, list) for group in groups):
                raise DatasetError(f"expected_business.{section}.{item_id} all_keyword_groups must be a list of lists")
    for item in business.get("api_operations") or []:
        if not isinstance(item, dict) or not item.get("operation"):
            raise DatasetError("expected_business.api_operations items need an operation")
    for item in business.get("api_mapping") or []:
        if not isinstance(item, dict) or not item.get("operation"):
            raise DatasetError("expected_business.api_mapping items need an operation")
        for key in ("requirement_keywords", "action_keywords"):
            if key in item and not isinstance(item[key], list):
                raise DatasetError(f"expected_business.api_mapping '{key}' must be a list")


def load_dataset(dataset_id: str, dataset_dir: str | Path | None = None) -> dict[str, Any]:
    """Load one dataset JSON by id and verify structural fields."""
    root = _root(dataset_dir)
    path = root / f"{dataset_id}.json"
    if not path.exists():
        # Allow passing a direct JSON path for external/experimental datasets.
        candidate = Path(dataset_id)
        if candidate.exists() and candidate.suffix == ".json":
            path = candidate
            root = candidate.parent
        else:
            raise DatasetError(f"dataset '{dataset_id}' not found under {root}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"dataset '{dataset_id}' cannot be parsed: {exc}") from exc
    if not isinstance(data, dict):
        raise DatasetError("dataset root must be a JSON object")
    for field in ("id", "version", "target_key", "requirement_file", "scenarios"):
        if not data.get(field):
            raise DatasetError(f"dataset missing required field '{field}'")
    if not isinstance(data["scenarios"], list):
        raise DatasetError("dataset 'scenarios' must be a list")
    seen: set[str] = set()
    for scenario in data["scenarios"]:
        if not isinstance(scenario, dict) or not scenario.get("id"):
            raise DatasetError("every scenario must be an object with an 'id'")
        sid = str(scenario["id"])
        if sid in seen:
            raise DatasetError(f"duplicate scenario id '{sid}'")
        seen.add(sid)
        if "expected_defects" in scenario and not isinstance(scenario["expected_defects"], list):
            raise DatasetError(f"scenario '{sid}' expected_defects must be a list")
    _validate_expected_requirement_specs(data.get("expected_requirement_specs"))
    _validate_expected_business(data.get("expected_business"))
    data["_dataset_path"] = str(path)
    data["_dataset_dir"] = str(root)
    return data


def load_requirement_text(dataset: dict[str, Any], *, verify_hash: bool = True) -> tuple[str, str]:
    """Read the fixed requirement snapshot; returns (text, sha256).

    Raises DatasetError on path traversal or hash mismatch so comparisons stay reproducible.
    """
    root = Path(dataset.get("_dataset_dir") or DATASETS_DIR).resolve()
    rel = str(dataset.get("requirement_file") or "")
    req_path = (root / rel).resolve()
    try:
        req_path.relative_to(root)
    except ValueError as exc:
        raise DatasetError("requirement_file must stay inside the dataset directory") from exc
    if not req_path.exists():
        raise DatasetError(f"requirement snapshot missing: {rel}")
    raw = req_path.read_bytes()
    # Hash canonical LF-normalized text so the snapshot stays reproducible across
    # LF/CRLF checkouts (Windows autocrlf) without weakening integrity checks.
    text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    expected = str(dataset.get("requirement_sha256") or "")
    if verify_hash and expected and digest != expected:
        raise DatasetError(
            f"requirement snapshot hash mismatch: expected {expected[:12]}..., got {digest[:12]}..."
        )
    return text, digest


def get_scenario(dataset: dict[str, Any], scenario_id: str) -> dict[str, Any]:
    for scenario in dataset.get("scenarios") or []:
        if str(scenario.get("id")) == scenario_id:
            return scenario
    raise DatasetError(f"scenario '{scenario_id}' not found in dataset '{dataset.get('id')}'")
"""File-backed storage for golden-dataset evaluation results."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from backend.config import Settings, get_settings


class EvaluationStore:
    """Persist evaluation JSON records under ``{runs_dir}/evaluations``."""

    def __init__(self, settings: Settings | None = None, root: str | Path | None = None) -> None:
        self.settings = settings or get_settings()
        self.root = Path(root) if root is not None else Path(self.settings.runs_dir) / "evaluations"
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _safe_id(identifier: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", identifier.strip())
        return cleaned or "evaluation"

    def path_for(self, evaluation_id: str) -> Path:
        return self.root / f"{self._safe_id(evaluation_id)}.json"

    def save(self, result: dict[str, Any]) -> Path:
        evaluation_id = str(result.get("evaluation_id") or "")
        if not evaluation_id:
            raise ValueError("evaluation result must include evaluation_id")
        path = self.path_for(evaluation_id)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return path

    def load(self, identifier: str) -> dict[str, Any]:
        raw_identifier = str(identifier or "").strip()
        if (
            not raw_identifier
            or "/" in raw_identifier
            or "\\" in raw_identifier
            or ".." in raw_identifier
            or Path(raw_identifier).is_absolute()
        ):
            raise ValueError("evaluation identifier must be an evaluation id, not a filesystem path")
        path = self.path_for(raw_identifier)
        if not path.exists():
            # Allow suffix matching for short ids if unambiguous.
            matches = sorted(p for p in self.root.glob("*.json") if p.stem.startswith(raw_identifier))
            if not matches:
                raise FileNotFoundError(f"evaluation '{raw_identifier}' not found")
            path = matches[-1]
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"evaluation file {path} is not a JSON object")
        return data

    @staticmethod
    def _summary(data: dict[str, Any], path: Path) -> dict[str, Any]:
        return {
            "evaluation_id": data.get("evaluation_id"),
            "label": data.get("label") or "",
            "generated_at": data.get("generated_at"),
            "system_version": data.get("system_version"),
            "dataset": data.get("dataset"),
            "model": data.get("model"),
            "passed": bool(data.get("passed")),
            "thresholds": data.get("thresholds") or {},
            "metrics": data.get("metrics") or {},
            "failed_checks": data.get("failed_checks") or [],
            "scenario_ids": [s.get("id") for s in data.get("scenarios") or []],
            "path": str(path),
        }

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        items: list[tuple[str, dict[str, Any], Path]] = []
        for path in self.root.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict) or not data.get("evaluation_id"):
                continue
            items.append((str(data.get("generated_at") or ""), data, path))
        items.sort(key=lambda row: (row[0], row[2].stem), reverse=True)
        return [self._summary(data, path) for _, data, path in items[: max(1, int(limit))]]

    def latest(self) -> dict[str, Any] | None:
        items = self.list(limit=1)
        if not items:
            return None
        return self.load(str(items[0]["evaluation_id"]))
"""Read-only API for golden-dataset evaluation results (Stage 3)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from backend.config import get_settings
from backend.evaluation.dataset import DatasetError, list_datasets, load_dataset
from backend.evaluation.runner import compare_evaluations
from backend.evaluation.store import EvaluationStore

router = APIRouter(prefix="/api/evaluations", tags=["evaluations"])


@router.get("/datasets")
def evaluation_datasets_endpoint() -> dict:
    items = list_datasets()
    detailed = []
    for item in items:
        try:
            data = load_dataset(item["id"])
            item = {**item, "thresholds": data.get("thresholds") or {}, "scenarios_detail": data.get("scenarios") or []}
        except DatasetError:
            pass
        detailed.append(item)
    return {"items": detailed, "total": len(detailed)}


@router.get("/compare")
def evaluation_compare_endpoint(
    old: str = Query(..., description="Older evaluation id or JSON path"),
    new: str | None = Query(default=None, description="Newer evaluation id (default: latest)"),
) -> dict:
    store = EvaluationStore(get_settings())
    try:
        old_data = store.load(old)
        if new:
            new_data = store.load(new)
        else:
            latest = store.latest()
            if latest is None:
                raise HTTPException(status_code=404, detail="no saved evaluations to compare against")
            new_data = latest
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return compare_evaluations(old_data, new_data)


@router.get("")
def list_evaluations_endpoint(limit: int = Query(default=20, ge=1, le=200)) -> dict:
    items = EvaluationStore(get_settings()).list(limit=limit)
    return {"items": items, "total": len(items)}


@router.get("/{evaluation_id}")
def get_evaluation_endpoint(evaluation_id: str) -> dict:
    store = EvaluationStore(get_settings())
    try:
        return store.load(evaluation_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
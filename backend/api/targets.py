from __future__ import annotations

from fastapi import APIRouter, HTTPException

from backend.config import get_settings
from backend.schemas.target import TargetCreate, TargetUpdate
from backend.services.targets import (
    create_target,
    delete_target,
    get_target,
    inspect_target,
    list_targets,
    update_target,
)
from backend.targets import list_adapters

router = APIRouter(prefix="/api/targets", tags=["targets"])


@router.get("")
def targets_endpoint() -> dict:
    settings = get_settings()
    builtin = list_adapters(settings)
    configured = list_targets(settings)
    return {
        "targets": builtin,
        "builtin": builtin,
        "configured": configured,
        "default_target": None,
        "explicit_target_required": True,
        "adapter_types": ["openapi", "postman", "http", "gin_vue_admin", "mock_shop"],
    }


@router.post("", status_code=201)
def create_target_endpoint(payload: TargetCreate) -> dict:
    try:
        return create_target(payload, get_settings())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{target_id}")
def get_target_endpoint(target_id: str) -> dict:
    target = get_target(target_id, get_settings())
    if target is None:
        raise HTTPException(status_code=404, detail=f"target {target_id} not found")
    return target


@router.put("/{target_id}")
@router.patch("/{target_id}")
def update_target_endpoint(target_id: str, payload: TargetUpdate) -> dict:
    try:
        return update_target(target_id, payload, get_settings())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"target {target_id} not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{target_id}")
def delete_target_endpoint(target_id: str) -> dict:
    if not delete_target(target_id):
        raise HTTPException(status_code=404, detail=f"target {target_id} not found")
    return {"deleted": True, "id": target_id}


@router.post("/{target_key}/check")
def check_target_endpoint(target_key: str) -> dict:
    """Environment Inspector: readiness report before running a task."""
    return inspect_target(target_key, get_settings())
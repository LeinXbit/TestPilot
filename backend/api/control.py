from __future__ import annotations

from fastapi import APIRouter, HTTPException

from backend.config import get_settings
from backend.llm.management import (
    ModelProfileInput,
    ModelRoutingInput,
    ProfileTestInput,
    RollbackInput as ModelRollbackInput,
    delete_profile,
    save_profile,
    save_routing,
    test_profile_connection,
    rollback_models,
)
from backend.services.knowledge_config import (
    KnowledgeCreateInput,
    create_knowledge_document,
    delete_knowledge_document,
    reindex_knowledge,
)
from backend.services.runtime_config import (
    RollbackInput as RuntimeRollbackInput,
    RuntimeConfigInput,
    RuntimeProfileInput,
    RuntimeTestInput,
    delete_runtime_profile,
    rollback_runtimes,
    runtime_records,
    save_runtime_config,
    save_runtime_profile,
    test_runtime_profile,
)
from backend.services.system_config import (
    SystemRollbackInput,
    SystemSettingsInput,
    rollback_system_settings,
    save_system_settings,
)

router = APIRouter(prefix="/api", tags=["control-plane"])


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


# ------------------------------------------------------------------ model providers
@router.post("/system/models/profiles", status_code=201)
def create_model_profile_endpoint(payload: ModelProfileInput) -> dict:
    try:
        return save_profile(payload, get_settings())
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.put("/system/models/profiles/{name}")
def update_model_profile_endpoint(name: str, payload: ModelProfileInput) -> dict:
    try:
        return save_profile(payload.model_copy(update={"name": name}), get_settings())
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.delete("/system/models/profiles/{name}")
def delete_model_profile_endpoint(name: str, expected_version: int | None = None) -> dict:
    try:
        return delete_profile(name, get_settings(), expected_version=expected_version)
    except KeyError as exc:
        raise _not_found(f"Provider {name} 不存在") from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/system/models/test")
def test_model_profile_inline_endpoint(payload: ProfileTestInput) -> dict:
    return test_profile_connection(payload=payload, settings=get_settings())


@router.post("/system/models/profiles/{name}/test")
def test_model_profile_saved_endpoint(name: str) -> dict:
    return test_profile_connection(name=name, settings=get_settings())


@router.put("/system/models/routing")
def update_model_routing_endpoint(payload: ModelRoutingInput) -> dict:
    try:
        return save_routing(payload, get_settings())
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/system/models/rollback")
def rollback_models_endpoint(payload: ModelRollbackInput) -> dict:
    try:
        return rollback_models(
            payload.version, payload.note, get_settings(), expected_version=payload.expected_version
        )
    except ValueError as exc:
        raise _bad_request(exc) from exc


# ------------------------------------------------------------------ agent runtimes
@router.post("/system/runtimes/profiles", status_code=201)
def create_runtime_profile_endpoint(payload: RuntimeProfileInput) -> dict:
    try:
        return save_runtime_profile(payload, get_settings())
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.put("/system/runtimes/profiles/{name}")
def update_runtime_profile_endpoint(name: str, payload: RuntimeProfileInput) -> dict:
    try:
        data = payload.model_copy(update={"name": name})
        return save_runtime_profile(data, get_settings())
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.delete("/system/runtimes/profiles/{name}")
def delete_runtime_profile_endpoint(name: str, expected_version: int | None = None) -> dict:
    try:
        return delete_runtime_profile(name, get_settings(), expected_version=expected_version)
    except KeyError as exc:
        raise _not_found(f"Runtime Profile {name} 不存在") from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.put("/system/runtimes/config")
def update_runtime_config_endpoint(payload: RuntimeConfigInput) -> dict:
    try:
        return save_runtime_config(payload, get_settings())
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/system/runtimes/test")
def test_runtime_profile_inline_endpoint(payload: RuntimeTestInput) -> dict:
    try:
        return test_runtime_profile(payload=payload, settings=get_settings())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/system/runtimes/profiles/{name}/test")
def test_runtime_profile_saved_endpoint(name: str) -> dict:
    return test_runtime_profile(name=name, settings=get_settings())


@router.post("/system/runtimes/rollback")
def rollback_runtimes_endpoint(payload: RuntimeRollbackInput) -> dict:
    try:
        return rollback_runtimes(
            payload.version, payload.note, get_settings(), expected_version=payload.expected_version
        )
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/system/runtimes/records")
def runtime_records_endpoint(limit: int = 30) -> dict:
    return {"items": runtime_records(limit)}


# ------------------------------------------------------------------ system settings
@router.put("/system/settings")
def update_system_settings_endpoint(payload: SystemSettingsInput) -> dict:
    try:
        return save_system_settings(payload, get_settings())
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/system/settings/rollback")
def rollback_system_settings_endpoint(payload: SystemRollbackInput) -> dict:
    try:
        return rollback_system_settings(
            payload.version, payload.note, expected_version=payload.expected_version
        )
    except ValueError as exc:
        raise _bad_request(exc) from exc


# ------------------------------------------------------------------ knowledge base
@router.post("/knowledge/documents", status_code=201)
def create_knowledge_document_endpoint(payload: KnowledgeCreateInput) -> dict:
    try:
        return create_knowledge_document(payload, get_settings())
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.delete("/knowledge/documents/{doc_id}")
def delete_knowledge_document_endpoint(doc_id: int) -> dict:
    try:
        return delete_knowledge_document(doc_id, get_settings())
    except KeyError as exc:
        raise _not_found(f"知识文档 {doc_id} 不存在") from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/knowledge/reindex")
def reindex_knowledge_endpoint() -> dict:
    try:
        return reindex_knowledge(get_settings())
    except ValueError as exc:
        raise _bad_request(exc) from exc
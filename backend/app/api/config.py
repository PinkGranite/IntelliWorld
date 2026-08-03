from collections.abc import Mapping

from fastapi import APIRouter, Depends, HTTPException

from app.config import ModelStage, Settings, StageModelConfig, get_settings
from app.providers import ProviderRegistry
from app.providers.base import ProviderConfigurationError
from app.schemas import (
    ActiveConfigurationResponse,
    ModelConfigurationUpdateRequest,
    StageConfiguration,
)
from app.services.runtime_config import (
    RuntimeSettings,
    active_model_config,
    model_overrides_active,
    reset_model_overrides,
    save_model_overrides,
    validate_model_config,
)

router = APIRouter(prefix="/config", tags=["configuration"])


@router.get("/active", response_model=ActiveConfigurationResponse)
async def active_configuration(
    settings: Settings = Depends(get_settings),
) -> ActiveConfigurationResponse:
    return _configuration_response(settings, active_model_config(settings))


@router.put("/models", response_model=ActiveConfigurationResponse)
async def update_model_configuration(
    request: ModelConfigurationUpdateRequest,
    settings: Settings = Depends(get_settings),
) -> ActiveConfigurationResponse:
    updates = {
        stage: StageModelConfig.model_validate(configuration.model_dump())
        for stage, configuration in request.models.items()
    }
    merged = active_model_config(settings)
    merged.update(updates)
    try:
        validate_model_config(merged)
        ProviderRegistry.from_settings(RuntimeSettings(base=settings, models=merged))
    except (ProviderConfigurationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    saved = save_model_overrides(settings, updates)
    return _configuration_response(settings, saved)


@router.delete("/models", response_model=ActiveConfigurationResponse)
async def restore_model_configuration(
    settings: Settings = Depends(get_settings),
) -> ActiveConfigurationResponse:
    return _configuration_response(settings, reset_model_overrides(settings))


def _configuration_response(
    settings: Settings,
    models: Mapping[ModelStage, StageModelConfig],
) -> ActiveConfigurationResponse:
    return ActiveConfigurationResponse(
        models={
            stage: StageConfiguration.model_validate(configuration)
            for stage, configuration in models.items()
        },
        limits={
            "max_upload_bytes": settings.max_upload_bytes,
            "max_url_bytes": settings.max_url_bytes,
            "max_document_pages": settings.max_document_pages,
            "max_chunks_per_document": settings.max_chunks_per_document,
            "max_graph_hops": settings.max_graph_hops,
            "max_graph_nodes": settings.max_graph_nodes,
            "max_graph_edges": settings.max_graph_edges,
        },
        model_overrides_active=model_overrides_active(settings),
    )

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.config import ModelStage, Settings, StageModelConfig

logger = logging.getLogger("intelliworld.runtime_config")

CONFIG_VERSION: Literal[1] = 1
CONFIG_FILENAME = "model-overrides.json"

GENERATION_PROVIDERS = frozenset({"mock", "anthropic", "openrouter"})
EMBEDDING_PROVIDERS = frozenset({"mock", "openrouter", "voyage"})


class RuntimeModelOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = CONFIG_VERSION
    models: dict[ModelStage, StageModelConfig]


@dataclass(frozen=True)
class RuntimeSettings:
    """Settings facade that replaces only the stage model mapping."""

    base: Settings
    models: Mapping[ModelStage, StageModelConfig]

    def __getattr__(self, name: str) -> Any:
        return getattr(self.base, name)


def model_override_path(settings: Settings) -> Path:
    return settings.data_dir / CONFIG_FILENAME


def model_overrides_active(settings: Settings) -> bool:
    return model_override_path(settings).is_file()


def active_model_config(settings: Settings) -> dict[ModelStage, StageModelConfig]:
    models = dict(settings.stage_models)
    path = model_override_path(settings)
    if not path.is_file():
        return models

    try:
        payload = RuntimeModelOverrides.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError, ValueError) as exc:
        logger.error("ignoring invalid runtime model configuration at %s: %s", path, exc)
        return models
    models.update(payload.models)
    return models


def runtime_settings(settings: Settings) -> RuntimeSettings:
    return RuntimeSettings(base=settings, models=active_model_config(settings))


def validate_model_config(models: Mapping[ModelStage, StageModelConfig]) -> None:
    unsupported = set(models).difference(settings_stage_names())
    if unsupported:
        raise ValueError(f"unsupported model stage(s): {', '.join(sorted(unsupported))}")

    for stage, config in models.items():
        provider = config.provider.casefold()
        allowed = EMBEDDING_PROVIDERS if stage == "embedding" else GENERATION_PROVIDERS
        if provider not in allowed:
            choices = ", ".join(sorted(allowed))
            raise ValueError(
                f"provider '{config.provider}' is not supported for {stage}; choose {choices}"
            )
        if stage == "embedding" and config.dimension is None:
            raise ValueError("embedding dimension is required")


def save_model_overrides(
    settings: Settings,
    updates: Mapping[ModelStage, StageModelConfig],
) -> dict[ModelStage, StageModelConfig]:
    models = active_model_config(settings)
    models.update(updates)
    validate_model_config(models)
    payload = RuntimeModelOverrides(models=models)
    path = model_override_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(payload.model_dump_json(indent=2))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink(missing_ok=True)
    return models


def reset_model_overrides(settings: Settings) -> dict[ModelStage, StageModelConfig]:
    model_override_path(settings).unlink(missing_ok=True)
    return dict(settings.stage_models)


def settings_stage_names() -> frozenset[str]:
    return frozenset(
        {
            "extraction",
            "resolution",
            "summarization",
            "query_planning",
            "answer",
            "citation_audit",
            "embedding",
            "research_memory",
        }
    )

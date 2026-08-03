from pathlib import Path

from app.config import Settings, StageModelConfig
from app.providers import ProviderRegistry
from app.services.runtime_config import (
    active_model_config,
    model_overrides_active,
    reset_model_overrides,
    runtime_settings,
    save_model_overrides,
)


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        environment="test",
        data_dir=tmp_path,
        extraction_provider="mock",
        resolution_provider="mock",
        summarization_provider="mock",
        query_planning_provider="mock",
        answer_provider="mock",
        citation_audit_provider="mock",
        embedding_provider="mock",
        research_memory_provider="mock",
    )


def test_runtime_model_overrides_are_persistent_and_provider_ready(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    updated = StageModelConfig(provider="mock", model="answer-custom-v2")

    saved = save_model_overrides(settings, {"answer": updated})

    assert saved["answer"].model == "answer-custom-v2"
    assert model_overrides_active(settings) is True
    assert active_model_config(settings)["answer"].model == "answer-custom-v2"
    assert ProviderRegistry.from_settings(runtime_settings(settings)).snapshot()["answer"] == {
        "provider": "mock",
        "model": "answer-custom-v2",
    }

    restored = reset_model_overrides(settings)
    assert restored["answer"].model == settings.answer_model
    assert model_overrides_active(settings) is False


def test_invalid_runtime_file_falls_back_to_environment_defaults(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    (tmp_path / "model-overrides.json").write_text("not-json", encoding="utf-8")

    active = active_model_config(settings)

    assert active["answer"].model == settings.answer_model

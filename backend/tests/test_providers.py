import json

import httpx
import pytest
from pydantic import BaseModel

from app.providers.base import StructuredOutputError, json_schema_for
from app.providers.mock import MockEmbeddingProvider, MockGenerationProvider
from app.providers.openrouter import (
    OpenRouterEmbeddingProvider,
    OpenRouterGenerationProvider,
)
from app.providers.registry import ProviderRegistry


class DemoSchema(BaseModel):
    name: str
    count: int = 0


class SettingsStub:
    anthropic_api_key = None
    anthropic_base_url = None
    voyage_api_key = None
    voyage_base_url = None
    openrouter_api_key = None
    openrouter_base_url = None
    models = {
        "extraction": {"provider": "mock", "model": "extract-v1"},
        "resolution": {"provider": "mock", "model": "resolve-v1"},
        "summarization": {"provider": "mock", "model": "summary-v1"},
        "query_planning": {"provider": "mock", "model": "plan-v1"},
        "answer": {"provider": "mock", "model": "answer-v1"},
        "citation_audit": {"provider": "mock", "model": "audit-v1"},
        "embedding": {"provider": "mock", "model": "embed-v1", "dimension": 8},
    }


def test_json_schema_for_closes_nested_object_definitions() -> None:
    schema = json_schema_for(
        {
            "type": "object",
            "properties": {
                "outer": {
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                }
            },
        }
    )

    assert schema["additionalProperties"] is False
    assert schema["properties"]["outer"]["additionalProperties"] is False


def test_json_schema_for_moves_unsupported_constraints_to_description() -> None:
    schema = json_schema_for(
        {
            "type": "object",
            "properties": {
                "confidence": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                },
                "name": {"type": "string", "minLength": 1},
            },
        }
    )

    confidence = schema["properties"]["confidence"]
    name = schema["properties"]["name"]
    assert "minimum" not in confidence
    assert "maximum" not in confidence
    assert confidence["description"] == (
        "Must be greater than or equal to 0. "
        "Must be less than or equal to 1."
    )
    assert "minLength" not in name
    assert name["description"] == "Must contain at least 1 characters."


@pytest.mark.asyncio
async def test_mock_generation_provider_validates_structured_output() -> None:
    provider = MockGenerationProvider(responses=[{"count": 3}])

    with pytest.raises(StructuredOutputError, match="validation failed"):
        await provider.generate_structured("system", "user", DemoSchema)


@pytest.mark.asyncio
async def test_mock_embedding_provider_returns_configured_dimension() -> None:
    provider = MockEmbeddingProvider(dimension=4)

    result = await provider.embed(["delta graph"], input_type="query")

    assert result.dimension == 4
    assert len(result.vectors) == 1
    assert len(result.vectors[0]) == 4


def test_provider_registry_from_settings_supports_stage_specific_models() -> None:
    registry = ProviderRegistry.from_settings(SettingsStub())

    snapshot = registry.snapshot()

    assert snapshot["answer"] == {"provider": "mock", "model": "answer-v1"}
    assert snapshot["resolution"] == {"provider": "mock", "model": "resolve-v1"}
    assert snapshot["embedding"] == {"provider": "mock", "model": "embed-v1"}


@pytest.mark.asyncio
async def test_openrouter_generation_uses_strict_schema_and_routing() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "gen-1",
                "model": "anthropic/claude-haiku-4.5",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps({"name": "GraphRAG", "count": 2})
                        },
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 6,
                    "total_tokens": 16,
                    "cost": 0.00004,
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenRouterGenerationProvider(
            model="anthropic/claude-haiku-4.5",
            api_key="test-key",
            reasoning_effort="none",
            client=client,
        )
        result = await provider.generate_structured("system", "user", DemoSchema)

    payload = json.loads(requests[0].content)
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["strict"] is True
    assert "JSON_SCHEMA" in payload["messages"][0]["content"]
    assert '"name"' in payload["messages"][0]["content"]
    assert payload["provider"] == {
        "allow_fallbacks": True,
        "require_parameters": True,
        "data_collection": "deny",
    }
    assert payload["reasoning"] == {"effort": "none", "exclude": True}
    assert result.data == {"name": "GraphRAG", "count": 2}
    assert result.usage.total_tokens == 16
    assert result.usage.estimated_cost_usd == 0.00004


@pytest.mark.asyncio
async def test_openrouter_embedding_preserves_order_and_dimension() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "emb-1",
                "model": "voyageai/voyage-4",
                "data": [
                    {"index": 1, "embedding": [0.3, 0.4]},
                    {"index": 0, "embedding": [0.1, 0.2]},
                ],
                "usage": {"prompt_tokens": 4, "total_tokens": 4},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenRouterEmbeddingProvider(
            model="voyageai/voyage-4",
            api_key="test-key",
            dimension=2,
            client=client,
        )
        result = await provider.embed(["paper", "query"], input_type="document")

    payload = json.loads(requests[0].content)
    assert payload["dimensions"] == 2
    assert payload["input_type"] == "document"
    assert result.vectors == [[0.1, 0.2], [0.3, 0.4]]
    assert result.dimension == 2


def test_provider_registry_supports_openrouter_for_generation_and_embedding() -> None:
    class OpenRouterSettings(SettingsStub):
        openrouter_api_key = "test-key"
        models = {
            **SettingsStub.models,
            "answer": {
                "provider": "openrouter",
                "model": "anthropic/claude-sonnet-4.6",
                "max_tokens": 2048,
                "max_retries": 3,
            },
            "embedding": {
                "provider": "openrouter",
                "model": "voyageai/voyage-4",
                "dimension": 1024,
            },
        }

    snapshot = ProviderRegistry.from_settings(OpenRouterSettings()).snapshot()

    assert snapshot["answer"] == {
        "provider": "openrouter",
        "model": "anthropic/claude-sonnet-4.6",
    }
    assert snapshot["embedding"] == {
        "provider": "openrouter",
        "model": "voyageai/voyage-4",
    }

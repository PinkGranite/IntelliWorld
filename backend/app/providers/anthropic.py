from __future__ import annotations

import json
from typing import Any

import httpx

from .base import (
    GenerationResult,
    ModelUsage,
    ProviderConfigurationError,
    ProviderRequestError,
    SchemaInput,
    StructuredOutputError,
    json_schema_for,
    validate_structured_data,
)


class AnthropicGenerationProvider:
    provider_name = "anthropic"

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None,
        temperature: float = 0,
        max_tokens: int = 4096,
        timeout_seconds: float = 120,
        base_url: str = "https://api.anthropic.com",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not model:
            raise ProviderConfigurationError("Anthropic model is required")
        if not api_key:
            raise ProviderConfigurationError("ANTHROPIC_API_KEY is required")
        self.model = model
        self._api_key = api_key
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._timeout = timeout_seconds
        self._base_url = base_url.rstrip("/")
        self._client = client

    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: SchemaInput,
    ) -> GenerationResult:
        payload = {
            "model": self.model,
            "max_tokens": self._max_tokens,
            "temperature": self._temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
            "output_config": {
                "format": {
                    "type": "json_schema",
                    "schema": json_schema_for(schema),
                }
            },
        }
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=self._timeout)
        try:
            response = await client.post(
                f"{self._base_url}/v1/messages", headers=headers, json=payload
            )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            detail = _response_detail(getattr(exc, "response", None))
            raise ProviderRequestError(
                f"Anthropic request failed{': ' + detail if detail else ''}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

        stop_reason = body.get("stop_reason")
        if stop_reason in {"max_tokens", "refusal"}:
            raise StructuredOutputError(
                f"Anthropic did not produce structured output: {stop_reason}"
            )
        raw_text = "".join(
            block.get("text", "")
            for block in body.get("content", [])
            if block.get("type") == "text"
        )
        try:
            decoded = json.loads(raw_text)
        except (json.JSONDecodeError, TypeError) as exc:
            raise StructuredOutputError("Anthropic returned invalid JSON") from exc
        if not isinstance(decoded, dict):
            raise StructuredOutputError("Anthropic structured output root is not an object")
        data = validate_structured_data(decoded, schema)
        raw_usage = body.get("usage") or {}
        usage = ModelUsage(
            input_tokens=int(raw_usage.get("input_tokens", 0)),
            output_tokens=int(raw_usage.get("output_tokens", 0)),
            total_tokens=int(raw_usage.get("input_tokens", 0))
            + int(raw_usage.get("output_tokens", 0)),
        )
        return GenerationResult(
            data=data,
            raw_text=raw_text,
            provider=self.provider_name,
            model=self.model,
            usage=usage,
            request_id=body.get("id"),
        )


def _response_detail(response: Any) -> str:
    if response is None:
        return ""
    try:
        data = response.json()
        error = data.get("error", data)
        if isinstance(error, dict):
            return str(error.get("message") or error)
        return str(error)
    except (ValueError, AttributeError):
        return str(getattr(response, "text", ""))[:500]

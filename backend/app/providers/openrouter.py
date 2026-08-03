from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from .base import (
    EmbeddingResult,
    GenerationResult,
    ModelUsage,
    ProviderConfigurationError,
    ProviderRequestError,
    SchemaInput,
    StructuredOutputError,
    json_schema_for,
    validate_structured_data,
)

_RETRYABLE_STATUS_CODES = {429, 502, 503, 529}
_MAX_RETRY_DELAY_SECONDS = 60.0


class OpenRouterGenerationProvider:
    provider_name = "openrouter"

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None,
        temperature: float = 0,
        max_tokens: int = 4096,
        timeout_seconds: float = 120,
        max_retries: int = 2,
        reasoning_effort: str | None = None,
        base_url: str = "https://openrouter.ai/api/v1",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not model:
            raise ProviderConfigurationError("OpenRouter model is required")
        if not api_key:
            raise ProviderConfigurationError(
                "IW_OPENROUTER_API_KEY or OPENROUTER_API_KEY is required"
            )
        self.model = model
        self._api_key = api_key
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._timeout = timeout_seconds
        self._max_retries = max(0, max_retries)
        self._reasoning_effort = reasoning_effort
        self._base_url = base_url.rstrip("/")
        self._client = client

    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: SchemaInput,
    ) -> GenerationResult:
        schema_payload = json_schema_for(schema)
        schema_text = json.dumps(
            schema_payload,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        f"{system_prompt}\n\n"
                        "Return one valid JSON object matching this exact JSON Schema. "
                        "Do not add keys that are absent from the schema.\n"
                        f"JSON_SCHEMA\n{schema_text}"
                    ),
                },
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "intelliworld_output",
                    "strict": True,
                    "schema": schema_payload,
                },
            },
            "provider": _provider_routing(require_parameters=True),
        }
        if self._reasoning_effort:
            payload["reasoning"] = {
                "effort": self._reasoning_effort,
                "exclude": True,
            }
        body, response = await self._post("chat/completions", payload)

        choices = body.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ProviderRequestError("OpenRouter returned no completion choice")
        choice = choices[0]
        finish_reason = choice.get("finish_reason")
        message = choice.get("message") or {}
        if finish_reason in {"length", "content_filter"} or message.get("refusal"):
            raise StructuredOutputError(
                f"OpenRouter did not produce structured output: "
                f"{message.get('refusal') or finish_reason}"
            )
        raw_text = _message_text(message.get("content"))
        try:
            decoded = json.loads(raw_text)
        except (json.JSONDecodeError, TypeError) as exc:
            raise StructuredOutputError("OpenRouter returned invalid JSON") from exc
        if not isinstance(decoded, dict):
            raise StructuredOutputError(
                "OpenRouter structured output root is not an object"
            )

        raw_usage = body.get("usage") or {}
        return GenerationResult(
            data=validate_structured_data(decoded, schema),
            raw_text=raw_text,
            provider=self.provider_name,
            model=str(body.get("model") or self.model),
            usage=_generation_usage(raw_usage),
            request_id=str(
                body.get("id")
                or response.headers.get("x-request-id")
                or response.headers.get("x-generation-id")
                or ""
            )
            or None,
        )

    async def _post(
        self, path: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], httpx.Response]:
        return await _post_json(
            client=self._client,
            url=f"{self._base_url}/{path}",
            headers=_headers(self._api_key),
            payload=payload,
            timeout_seconds=self._timeout,
            max_retries=self._max_retries,
        )


class OpenRouterEmbeddingProvider:
    provider_name = "openrouter"

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None,
        dimension: int | None = None,
        timeout_seconds: float = 120,
        max_retries: int = 2,
        base_url: str = "https://openrouter.ai/api/v1",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not model:
            raise ProviderConfigurationError("OpenRouter embedding model is required")
        if not api_key:
            raise ProviderConfigurationError(
                "IW_OPENROUTER_API_KEY or OPENROUTER_API_KEY is required"
            )
        self.model = model
        self._api_key = api_key
        self._dimension = dimension
        self._timeout = timeout_seconds
        self._max_retries = max(0, max_retries)
        self._base_url = base_url.rstrip("/")
        self._client = client

    async def embed(
        self,
        texts: Sequence[str],
        *,
        input_type: str = "document",
    ) -> EmbeddingResult:
        if input_type not in {"document", "query"}:
            raise ValueError("input_type must be 'document' or 'query'")
        if not texts:
            return EmbeddingResult(
                vectors=[],
                provider=self.provider_name,
                model=self.model,
                dimension=self._dimension or 0,
            )

        payload: dict[str, Any] = {
            "model": self.model,
            "input": list(texts),
            "input_type": input_type,
            "encoding_format": "float",
            "provider": _provider_routing(require_parameters=False),
        }
        if self._dimension is not None:
            payload["dimensions"] = self._dimension
        body, response = await _post_json(
            client=self._client,
            url=f"{self._base_url}/embeddings",
            headers=_headers(self._api_key),
            payload=payload,
            timeout_seconds=self._timeout,
            max_retries=self._max_retries,
        )

        ordered = sorted(body.get("data") or [], key=lambda item: item.get("index", 0))
        vectors = [list(map(float, item.get("embedding", []))) for item in ordered]
        if len(vectors) != len(texts) or any(not vector for vector in vectors):
            raise ProviderRequestError("OpenRouter returned incomplete embeddings")
        dimension = len(vectors[0])
        if any(len(vector) != dimension for vector in vectors):
            raise ProviderRequestError(
                "OpenRouter returned inconsistent embedding dimensions"
            )
        if self._dimension is not None and dimension != self._dimension:
            raise ProviderRequestError(
                f"OpenRouter returned {dimension} dimensions; expected {self._dimension}"
            )

        raw_usage = body.get("usage") or {}
        input_tokens = int(
            raw_usage.get("prompt_tokens", raw_usage.get("total_tokens", 0))
        )
        return EmbeddingResult(
            vectors=vectors,
            provider=self.provider_name,
            model=str(body.get("model") or self.model),
            dimension=dimension,
            usage=ModelUsage(
                input_tokens=input_tokens,
                total_tokens=int(raw_usage.get("total_tokens", input_tokens)),
                estimated_cost_usd=_optional_float(raw_usage.get("cost")),
            ),
            request_id=str(
                body.get("id")
                or response.headers.get("x-request-id")
                or response.headers.get("x-generation-id")
                or ""
            )
            or None,
        )


async def _post_json(
    *,
    client: httpx.AsyncClient | None,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: float,
    max_retries: int,
) -> tuple[dict[str, Any], httpx.Response]:
    owns_client = client is None
    active_client = client or httpx.AsyncClient(timeout=timeout_seconds)
    try:
        for attempt in range(max_retries + 1):
            try:
                response = await active_client.post(url, headers=headers, json=payload)
                if (
                    response.status_code in _RETRYABLE_STATUS_CODES
                    and attempt < max_retries
                ):
                    await asyncio.sleep(_retry_delay(response, attempt))
                    continue
                response.raise_for_status()
                body = response.json()
                if not isinstance(body, dict):
                    raise ProviderRequestError(
                        "OpenRouter returned a non-object response"
                    )
                return body, response
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt >= max_retries:
                    raise ProviderRequestError(
                        "OpenRouter request failed after retries"
                    ) from exc
                await asyncio.sleep(_retry_delay(None, attempt))
            except httpx.HTTPStatusError as exc:
                detail = _response_detail(exc.response)
                raise ProviderRequestError(
                    f"OpenRouter request failed"
                    f"{': ' + detail if detail else ''}"
                ) from exc
            except ValueError as exc:
                raise ProviderRequestError(
                    "OpenRouter returned an invalid JSON response"
                ) from exc
    finally:
        if owns_client:
            await active_client.aclose()
    raise ProviderRequestError("OpenRouter request failed")


def _headers(api_key: str) -> dict[str, str]:
    return {
        "authorization": f"Bearer {api_key}",
        "content-type": "application/json",
        "x-title": "IntelliWorld",
    }


def _provider_routing(*, require_parameters: bool) -> dict[str, Any]:
    return {
        "allow_fallbacks": True,
        "require_parameters": require_parameters,
        "data_collection": "deny",
    }


def _message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(block.get("text", ""))
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return ""


def _generation_usage(raw_usage: dict[str, Any]) -> ModelUsage:
    input_tokens = int(raw_usage.get("prompt_tokens", 0))
    output_tokens = int(raw_usage.get("completion_tokens", 0))
    return ModelUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=int(
            raw_usage.get("total_tokens", input_tokens + output_tokens)
        ),
        estimated_cost_usd=_optional_float(raw_usage.get("cost")),
    )


def _optional_float(value: Any) -> float | None:
    return float(value) if value is not None else None


def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
    if response is not None:
        raw = response.headers.get("retry-after")
        if raw:
            try:
                return min(_MAX_RETRY_DELAY_SECONDS, max(0.0, float(raw)))
            except ValueError:
                try:
                    target = parsedate_to_datetime(raw)
                    now = parsedate_to_datetime(response.headers.get("date", raw))
                    return min(
                        _MAX_RETRY_DELAY_SECONDS,
                        max(0.0, (target - now).total_seconds()),
                    )
                except (TypeError, ValueError, OverflowError):
                    pass
    return min(_MAX_RETRY_DELAY_SECONDS, float(2**attempt))


def _response_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
        error = data.get("error", data)
        if isinstance(error, dict):
            return str(error.get("message") or error)
        return str(error)
    except (ValueError, AttributeError):
        return response.text[:500]

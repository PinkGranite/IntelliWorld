from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx

from .base import (
    EmbeddingResult,
    ModelUsage,
    ProviderConfigurationError,
    ProviderRequestError,
)


class VoyageEmbeddingProvider:
    provider_name = "voyage"

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None,
        dimension: int | None = None,
        timeout_seconds: float = 60,
        base_url: str = "https://api.voyageai.com",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not model:
            raise ProviderConfigurationError("Voyage embedding model is required")
        if not api_key:
            raise ProviderConfigurationError("VOYAGE_API_KEY is required")
        self.model = model
        self._api_key = api_key
        self._dimension = dimension
        self._timeout = timeout_seconds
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
            "input": list(texts),
            "model": self.model,
            "input_type": input_type,
        }
        if self._dimension is not None:
            payload["output_dimension"] = self._dimension
        headers = {
            "authorization": f"Bearer {self._api_key}",
            "content-type": "application/json",
        }
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=self._timeout)
        try:
            response = await client.post(
                f"{self._base_url}/v1/embeddings", headers=headers, json=payload
            )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            detail = _response_detail(getattr(exc, "response", None))
            raise ProviderRequestError(
                f"Voyage request failed{': ' + detail if detail else ''}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

        ordered = sorted(body.get("data") or [], key=lambda item: item.get("index", 0))
        vectors = [list(map(float, item.get("embedding", []))) for item in ordered]
        if len(vectors) != len(texts) or any(not vector for vector in vectors):
            raise ProviderRequestError("Voyage returned incomplete embeddings")
        dimension = len(vectors[0])
        if any(len(vector) != dimension for vector in vectors):
            raise ProviderRequestError("Voyage returned inconsistent embedding dimensions")
        raw_usage = body.get("usage") or {}
        total_tokens = int(raw_usage.get("total_tokens", 0))
        return EmbeddingResult(
            vectors=vectors,
            provider=self.provider_name,
            model=self.model,
            dimension=dimension,
            usage=ModelUsage(input_tokens=total_tokens, total_tokens=total_tokens),
            request_id=response.headers.get("request-id"),
        )


def _response_detail(response: Any) -> str:
    if response is None:
        return ""
    try:
        data = response.json()
        return str(data.get("detail") or data.get("message") or data)
    except (ValueError, AttributeError):
        return str(getattr(response, "text", ""))[:500]

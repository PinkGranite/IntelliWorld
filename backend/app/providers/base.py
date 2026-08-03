from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeAlias, cast

from pydantic import BaseModel, TypeAdapter, ValidationError

JsonSchema: TypeAlias = dict[str, Any]
SchemaInput: TypeAlias = type[BaseModel] | JsonSchema


class ProviderError(RuntimeError):
    """Base error for all model-provider failures."""


class ProviderConfigurationError(ProviderError):
    """The selected provider is missing required configuration."""


class ProviderRequestError(ProviderError):
    """A provider request failed or returned an unusable response."""


class StructuredOutputError(ProviderError):
    """The provider response did not conform to the requested schema."""


@dataclass(frozen=True, slots=True)
class ModelUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float | None = None


@dataclass(frozen=True, slots=True)
class GenerationResult:
    data: dict[str, Any]
    provider: str
    model: str
    raw_text: str = ""
    usage: ModelUsage = field(default_factory=ModelUsage)
    request_id: str | None = None


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    vectors: list[list[float]]
    provider: str
    model: str
    dimension: int
    usage: ModelUsage = field(default_factory=ModelUsage)
    request_id: str | None = None


class GenerationProvider(Protocol):
    provider_name: str
    model: str

    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: SchemaInput,
    ) -> GenerationResult: ...


class EmbeddingProvider(Protocol):
    provider_name: str
    model: str

    async def embed(
        self,
        texts: Sequence[str],
        *,
        input_type: str = "document",
    ) -> EmbeddingResult: ...


def json_schema_for(schema: SchemaInput) -> JsonSchema:
    if isinstance(schema, dict):
        return cast(JsonSchema, _prepare_provider_schema(dict(schema)))
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        return cast(JsonSchema, _prepare_provider_schema(schema.model_json_schema()))
    raise TypeError("schema must be a Pydantic BaseModel class or JSON Schema mapping")


def validate_structured_data(data: Mapping[str, Any], schema: SchemaInput) -> dict[str, Any]:
    try:
        if isinstance(schema, dict):
            # Vendor constrained decoding validates JSON-schema inputs. Keeping this
            # branch dependency-free also lets fake providers accept raw schemas.
            if schema.get("type") == "object" and not isinstance(data, Mapping):
                raise StructuredOutputError("structured output must be an object")
            return dict(data)
        parsed = TypeAdapter(schema).validate_python(data)
        if isinstance(parsed, BaseModel):
            return parsed.model_dump(mode="json")
        if isinstance(parsed, Mapping):
            return dict(parsed)
        raise StructuredOutputError("structured output root must be an object")
    except ValidationError as exc:
        raise StructuredOutputError(f"structured output validation failed: {exc}") from exc


def _prepare_provider_schema(value: Any) -> Any:
    """Adapt Pydantic JSON Schema to Claude's constrained-output subset.

    The original Pydantic model is still used to validate the response, so
    removing unsupported grammar constraints does not weaken application-side
    validation.
    """

    if isinstance(value, dict):
        result = {
            key: _prepare_provider_schema(item)
            for key, item in value.items()
            if key not in _UNSUPPORTED_CONSTRAINTS
        }
        notes = [
            note
            for key, render in _UNSUPPORTED_CONSTRAINTS.items()
            if key in value
            for note in [render(value[key])]
        ]
        min_items = value.get("minItems")
        if min_items not in {None, 0, 1}:
            result.pop("minItems", None)
            notes.append(f"Must contain at least {min_items} items.")
        if result.get("type") == "object":
            result.setdefault("additionalProperties", False)
        if notes:
            description = str(result.get("description") or "").strip()
            result["description"] = " ".join(
                part for part in (description, *notes) if part
            )
        return result
    if isinstance(value, list):
        return [_prepare_provider_schema(item) for item in value]
    return value


_UNSUPPORTED_CONSTRAINTS: dict[str, Callable[[Any], str]] = {
    "minimum": lambda value: f"Must be greater than or equal to {value}.",
    "maximum": lambda value: f"Must be less than or equal to {value}.",
    "exclusiveMinimum": lambda value: f"Must be greater than {value}.",
    "exclusiveMaximum": lambda value: f"Must be less than {value}.",
    "multipleOf": lambda value: f"Must be a multiple of {value}.",
    "minLength": lambda value: f"Must contain at least {value} characters.",
    "maxLength": lambda value: f"Must contain at most {value} characters.",
    "maxItems": lambda value: f"Must contain at most {value} items.",
}

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .base import (
    EmbeddingResult,
    GenerationResult,
    ModelUsage,
    SchemaInput,
    json_schema_for,
    validate_structured_data,
)

ResponseFactory = Callable[[str, str, dict[str, Any]], Mapping[str, Any]]


class MockGenerationProvider:
    provider_name = "mock"

    def __init__(
        self,
        *,
        model: str = "mock-generation-v1",
        stage: str = "generation",
        response_factory: ResponseFactory | None = None,
        responses: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        self.model = model
        self.stage = stage
        self._response_factory = response_factory
        self._responses = list(responses or [])

    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: SchemaInput,
    ) -> GenerationResult:
        schema_dict = json_schema_for(schema)
        response: Mapping[str, Any]
        if self._responses:
            response = dict(self._responses.pop(0))
        elif self._response_factory:
            response = dict(self._response_factory(system_prompt, user_prompt, schema_dict))
        else:
            response = _stage_response(self.stage, user_prompt, schema_dict)
        data = validate_structured_data(response, schema)
        return GenerationResult(
            data=data,
            raw_text="",
            provider=self.provider_name,
            model=self.model,
            usage=ModelUsage(),
            request_id=f"mock-{self.stage}",
        )


class MockEmbeddingProvider:
    provider_name = "mock"

    def __init__(self, *, model: str = "mock-embedding-v1", dimension: int = 64) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be positive")
        self.model = model
        self.dimension = dimension

    async def embed(
        self,
        texts: Sequence[str],
        *,
        input_type: str = "document",
    ) -> EmbeddingResult:
        if input_type not in {"document", "query"}:
            raise ValueError("input_type must be 'document' or 'query'")
        vectors = [_hash_embedding(text, self.dimension) for text in texts]
        return EmbeddingResult(
            vectors=vectors,
            provider=self.provider_name,
            model=self.model,
            dimension=self.dimension,
        )


def _hash_embedding(text: str, dimension: int) -> list[float]:
    vector = [0.0] * dimension
    tokens = text.casefold().split()
    for token in tokens:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=16).digest()
        slot = int.from_bytes(digest[:4], "big") % dimension
        vector[slot] += -1.0 if digest[4] & 1 else 1.0
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def _empty_for_schema(schema: dict[str, Any]) -> Any:
    if "default" in schema:
        return schema["default"]
    if "anyOf" in schema:
        non_null = [option for option in schema["anyOf"] if option.get("type") != "null"]
        return _empty_for_schema(non_null[0]) if non_null else None
    schema_type = schema.get("type")
    if schema_type == "object":
        properties = schema.get("properties", {})
        return {
            name: _empty_for_schema(properties[name])
            for name in schema.get("required", [])
            if name in properties
        }
    if schema_type == "array":
        return []
    if schema_type == "string":
        enum = schema.get("enum")
        return enum[0] if enum else ""
    if schema_type in {"integer", "number"}:
        return 0
    if schema_type == "boolean":
        return False
    return None


def _stage_response(stage: str, user_prompt: str, schema: dict[str, Any]) -> Mapping[str, Any]:
    if stage == "extraction":
        return _mock_extraction(user_prompt)
    if stage == "resolution":
        return _mock_resolution(user_prompt)
    if stage == "answer":
        return _mock_answer(user_prompt)
    fallback = _empty_for_schema(schema)
    return fallback if isinstance(fallback, Mapping) else {}


def _mock_extraction(user_prompt: str) -> dict[str, Any]:
    text_match = re.search(
        r"CHUNK_TEXT_START\n(?P<text>.*)\nCHUNK_TEXT_END\Z",
        user_prompt,
        flags=re.DOTALL,
    )
    text = text_match.group("text") if text_match else user_prompt
    mentions: list[dict[str, Any]] = []
    claims: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    entity_by_name: dict[str, str] = {}

    def add_entity(name: str, node_type: str, start: int) -> str:
        existing = entity_by_name.get(name.casefold())
        if existing:
            return existing
        local_id = f"n{len(mentions)}"
        entity_by_name[name.casefold()] = local_id
        mentions.append(
            {
                "local_id": local_id,
                "node_type": node_type,
                "name": name,
                "description": None,
                "aliases": [],
                "identifiers": {},
                "confidence": 0.8,
                "evidence": {
                    "start_offset": start,
                    "end_offset": start + len(name),
                    "quote": name,
                },
            }
        )
        return local_id

    # Product/method names in the target domain usually use a stable CamelCase
    # identifier (DeltaGraph, GraphRAG, MemGPT, etc.).
    for match in re.finditer(r"\b[A-Z][A-Za-z0-9]*(?:Graph|RAG|GPT|Bench)\b", text):
        add_entity(match.group(0), "Method", match.start())
    for match in re.finditer(r"\b([A-Z][A-Za-z0-9_-]+)\s+dataset\b", text):
        add_entity(match.group(1), "Dataset", match.start(1))

    sentence_matches = list(re.finditer(r"[^.!?]+(?:[.!?]|\Z)", text))
    claim_by_sentence: list[tuple[str, re.Match[str]]] = []
    claim_terms = re.compile(
        r"\b(claim|conclusion|report|support|contradict|qualif|recommend|evaluat|"
        r"reduce|increase|improve|preserv|suitable)\w*\b",
        re.IGNORECASE,
    )
    for match in sentence_matches:
        sentence_raw = match.group(0)
        leading = len(sentence_raw) - len(sentence_raw.lstrip())
        sentence = sentence_raw.strip()
        if not sentence or not claim_terms.search(sentence):
            continue
        start = match.start() + leading
        local_id = f"c{len(claims)}"
        claims.append(
            {
                "local_id": local_id,
                "text": sentence,
                "qualifiers": {},
                "confidence": 0.75,
                "evidence": {
                    "start_offset": start,
                    "end_offset": start + len(sentence),
                    "quote": sentence,
                },
            }
        )
        claim_by_sentence.append((local_id, match))

    for claim_id, match in claim_by_sentence:
        sentence = match.group(0).strip()
        sentence_start = match.start() + (len(match.group(0)) - len(match.group(0).lstrip()))
        evidence = {
            "start_offset": sentence_start,
            "end_offset": sentence_start + len(sentence),
            "quote": sentence,
        }
        lowered = sentence.casefold()
        methods = [
            (name, local_id)
            for name, local_id in entity_by_name.items()
            if mentions[int(local_id[1:])]["node_type"] == "Method" and name in lowered
        ]
        datasets = [
            (name, local_id)
            for name, local_id in entity_by_name.items()
            if mentions[int(local_id[1:])]["node_type"] == "Dataset" and name in lowered
        ]
        if methods and datasets:
            relations.append(
                {
                    "source_local_id": methods[0][1],
                    "target_local_id": datasets[0][1],
                    "predicate": "EVALUATED_ON",
                    "confidence": 0.8,
                    "evidence": evidence,
                }
            )
        for token, predicate in (
            ("contradict", "CONTRADICTS"),
            ("support", "SUPPORTS"),
            ("qualif", "QUALIFIES"),
        ):
            if token in lowered:
                target = next(
                    (
                        other_id
                        for other_id, other_match in claim_by_sentence
                        if other_id != claim_id and other_match.start() < match.start()
                    ),
                    None,
                )
                if target is None:
                    target = f"c{len(claims)}"
                    claims.append(
                        {
                            "local_id": target,
                            "text": _relationship_target_text(sentence, token),
                            "qualifiers": {},
                            "confidence": 0.65,
                            "evidence": evidence,
                        }
                    )
                relations.append(
                    {
                        "source_local_id": claim_id,
                        "target_local_id": target,
                        "predicate": predicate,
                        "confidence": 0.75,
                        "evidence": evidence,
                    }
                )
                break
    return {
        "schema_version": "graph-extraction-v1",
        "mentions": mentions,
        "claims": claims,
        "relations": relations,
    }


def _relationship_target_text(sentence: str, token: str) -> str:
    match = re.search(
        rf"\b{re.escape(token)}\w*\b(?:\s+the)?\s+(?P<target>.+)",
        sentence,
        flags=re.IGNORECASE,
    )
    return match.group("target").strip(" .:") if match else f"Claim related by {token}"


def _mock_resolution(user_prompt: str) -> dict[str, Any]:
    candidate_match = re.search(
        r"CANONICAL_CANDIDATES\n(?P<json>\[.*\])\Z",
        user_prompt,
        flags=re.DOTALL,
    )
    decoded = json.loads(candidate_match.group("json")) if candidate_match else []
    candidates: list[dict[str, Any]] = decoded if isinstance(decoded, list) else []
    best = max(candidates, key=lambda item: item.get("lexical_score", 0), default=None)
    should_merge = bool(best and best.get("lexical_score", 0) >= 0.92)
    return {
        "chosen_candidate_id": best.get("id") if should_merge and best else None,
        "create_new": not should_merge,
        "confidence": best.get("lexical_score", 1.0) if best else 1.0,
        "explanation": (
            "deterministic mock selected the strongest identity candidate"
            if should_merge
            else "deterministic mock found no sufficiently strong identity match"
        ),
    }


def _mock_answer(user_prompt: str) -> dict[str, Any]:
    try:
        payload = json.loads(user_prompt)
    except json.JSONDecodeError:
        payload = {}
    context = payload.get("retrieval_context", payload)
    graph = context.get("graph", {})
    assertions = graph.get("assertions", [])
    paths = graph.get("paths", [])
    path_by_edge: dict[str, str] = {}
    node_paths: dict[str, str] = {}
    for path in paths:
        for edge_id in path.get("edge_ids", []):
            path_by_edge.setdefault(str(edge_id), str(path["id"]))
        for node_id in path.get("node_ids", []):
            node_paths.setdefault(str(node_id), str(path["id"]))
    segments: list[dict[str, Any]] = []
    for assertion in assertions[:6]:
        path_id = (
            path_by_edge.get(str(assertion.get("edge_id")))
            if assertion.get("edge_id")
            else node_paths.get(str(assertion.get("node_id")))
        )
        if not path_id:
            continue
        source = assertion.get("document_title") or "Imported source"
        excerpt = str(assertion.get("excerpt", "")).strip()
        if not excerpt:
            continue
        segments.append(
            {
                "text": f"{source} states: {excerpt}",
                "origin": "knowledge_base",
                "assertion_ids": [str(assertion["id"])],
                "graph_path_ids": [path_id],
            }
        )
    return {
        "knowledge_base_answer": segments,
        "coverage_note": (
            "" if segments else "The current knowledge base is insufficient for a grounded answer."
        ),
        "model_prior_supplement": [],
    }

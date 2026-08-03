# Configuration

Copy `.env.example` to `.env` for local Docker Compose use. The checked-in
template contains no secrets and uses deterministic mock providers so the
complete stack can start without cloud accounts.

## Stage-specific model routing

Every model-backed stage has an independent provider and model:

| Stage | Purpose | Provider variable | Model variable |
|---|---|---|---|
| Extraction | Extract typed mentions, claims, relations, and evidence | `IW_EXTRACTION_PROVIDER` | `IW_EXTRACTION_MODEL` |
| Resolution | Resolve ambiguous mentions against canonical nodes | `IW_RESOLUTION_PROVIDER` | `IW_RESOLUTION_MODEL` |
| Summarization | Build document/node summaries | `IW_SUMMARIZATION_PROVIDER` | `IW_SUMMARIZATION_MODEL` |
| Query planning | Interpret questions and select retrieval strategy | `IW_QUERY_PLANNING_PROVIDER` | `IW_QUERY_PLANNING_MODEL` |
| Answer | Synthesize typed grounded/prior segments | `IW_ANSWER_PROVIDER` | `IW_ANSWER_MODEL` |
| Citation audit | Check semantic citation coverage | `IW_CITATION_AUDIT_PROVIDER` | `IW_CITATION_AUDIT_MODEL` |
| Research memory | Reserved route for future opt-in synthesis; current delivery uses deterministic question-derived heuristics | `IW_RESEARCH_MEMORY_PROVIDER` | `IW_RESEARCH_MEMORY_MODEL` |
| Embedding | Embed chunks, claims, and nodes | `IW_EMBEDDING_PROVIDER` | `IW_EMBEDDING_MODEL` |

For a cloud-backed configuration, for example:

```dotenv
ANTHROPIC_API_KEY=...
VOYAGE_API_KEY=...

IW_EXTRACTION_PROVIDER=anthropic
IW_EXTRACTION_MODEL=<structured-output-capable-model>
IW_RESOLUTION_PROVIDER=anthropic
IW_RESOLUTION_MODEL=<resolution-model>
IW_ANSWER_PROVIDER=anthropic
IW_ANSWER_MODEL=<answer-model>
IW_EMBEDDING_PROVIDER=voyage
IW_EMBEDDING_MODEL=<embedding-model>
```

OpenRouter can provide both generation and embeddings through one key:

```dotenv
IW_OPENROUTER_API_KEY=...
IW_OPENROUTER_REASONING_EFFORT=none

IW_EXTRACTION_PROVIDER=openrouter
IW_EXTRACTION_MODEL=qwen/qwen3.5-flash-02-23
IW_EXTRACTION_MAX_TOKENS=4096

IW_RESOLUTION_PROVIDER=openrouter
IW_RESOLUTION_MODEL=qwen/qwen3.5-flash-02-23
IW_RESOLUTION_MAX_TOKENS=2048

IW_SUMMARIZATION_PROVIDER=openrouter
IW_SUMMARIZATION_MODEL=qwen/qwen3.5-flash-02-23
IW_SUMMARIZATION_MAX_TOKENS=2048

IW_QUERY_PLANNING_PROVIDER=openrouter
IW_QUERY_PLANNING_MODEL=qwen/qwen3.5-flash-02-23
IW_QUERY_PLANNING_MAX_TOKENS=1024

IW_ANSWER_PROVIDER=openrouter
IW_ANSWER_MODEL=qwen/qwen3.5-flash-02-23
IW_ANSWER_MAX_TOKENS=2048

IW_CITATION_AUDIT_PROVIDER=openrouter
IW_CITATION_AUDIT_MODEL=qwen/qwen3.5-flash-02-23
IW_CITATION_AUDIT_MAX_TOKENS=1024

IW_RESEARCH_MEMORY_PROVIDER=openrouter
IW_RESEARCH_MEMORY_MODEL=qwen/qwen3.5-flash-02-23
IW_RESEARCH_MEMORY_MAX_TOKENS=1024

IW_EMBEDDING_PROVIDER=openrouter
IW_EMBEDDING_MODEL=qwen/qwen3-embedding-8b
IW_EMBEDDING_DIMENSION=1024
```

This cost-first profile uses one low-cost multilingual generation model for all
stages and disables billable reasoning tokens. The provider sends the JSON
Schema both as `response_format` and explicit prompt context, then validates the
result with the original Pydantic model. Embeddings are batched in groups of 64.
OpenRouter requests allow provider fallbacks, exclude endpoints that may collect
request data, and require generation endpoints to honor structured-output
parameters where the upstream supports them.

Use provider model identifiers that are currently available to your account;
model IDs are intentionally not hard-coded in this document. Startup
validation rejects a provider that does not implement a stage's required
capability.

Changing a stage model affects future runs only. Each run snapshots provider,
model, parameters, prompt version, schema version, usage, and latency.
Embedding model or dimension changes create a separate embedding namespace;
vectors from incompatible models must not share an index.

### Runtime changes from Settings

The Settings drawer can override each stage's provider, model, temperature,
token limit, timeout, retry count, and embedding dimension. These values are
validated by the API and stored atomically in
`IW_DATA_DIR/model-overrides.json`. Under Compose, the API and ingestion worker
share this file through the application-data volume.

Saved overrides apply to the next QA request and to each new import when the
worker claims it. They do not interrupt a model call or import already in
progress. **Restore server defaults** removes the runtime overrides and returns
to the `IW_*` environment configuration.

Provider credentials remain environment-only: the browser never reads or
writes API keys. Selecting a provider without a corresponding server-side key
is rejected before the override is saved. Reprocess existing materials after
changing the embedding model or dimension so stored and query vectors remain
compatible.

The current Research Memory implementation deliberately does not call its
configured model route. It derives topics, attention changes, unresolved
patterns, and candidate traits deterministically from saved questions. The
route is exposed now so a future opt-in synthesis stage can be configured
independently without changing the configuration contract.

## Database

Compose derives the internal `IW_DATABASE_URL` from `POSTGRES_DB`,
`POSTGRES_USER`, and `POSTGRES_PASSWORD`. The host is the Compose service name
`db`, not `localhost`.

For native development outside Docker, set a host-accessible URL, for example:

```dotenv
IW_DATABASE_URL=postgresql+asyncpg://intelliworld:intelliworld-local@localhost:5432/intelliworld
```

Never commit `.env`; it is ignored. Rotate credentials if a secret is ever
printed or committed.

## Safety and retrieval limits

The remaining variables in `.env.example` cap:

- uploaded and fetched bytes;
- page, chunk, and extracted-object counts;
- URL redirects and timeouts;
- entity-resolution candidate counts;
- graph traversal depth and result size;
- provider retries and timeouts.

Raise limits cautiously: document size and graph breadth affect model cost,
worker latency, answer context size, and denial-of-service exposure.

`IW_WORKER_POLL_SECONDS` controls idle queue polling. A worker lock older than
`IW_WORKER_STALE_LOCK_MINUTES` is eligible for recovery after a crashed
process. Lower stale-lock thresholds can cause a genuinely slow job to be
claimed twice, so tune them only with observed job durations.

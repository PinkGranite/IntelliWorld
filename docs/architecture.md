# Architecture

IntelliWorld is a single-user research knowledge system. It ingests papers,
reports, and static web pages into an assertion-backed graph and answers
questions using traceable source evidence.

## Runtime components

```mermaid
flowchart LR
    Browser["Browser"] --> Frontend["React UI / Nginx"]
    Frontend --> API["FastAPI API"]
    API --> Postgres["PostgreSQL + pgvector"]
    Worker["Ingestion worker"] --> Postgres
    Worker --> Providers["Model providers"]
    API --> Providers
    Postgres --> Volume["Durable database volume"]
    Worker --> Files["Durable source-file volume"]
```

Docker Compose runs five responsibilities:

- `db`: the sole transactional system of record, with pgvector enabled;
- `migrate`: a one-shot schema upgrade that must succeed before application
  processes start;
- `api`: imports, library access, QA, evidence, graph neighborhoods, and health;
- `worker`: durable asynchronous ingestion and incremental graph publication;
- `frontend`: static React assets plus a same-origin `/api` reverse proxy.

The API and worker use the same backend image but have different process
commands. Uploaded/fetched originals live in the `app_data` volume; their
metadata, hashes, source locations, graph assertions, jobs, and audit records
live in PostgreSQL.

The browser shell has three durable workspaces: Ask, Research Memory, and
Knowledge Base. Evidence and import are contextual drawers rather than peer
workflow steps. QA sessions, selected turns, evidence deep links, batch records,
and per-source jobs survive frontend navigation and process restarts.

## Data and knowledge flow

```mermaid
flowchart TD
    Source["Local file or URL"] --> Version["Immutable document version"]
    Version --> Parse["Page/heading-aware parsing"]
    Parse --> Extract["Typed extraction"]
    Extract --> Resolve["Incremental entity resolution"]
    Resolve --> Validate["Staging validation"]
    Validate --> Publish["Atomic graph publication"]
    Publish --> Retrieve["Lexical/vector seeds + bounded traversal"]
    Retrieve --> Answer["Typed answer + deterministic citation audit"]
```

An identical content hash is an idempotent no-op. Changed content creates a
new immutable version. Reprocessing creates a new extraction run instead of
overwriting old provenance. Publishing is transactional and affects only the
new or changed document's assertions.

## Persistence model

NetworkX is not a database and is not the source of truth. It may be used for
small diagnostic exports only. PostgreSQL persists:

- documents, immutable versions, sections, chunks, and exact evidence spans;
- ingestion jobs, extraction runs, provider/model snapshots, and failures;
- canonical knowledge nodes, aliases, mentions, and semantic edges;
- per-source assertions that connect graph facts to source evidence;
- model-versioned embeddings;
- QA turns, retrieved context, answer origins, and citations.
- portable QA search projections and weighted terms;
- question-derived Research Memory topics, support links, editable traits, and
  deterministic snapshots;
- mixed-source import batches whose members point to independent ingestion
  jobs.

The distinction between a canonical edge and an assertion is essential. A
single edge can be asserted by several documents, and a conflicting Claim can
coexist without deleting or overwriting other evidence.

Research Memory is not graph evidence. It can help resolve conversational
references and provide non-exclusive ranking hints, but its IDs never enter the
citation allowlist. Every QA turn still performs fresh retrieval, and
processing or failed document versions are excluded even if an inconsistent
row were marked active.

## Scaling boundary

The MVP targets personal libraries of 1,000+ documents. Indexed relational
edge tables, PostgreSQL full-text search, pgvector, and bounded one-to-three
hop recursive queries avoid a second graph database and its dual-write
failure modes. A property-graph adapter should only be introduced after
measured query latency or graph-algorithm requirements justify it.

## Security boundary

URL ingestion is a server-side network boundary. It accepts only HTTP(S),
fetches one resource without crawling, caps redirects and payload size, and
must reject loopback, private, link-local, and cloud-metadata destinations.
Cloud providers may receive document text when their stage is selected.
Secrets are read from environment variables and are never returned by the
configuration API or embedded into frontend assets.

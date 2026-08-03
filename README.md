# IntelliWorld

**Ask your research library. Inspect every answer.**

把个人论文、报告与网页变成一个可增量更新、可追溯证据的研究知识系统。

IntelliWorld turns a personal corpus into an **assertion-backed research graph** for
evidence-traceable question answering. It preserves disagreement, keeps every
grounded answer connected to the exact source excerpt and graph path that supports
it, and clearly separates retrieved evidence from model background.

![IntelliWorld traces answers through claims and assertions to exact source evidence](docs/images/intelliworld-evidence-flow.jpg)

## Why IntelliWorld?

Most research assistants can return a citation. IntelliWorld is designed to show
**why that citation is allowed to support that specific answer**.

- **Trace evidence, not just documents.** Follow an answer segment through its
  retrieved assertion and graph path to an exact PDF page or webpage excerpt.
- **Keep disagreement visible.** `SUPPORTS`, `CONTRADICTS`, `QUALIFIES`,
  `EXTENDS`, and `COMPARES_WITH` relationships coexist instead of being flattened
  into a false consensus.
- **Update without erasing history.** Content hashes, immutable document versions,
  versioned extraction runs, and transactional publication make incremental changes
  auditable.
- **Know what came from where.** Knowledge-base evidence, question-derived Research
  Memory, and pretrained model background remain structurally separate.

## Start in three commands

Requirements: Docker Engine and Docker Compose v2.

```sh
cp .env.example .env
docker compose up --build -d
./scripts/smoke.sh
```

Open [http://localhost:5173](http://localhost:5173). The default configuration uses
mock providers, so the complete stack starts without API keys. Each model-backed
pipeline stage can later be configured independently; see
[Model configuration](docs/configuration.md).

## See it in action

| Grounded, multi-turn research | Inspect the exact evidence |
| --- | --- |
| ![A source-linked answer with persistent research sessions](docs/images/intelliworld-ask.jpg) | ![The evidence inspector showing the source excerpt and graph path](docs/images/intelliworld-evidence.jpg) |
| Ask across the corpus, continue a line of inquiry, reopen past sessions, and choose whether separately labeled model background is allowed. | Open any inline citation without losing the active answer. Review the exact excerpt, page, relationship trail, and extraction audit record. |

| Manage a durable knowledge base | Understand how your inquiry evolves |
| --- | --- |
| ![Knowledge Base with source status, versions, and provenance](docs/images/intelliworld-knowledge-base.jpg) | ![Research Memory with recurring topics and supporting questions](docs/images/intelliworld-research-memory.jpg) |
| Import mixed batches of local files and URLs. Processing continues across navigation and refresh while each source keeps its own version and job history. | Research Memory derives transparent themes from saved questions. Every inference is traceable, editable, and explicitly barred from becoming citation evidence. |

## Core capabilities

| Capability | What it gives you |
| --- | --- |
| **Durable ingestion** | Local text-based PDFs, Markdown, text files, static HTML pages, and direct PDF URLs; mixed batches continue asynchronously with per-source progress and retry. |
| **Assertion-backed graph** | First-class atomic `Claim` nodes, canonical entities, typed relationships, and source-specific assertions that preserve provenance. |
| **Hybrid graph retrieval** | Lexical and vector seeds followed by bounded, cycle-safe graph traversal rather than an unbounded graph dump. |
| **Evidence-traceable QA** | Persistent multi-turn sessions, cross-session search, inline citations, exact excerpts, graph paths, and deterministic citation auditing. |
| **Conflict surfacing** | Contradictory and qualifying evidence is returned beside the answer instead of silently merged away. |
| **Research Memory** | Deterministic, question-derived topics and editable inferences that can help interpret intent but can never create citations. |
| **Explicit model prior** | Optional pretrained knowledge appears only as **Model background — not verified by this knowledge base**. |
| **Stage-specific model routing** | Select providers and models independently for extraction, resolution, summarization, query planning, answering, citation audit, future memory synthesis, and embeddings. |

## IntelliWorld vs. common Graph-based RAG patterns

IntelliWorld **uses graph-based retrieval**, but it is positioned as an evidence
contract system rather than only a graph retrieval layer. The comparison below
describes common patterns, not every Graph-based RAG implementation.

| Common Graph-based RAG pattern | IntelliWorld |
| --- | --- |
| The graph improves retrieval, ranking, or multi-hop context. | A grounded answer segment must reference assertions and graph paths from the frozen retrieval context; a deterministic validator rejects unsupported grounding. |
| Entities and relationships are the primary knowledge objects. | Atomic claims and source-specific assertions are first-class, so the same canonical relationship can retain support from multiple documents. |
| A source is cited at document or chunk level. | Evidence resolves to the immutable source version plus the exact PDF page or webpage section and excerpt used by the assertion. |
| Generation may reconcile conflicting passages into one response. | Support, contradiction, and qualification remain explicit graph relations and are surfaced to the reader. |
| Refreshes may rebuild or overwrite a graph index. | Duplicate content is an idempotent no-op; changed content creates a new immutable version, and only new or changed assertions are published transactionally. |
| Conversation memory and model knowledge may share the prompt context with retrieved evidence. | Research Memory cannot enter the citation allowlist, and model prior is returned under a separate response origin and UI label. |
| A dedicated graph database is often the operational center. | PostgreSQL + pgvector is the sole system of record; indexed edge tables and bounded traversal avoid a second database and dual-write path at personal-library scale. |

This is a difference in **mechanism and guarantees**, not a claim that every answer
will be more accurate than every other Graph-based RAG system. IntelliWorld makes
grounding inspectable; it does not make an imported publication objectively true.

## From source to inspectable answer

1. **Version the source.** A file or URL becomes an immutable document version;
   identical content short-circuits as a duplicate.
2. **Extract typed research objects.** Page- and heading-aware parsing feeds
   versioned extraction runs that produce entities, claims, relationships, and exact
   evidence spans.
3. **Resolve incrementally.** New mentions are matched to canonical nodes without
   rebuilding the complete graph.
4. **Validate, then publish.** Staged results are checked and published atomically so
   processing or failed versions never leak into retrieval.
5. **Retrieve a bounded neighborhood.** Lexical/vector candidates seed a limited
   graph traversal with explicit hop, node, edge, and assertion caps.
6. **Generate and audit.** The answer is checked against the retrieved assertion and
   path allowlists. Invalid grounded segments are removed or regenerated—never
   silently relabeled as model background.

For the complete contract, read [Trust and citation contract](docs/trust-contract.md).

## End-to-end workflow

1. Open **Knowledge base**, choose **Add sources**, and submit any combination of
   supported local files and accessible URLs.
2. Continue working in **Ask** while parse, extraction, resolution, and publication
   progress remains durable in the background.
3. Review a document's versions, provenance, processing history, and extracted
   research objects.
4. Ask cross-document or follow-up questions in a persistent research session.
5. Open inline citations in the evidence inspector to verify the source excerpt and
   graph path without leaving the conversation.
6. Visit **Research memory** to confirm, revise, or remove question-derived system
   inferences.

Command-line examples are available in the
[Import and QA walkthrough](docs/api-usage.md).

## Common commands

```sh
make setup      # create .env when absent
make up         # build, migrate, and start the stack
make logs       # follow service logs
make ps         # inspect service health
make smoke      # verify a running stack
make check      # run static checks and tests
make down       # stop while preserving data
```

PostgreSQL and imported source files live in named Docker volumes. Process restarts
and `make down` preserve them.

## Architecture at a glance

```mermaid
flowchart LR
    Sources["PDFs · Markdown · text · URLs"] --> Ingest["Versioned ingestion"]
    Ingest --> Extract["Claims · entities · assertions"]
    Extract --> Store["PostgreSQL + pgvector"]
    Store --> Retrieve["Hybrid seeds + bounded traversal"]
    Retrieve --> Answer["Typed answer"]
    Answer --> Audit["Deterministic citation audit"]
    Audit --> Inspect["Exact evidence + graph path"]
```

Docker Compose runs the database, one-shot migrations, FastAPI service, durable
ingestion worker, and React frontend. PostgreSQL is the sole transactional system of
record; NetworkX is diagnostic only.

Read [Architecture and persistence](docs/architecture.md) for the data model,
publication flow, scaling boundary, and security boundary.

## Scope and non-goals

IntelliWorld is a single-user system for personal corpora of **1,000+ documents**.
It is intentionally not a citation manager, general web crawler, visual ontology
editor, multi-user collaboration platform, or general-purpose graph database.

URL ingestion fetches only the supplied public HTTP(S) resource. Authenticated,
paywalled, dynamic browser-only, and private-network URLs are outside the MVP.

## Documentation

- [Architecture and persistence](docs/architecture.md)
- [Trust and citation contract](docs/trust-contract.md)
- [Stage-specific model configuration](docs/configuration.md)
- [Development and verification](docs/development.md)
- [Operations, persistence, and backup](docs/operations.md)
- [Import and QA walkthrough](docs/api-usage.md)

## License

MIT. See [LICENSE](LICENSE).

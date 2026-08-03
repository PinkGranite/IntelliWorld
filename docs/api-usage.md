# Import and QA walkthrough

The web UI is the primary workflow. These HTTP examples are useful for
automation and diagnosis. API schemas are also visible in FastAPI's generated
OpenAPI UI at <http://localhost:8000/docs>.

## Check service readiness

```sh
curl --fail http://localhost:8000/health
curl --fail http://localhost:8000/ready
```

## Import a local file

```sh
curl --fail \
  -F "file=@/absolute/path/to/paper.pdf" \
  http://localhost:8000/api/imports/file
```

The response includes a durable job identifier. Import is asynchronous: the
HTTP request does not wait for parsing, extraction, resolution, and graph
publication.

```sh
curl --fail http://localhost:8000/api/jobs/JOB_ID
```

## Import a mixed batch

The workspace UI uses the durable batch endpoint so several files and URLs can
be submitted together while each source retains an independent ingestion job:

```sh
curl --fail \
  -F "files=@/absolute/path/to/paper-a.pdf" \
  -F "files=@/absolute/path/to/paper-b.md" \
  -F 'urls=["https://example.org/report","https://example.org/paper.pdf"]' \
  http://localhost:8000/api/import-batches
```

Restore current and recent progress after navigation or restart:

```sh
curl --fail http://localhost:8000/api/import-batches
curl --fail http://localhost:8000/api/import-batches/BATCH_ID
```

## Import an accessible URL

```sh
curl --fail \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.org/report.pdf"}' \
  http://localhost:8000/api/imports/url
```

Only the supplied HTTP(S) resource is fetched; IntelliWorld does not crawl its
links. Authenticated, paywalled, dynamic browser-only, and private-network
URLs are outside the MVP.

## Ask a question

```sh
curl --fail \
  -H "Content-Type: application/json" \
  -d '{
    "question": "Graph RAG一般用什么方法来进行knowledge的update？",
    "include_model_prior": true
  }' \
  http://localhost:8000/api/qa/ask
```

For an explicit persistent conversation, create a session and pass its ID on
every turn:

```sh
curl --fail \
  -H "Content-Type: application/json" \
  -d '{"title":"Graph update strategies"}' \
  http://localhost:8000/api/qa/sessions

curl --fail \
  -H "Content-Type: application/json" \
  -d '{
    "session_id":"SESSION_ID",
    "question":"Which of those methods is incremental?",
    "include_model_prior":false
  }' \
  http://localhost:8000/api/qa/ask
```

List or reopen sessions and search saved questions or answers:

```sh
curl --fail http://localhost:8000/api/qa/sessions
curl --fail http://localhost:8000/api/qa/sessions/SESSION_ID
curl --fail "http://localhost:8000/api/qa/search?q=incremental"
```

The response separates:

- `knowledge_base_answer`: assertion-backed answer segments;
- `conflicts`: contradictory or qualifying graph evidence;
- `coverage_note`: what the imported corpus does and does not support;
- `model_prior_supplement`: clearly labeled pretrained knowledge;
- `retrieved_subgraph`: paths actually used by grounded synthesis.

Use the returned citation/evidence identifiers to inspect source excerpts and
graph paths. A model-prior segment never receives a knowledge-base citation.

```sh
curl --fail \
  "http://localhost:8000/api/evidence/EVIDENCE_ID?assertion_id=ASSERTION_ID"
```

Passing the assertion ID is important when one excerpt grounds both a node and
a relationship. The evidence response includes the exact assertion, readable
relationship path, extraction metadata, and a `content_url` for the immutable
stored source. For PDFs, append `#page=PAGE_NUMBER` to that content URL.

## Inspect Research Memory

Research Memory is deterministically derived from saved questions and remains
separate from evidence:

```sh
curl --fail http://localhost:8000/api/research-memory
curl --fail http://localhost:8000/api/research-memory/topics
curl --fail http://localhost:8000/api/research-memory/traits
```

Every topic and trait includes supporting turn links. Trait candidates can be
confirmed, edited, or deleted without changing any source assertion.

# Operations

The supplied Compose stack is intended for a trusted local workstation or
private development network. The MVP has no user authentication or tenant
isolation. Do not expose its API, database, or frontend directly to the public
Internet.

## Service lifecycle

```sh
make up
make ps
make logs
make down
```

`migrate` is a one-shot service. `api` and `worker` start only after migrations
succeed; `frontend` starts after API readiness. Failed jobs remain durable in
PostgreSQL and can be inspected after process restarts.

At API startup, legacy QA turns missing portable search rows are backfilled
idempotently and the deterministic Research Memory snapshot is refreshed.
Import batches require no in-process coordinator: their status is reconstructed
from durable per-source jobs.

Useful diagnostics:

```sh
docker compose logs --tail=200 migrate
docker compose logs --tail=200 api
docker compose logs --tail=200 worker
docker compose exec db pg_isready -U intelliworld -d intelliworld
curl --fail http://localhost:8000/ready
curl --fail http://localhost:8000/api/config/active
```

The active-configuration endpoint reports model IDs and safety limits, but
never provider credentials.

## Persistence

Compose uses:

- `postgres_data` for graph, document metadata, jobs, and QA audit records;
- `app_data` for original uploaded or fetched source representations.

Both are needed for a complete backup. A database-only backup retains graph
and provenance metadata but not necessarily the original source bytes used by
evidence links.

Example logical database backup:

```sh
docker compose exec -T db \
  pg_dump -U intelliworld -d intelliworld -Fc > intelliworld.dump
```

Keep backups outside the repository and protect them as research data. Before
upgrading across schema changes, take a database and source-volume backup,
then run `make migrate`.

## Logs and secrets

Provider failures should log stage, provider, model, request ID, duration, and
structured error category. Logs must not include API keys, full provider
authorization headers, or entire source documents. If a secret is exposed,
rotate it at the provider and replace the local `.env` value.

## Destructive reset

`make down` preserves all data. The following command deletes the local
database and imported source volume:

```sh
docker compose down --volumes
```

Use it only when a full unrecoverable local reset is intended.

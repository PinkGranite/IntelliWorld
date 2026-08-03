# Development workflow

## Requirements

- Docker Engine with Docker Compose v2;
- optionally Python 3.12 and Node.js 20.19+ for native development;
- `curl` for the smoke test.

## Compose workflow

```sh
make setup
make up
make ps
make smoke
```

Open <http://localhost:5173>. The API is also exposed directly at
<http://localhost:8000>. `make up` preserves data across restarts and runs
database migrations before starting the API and worker.

Useful commands:

```sh
make logs
docker compose logs -f worker
make migrate
make test
make check
make down
```

`make down` preserves named volumes. To deliberately delete the local
database and imported source files, run:

```sh
docker compose down --volumes
```

That operation is destructive and cannot be undone without a backup.

## Native backend

With PostgreSQL running and `IW_DATABASE_URL` pointing to localhost:

```sh
cd backend
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
alembic upgrade head
uvicorn app.main:app --reload
```

In another shell:

```sh
cd backend
. .venv/bin/activate
python -m app.worker
```

## Native frontend

```sh
cd frontend
npm ci
VITE_API_BASE_URL=http://localhost:8000/api npm run dev -- --host 0.0.0.0
```

The production Compose build uses a same-origin `/api` path through Nginx.

## Verification

`scripts/check.sh` validates Compose and shell syntax, then runs available
backend lint/type/test commands and the frontend lint, tests, and build
(`npm run build` includes TypeScript checking). `scripts/smoke.sh` expects a
running stack and checks API health,
readiness, and frontend health.

The backend suite includes a ten-document hand-authored graph corpus with
support, contradiction, qualification, cross-document, and insufficient-
evidence cases. It asserts 100% grounded citation precision and zero
unsupported claims labeled as knowledge-base-grounded. A separate lightweight
capacity test persists 1,000 documents and performs bounded list and graph
queries.

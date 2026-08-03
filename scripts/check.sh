#!/bin/sh
set -eu

repo_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$repo_dir"

echo "Validating Docker Compose configuration"
docker compose --env-file .env.example config --quiet

echo "Checking shell scripts"
for script in scripts/*.sh; do
  sh -n "$script"
done

if command -v uv >/dev/null 2>&1; then
  echo "Running backend checks through uv"
  uv run --project backend ruff check backend/app backend/tests
  uv run --project backend mypy --config-file backend/pyproject.toml backend/app
  uv run --project backend pytest backend/tests
elif [ -x backend/.venv/bin/pytest ]; then
  echo "Running backend checks through backend/.venv"
  backend/.venv/bin/ruff check backend/app backend/tests
  backend/.venv/bin/mypy --config-file backend/pyproject.toml backend/app
  backend/.venv/bin/pytest backend/tests
else
  echo "Backend tooling is unavailable; install uv or backend dev dependencies." >&2
  exit 1
fi

if [ -d frontend ] && command -v npm >/dev/null 2>&1; then
  echo "Running frontend checks"
  (
    cd frontend
    if [ ! -d node_modules ]; then npm ci; fi
    npm run lint
    npm test
    npm run build
  )
else
  echo "npm is required for frontend checks." >&2
  exit 1
fi

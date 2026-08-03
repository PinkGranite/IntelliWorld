#!/bin/sh
set -eu

api_url=${API_URL:-http://localhost:8000}
frontend_url=${FRONTEND_URL:-http://localhost:5173}

wait_for_url() {
  url=$1
  attempts=${2:-30}
  current=1
  while [ "$current" -le "$attempts" ]; do
    if curl --fail --silent --show-error "$url" >/dev/null 2>&1; then
      return 0
    fi
    current=$((current + 1))
    sleep 2
  done
  echo "Timed out waiting for $url" >&2
  return 1
}

echo "Waiting for API"
wait_for_url "$api_url/health" 30

echo "Waiting for frontend"
wait_for_url "$frontend_url/healthz" 30

echo "Checking API readiness payload"
ready_payload=$(curl --fail --silent --show-error "$api_url/ready")
if ! printf '%s' "$ready_payload" |
  grep -Eq '"status"[[:space:]]*:[[:space:]]*"ok"'; then
  echo "API is reachable but not ready: $ready_payload" >&2
  exit 1
fi

echo "Compose smoke check passed"

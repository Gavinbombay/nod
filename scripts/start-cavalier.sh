#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ -n "${NOD_EXTRA_PATH:-}" ]]; then
  export PATH="${NOD_EXTRA_PATH}:${PATH}"
fi

cd "$REPO_ROOT"

if [[ -n "${CAVALIER_ENV_FILE:-}" && -f "$CAVALIER_ENV_FILE" ]]; then
  set -a
  source "$CAVALIER_ENV_FILE"
  set +a
fi

if [[ -n "${OPENAI_COMPATIBLE_TOKEN_FILE:-}" && -r "$OPENAI_COMPATIBLE_TOKEN_FILE" ]]; then
  OPENAI_COMPATIBLE_API_KEY="$(tr -d '\r\n' < "$OPENAI_COMPATIBLE_TOKEN_FILE")"
  export OPENAI_COMPATIBLE_API_KEY
fi

if [[ -n "${TYPESAFE_BASE_URL:-}" && -n "${TYPESAFE_TOKEN_FILE:-}" && -r "$TYPESAFE_TOKEN_FILE" ]]; then
  TYPESAFE_API_KEY="$(tr -d '\r\n' < "$TYPESAFE_TOKEN_FILE")"
  export TYPESAFE_API_KEY
fi

exec "${REPO_ROOT}/node_modules/.bin/tsx" "${REPO_ROOT}/src/server/index.ts"

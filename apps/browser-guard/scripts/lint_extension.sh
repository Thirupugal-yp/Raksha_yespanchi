#!/usr/bin/env bash
# Lint the browser extension (classic scripts sharing globals via manifest load order).
# Uses scripts/eslint.extension.json. Exit 0 = zero problems.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
exec npx --yes eslint@8 --no-eslintrc -c scripts/eslint.extension.json extension/*.js

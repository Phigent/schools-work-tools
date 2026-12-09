#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export BATCH_HOST="${BATCH_HOST:-127.0.0.1}"
export BATCH_PORT="${BATCH_PORT:-8765}"
python -m app.main

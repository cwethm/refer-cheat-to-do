#!/usr/bin/env bash
# The model lane: one queued thread prompt, else one inbox note, per run. It can take minutes on a
# CPU-only LocalAI, so Huginn runs it every few minutes and a second run just prints "busy"
# (see docs/huginn-setup.md). Settings, including RCT_LLM_*, come from the trusted env file.
set -euo pipefail

# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/rct-common.sh"
rct_load_env

cd "$RCT_WORKER_DIR"
exec "$RCT_PYTHON" -m rct run --webdav

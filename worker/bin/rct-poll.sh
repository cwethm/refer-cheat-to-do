#!/usr/bin/env bash
# One change-detecting poll of the Nextcloud share (see docs/huginn-setup.md).
# Huginn's Shell Command Agent (or cron) runs this with no arguments. Every setting comes from a
# trusted env file, never from the caller, so the agent options hold no secrets and no input.
set -euo pipefail

# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/rct-common.sh"
rct_load_env

cd "$RCT_WORKER_DIR"
exec "$RCT_PYTHON" -m rct poll --webdav

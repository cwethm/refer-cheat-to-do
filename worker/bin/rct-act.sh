#!/usr/bin/env bash
# The fast lane: carry out queued apply / reject / edit jobs from the viewer. No model is called, so
# Huginn can run this every minute (see docs/huginn-setup.md). Settings come from the trusted env file.
set -euo pipefail

# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/rct-common.sh"
rct_load_env

cd "$RCT_WORKER_DIR"
exec "$RCT_PYTHON" -m rct act --webdav

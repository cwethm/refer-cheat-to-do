#!/usr/bin/env bash
# Host command: accept or reject one proposal right now, without the viewer.
# Usage: rct-decide.sh apply|reject p-0007. Settings come from the trusted env file.
set -euo pipefail

if [ "$#" -ne 2 ] || { [ "$1" != apply ] && [ "$1" != reject ]; }; then
    echo "usage: rct-decide.sh apply|reject p-0007" >&2
    exit 2
fi

# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/rct-common.sh"
rct_load_env

cd "$RCT_WORKER_DIR"
exec "$RCT_PYTHON" -m rct "$1" "$2" --webdav

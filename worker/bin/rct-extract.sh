#!/usr/bin/env bash
# Dry run of the LocalAI task extraction on one note (see docs/huginn-setup.md, checking the model).
# Usage: rct-extract.sh NOTE.md. Settings come from the trusted env file. Writes nothing.
set -euo pipefail

if [ "$#" -ne 1 ]; then
    echo "usage: rct-extract.sh NOTE.md" >&2
    exit 2
fi
note="$(realpath -- "$1")"

# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/rct-common.sh"
rct_load_env

cd "$RCT_WORKER_DIR"
exec "$RCT_PYTHON" -m rct extract --file "$note"

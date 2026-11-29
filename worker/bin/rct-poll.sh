#!/usr/bin/env bash
# One change-detecting poll of the Nextcloud share (see docs/huginn-setup.md).
# Huginn's Shell Command Agent (or cron) runs this with no arguments. Every setting comes from a
# trusted env file, never from the caller, so the agent options hold no secrets and no input.
set -euo pipefail

env_file="${RCT_ENV_FILE:-/etc/rct/env}"

if [ ! -f "$env_file" ]; then
    echo "config error: $env_file not found" >&2
    exit 2
fi

read -r owner mode < <(stat -c '%u %a' "$env_file")
if { [ "$owner" != 0 ] && [ "$owner" != "$(id -u)" ]; } || [ $((8#$mode & 8#022)) -ne 0 ]; then
    echo "config error: $env_file must belong to root or this user and not be writable by others" >&2
    exit 2
fi

set -a
# shellcheck disable=SC1090
. "$env_file"
set +a

if [ -z "${RCT_PYTHON:-}" ] || [ ! -x "$RCT_PYTHON" ]; then
    echo "config error: RCT_PYTHON in $env_file is not an executable file" >&2
    exit 2
fi

cd "$(dirname "${BASH_SOURCE[0]}")/.."
exec "$RCT_PYTHON" -m rct poll --webdav

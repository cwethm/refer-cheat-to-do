# Shared by the rct-*.sh wrappers; sourced, never run. Loads the trusted env file and checks the
# worker's Python. The wrapper then runs a fixed command, so scheduler options hold no secrets.
# Sets RCT_WORKER_DIR. Exits 2 on any config problem.

rct_load_env() {
    local env_file="${RCT_ENV_FILE:-/etc/rct/env}" owner mode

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

    RCT_WORKER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
}

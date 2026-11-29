#!/usr/bin/env bash
# Start the throwaway end-to-end stack (Nextcloud, Huginn, a stub LLM, a mail catcher) and run the
# scenarios against it. See README.md.
#
#   ./run.sh               clean start, set up, run every scenario, leave the stack running
#   ./run.sh --keep        same, but reuse the containers and volumes from the last run
#   ./run.sh test [NAME]   run the scenarios (or only NAME ...) against the running stack
#   ./run.sh down          remove containers, volumes and the built image
#   ./run.sh logs [SERVICE]
#
# Exit codes: 0 all scenarios passed, 1 a scenario or a service failed, 2 Docker, an image or a port
# is not usable.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

compose() { docker compose "$@"; }

need_docker() {
    if ! docker info > /dev/null 2>&1; then
        echo "Docker is not reachable. Install Docker, then add yourself to the docker group and start a new login shell:" >&2
        echo "  sudo usermod -aG docker \"\$USER\"" >&2
        exit 2
    fi
    if ! docker compose version > /dev/null 2>&1; then
        echo "Docker Compose v2 is required ('docker compose version' failed)." >&2
        exit 2
    fi
}

port_busy() { (exec 3<> "/dev/tcp/127.0.0.1/$1") 2> /dev/null; }

check_free_ports() {
    local entry var default port
    for entry in SANDBOX_NEXTCLOUD_PORT:18080 SANDBOX_HUGINN_PORT:13000 SANDBOX_LLM_PORT:18089 SANDBOX_MAIL_PORT:18025; do
        var="${entry%%:*}"
        default="${entry##*:}"
        port="${!var:-$default}"
        if port_busy "$port"; then
            echo "Port $port is already in use. Free it, or set $var to another port." >&2
            exit 2
        fi
    done
}

up() {
    local keep="$1"
    need_docker
    if [ "$keep" != keep ]; then
        compose down --volumes --remove-orphans > /dev/null 2>&1 || true
        check_free_ports
    fi
    echo "Pulling images (the first run downloads several GB)..."
    if ! compose pull --quiet --ignore-buildable; then
        echo "An image could not be pulled; check the network and the image named above." >&2
        exit 2
    fi
    echo "Building the Huginn image and starting the stack..."
    if ! compose up --detach --build --wait --wait-timeout 300; then
        echo "A service did not become healthy within 5 minutes. Last 50 log lines per service:" >&2
        compose logs --tail 50 >&2 || true
        echo "The stack is still running for inspection; './run.sh down' removes it." >&2
        exit 1
    fi
    python3 e2e.py setup
}

case "${1:-}" in
    down)
        need_docker
        compose down --volumes --remove-orphans --rmi local
        ;;
    logs)
        need_docker
        shift
        compose logs --tail 100 "$@"
        ;;
    test)
        need_docker
        shift
        python3 e2e.py test "$@"
        ;;
    "" | --keep)
        keep=fresh
        [ "${1:-}" = --keep ] && keep=keep
        up "$keep"
        status=0
        python3 e2e.py test || status=$?
        echo
        echo "Stack is running. Nextcloud: http://127.0.0.1:${SANDBOX_NEXTCLOUD_PORT:-18080} (admin / sandbox-admin-password)"
        echo "Huginn: http://127.0.0.1:${SANDBOX_HUGINN_PORT:-13000} (admin / sandbox-huginn-password), mail: http://127.0.0.1:${SANDBOX_MAIL_PORT:-18025}"
        echo "Remove it with ./run.sh down"
        exit "$status"
        ;;
    *)
        echo "usage: ./run.sh [--keep] | test [NAME ...] | logs [SERVICE] | down" >&2
        exit 2
        ;;
esac

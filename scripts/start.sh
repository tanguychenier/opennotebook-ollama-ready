#!/usr/bin/env bash
# Bootstrap the Open Notebook + Ollama stack on macOS or Linux.
#
# Usage:
#   ./scripts/start.sh
#
# 1. ensure host Ollama is running (attempt to start it on Linux)
# 2. generate a fresh .env if missing
# 3. docker compose up -d
# 4. python3 scripts/seed.py
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/.." && pwd)
cd "$root"

resolve_python() {
    for name in python3 python; do
        if command -v "$name" >/dev/null 2>&1; then
            echo "$name"
            return 0
        fi
    done
    echo "Python 3.8+ is required. https://www.python.org/downloads/" >&2
    exit 1
}

ensure_env_file() {
    [[ -f .env ]] && return 0
    cp .env.example .env
    if command -v openssl >/dev/null 2>&1; then
        local key
        key=$(openssl rand -hex 32)
        local sed_inplace=(-i)
        if [[ "$(uname -s)" == "Darwin" ]]; then sed_inplace=(-i ''); fi
        sed "${sed_inplace[@]}" "s|replace-me-with-a-random-64-char-hex-string|$key|" .env
        echo ".env created with a fresh OPEN_NOTEBOOK_ENCRYPTION_KEY."
    else
        echo "WARN: openssl not found. Edit .env to set OPEN_NOTEBOOK_ENCRYPTION_KEY manually." >&2
    fi
}

start_host_ollama() {
    if curl -sS --max-time 2 http://localhost:11434/api/tags >/dev/null 2>&1; then
        return 0
    fi
    if command -v ollama >/dev/null 2>&1; then
        # On macOS the user is expected to have launched the app; on Linux we
        # start the daemon detached so subsequent steps see it.
        if [[ "$(uname -s)" != "Darwin" ]]; then
            echo "Starting host Ollama..."
            nohup ollama serve >/dev/null 2>&1 &
            disown 2>/dev/null || true
        else
            echo "Ollama daemon not reachable on macOS. Open the Ollama app first." >&2
        fi
    else
        echo "WARN: ollama not in PATH. Install it from https://ollama.com/download" >&2
    fi
}

python=$(resolve_python)
ensure_env_file
start_host_ollama

echo
echo "Bringing up the containers..."
docker compose up -d

echo
echo "Auto-configuring Open Notebook..."
"$python" "$here/seed.py" "$@"

echo
echo "Open Notebook is ready at http://localhost:8502"

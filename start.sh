#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Ensure common CLI locations (pi, agy, codex, claude, homebrew, nvm) are on PATH
export PATH="$HOME/.local/bin:$HOME/.bun/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if [ -d "$HOME/.nvm/versions/node" ]; then
  LATEST_NODE="$(ls -1 "$HOME/.nvm/versions/node" | sort -V | tail -n 1 || true)"
  if [ -n "$LATEST_NODE" ] && [ -d "$HOME/.nvm/versions/node/$LATEST_NODE/bin" ]; then
    export PATH="$HOME/.nvm/versions/node/$LATEST_NODE/bin:$PATH"
  fi
fi

PYTHON="$ROOT/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3)"
fi

# Auto-reload by default when tools/*.py, tools/arena.html, or worlds.json change
# (pass --no-reload to disable; active agent runs are never interrupted mid-run)
WANT_RELOAD=1
WANT_OPEN=1
for arg in "$@"; do
  case "$arg" in
    --no-reload)
      WANT_RELOAD=0
      ;;
    --finalize)
      WANT_RELOAD=0
      WANT_OPEN=0
      ;;
  esac
done

EXTRA_ARGS=()
if [ "$WANT_RELOAD" = "1" ]; then
  EXTRA_ARGS+=(--reload)
fi
if [ "$WANT_OPEN" = "1" ]; then
  EXTRA_ARGS+=(--open)
fi

exec "$PYTHON" "$ROOT/tools/arena.py" "${EXTRA_ARGS[@]}" "$@"

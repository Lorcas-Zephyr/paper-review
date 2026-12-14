#!/usr/bin/env bash
set -euo pipefail

# Stop only processes recorded by start.sh. Never kill by executable name.
APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_MANIFEST="$APP_ROOT/log/runtime-pids.tsv"

if [[ ! -s "$PID_MANIFEST" ]]; then
  echo "No runtime PID manifest found; nothing was stopped."
  exit 0
fi

stopped=0
while IFS=$'\t' read -r name pid port; do
  [[ "$pid" =~ ^[0-9]+$ ]] || continue
  if kill -0 "$pid" 2>/dev/null; then
    if command -v pkill >/dev/null 2>&1; then pkill -TERM -P "$pid" 2>/dev/null || true; fi
    kill -TERM "$pid" 2>/dev/null || true
    stopped=$((stopped + 1))
    echo "[stop] $name PID $pid"
  fi
done < "$PID_MANIFEST"

: > "$PID_MANIFEST"
echo "Stopped $stopped recorded process(es). Unrelated processes were not touched."

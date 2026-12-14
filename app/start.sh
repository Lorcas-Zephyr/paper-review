#!/usr/bin/env bash
set -euo pipefail

# Academic paper review system - safe Unix launcher.
# Services already healthy on their configured ports are reused. Every process
# started here is recorded in log/runtime-pids.tsv for stop.sh.

APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_ROOT="$(cd "$APP_ROOT/.." && pwd)"
LOG_DIR="$APP_ROOT/log"
PID_MANIFEST="$LOG_DIR/runtime-pids.tsv"
PYTHON_BIN="${PYTHON_BIN:-$WORKSPACE_ROOT/.venv/bin/python}"
if [[ ! -x "$PYTHON_BIN" ]]; then PYTHON_BIN="${PYTHON_BIN_FALLBACK:-python3}"; fi
mkdir -p "$LOG_DIR"

if [[ -f "$APP_ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$APP_ROOT/.env"
  set +a
fi
export PYTHONUNBUFFERED=1
export PYTHONPATH="$APP_ROOT${PYTHONPATH:+:$PYTHONPATH}"
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
export TRANSFORMERS_OFFLINE="${TRANSFORMERS_OFFLINE:-1}"
export MINERU_MODEL_SOURCE="${MINERU_MODEL_SOURCE:-local}"
export MINERU_DEVICE_MODE="${MINERU_DEVICE_MODE:-cuda}"

if [[ -f "$PID_MANIFEST" ]]; then
  manifest_tmp="$(mktemp "$LOG_DIR/runtime-pids.XXXXXX")"
  while IFS=$'\t' read -r old_name old_pid old_port; do
    if [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -0 "$old_pid" 2>/dev/null; then
      printf '%s\t%s\t%s\n' "$old_name" "$old_pid" "$old_port" >> "$manifest_tmp"
    fi
  done < "$PID_MANIFEST"
  mv "$manifest_tmp" "$PID_MANIFEST"
else
  touch "$PID_MANIFEST"
fi

healthy() {
  local url="$1"
  command -v curl >/dev/null 2>&1 && curl -fsS --max-time 3 "$url" >/dev/null 2>&1
}

port_in_use() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1
  elif command -v ss >/dev/null 2>&1; then
    ss -ltn "sport = :$port" | tail -n +2 | grep -q .
  else
    return 1
  fi
}

start_service() {
  local name="$1" port="$2" health_url="$3" cwd="$4" logfile="$5"
  shift 5
  if healthy "$health_url"; then
    echo "[reuse] $name is healthy on port $port"
    return 0
  fi
  if port_in_use "$port"; then
    echo "[error] port $port is occupied but $name is not healthy; no process was stopped" >&2
    return 1
  fi
  echo "[start] $name on port $port"
  (
    cd "$cwd"
    exec "$@"
  ) >"$LOG_DIR/${logfile}.stdout.log" 2>"$LOG_DIR/${logfile}.stderr.log" &
  local pid=$!
  printf '%s\t%s\t%s\n' "$name" "$pid" "$port" >> "$PID_MANIFEST"
}

start_service pdf_api 5000 http://127.0.0.1:5000/api/health "$APP_ROOT/pdf_api" pdf_api "$PYTHON_BIN" -u main.py
start_service pdf_to_md 8002 http://127.0.0.1:8002/health "$APP_ROOT/pdf_to_md" pdf_to_md "$PYTHON_BIN" -u main.py
start_service audit_citation 8005 http://127.0.0.1:8005/health "$APP_ROOT/audit_citation" audit_citation "$PYTHON_BIN" -u -m uvicorn main:app --host 0.0.0.0 --port 8005
start_service audit_experiment 8006 http://127.0.0.1:8006/health "$APP_ROOT/audit_experiment" audit_experiment "$PYTHON_BIN" -u group6_api_server.py
start_service audit_format 8007 http://127.0.0.1:8007/health "$APP_ROOT/audit_format" audit_format "$PYTHON_BIN" -u main.py
start_service audit_logic 8008 http://127.0.0.1:8008/health "$APP_ROOT/audit_logic" audit_logic "$PYTHON_BIN" -u -m uvicorn src.logic_auditor.main:app --host 0.0.0.0 --port 8008
start_service audit_reflection 8009 http://127.0.0.1:8009/health "$APP_ROOT/audit_reflection" audit_reflection "$PYTHON_BIN" -u main.py
start_service orchestrator 7861 http://127.0.0.1:7861/health "$APP_ROOT/orchestrator" orchestrator "$PYTHON_BIN" -u -m uvicorn orchestrator:app --host 127.0.0.1 --port 7861

export PORT="${FRONTEND_PORT:-3000}"
start_service frontend "$PORT" http://127.0.0.1:"$PORT" "$APP_ROOT/website" frontend npm start

sleep 2
echo "Frontend: http://localhost:${PORT}"
echo "PID manifest: $PID_MANIFEST"

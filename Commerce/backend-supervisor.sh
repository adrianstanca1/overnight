#!/usr/bin/env bash
set -u
cd "$(dirname "$0")" || exit 1
LOG="server.log"
while true; do
  printf '\n[%s] starting backend\n' "$(date -u +%FT%TZ)" >> "$LOG"
  python3 backend.py >> "$LOG" 2>&1
  code=$?
  printf '[%s] backend exited %s; restarting in 2s\n' "$(date -u +%FT%TZ)" "$code" >> "$LOG"
  sleep 2
done
#!/usr/bin/env bash
# Keep the status page server running.
#
# The server is a foreground Python process; nothing here survives a reboot on its own.
# This script is the watchdog: run it from cron (or a timer) and it starts the server
# only when the port is not already answering. It prints one line only when it acts, so
# a quiet cron tick means "still up".
set -u

PORT="${STATUS_PORT:-8765}"
ROOT="/opt/data/home/Code/origin-tree"
LOG="/tmp/status_server.log"

if curl -fsS --max-time 3 "http://127.0.0.1:${PORT}/" >/dev/null 2>&1; then
  exit 0
fi

cd "$ROOT" || exit 1
setsid nohup python3 scripts/serve_status.py --port "$PORT" >>"$LOG" 2>&1 </dev/null &
sleep 4

if curl -fsS --max-time 3 "http://127.0.0.1:${PORT}/" >/dev/null 2>&1; then
  echo "status page server restarted on port ${PORT}"
else
  echo "status page server FAILED to start on port ${PORT}; last log lines:"
  tail -5 "$LOG"
fi

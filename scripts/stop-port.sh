#!/usr/bin/env bash
# Stop the process listening on a TCP port, only if its command line
# matches the expected pattern (so an unrelated program is never killed).
#
# Usage: scripts/stop-port.sh PORT PATTERN LABEL
#   PORT     TCP port, e.g. 8000
#   PATTERN  extended regex the listener's command line must match
#   LABEL    human name used in messages
set -euo pipefail

port=$1
pattern=$2
label=$3

pids=$(ss -ltnpH "sport = :$port" | grep -o 'pid=[0-9]*' | cut -d= -f2 \
  | sort -u || true)
if [ -z "$pids" ]; then
  exit 0
fi

for pid in $pids; do
  cmdline=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)
  if ! grep -Eq -- "$pattern" <<< "$cmdline"; then
    echo "Port $port is used by another program (pid $pid):" >&2
    echo "  $cmdline" >&2
    echo "Stop it yourself; it is not a previous $label." >&2
    exit 1
  fi
  echo "Stopping previous $label (pid $pid, port $port)"
  kill -TERM "$pid" 2>/dev/null || true
done

# Wait up to 5 s for a graceful shutdown, then force it.
for _ in $(seq 50); do
  alive=''
  for pid in $pids; do
    if kill -0 "$pid" 2>/dev/null; then alive=1; fi
  done
  [ -z "$alive" ] && exit 0
  sleep 0.1
done
for pid in $pids; do
  kill -KILL "$pid" 2>/dev/null || true
done

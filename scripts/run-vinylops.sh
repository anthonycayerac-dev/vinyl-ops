#!/bin/bash
# VinylOps wrapper for macOS/Linux (launchd, cron, Shortcuts).
# Usage: scripts/run-vinylops.sh [briefing|watch|orders-sync|collection-valo|...]
cmd="${1:-briefing}"
root="${VINYLOPS_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
cd "$root" || exit 1
mkdir -p data/logs
if [[ ! -w data ]]; then
  echo "VinylOps: data directory is not writable" >&2
  exit 1
fi
if [[ ! -f .env ]] && [[ -z "${DISCOGS_TOKEN:-}" ]]; then
  echo "VinylOps: DISCOGS_TOKEN missing; create .env from .env.example" >&2
  exit 1
fi
export PYTHONIOENCODING=utf-8
export PYTHONUTF8=1
log="data/logs/${cmd}-$(date '+%Y%m%d').log"
py="/opt/homebrew/bin/python3"
[[ -x "$py" ]] || py="$(command -v python3 || true)"
if [[ -z "$py" ]]; then
  echo "python3 not found" >> "$log"
  exit 1
fi
rc=1
for i in 1 2; do
  echo "=== $(date '+%Y-%m-%dT%H:%M:%S') $cmd attempt $i ===" >> "$log"
  "$py" vinyl.py "$cmd" >> "$log" 2>&1
  rc=$?
  echo "exit $rc" >> "$log"
  if [[ "$rc" -eq 0 ]]; then
    break
  fi
  if [[ "$i" -eq 1 ]]; then
    sleep 120
  fi
done
exit "$rc"

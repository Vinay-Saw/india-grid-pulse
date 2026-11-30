#!/usr/bin/env bash
# Runs from cron on the India server: update the code, then load any of the
# last 7 days not yet loaded straight from Grid-India.
set -uo pipefail
APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$APP_DIR" || exit 1

echo "---- $(date -u '+%Y-%m-%d %H:%M UTC')"
git pull --ff-only -q || echo "git pull failed; running the current code"
.venv/bin/pip install -q -r requirements.txt || true
.venv/bin/python -m pipeline.extract_grid direct
status=$?

# Keep the log small on the 1 GB server.
log="$HOME/grid.log"
if [ -f "$log" ] && [ "$(wc -l < "$log")" -gt 5000 ]; then
  tail -n 2000 "$log" > "$log.tmp" && mv "$log.tmp" "$log"
fi
exit $status

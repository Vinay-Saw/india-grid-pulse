#!/usr/bin/env bash
# One-time setup of the India server (Ubuntu) that downloads Grid-India PSP
# reports directly. See docs/india-server.md. Safe to run again.
#
#   bash setup.sh
#
# What it does:
#   1. checks that Grid-India accepts connections from this server
#   2. installs git + Python, clones the repo, creates a virtualenv
#   3. asks for the Neon connection string and stores it in .env (chmod 600)
#   4. runs one direct load as a test
#   5. schedules run_grid.sh twice a day with cron
set -euo pipefail

REPO_URL="https://github.com/Vinay-Saw/india-grid-pulse.git"
APP_DIR="$HOME/india-grid-pulse"

echo "== 1/5  Can this server reach Grid-India?"
code=$(curl -s -o /dev/null -m 30 -w '%{http_code}' \
  "https://webcdn.grid-india.in/?list-type=2&prefix=files/grdw/$(date -u +%Y/%m)/" || true)
echo "   webcdn.grid-india.in answered HTTP ${code:-none}"
if [ -z "$code" ] || [ "$code" = "000" ]; then
  echo "   Grid-India refused this server. Stop here: this server can't be used."
  echo "   (The pipeline keeps using the public mirror, so nothing is broken.)"
  exit 1
fi

echo "== 2/5  Installing git and Python"
sudo apt-get update -qq
sudo apt-get install -y -qq git python3-venv python3-pip curl >/dev/null

if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull --ff-only -q
else
  git clone -q "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "== 3/5  Neon connection string"
if [ ! -s .env ]; then
  read -r -s -p "   Paste NEON_DATABASE_URL (input hidden), then Enter: " url; echo
  case "$url" in postgresql://*|postgres://*) ;; *) echo "   That doesn't look like a postgresql:// URL"; exit 1;; esac
  umask 077
  printf 'NEON_DATABASE_URL=%s\n' "$url" > .env
fi
chmod 600 .env

echo "== 4/5  Test load (last 7 days from Grid-India)"
.venv/bin/python -m pipeline.extract_grid direct
found=$(.venv/bin/python - <<'PY'
from pipeline.db import connect
with connect() as c:
    print(c.execute("SELECT count(*) FROM mart.agg_daily_grid_india "
                    "WHERE source = 'grid-india' AND report_date >= current_date - 10").fetchone()[0])
PY
)
echo "   days loaded straight from Grid-India: $found"
if [ "$found" = "0" ]; then
  echo "   Connected, but no reports were found. Grid-India may have changed how files are"
  echo "   listed. Send the output above to Claude before scheduling."
  exit 1
fi

echo "== 5/5  Scheduling twice a day (11:47 and 16:47 IST)"
chmod +x scripts/india_server/run_grid.sh
# Server clock is UTC: 06:17 and 11:17 UTC = 11:47 and 16:47 IST.
( crontab -l 2>/dev/null | grep -v 'india_server/run_grid.sh' || true
  echo "17 6,11 * * * $APP_DIR/scripts/india_server/run_grid.sh >> $HOME/grid.log 2>&1"
) | crontab -
crontab -l | grep run_grid.sh
echo "Done. Logs: tail -n 50 ~/grid.log"

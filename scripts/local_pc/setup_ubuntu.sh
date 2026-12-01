#!/usr/bin/env bash
# One-time setup: load Grid-India reports from your own Ubuntu PC or laptop in
# India (Grid-India refuses GitHub's servers abroad). Safe to run again.
#
#   wget -qO setup_ubuntu.sh https://raw.githubusercontent.com/Vinay-Saw/india-grid-pulse/main/scripts/local_pc/setup_ubuntu.sh
#   bash setup_ubuntu.sh
#
# What it does:
#   1. installs git, Python venv and curl (asks for your password once, for sudo)
#   2. checks that Grid-India answers from this machine
#   3. clones the repo to ~/india-grid-pulse and creates a virtualenv
#   4. asks for the Neon connection string and stores it in .env (chmod 600)
#   5. runs one load of the last 7 days as a test
#   6. schedules it with a systemd user timer at 11:47 and 16:47 IST; a run
#      missed while the machine was off starts as soon as you next log in
set -euo pipefail

REPO_URL="https://github.com/Vinay-Saw/india-grid-pulse.git"
APP_DIR="$HOME/india-grid-pulse"
UNIT="india-grid-pulse"

echo "== 1/6  Installing git, Python venv and curl"
sudo apt-get update -qq
sudo apt-get install -y -qq git python3-venv python3-pip curl >/dev/null

echo "== 2/6  Can this machine reach Grid-India?"
code=$(curl -s -o /dev/null -m 30 -w '%{http_code}' \
  "https://webcdn.grid-india.in/?list-type=2&prefix=files/grdw/$(date -u +%Y/%m)/" || true)
echo "   webcdn.grid-india.in answered HTTP ${code:-none}"
if [ -z "$code" ] || [ "$code" = "000" ]; then
  echo "   Grid-India did not answer. Check the internet connection (a VPN outside"
  echo "   India will be refused) and run this again."
  exit 1
fi

echo "== 3/6  Code and Python packages"
if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull --ff-only -q
else
  git clone -q "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "== 4/6  Neon connection string"
# Cleans common paste slips (spaces, quotes, a leading "psql" or
# "NEON_DATABASE_URL="), rejects a string pasted twice, and test-connects.
# Prints the cleaned URL on stdout only when it works; never prints the password.
check_url() {
  CHECK_URL="$1" .venv/bin/python -I - <<'PY2'
import os, sys
import psycopg
from psycopg.conninfo import conninfo_to_dict

u = os.environ.get("CHECK_URL", "").replace("\r", "").strip()
for prefix in ("psql ", "NEON_DATABASE_URL=", "DATABASE_URL="):
    if u.startswith(prefix):
        u = u[len(prefix):].strip()
u = u.strip("'\"").strip()
if not u.startswith(("postgresql://", "postgres://")):
    sys.exit("   That doesn't start with postgresql:// - copy it from Neon > Connect.")
if u.count("://") > 1:
    sys.exit("   It looks like it was pasted twice. Paste it once only.")
try:
    info = conninfo_to_dict(u)
except Exception as e:
    sys.exit(f"   Not a valid connection string ({str(e).splitlines()[0][:120]}).")
try:
    with psycopg.connect(u, connect_timeout=20) as conn:
        conn.execute("SELECT 1")
except Exception as e:
    sys.exit(f"   Could not connect: {str(e).splitlines()[0][:160]}")
print(f"   Connected to {info.get('host')} / {info.get('dbname')}", file=sys.stderr)
print(u)
PY2
}

if [ -s .env ]; then
  saved=$(sed -n 's/^NEON_DATABASE_URL=//p' .env | head -n 1)
  if ! url=$(check_url "$saved"); then
    echo "   The saved connection string doesn't work, so it will be asked again."
    rm -f .env
  fi
fi
if [ ! -s .env ]; then
  echo "   Copy it from Neon > Connect (or your GitHub secret). Nothing shows while"
  echo "   you paste - that's normal. Paste ONCE, then press Enter."
  for attempt in 1 2 3; do
    read -r -s -p "   NEON_DATABASE_URL: " raw; echo
    if url=$(check_url "$raw"); then
      umask 077
      printf 'NEON_DATABASE_URL=%s\n' "$url" > .env
      break
    fi
    if [ "$attempt" = 3 ]; then echo "   Stopping after 3 tries. Run the script again when ready."; exit 1; fi
    echo "   Let's try again."
  done
fi
chmod 600 .env

echo "== 5/6  Test load (last 7 days from Grid-India)"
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
  echo "   Connected, but no reports were found. Send the output above to Claude before scheduling."
  exit 1
fi

echo "== 6/6  Scheduling at 11:47 and 16:47 IST (systemd user timer)"
chmod +x scripts/india_server/run_grid.sh
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/$UNIT.service" <<EOF
[Unit]
Description=Load Grid-India PSP reports into Neon (india-grid-pulse)
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$APP_DIR
ExecStart=/bin/bash -c '$APP_DIR/scripts/india_server/run_grid.sh >> %h/grid.log 2>&1'
TimeoutStartSec=20min
EOF
cat > "$HOME/.config/systemd/user/$UNIT.timer" <<EOF
[Unit]
Description=Twice-daily Grid-India load (india-grid-pulse)

[Timer]
OnCalendar=*-*-* 11:47:00 Asia/Kolkata
OnCalendar=*-*-* 16:47:00 Asia/Kolkata
Persistent=true
RandomizedDelaySec=2min

[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now "$UNIT.timer"
systemctl --user list-timers "$UNIT.timer" --no-pager
echo "Done. Log: tail -n 30 ~/grid.log   Run now: systemctl --user start $UNIT.service"

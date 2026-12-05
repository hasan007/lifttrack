#!/usr/bin/env bash
# One-time macOS setup: installs InfluxDB v2 + Telegraf via Homebrew, creates the
# org/bucket, and prints the next steps. Safe to re-run.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
ORG="lifting"
BUCKET="lifts"

command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }

# Homebrew's plain "influxdb" is now InfluxDB 3, which this project does not use.
brew services stop influxdb >/dev/null 2>&1 || true
brew install influxdb@2 influxdb-cli telegraf
brew services start influxdb@2

echo "Waiting for InfluxDB..."
for i in $(seq 1 60); do
  curl -fs http://127.0.0.1:8086/health >/dev/null && break
  if [ "$i" -eq 60 ]; then
    echo "InfluxDB did not come up on port 8086 after 60s." >&2
    echo "Check: brew services list | grep influx   and   ls \"\$(brew --prefix)/var/log\"" >&2
    exit 1
  fi
  sleep 1
done

if influx bucket list --org "$ORG" >/dev/null 2>&1; then
  echo "InfluxDB already set up."
else
  read -r -p "Choose an InfluxDB username: " IUSER
  read -r -s -p "Choose an InfluxDB password (8+ chars): " IPASS; echo
  influx setup --username "$IUSER" --password "$IPASS" \
    --org "$ORG" --bucket "$BUCKET" --retention 0 --force
fi

cat <<EOF

Done. Next:
  1. Open http://localhost:8086, log in, go to Load Data > API Tokens, create a token
     with write access to the '$BUCKET' bucket, and copy it.
  2. Put the token where Telegraf can see it:
       echo 'INFLUX_TOKEN=PASTE_TOKEN_HERE' >> "\$(brew --prefix)/etc/default/telegraf"
     (Homebrew's Telegraf service does not read your shell profile.)
  3. Install the Telegraf config:
       sed -e "s|__PYTHON__|\$(command -v python3)|" -e "s|__REPO__|$REPO|" \\
         "$REPO/config/telegraf.conf" > "\$(brew --prefix)/etc/telegraf.d/lifttrack.conf"
       brew services restart telegraf
  4. In the Notes app, make an iCloud folder called "Lifting" and add a note.
     The first time Telegraf runs, macOS asks whether it may control Notes: click OK.
     If it never asks, or you click Don't Allow, see "Permissions" in the README.
  5. Paste the queries from queries.flux into the Data Explorer to build charts.
EOF

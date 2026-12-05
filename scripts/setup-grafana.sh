#!/usr/bin/env bash
# Installs Grafana (free, open source) via Homebrew, connects it to your local InfluxDB,
# and imports the LiftTrack dashboard. Safe to re-run: it updates the data source and
# overwrites the "LiftTrack" dashboard (dashboards you make with other names are untouched).
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"

command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }
curl -fs http://127.0.0.1:8086/health >/dev/null || {
  echo "InfluxDB is not answering on port 8086. Run scripts/setup.sh first." >&2; exit 1; }

brew install grafana
brew services start grafana

echo "Waiting for Grafana..."
for i in $(seq 1 90); do
  curl -fs http://127.0.0.1:3000/api/health >/dev/null && break
  if [ "$i" -eq 90 ]; then
    echo "Grafana did not come up on port 3000 after 90s." >&2
    echo "Check: brew services list | grep grafana   and   ls \"\$(brew --prefix)/var/log/grafana\"" >&2
    exit 1
  fi
  sleep 1
done

read -r -s -p "Grafana admin password (press Enter if you have not changed the default 'admin'): " GPW; echo
export GRAFANA_PASSWORD="${GPW:-admin}"
read -r -s -p "InfluxDB API token with READ access to the 'lifts' bucket (input hidden): " ITOKEN; echo
export INFLUX_TOKEN="$ITOKEN"

python3 "$REPO/scripts/grafana_provision.py"

cat <<EOF

Done. Open http://localhost:3000
  - First login is admin / admin; Grafana asks you to set a new password. Do that.
  - Dashboards > LiftTrack. Use the Athlete and Lift dropdowns at the top.
  - Build your own: Dashboards > New. The data source is already set to "LiftTrack InfluxDB".
    Tip: open any panel, choose Edit, and reuse its Flux query as a starting point.
EOF

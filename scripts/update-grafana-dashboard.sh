#!/usr/bin/env bash
# Re-imports the LiftTrack dashboard from grafana/dashboards/lifttrack.json.
# Use after "git pull" when the dashboard file changed. Asks only for your Grafana password;
# the InfluxDB data source is left exactly as it is.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
curl -fs http://127.0.0.1:3000/api/health >/dev/null || {
  echo "Grafana is not answering on port 3000. Start it: brew services start grafana" >&2; exit 1; }
read -r -s -p "Grafana admin password: " GPW; echo
GRAFANA_PASSWORD="$GPW" python3 "$REPO/scripts/grafana_provision.py"

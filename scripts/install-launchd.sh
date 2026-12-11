#!/usr/bin/env bash
# Installs a macOS LaunchAgent that runs lifttrack every 5 minutes: it pushes new sets to
# InfluxDB, then refreshes the coach notes (insights.py). The token is stored in ~/.config/lifttrack/env (mode 600),
# outside the repo. Re-run any time to change the token or settings.
# Remove with: bash scripts/uninstall-launchd.sh
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="$(command -v python3)"
LABEL="com.lifttrack.sync"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
CONF_DIR="$HOME/.config/lifttrack"
ENV_FILE="$CONF_DIR/env"
LOG="$HOME/Library/Logs/lifttrack.log"

mkdir -p "$CONF_DIR" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"

KEEP=n
if [ -f "$ENV_FILE" ]; then
  read -r -p "Found saved settings in $ENV_FILE. Keep them? [Y/n]: " ANS
  case "${ANS:-Y}" in [Nn]*) KEEP=n ;; *) KEEP=y ;; esac
fi

if [ "$KEEP" = n ]; then
  read -r -s -p "InfluxDB API token with read AND write access to 'lifts' (input hidden): " TOKEN; echo
  [ -n "$TOKEN" ] || { echo "No token entered." >&2; exit 1; }
  read -r -p "Default athlete name if a header has none [leave blank for none]: " WHO
  read -r -p "Notes folder name [Lifting]: " FOLDER
  FOLDER="${FOLDER:-Lifting}"

  umask 077
  cat > "$ENV_FILE" <<EOF2
INFLUX_URL=http://127.0.0.1:8086
INFLUX_ORG=lifting
INFLUX_BUCKET=lifts
INFLUX_TOKEN=$TOKEN
LIFT_FOLDER=$FOLDER
LIFT_WHO=$WHO
# Optional: let a model reword the coach notes (prompt on stdin, text on stdout), e.g.
# LIFT_LLM_CMD="claude -p --permission-mode dontAsk"
# LIFT_LLM_CMD="ollama run llama3.2"
# Optional: text coach notes and nudges by iMessage (see README, "Texting"). Only listed people get texts.
# LIFT_NOTIFY="hasan=+15551234567,yasin=yasin@example.com"
# LIFT_NOTIFY_QUIET=22-8
# LIFT_NOTIFY_WEEKLY=sun@19
# LIFT_NOTIFY_NUDGE_DAYS=3
# Optional targets for the Mind/Body/Spirit scores (defaults shown)
# LIFT_TARGET_PAGES=20
# LIFT_TARGET_STEPS=10000
# LIFT_TARGET_PROTEIN=150
# LIFT_TARGET_SESSIONS=4
EOF2
  chmod 600 "$ENV_FILE"
fi

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>-c</string>
    <string>export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; set -a; . "$ENV_FILE"; "$PYTHON" "$REPO/lifttrack.py" --notes --push; "$PYTHON" "$REPO/insights.py" --push; "$PYTHON" "$REPO/life.py" --push; "$PYTHON" "$REPO/notify.py"</string>
  </array>
  <key>StartInterval</key><integer>300</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo
echo "Installed. It runs now and then every 5 minutes."
echo "Log: $LOG   (tail -f it to watch)"
echo "If macOS asks whether python may control Notes (or Messages), click OK."
echo "If the log shows an Automation/permission error, see 'Permissions' in the README."

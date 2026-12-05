#!/usr/bin/env bash
# Removes the lifttrack background job. Leaves your InfluxDB data and the token file alone.
set -euo pipefail
LABEL="com.lifttrack.sync"
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "Removed. To also delete the stored token: rm -r ~/.config/lifttrack"

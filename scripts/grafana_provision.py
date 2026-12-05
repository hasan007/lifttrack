#!/usr/bin/env python3
"""Create or update the Grafana data source and import the LiftTrack dashboard.

Uses Grafana's HTTP API, so it does not depend on where Homebrew keeps files.
Environment: GRAFANA_PASSWORD, INFLUX_TOKEN (read access to the 'lifts' bucket is enough).
Optional: GRAFANA_URL (default http://127.0.0.1:3000), GRAFANA_USER (default admin),
INFLUX_URL, INFLUX_ORG, INFLUX_BUCKET.
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

GRAFANA = os.environ.get("GRAFANA_URL", "http://127.0.0.1:3000").rstrip("/")
USER = os.environ.get("GRAFANA_USER", "admin")
PASSWORD = os.environ.get("GRAFANA_PASSWORD", "")
TOKEN = os.environ.get("INFLUX_TOKEN", "")
DASHBOARD = Path(__file__).resolve().parent.parent / "grafana" / "dashboards" / "lifttrack.json"
UID = "lifttrack-influx"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GRAFANA + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    auth = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
    req.add_header("Authorization", f"Basic {auth}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read().decode()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"message": raw}


def main():
    if not PASSWORD:
        print("GRAFANA_PASSWORD must be set.", file=sys.stderr)
        return 2

    if TOKEN:
        rc = setup_datasource()
        if rc:
            return rc
    else:
        print("No INFLUX_TOKEN given: leaving the data source as it is.")

    status, _ = call("GET", f"/api/datasources/uid/{UID}")
    if status == 401:
        print("Grafana rejected the admin password (401).", file=sys.stderr)
        return 1
    dash = json.loads(DASHBOARD.read_text())
    dash["id"] = None
    status, resp = call("POST", "/api/dashboards/db",
                        {"dashboard": dash, "overwrite": True, "message": "Imported by lifttrack"})
    if status >= 300:
        print(f"Dashboard import failed ({status}): {resp.get('message', resp)}", file=sys.stderr)
        return 1
    print(f"Dashboard imported: {GRAFANA}{resp.get('url', '/d/lifttrack')}")
    return 0


def setup_datasource():
    ds = {
        "uid": UID,
        "name": "LiftTrack InfluxDB",
        "type": "influxdb",
        "access": "proxy",
        "url": os.environ.get("INFLUX_URL", "http://127.0.0.1:8086"),
        "isDefault": True,
        "jsonData": {
            "version": "Flux",
            "organization": os.environ.get("INFLUX_ORG", "lifting"),
            "defaultBucket": os.environ.get("INFLUX_BUCKET", "lifts"),
        },
        "secureJsonData": {"token": TOKEN},
    }
    status, _ = call("GET", f"/api/datasources/uid/{UID}")
    if status == 200:
        status, resp = call("PUT", f"/api/datasources/uid/{UID}", ds)
        action = "updated"
    elif status == 401:
        print("Grafana rejected the admin password (401). If you changed it from 'admin', "
              "enter the new one.", file=sys.stderr)
        return 1
    else:
        status, resp = call("POST", "/api/datasources", ds)
        action = "created"
    if status >= 300:
        print(f"Data source {action} failed ({status}): {resp.get('message', resp)}", file=sys.stderr)
        return 1
    print(f"Data source {action}.")

    status, resp = call("GET", f"/api/datasources/uid/{UID}/health")
    print(f"Connection test: {resp.get('status', status)} - {resp.get('message', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

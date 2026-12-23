#!/usr/bin/env bash
# Cron (every 10 min): copy control changes into ha-config/control-logs/control.db.
# Inside /config so the encrypted HA backup (and its Windows copy) carries it.
# ponytail: scans the whole states table each run (30 days, small); index by state_id if it grows.
set -euo pipefail
mkdir -p ~/homeassistant/ha-config/control-logs
docker exec -i homeassistant python3 - < ~/homeassistant/scripts/control-log.py

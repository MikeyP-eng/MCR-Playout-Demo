#!/bin/sh
# Dual-region automation demo:
#  1. stop region A  -> region B takes over within ~10 s, channel keeps airing
#  2. stop region B  -> no automation at all: the player airs from its local cache
#  3. start both     -> the region with the newest data (highest epoch) leads
cd "$(dirname "$0")/.."
show() { curl -fs http://localhost:8080/monitor/status | python3 -c "
import json,sys; d=json.load(sys.stdin)
r=' '.join(f\"{k}={v.get('role','DOWN')}\" for k,v in d['regions'].items())
e=d['engine']; print(f\"  regions: {r} | player playlist from: {e.get('playlist_source')} | on air: {(e.get('on_air') or {}).get('title')}\")"; }
echo "Now:"; show
echo "Stopping region A..."; docker compose stop automation-a >/dev/null 2>&1; sleep 15; show
echo "Stopping region B too..."; docker compose stop automation-b >/dev/null 2>&1; sleep 20; show
echo "Starting both regions..."; docker compose start automation-a automation-b >/dev/null 2>&1; sleep 15; show

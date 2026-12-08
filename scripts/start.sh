#!/bin/sh
# One-command start for the local MCR demo.
set -e
cd "$(dirname "$0")/.."
if ! docker info >/dev/null 2>&1; then
  echo "Docker is not running or you are not in the docker group. See README, step 2." >&2
  exit 1
fi
[ -f .env ] || cp .env.example .env
echo "Building and starting (first run: about 5-15 minutes for the image and demo media)..."
docker compose up -d --build
# rebuilt services get new addresses: restart the front door so it finds them at once
docker compose restart nginx >/dev/null
echo "Waiting for the channel to come on air..."
for i in $(seq 1 120); do
  if curl -fs http://localhost:8080/hls/720p/index.m3u8 >/dev/null 2>&1; then
    echo
    echo "On air. Open http://localhost:8080 in Chrome."
    exit 0
  fi
  printf "."
  sleep 5
done
echo
echo "Not on air after 10 minutes. Check: docker compose ps   and   docker compose logs engine" >&2
exit 1

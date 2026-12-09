#!/bin/bash
# Neue Basis-Images holen (Sicherheitsupdates), ohne Cache neu bauen, Container neu starten.
#   ./update.sh            immer ausfuehren (Cron sonntags 4:30)
#   ./update.sh --if-due   nur, wenn das letzte Update aelter als 6 Tage ist
#                          (Cron nach jedem Hochfahren - falls der Server sonntags aus war)
set -e
cd "$(dirname "$0")"
STAMP="$HOME/.sticker-print-last-update"

if [ "$1" = "--if-due" ] && [ -f "$STAMP" ]; then
  age=$(( $(date +%s) - $(stat -c %Y "$STAMP") ))
  if [ "$age" -lt $((6 * 24 * 3600)) ]; then
    echo "$(date '+%F %T') uebersprungen: letztes Update vor $((age / 3600)) h"
    exit 0
  fi
fi

echo "$(date '+%F %T') Update startet"
docker compose pull -q
docker compose build -q --pull --no-cache
docker compose up -d --remove-orphans
docker image prune -f >/dev/null
touch "$STAMP"
echo "$(date '+%F %T') Update fertig"

#!/usr/bin/env bash
# ReceptApp: zet een databasebackup terug (bijv. na een mislukte update).
#
#   bash scripts/terugzetten.sh                 # toont de backups
#   bash scripts/terugzetten.sh <backupbestand> [commit]
#
# Stopt de backend, bewaart de huidige database als receptapp-voor-terugzetten-<tijd>.db,
# zet de backup terug en start de backend weer. Geef een commit mee (bijv. de commit
# van voor de update) om ook de code terug te zetten; anders draait de nieuwe code
# de migratie bij het starten gewoon opnieuw (met een nieuwe backup).
set -euo pipefail
INSTALL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$INSTALL_DIR/backend"
DB="$BACKEND_DIR/receptapp.db"

if [ $# -lt 1 ]; then
  echo "Backups in $BACKEND_DIR/backups:"
  ls -1t "$BACKEND_DIR/backups" 2>/dev/null || echo "  (geen)"
  exit 0
fi
BACKUP="$1"
[ -f "$BACKUP" ] || BACKUP="$BACKEND_DIR/backups/$1"
[ -f "$BACKUP" ] || { echo "Backup niet gevonden: $1"; exit 1; }

systemctl --user stop receptapp-backend || true
STAMP="$(date +%Y%m%d-%H%M%S)"
cp "$DB" "$BACKEND_DIR/backups/receptapp-voor-terugzetten-$STAMP.db"
if [ $# -ge 2 ]; then
  cd "$INSTALL_DIR" && git checkout "$2"
  npm --prefix "$INSTALL_DIR/frontend" run build
fi
cp "$BACKUP" "$DB"
rm -f "$DB-wal" "$DB-shm"
systemctl --user start receptapp-backend
systemctl --user restart receptapp-frontend || true
echo "Teruggezet: $BACKUP (huidige database bewaard als receptapp-voor-terugzetten-$STAMP.db)"

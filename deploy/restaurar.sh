#!/usr/bin/env bash
# Restaura un respaldo cifrado.   Uso: sudo ./restaurar.sh negocio_2026-12-08_0230.db.gz.enc
# (si no das nombre, usa el más reciente). Guarda antes una copia de la base actual.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Ejecútalo con sudo."; exit 1; }
set -a; . /etc/compulsivas/compulsivas.env; set +a
DB="${COMPULSIVAS_DB:-/var/lib/compulsivas/negocio.db}"
REPO_DIR="${BACKUP_REPO_DIR:-/var/lib/compulsivas/respaldos}"

sudo -u compulsivas git -C "$REPO_DIR" pull --quiet --rebase 2>/dev/null || true
ARCH="${1:-$(ls -1t "$REPO_DIR"/respaldos/*.enc | head -n1)}"
[ -f "$ARCH" ] || ARCH="$REPO_DIR/respaldos/$1"
[ -f "$ARCH" ] || { echo "No encuentro el respaldo."; exit 1; }
echo "Restaurando: $ARCH"

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:BACKUP_PASSPHRASE -in "$ARCH" | gunzip > "$TMP/restaurada.db"
[ "$(sqlite3 "$TMP/restaurada.db" 'PRAGMA integrity_check;')" = "ok" ] || { echo "El respaldo está dañado."; exit 1; }

systemctl stop compulsivas
[ -f "$DB" ] && cp "$DB" "$DB.antes_de_restaurar.$(date +%Y%m%d%H%M%S)"
rm -f "$DB-wal" "$DB-shm"
install -o compulsivas -g compulsivas -m 600 "$TMP/restaurada.db" "$DB"
systemctl start compulsivas
echo "Listo. La app ya usa el respaldo."

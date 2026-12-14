#!/usr/bin/env bash
# Respaldo cifrado de la base de datos hacia un repositorio PRIVADO de GitHub.
# Lo ejecuta el temporizador cada noche y el botón «Respaldar ahora» de la app.
set -euo pipefail

ENV_FILE="${COMPULSIVAS_ENV:-/etc/compulsivas/compulsivas.env}"
set -a; . "$ENV_FILE"; set +a

DB="${COMPULSIVAS_DB:-/var/lib/compulsivas/negocio.db}"
REPO_DIR="${BACKUP_REPO_DIR:-/var/lib/compulsivas/respaldos}"
ESTADO="${COMPULSIVAS_BACKUP_STATUS:-/var/lib/compulsivas/respaldo_estado.json}"
KEEP="${BACKUP_KEEP:-60}"
MAX_BYTES=$((90 * 1024 * 1024))   # GitHub rechaza archivos de más de 100 MB

ahora() { TZ=America/Costa_Rica date '+%Y-%m-%d %H:%M'; }
estado() {  # estado <ok:true|false> <archivo> <tamano> <mensaje>
  printf '{"ok": %s, "fecha": "%s", "archivo": "%s", "tamano": "%s", "mensaje": "%s"}\n' \
    "$1" "$(ahora)" "$2" "$3" "${4//\"/\'}" > "$ESTADO.tmp" && mv "$ESTADO.tmp" "$ESTADO"
}
fallo() { estado false "" "" "$1"; echo "ERROR: $1" >&2; exit 1; }
trap 'fallo "Falló el paso: ${BASH_COMMAND:0:80}"' ERR

[ -n "${BACKUP_PASSPHRASE:-}" ] && [ "$BACKUP_PASSPHRASE" != "CAMBIA_ESTO_POR_UNA_FRASE_LARGA" ] \
  || fallo "Falta definir BACKUP_PASSPHRASE en $ENV_FILE"
[ -f "$DB" ] || fallo "No existe la base de datos $DB"

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
export GIT_SSH_COMMAND="ssh -i ${BACKUP_SSH_KEY:-/var/lib/compulsivas/.ssh/respaldos_ed25519} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"

# 1) Repositorio local de respaldos
if [ ! -d "$REPO_DIR/.git" ]; then
  git clone --quiet "$BACKUP_REPO" "$REPO_DIR"
fi
cd "$REPO_DIR"
git config user.name  "Respaldos Compulsivas"
git config user.email "respaldos@compulsivas.local"
RAMA="$(git symbolic-ref --short HEAD)"
# Igualar con lo que hay en GitHub (el historial se reescribe cada noche, así que no se hace «pull --rebase»)
git fetch --quiet origin 2>/dev/null || true
if git rev-parse --verify --quiet "origin/$RAMA" >/dev/null; then git reset --quiet --hard "origin/$RAMA"; fi

# 2) Copia consistente de la base (segura aunque la app esté en uso)
sqlite3 "$DB" ".backup '$TMP/copia.db'"
[ "$(sqlite3 "$TMP/copia.db" 'PRAGMA integrity_check;')" = "ok" ] || fallo "La copia de la base está dañada"

# 3) Comprimir y cifrar (AES-256)
NOMBRE="negocio_$(TZ=America/Costa_Rica date +%Y-%m-%d_%H%M%S).db.gz.enc"
gzip -9 -c "$TMP/copia.db" | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt \
  -pass env:BACKUP_PASSPHRASE -out "$TMP/$NOMBRE"
BYTES=$(stat -c %s "$TMP/$NOMBRE")
[ "$BYTES" -lt "$MAX_BYTES" ] || fallo "El respaldo pesa $((BYTES/1024/1024)) MB y GitHub no admite más de 100 MB"

# 4) Subir a GitHub
mkdir -p respaldos
cp "$TMP/$NOMBRE" "respaldos/$NOMBRE"
# conservar solo los últimos $KEEP
ls -1t respaldos/*.enc 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r git rm -q --
git add -A
if [ "${BACKUP_LIMPIAR_HISTORIAL:-1}" = "1" ]; then
  # Los respaldos viejos que se quitan de la carpeta seguirían ocupando espacio en el historial de GitHub.
  # Se deja un solo commit con los últimos $KEEP respaldos y se descarta todo lo anterior.
  git checkout -q --orphan limpio
  git commit -q -m "Respaldos hasta $NOMBRE"
  git branch -q -D "$RAMA" 2>/dev/null || true
  git branch -q -m "$RAMA"
  git push --quiet --force origin "$RAMA"
  git reflog expire --expire=now --all
  git gc --quiet --prune=now
else
  git commit -q -m "Respaldo $NOMBRE"
  git push --quiet origin HEAD
fi

TAM="$(numfmt --to=iec "$BYTES")"
estado true "$NOMBRE" "$TAM" "ok"
echo "Respaldo listo: $NOMBRE ($TAM)"

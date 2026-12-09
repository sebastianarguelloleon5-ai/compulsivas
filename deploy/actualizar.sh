#!/usr/bin/env bash
# Baja la última versión del código desde GitHub y reinicia la app.  Uso: sudo /opt/compulsivas/deploy/actualizar.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Ejecútalo con sudo."; exit 1; }
cd /opt/compulsivas
sudo -u compulsivas git pull --ff-only
sudo -u compulsivas /opt/compulsivas/venv/bin/pip install -q -r requirements.txt
systemctl restart compulsivas
systemctl is-active compulsivas

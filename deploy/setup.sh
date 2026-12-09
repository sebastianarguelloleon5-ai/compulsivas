#!/usr/bin/env bash
# Instalación completa en un droplet NUEVO de Ubuntu 24.04 (o 22.04).
# Uso:  sudo bash setup.sh tu-dominio.com tu-correo@ejemplo.com
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Ejecútalo con sudo."; exit 1; }
DOMINIO="${1:?Falta el dominio. Ej: sudo bash setup.sh app.midominio.com yo@correo.com}"
CORREO="${2:?Falta el correo (para el certificado HTTPS)}"
REPO_APP="${REPO_APP:-https://github.com/sebastianarguelloleon5-ai/compulsivas.git}"

echo "==> Paquetes"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip git sqlite3 openssl nginx certbot python3-certbot-nginx ufw unattended-upgrades

echo "==> Usuario y carpetas"
id compulsivas &>/dev/null || useradd --system --create-home --home-dir /var/lib/compulsivas --shell /usr/sbin/nologin compulsivas
mkdir -p /etc/compulsivas /var/lib/compulsivas/.ssh
chown -R compulsivas:compulsivas /var/lib/compulsivas
chmod 700 /var/lib/compulsivas/.ssh

echo "==> Código de la app"
if [ ! -d /opt/compulsivas/.git ]; then
  git clone --quiet "$REPO_APP" /opt/compulsivas
fi
chown -R compulsivas:compulsivas /opt/compulsivas
sudo -u compulsivas python3 -m venv /opt/compulsivas/venv
sudo -u compulsivas /opt/compulsivas/venv/bin/pip install -q --upgrade pip
sudo -u compulsivas /opt/compulsivas/venv/bin/pip install -q -r /opt/compulsivas/requirements.txt
chmod +x /opt/compulsivas/deploy/*.sh

echo "==> Configuración"
if [ ! -f /etc/compulsivas/compulsivas.env ]; then
  cp /opt/compulsivas/deploy/compulsivas.env.ejemplo /etc/compulsivas/compulsivas.env
  PASS="$(openssl rand -base64 36 | tr -d '\n')"
  sed -i "s|^BACKUP_PASSPHRASE=.*|BACKUP_PASSPHRASE=${PASS}|" /etc/compulsivas/compulsivas.env
  echo ">>> Se generó la clave de cifrado de los respaldos. GUÁRDALA FUERA DEL SERVIDOR:"
  echo ">>> ${PASS}"
fi
chown root:compulsivas /etc/compulsivas/compulsivas.env
chmod 640 /etc/compulsivas/compulsivas.env

echo "==> Llave para subir respaldos a GitHub"
KEY=/var/lib/compulsivas/.ssh/respaldos_ed25519
if [ ! -f "$KEY" ]; then
  sudo -u compulsivas ssh-keygen -q -t ed25519 -N "" -C "respaldos-compulsivas" -f "$KEY"
fi

echo "==> Servicios"
cp /opt/compulsivas/deploy/compulsivas.service /etc/systemd/system/
cp /opt/compulsivas/deploy/respaldo.service /opt/compulsivas/deploy/respaldo.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now compulsivas
systemctl enable --now respaldo.timer

echo "==> Nginx + HTTPS"
sed "s/DOMINIO/${DOMINIO}/g" /opt/compulsivas/deploy/nginx.conf > /etc/nginx/sites-available/compulsivas
ln -sf /etc/nginx/sites-available/compulsivas /etc/nginx/sites-enabled/compulsivas
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
certbot --nginx -d "$DOMINIO" -m "$CORREO" --agree-tos --no-eff-email --redirect -n

echo "==> Firewall"
ufw allow OpenSSH >/dev/null
ufw allow 'Nginx Full' >/dev/null
ufw --force enable >/dev/null

cat <<MSG

======================================================================
 LISTO. La app responde en https://${DOMINIO}

 Falta activar los respaldos en GitHub (una sola vez):
  1) Crea un repositorio PRIVADO llamado  compulsivas-respaldos
  2) En ese repositorio: Settings > Deploy keys > Add deploy key,
     marca "Allow write access" y pega esta llave:

$(cat ${KEY}.pub)

  3) Ajusta BACKUP_REPO en /etc/compulsivas/compulsivas.env si el
     nombre del repositorio es distinto.
  4) Prueba:  sudo -u compulsivas /opt/compulsivas/deploy/respaldar.sh
 Y en la app: Configuración > Respaldos automáticos en GitHub.
======================================================================
MSG

#!/usr/bin/env bash
# Installs MITRA on an Ubuntu 24.04 server (Google Compute Engine or any other) with HTTPS.
#   sudo bash deploy/setup-google-vm.sh              -> address https://<server-ip>.sslip.io
#   sudo bash deploy/setup-google-vm.sh my.domain.com
# Safe to run again after updating the files; accounts and files stay in /var/lib/mitra.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DOMAIN="${1:-}"
if [ -z "$DOMAIN" ]; then
  IP="$(curl -fsS -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip 2>/dev/null || curl -fsS https://api.ipify.org)"
  DOMAIN="${IP}.sslip.io"
fi

apt-get update -y
apt-get install -y python3 caddy curl

id mitra >/dev/null 2>&1 || useradd --system --home /var/lib/mitra --shell /usr/sbin/nologin mitra
install -d -o mitra -g mitra -m 750 /var/lib/mitra
install -d /opt/mitra
cp -r "$SRC"/{server.py,chat.py,stars.py,supa.py,social.py,extra.py,v8.py,sw.js,MITRA.html,HTMLS,frontend} /opt/mitra/
[ -f /opt/mitra/config.json ] || cp "$SRC/config.json" /opt/mitra/
chown root:mitra /opt/mitra/config.json && chmod 640 /opt/mitra/config.json
[ -f /etc/mitra.env ] || printf '# MITRA_BOT_TOKEN=\n# MITRA_OWNER_IDS=\n' > /etc/mitra.env
chmod 600 /etc/mitra.env

cat > /etc/systemd/system/mitra.service <<UNIT
[Unit]
Description=MITRA server
After=network-online.target
Wants=network-online.target

[Service]
User=mitra
WorkingDirectory=/opt/mitra
Environment=MITRA_HOST=127.0.0.1 PORT=8000 MITRA_DB=/var/lib/mitra/db.json PYTHONUNBUFFERED=1
EnvironmentFile=/etc/mitra.env
ExecStart=/usr/bin/python3 /opt/mitra/server.py
Restart=always

[Install]
WantedBy=multi-user.target
UNIT

cat > /etc/caddy/Caddyfile <<CADDY
$DOMAIN {
    encode gzip
    reverse_proxy 127.0.0.1:8000
}
CADDY

systemctl daemon-reload
systemctl enable mitra caddy
systemctl restart mitra caddy
echo
echo "MITRA is at: https://$DOMAIN/"

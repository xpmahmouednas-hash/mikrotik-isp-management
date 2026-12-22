#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Run this installer as root (for example: sudo bash deploy/install-ubuntu.sh app.example.com)." >&2
    exit 1
fi

if [[ "$#" -ne 1 ]]; then
    echo "Usage: sudo bash deploy/install-ubuntu.sh app.example.com" >&2
    exit 1
fi

domain="$1"
if [[ ! "$domain" =~ ^[A-Za-z0-9.-]+$ || "$domain" != *.* ]]; then
    echo "Provide a valid DNS hostname, not an IP address." >&2
    exit 1
fi

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
app_dir="/opt/mikrotik-isp-management"
data_dir="/var/lib/mikrotik-isp"
env_dir="/etc/mikrotik-isp"

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
    ca-certificates curl gnupg python3-venv rsync

if ! command -v caddy >/dev/null 2>&1; then
    install -d -m 0755 /usr/share/keyrings
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
        | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
        -o /etc/apt/sources.list.d/caddy-stable.list
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y caddy
fi

if ! getent passwd hotspot >/dev/null; then
    useradd --system --home-dir "$data_dir" --shell /usr/sbin/nologin hotspot
fi

install -d -o hotspot -g hotspot -m 0750 "$app_dir" "$data_dir" "$data_dir/backups"
install -d -o root -g hotspot -m 0750 "$env_dir"
rsync -a \
    --exclude='.git/' \
    --exclude='.env' \
    --exclude='*.db' \
    --exclude='*.db-shm' \
    --exclude='*.db-wal' \
    --exclude='venv/' \
    --exclude='.venv/' \
    --exclude='backups/' \
    "$repo_dir/" "$app_dir/"

python3 -m venv "$app_dir/venv"
"$app_dir/venv/bin/pip" install --upgrade pip
"$app_dir/venv/bin/pip" install -r "$app_dir/requirements.txt"
chown -R hotspot:hotspot "$app_dir" "$data_dir"

if [[ ! -f "$env_dir/app.env" ]]; then
    secret_key="$("$app_dir/venv/bin/python" -c 'import secrets; print(secrets.token_hex(32))')"
    fernet_key="$("$app_dir/venv/bin/python" -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
    cat > "$env_dir/app.env" <<EOF
SECRET_KEY=$secret_key
FERNET_KEY=$fernet_key
HOST=127.0.0.1
PORT=8000
HOTSPOT_DB_PATH=$data_dir/hotspot.db
HOTSPOT_BACKUP_DIR=$data_dir/backups
SESSION_COOKIE_SECURE=true
DISABLE_BACKGROUND=true
EOF
    chmod 0640 "$env_dir/app.env"
    chown root:hotspot "$env_dir/app.env"
fi

install -o root -g root -m 0644 "$app_dir/deploy/mikrotik-isp.service" \
    /etc/systemd/system/mikrotik-isp.service
install -o root -g root -m 0644 "$app_dir/deploy/mikrotik-isp-backup.service" \
    /etc/systemd/system/mikrotik-isp-backup.service
install -o root -g root -m 0644 "$app_dir/deploy/mikrotik-isp-backup.timer" \
    /etc/systemd/system/mikrotik-isp-backup.timer

cat > /etc/caddy/Caddyfile <<EOF
$domain {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8000
}
EOF

systemctl daemon-reload
systemctl enable --now mikrotik-isp.service
systemctl enable --now mikrotik-isp-backup.timer
systemctl reload-or-restart caddy

echo "Deployment started. Ensure DNS points to this VM and inbound TCP ports 80/443 are allowed."
echo "Health check: https://$domain/health"
echo "Create the first administrator through the setup page."

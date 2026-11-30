#!/usr/bin/env bash
# Первичная настройка сервера Ubuntu 24.04 (EC2). Запуск: sudo bash deploy/setup.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_USER="${SUDO_USER:-ubuntu}"

echo "==> Обновление системы и установка Docker"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y docker.io docker-compose-v2 unattended-upgrades ca-certificates curl
systemctl enable --now docker
usermod -aG docker "$APP_USER"

echo "==> Файл подкачки 2 ГБ (на маленьких серверах спасает от нехватки памяти)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q /swapfile /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "==> Каталоги данных"
mkdir -p "$APP_DIR/data/workspace" "$APP_DIR/backups"
chown -R 1000:1000 "$APP_DIR/data"
chown -R "$APP_USER":"$APP_USER" "$APP_DIR/backups"
chmod +x "$APP_DIR/deploy/"*.sh

if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  PASS="$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32)"
  sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=${PASS}/" "$APP_DIR/.env"
  chown "$APP_USER":"$APP_USER" "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
  echo "!!! Создан $APP_DIR/.env — впишите в него токен бота и ключи API"
fi

echo "==> Ежедневный бэкап в 03:30 UTC"
CRON_LINE="30 3 * * * $APP_DIR/deploy/backup.sh >> $APP_DIR/backups/backup.log 2>&1"
( crontab -u "$APP_USER" -l 2>/dev/null | grep -v deploy/backup.sh; echo "$CRON_LINE" ) | crontab -u "$APP_USER" -

echo "==> Готово. Дальше: заполните .env и выполните: cd $APP_DIR && docker compose up -d --build"

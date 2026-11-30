#!/usr/bin/env bash
# Загрузка проекта с Mac на сервер EC2 по IP-адресу (DNS не нужен).
# Использование: bash deploy/upload.sh <IP-сервера> <путь-к-ключу.pem>
set -euo pipefail

IP="${1:?укажите IP сервера}"
KEY="${2:?укажите путь к .pem-ключу}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
chmod 600 "$KEY"
SSH_OPTS=(-i "$KEY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15)

echo "==> Упаковка проекта"
TAR="$(mktemp -t ai-company).tar.gz"
COPYFILE_DISABLE=1 tar -czf "$TAR" -C "$ROOT" --exclude ./.env --exclude ./data --exclude ./backups \
  --exclude '*.db' --exclude '__pycache__' --exclude ./workspace .

echo "==> Копирование на $IP"
scp "${SSH_OPTS[@]}" "$TAR" "ubuntu@$IP:/tmp/ai-company.tar.gz"
ssh "${SSH_OPTS[@]}" "ubuntu@$IP" 'mkdir -p ~/ai-company && tar -xzf /tmp/ai-company.tar.gz -C ~/ai-company && rm /tmp/ai-company.tar.gz'
rm -f "$TAR"

if [ -f "$ROOT/.env" ]; then
  echo "==> Копирование локального .env"
  scp "${SSH_OPTS[@]}" "$ROOT/.env" "ubuntu@$IP:ai-company/.env"
  ssh "${SSH_OPTS[@]}" "ubuntu@$IP" 'chmod 600 ~/ai-company/.env'
fi

echo "==> Готово. Код лежит в ~/ai-company на сервере."

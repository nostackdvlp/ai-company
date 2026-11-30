#!/usr/bin/env bash
# Бэкап базы и файлов проектов. Хранит 14 последних копий и отправляет свежую владельцу в Telegram
# (важно: бесплатный план AWS через 6 месяцев закрывается вместе с данными).
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"
STAMP="$(date -u +%Y%m%d-%H%M)"
OUT="backups/company-$STAMP.tar.gz"
TMP="$(mktemp -d)"

docker compose exec -T db pg_dump -U company -d company > "$TMP/company.sql"
tar -czf "$OUT" -C "$TMP" company.sql -C "$APP_DIR" data/workspace
rm -rf "$TMP"
ls -1t backups/company-*.tar.gz | tail -n +15 | xargs -r rm -f
echo "$(date -u) backup ok: $OUT ($(du -h "$OUT" | cut -f1))"

TOKEN="$(grep -E '^TELEGRAM_BOT_TOKEN=' .env | cut -d= -f2-)"
OWNER="$(grep -E '^OWNER_TELEGRAM_ID=' .env | cut -d= -f2-)"
SIZE=$(stat -c %s "$OUT")
if [ -n "$TOKEN" ] && [ -n "$OWNER" ] && [ "$SIZE" -lt 45000000 ]; then
  curl -s -o /dev/null -F "chat_id=$OWNER" -F "caption=Бэкап AI-компании $STAMP" \
    -F "document=@$OUT" "https://api.telegram.org/bot$TOKEN/sendDocument" || true
fi

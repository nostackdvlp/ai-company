"""Синхронизация состояния с базой данных.

На хостингах вроде Render диск стирается при каждом перезапуске, поэтому всё важное
(реестр провайдеров, ключи, добавленные из панели, файлы проектов) хранится в базе
и восстанавливается при старте. Локально это тоже работает и ничему не мешает.
"""
from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path

from . import config, db, providers, secret_store

log = logging.getLogger("storage")


async def startup_sync() -> None:
    # 1. Реестр провайдеров: база главнее файла
    raw = await db.kv_get("providers_registry")
    if raw:
        try:
            providers.set_registry(json.loads(raw))
        except (ValueError, TypeError) as e:
            log.warning("реестр провайдеров в базе повреждён (%s), беру из файла", e)
            await persist_registry()
    else:
        await persist_registry()

    # 2. Ключи, добавленные через панель: объединяем с переменными окружения
    for name, stored_value in (await db.kv_prefix("secret:")).items():
        if secret_store.is_encrypted(stored_value):
            value = secret_store.decrypt_secret(stored_value)
        else:
            # Одноразовая миграция старых plaintext-записей. Без внешнего ключа
            # не запускаемся с незашифрованными секретами и не перезаписываем их.
            value = stored_value
            await db.kv_set(f"secret:{name}", secret_store.encrypt_secret(value))
        current = [k for k in os.environ.get(name, "").split(",") if k.strip()]
        for k in value.split(","):
            if k.strip() and k.strip() not in current:
                current.append(k.strip())
        os.environ[name] = ",".join(current)

    # 3. Файлы проектов: восстанавливаем на диск то, чего там нет
    restored = 0
    root = Path(config.WORKSPACE_DIR)
    for f in await db.all_files():
        target = root / f"project_{f['project_id']}" / f["path"]
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            content = f["content"] or ""
            if content.startswith("base64:"):  # загруженный пользователем двоичный файл
                try:
                    target.write_bytes(base64.b64decode(content[7:]))
                except (ValueError, TypeError):
                    continue
            else:
                target.write_text(content, encoding="utf-8")
            restored += 1
    if restored:
        log.info("восстановлено файлов проектов из базы: %s", restored)


async def persist_registry() -> None:
    await db.kv_set("providers_registry", providers.dumps())


async def persist_secret(name: str, joined: str) -> None:
    await db.kv_set(f"secret:{name}", secret_store.encrypt_secret(joined))

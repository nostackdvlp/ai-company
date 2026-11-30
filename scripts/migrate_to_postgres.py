"""Перенос данных с Mac (SQLite + папка data/) в облачную базу PostgreSQL (Supabase).

Переносит проекты, задачи, журнал, статистику, настройки, реестр провайдеров,
файлы проектов и ключи нейросетей из .env (кроме Telegram — его задают на хостинге).

Запуск из корня проекта:
    TARGET_DATABASE_URL='postgresql://...' .venv/bin/python -m scripts.migrate_to_postgres
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from sqlalchemy import delete, insert, select, text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402
from app.config import _normalize_db_url  # noqa: E402

TABLES = ["projects", "tasks", "events", "llm_calls", "outbox", "settings", "files"]
SKIP_SECRETS = {"TELEGRAM_BOT_TOKEN", "OWNER_TELEGRAM_ID", "POSTGRES_PASSWORD", "DASHBOARD_TOKEN"}


def read_env(path: Path) -> dict:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


async def main() -> None:
    target = os.environ.get("TARGET_DATABASE_URL", "")
    if not target:
        sys.exit("Укажите TARGET_DATABASE_URL")
    url, ssl = _normalize_db_url(target)
    args = {"statement_cache_size": 0}
    if ssl:
        args["ssl"] = "require"
    src = create_async_engine(f"sqlite+aiosqlite:///{ROOT / 'data' / 'company.db'}")
    dst = create_async_engine(url, connect_args=args)

    async with dst.begin() as conn:
        await conn.run_sync(db.metadata.create_all)
    print("Таблицы в облачной базе созданы")

    async with src.connect() as s:
        rows = {}
        for name in TABLES:
            table = db.metadata.tables[name]
            try:
                rows[name] = [dict(r._mapping) for r in await s.execute(select(table))]
            except Exception:
                rows[name] = []
    for r in rows["outbox"]:
        r["sent"] = True  # старые уведомления повторно не отправляем

    # файлы с диска (старые версии системы хранили их только на диске)
    ws = ROOT / "data" / "workspace"
    known = {(r["project_id"], r["path"]) for r in rows["files"]}
    for pdir in ws.glob("project_*"):
        if not pdir.is_dir():
            continue
        pid = int(pdir.name.split("_")[1])
        for f in pdir.rglob("*"):
            rel = str(f.relative_to(pdir))
            if f.is_file() and not rel.startswith(".sandbox") and (pid, rel) not in known:
                try:
                    rows["files"].append({"project_id": pid, "path": rel,
                                          "content": f.read_text(encoding="utf-8"), "updated_at": f.stat().st_mtime})
                except UnicodeDecodeError:
                    pass

    # реестр провайдеров и ключи
    settings = {r["key"]: r for r in rows["settings"]}
    reg = ROOT / "data" / "providers.json"
    if reg.exists():
        settings["providers_registry"] = {"key": "providers_registry", "value": reg.read_text(encoding="utf-8")}
    for k, v in read_env(ROOT / ".env").items():
        if v and (k.endswith("_API_KEY") or k.endswith("_API_TOKEN") or k.endswith("_ACCOUNT_ID")) \
                and k not in SKIP_SECRETS:
            settings[f"secret:{k}"] = {"key": f"secret:{k}", "value": v}
    rows["settings"] = list(settings.values())

    async with dst.begin() as conn:
        for name in reversed(TABLES):
            await conn.execute(delete(db.metadata.tables[name]))
        for name in TABLES:
            if rows[name]:
                await conn.execute(insert(db.metadata.tables[name]), rows[name])
            print(f"  {name}: {len(rows[name])}")
        for name in ("projects", "tasks", "events", "llm_calls", "outbox"):
            await conn.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {name}), 0) + 1, false)"))
    secrets = [k for k in settings if k.startswith("secret:")]
    print(f"Перенесено ключей нейросетей: {len(secrets)}")
    await src.dispose()
    await dst.dispose()
    print("Готово")


if __name__ == "__main__":
    asyncio.run(main())

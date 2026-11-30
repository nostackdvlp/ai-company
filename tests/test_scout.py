"""Разведчик провайдеров на подменённом HTTP: без сети и без ключей."""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="ai-company-scout-"))
os.environ["WORKSPACE_DIR"] = str(TMP / "workspace")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TMP / 'scout.db'}"
os.environ["PROVIDERS_FILE"] = str(TMP / "providers.json")
os.environ["LLM_MOCK"] = "1"
os.environ["SCOUT_ENABLED"] = "1"

from app import db, providers, scout  # noqa: E402

CATALOG = {
    "anonfree": {"title": "Anon Free", "base_url": "https://anon.test/v1",
                 "model": "m1", "anonymous": True},
    "keyonly": {"title": "Key Only", "base_url": "https://key.test/v1",
                "model": "k1", "anonymous": False,
                "signup_url": "https://key.test/keys",
                "steps": ["Открыть страницу ключей", "Создать ключ", "Прислать в панель"]},
    "broken": {"title": "Broken", "base_url": "https://broken.test/v1",
               "model": "b1", "anonymous": True},
}


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host == "anon.test" and path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "m1"}, {"id": "m2"}]})
    if host == "anon.test" and path.endswith("/chat/completions"):
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})
    if host == "key.test":
        return httpx.Response(401, json={"error": "missing api key"})
    if host == "broken.test":
        return httpx.Response(200, text="<html>not json</html>",
                              headers={"Content-Type": "text/html"})
    return httpx.Response(404, json={"path": path})


async def main() -> None:
    await db.init()
    transport = httpx.MockTransport(handler)

    async with httpx.AsyncClient(transport=transport) as client:
        need = await scout.probe(client, "https://key.test/v1")
        dead = await scout.probe(client, "https://broken.test/v1")
    assert need["state"] == "needs_key", need
    assert dead["state"] == "dead", dead
    print("scout: классификация ответов (нужен ключ / мусор) — OK")

    async with httpx.AsyncClient(transport=transport) as client:
        res = await scout.run_once(router=None, client=client, catalog=CATALOG)
    assert res["added"] == ["anonfree"], res
    reg = providers.load()
    added = reg["providers"]["anonfree"]
    assert added["anonymous"] is True and added["enabled"] is True, added
    assert "anonfree:m1" in reg["routes"]["fast"], reg["routes"]["fast"]
    assert "anonfree:m1" in reg["routes"]["code"], reg["routes"]["code"]
    assert "anonfree:m2" in reg["routes"]["code"], reg["routes"]["code"]
    print("scout: анонимный провайдер подключён и добавлен в маршруты — OK")

    tickets = await db.open_tasks()
    assert [t["provider"] for t in tickets] == ["keyonly"], tickets
    assert tickets[0]["url"] == "https://key.test/keys"
    assert "Создать ключ" in tickets[0]["steps"]
    print("scout: на регистрацию создан тикет с шагами и ссылкой — OK")

    async with httpx.AsyncClient(transport=transport) as client:
        await scout.run_once(router=None, client=client, catalog=CATALOG)
    tickets = await db.open_tasks()
    assert len([t for t in tickets if t["provider"] == "keyonly"]) == 1, tickets
    print("scout: повторная проверка не дублирует тикет — OK")

    await db.close()
    print("scout: все проверки пройдены")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

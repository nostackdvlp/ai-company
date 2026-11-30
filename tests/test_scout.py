"""Разведчик провайдеров на подменённом HTTP: без сети и без ключей."""
from __future__ import annotations

import asyncio
import json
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
    # модель в каталоге устарела — должна взяться из /models
    "renamed": {"title": "Renamed", "base_url": "https://renamed.test/v1",
                "model": "old-name", "anonymous": True},
    # уже подключён, но перестал пускать без ключа
    "legacy": {"title": "Legacy", "base_url": "https://legacy.test/v1",
               "model": "lx", "anonymous": True},
    # требует карту — тикет создавать не должны
    "cardwall": {"title": "Card Wall", "base_url": "https://cardwall.test/v1",
                 "model": "cw", "anonymous": False, "card_required": True,
                 "signup_url": "https://cardwall.test/"},
    # шлюз: первые модели в /models платные, бесплатная — с суффиксом -free
    "gateway": {"title": "Gateway", "base_url": "https://gateway.test/v1",
                "model": "", "anonymous": True},
    # шлюз без бесплатных моделей вовсе — он жив, помечать мёртвым нельзя
    "paids": {"title": "Paids", "base_url": "https://paids.test/v1",
              "model": "", "anonymous": True},
}

CHAT_MODELS: list[str] = []
GW_CHATS: list[str] = []


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host == "anon.test" and path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "m1"}, {"id": "m2"}]})
    if host == "anon.test" and path.endswith("/chat/completions"):
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})
    if host == "renamed.test" and path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "new-name"}]})
    if host == "renamed.test" and path.endswith("/chat/completions"):
        payload = json.loads(request.content)
        CHAT_MODELS.append(payload["model"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})
    if host == "gateway.test" and path.endswith("/models"):
        return httpx.Response(200, json={"data": [
            {"id": "paid/big", "pricing": {"input": "0.00001", "output": "0.00002"}},
            {"id": "paid/small", "pricing": {"input": "0.000001", "output": "0.000002"}},
            {"id": "vendor/small-free", "pricing": {"input": "0", "output": "0"}},
        ]})
    if host == "gateway.test" and path.endswith("/chat/completions"):
        payload = json.loads(request.content)
        if "free" not in payload["model"]:
            return httpx.Response(402, json={"error": "payment required"})
        GW_CHATS.append(payload["model"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})
    if host == "paids.test" and path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "p/one"}, {"id": "p/two"}]})
    if host == "paids.test" and path.endswith("/chat/completions"):
        return httpx.Response(404, json={"error": "model not found"})
    if host == "key.test" or host == "legacy.test" or host == "cardwall.test":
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
        gw = await scout.probe(client, "https://gateway.test/v1")
        paid = await scout.probe(client, "https://paids.test/v1")
    assert need["state"] == "needs_key", need
    assert dead["state"] == "dead", dead
    # на шлюзе проба идёт по бесплатной модели, а не по первой платной
    assert gw["state"] == "ok" and gw["model"] == "vendor/small-free", gw
    assert gw["free_models"] == ["vendor/small-free"], gw
    # все модели платные/чужие — провайдер жив, но бесплатной модели нет
    assert paid["state"] == "model_error", paid
    print("scout: классификация ответов (ключ / мусор / шлюз / одни платные) — OK")

    reg0 = providers.load()
    reg0["providers"]["legacy"] = {"title": "Legacy", "base_url": "https://legacy.test/v1",
                                    "key_env": "LEGACY_API_KEY", "anonymous": True,
                                    "min_interval": 2, "max_concurrent": 1, "enabled": True,
                                    "note": ""}
    providers.save(reg0)

    async with httpx.AsyncClient(transport=transport) as client:
        res = await scout.run_once(router=None, client=client, catalog=CATALOG)
    assert set(res["added"]) == {"anonfree", "renamed", "gateway"}, res
    assert CHAT_MODELS == ["new-name"], f"модель должна браться из /models: {CHAT_MODELS}"
    # две записи: прямая проба выше и проход разведки; платную модель не трогали
    assert set(GW_CHATS) == {"vendor/small-free"}, f"пробовать надо бесплатную модель: {GW_CHATS}"
    assert "paids" not in res["added"] and "paids" not in res["broken"], res
    assert "legacy" in res["broken"], res
    reg = providers.load()
    added = reg["providers"]["anonfree"]
    assert added["anonymous"] is True and added["enabled"] is True, added
    assert "anonfree:m1" in reg["routes"]["fast"], reg["routes"]["fast"]
    assert "anonfree:m1" in reg["routes"]["code"], reg["routes"]["code"]
    # непроверенные модели в маршруты больше не попадают
    assert "anonfree:m2" not in reg["routes"]["code"], reg["routes"]["code"]
    assert "gateway:vendor/small-free" in reg["routes"]["code"], reg["routes"]["code"]
    assert not any("paid/" in spec for lst in reg["routes"].values() for spec in lst), reg["routes"]
    print("scout: анонимный провайдер подключён, в маршруты идут только проверенные/бесплатные — OK")

    assert "needs_key" in providers.load()["providers"]["legacy"]["note"]
    tickets = await db.open_tasks()
    assert [t["provider"] for t in tickets] == ["keyonly"], tickets
    assert not any(t["provider"] == "cardwall" for t in tickets), tickets
    wall = next(r for r in res["results"] if r["name"] == "cardwall")
    assert "нужна карта" in wall["detail"], wall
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

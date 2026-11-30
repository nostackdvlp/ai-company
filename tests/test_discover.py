"""Разведчик 2.0: поиск новых провайдеров на подменённых вебе, модели и HTTP."""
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

TMP = Path(tempfile.mkdtemp(prefix="ai-company-discover-"))
os.environ["WORKSPACE_DIR"] = str(TMP / "workspace")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TMP / 'discover.db'}"
os.environ["PROVIDERS_FILE"] = str(TMP / "providers.json")
os.environ["LLM_MOCK"] = "1"
os.environ["SCOUT_ENABLED"] = "1"
os.environ["SCOUT_DISCOVERY_ENABLED"] = "1"

from app import db, discover, providers, scout  # noqa: E402

PROBES: list[str] = []
SEARCHES: list[str] = []

# Выдача поиска: единственный источник правды для кандидатов.
EVIDENCE = (
    "Результаты поиска по запросу «free openai compatible api»:\n"
    "1. Free LLM APIs — список бесплатных сервисов\n"
    "   https://list.example.com/free-llm\n"
    "   Free tiers: Anon New и Key New, без ключа. Gone API тоже бесплатен.\n"
    "2. Anon New docs\n"
    "   https://anon-new.test/docs\n"
    "   Anon New API: https://anon-new.test/v1 — бесплатно, без ключа.\n"
)

CANDIDATES = [
    {"name": "Anon New", "title": "Anon New", "base_url": "https://anon-new.test/v1",
     "model": "n1", "auth": "anonymous",
     "source_url": "https://list.example.com/free-llm",
     "quote": "Free tiers: Anon New и Key New, без ключа"},
    {"name": "key-new", "title": "Key New", "base_url": "https://key-new.test/v1/",
     "auth": "key", "signup_url": "https://key-new.test/keys",
     "source_url": "https://anon-new.test/docs",
     "quote": "Anon New API: https://anon-new.test/v1 — бесплатно, без ключа"},
    # тот же хост, что у уже подключённого Groq — кандидат должен быть отброшен
    {"name": "groq-copy", "title": "Groq copy", "base_url": "https://api.groq.com/openai/v1",
     "auth": "key", "source_url": "https://list.example.com/free-llm", "quote": ""},
    # имя из сид-каталога
    {"name": "kilo", "title": "Kilo", "base_url": "https://kilo-new.test/v1", "auth": "key",
     "source_url": "https://list.example.com/free-llm", "quote": ""},
    # не https
    {"name": "insecure", "title": "Insecure", "base_url": "http://insecure.test/v1",
     "auth": "anonymous", "source_url": "https://list.example.com/free-llm", "quote": ""},
    # живой хост, но мёртвый эндпоинт: должен перепроверяться после паузы
    {"name": "gone", "title": "Gone", "base_url": "https://gone.test/v1",
     "auth": "anonymous", "source_url": "https://list.example.com/free-llm",
     "quote": "Gone API тоже бесплатен"},
    # источник, которого нет в выдаче — это выдуманный провайдер
    {"name": "invented", "title": "Invented", "base_url": "https://invented.test/v1",
     "auth": "anonymous", "source_url": "https://nowhere.example/nothing", "quote": ""},
    # источник реальный, но квота выдумана: кандидат остаётся, цифры в отчёт не идут
    {"name": "quoted", "title": "Quoted", "base_url": "https://quoted.test/v1",
     "auth": "anonymous", "source_url": "https://list.example.com/free-llm",
     "quote": "5 000 000 токенов в день без карты"},
]


async def fake_search(query: str) -> str:
    SEARCHES.append(query)
    return EVIDENCE


async def fake_generator(evidence: str) -> list[dict]:
    assert "list.example.com" in evidence
    return CANDIDATES


async def fake_public(url: str) -> bool:
    return True


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    PROBES.append(host)
    if host in ("anon-new.test", "quoted.test") and path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "n1"}]})
    if host in ("anon-new.test", "quoted.test") and path.endswith("/chat/completions"):
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})
    if host in ("key-new.test", "gone.test"):
        return httpx.Response(401 if host == "key-new.test" else 404, json={"error": "x"})
    return httpx.Response(404, json={"path": path})


class FakeRouter:
    def reload(self) -> None:
        pass

    async def validate_models(self) -> None:
        pass


async def main() -> None:
    await db.init()
    discover.tools.is_public_url = fake_public  # в тесте нет DNS для выдуманных доменов
    transport = httpx.MockTransport(handler)

    async with httpx.AsyncClient(transport=transport) as client:
        res = await discover.run(None, client, scout.probe,
                                 searcher=fake_search, generator=fake_generator)
    assert res["status"] == "ok", res
    assert len(SEARCHES) == len(discover.QUERIES), SEARCHES
    names = {v["name"] for v in res["verified"]}
    assert names == {"anon-new", "key-new", "quoted"}, names

    # опора на выдачу
    invented = [c for c in res["candidates"] if c["name"] == "invented"]
    assert invented == [], f"кандидат без ссылки из выдачи не должен попадать в проверку: {invented}"
    assert "invented.test" not in PROBES, PROBES
    assert all(c.get("source_url") for c in res["candidates"]), res["candidates"]
    anon = next(v for v in res["verified"] if v["name"] == "anon-new")
    assert anon["meta"]["source_url"] == "https://list.example.com/free-llm", anon["meta"]
    assert anon["meta"]["quote"] == "Free tiers: Anon New и Key New, без ключа", anon["meta"]
    assert anon["meta"]["grounded"] is True, anon["meta"]

    # выдуманная квота выброшена, кандидат остался
    quot = next(v for v in res["verified"] if v["name"] == "quoted")
    assert quot["meta"]["grounded"] is False, quot["meta"]
    assert "5 000 000" not in quot["meta"]["note"], quot["meta"]
    assert quot["meta"]["note"] == "источник: list.example.com", quot["meta"]

    assert "api.groq.com" not in PROBES, PROBES
    assert "kilo-new.test" not in PROBES, PROBES
    assert not any(c["name"] == "insecure" for c in res["candidates"]), res["candidates"]
    gone = next(c for c in res["candidates"] if c["name"] == "gone")
    assert gone["state"] == "dead", gone
    print("discover: без ссылки из выдачи кандидатов нет, выдуманные квоты выброшены — OK")

    # второй проход: свежие записи в кулдауне и заново не проверяются
    before = len(PROBES)
    async with httpx.AsyncClient(transport=transport) as client:
        res2 = await discover.run(None, client, scout.probe,
                                  searcher=fake_search, generator=fake_generator)
    assert res2["status"] == "ok", res2
    assert res2["verified"] == [], res2["verified"]
    assert len(PROBES) == before, f"повторная проверка без паузы: {PROBES[before:]}"
    known = await discover._known()
    assert known["anon-new"]["state"] == "ok", known
    assert known["anon-new"]["source_url"] == "https://list.example.com/free-llm", known
    print("discover: повторный проход не дёргает проверенных (пауза) — OK")

    # мёртвый кандидат ОБЯЗАН проверяться снова, когда пауза истекла:
    # раньше его навсегда отсекал отсев по хосту, и тест проходил не по той причине
    known = await discover._known()
    known["gone"]["checked"] = 0.0
    await discover._save(known)
    before = PROBES.count("gone.test")
    async with httpx.AsyncClient(transport=transport) as client:
        res3 = await discover.run(None, client, scout.probe,
                                  searcher=fake_search, generator=fake_generator)
    assert PROBES.count("gone.test") == before + 1, f"мёртвый не перепроверен: {PROBES}"
    assert any(c["name"] == "gone" and c["state"] == "dead" for c in res3["candidates"]), res3
    assert "gone" not in {v["name"] for v in res3["verified"]}, res3
    print("discover: мёртвый кандидат перепроверяется после паузы — OK")

    # если поисковики заблокированы, «Поиск не дал результатов» — не доказательство:
    # модель нельзя вызывать, кандидатов и тикетов быть не должно
    async def dead_search(query: str) -> str:
        return "Поиск не дал результатов (_ddg_html: RuntimeError). Попробуйте переформулировать запрос."

    async def failed_generator(evidence: str) -> list[dict]:
        raise AssertionError("модель не должна вызываться без выдачи поиска")

    before = len(PROBES)
    async with httpx.AsyncClient(transport=transport) as client:
        res4 = await discover.run(None, client, scout.probe,
                                  searcher=dead_search, generator=failed_generator)
    assert res4["status"] == "no_search", res4
    assert res4["candidates"] == [] and res4["verified"] == [], res4
    assert len(PROBES) == before, f"без выдачи нечего проверять: {PROBES[before:]}"
    print("discover: без выдачи поиска кандидатов не выдумываем — OK")

    # интеграция: найденное попадает в реестр, ключевое — в задачи владельцу
    async def fake_discover(router, client, probe, **kw):
        return {"status": "ok", "message": "тест", "found": 2, "candidates": [],
                "verified": [
                    {"name": "found-anon",
                     "probe": {"state": "ok", "detail": "ответила n1", "latency": 12,
                               "model": "n1", "models": ["n1"]},
                     "meta": {"title": "Found Anon", "base_url": "https://found-anon.test/v1",
                              "model": "n1", "anonymous": True, "signup_url": "",
                              "steps": [], "note": "", "source_url": "https://list.example.com/x",
                              "quote": "", "grounded": False}},
                    {"name": "found-key",
                     "probe": {"state": "needs_key", "detail": "HTTP 401", "latency": 0,
                               "model": "", "models": []},
                     "meta": {"title": "Found Key", "base_url": "https://found-key.test/v1",
                              "model": "", "anonymous": False,
                              "signup_url": "https://found-key.test/keys",
                              "steps": ["Открыть", "Создать ключ"],
                              "note": "", "source_url": "https://list.example.com/x",
                              "quote": "", "grounded": False}},
                ]}

    original_run = discover.run
    discover.run = fake_discover
    try:
        async with httpx.AsyncClient(transport=transport) as client:
            out = await scout.run_once(router=FakeRouter(), client=client, catalog={})
    finally:
        discover.run = original_run
    assert "found-anon" in out["added"], out
    reg = providers.load()
    assert reg["providers"]["found-anon"]["anonymous"] is True, reg["providers"]["found-anon"]
    assert "found-anon:n1" in reg["routes"]["fast"], reg["routes"]["fast"]
    tickets = await db.open_tasks()
    assert [t["provider"] for t in tickets] == ["found-key"], tickets
    assert "поиском" in out["message"], out["message"]
    print("discover: найдённое подключено, ключевое стало задачей — OK")

    # «поиск недоступен» должно доходить до владельца в сообщении разведки
    async def no_search(router, client, probe, **kw):
        return {"status": "no_search", "message": "веб-поиск не дал результатов",
                "found": 0, "verified": [], "candidates": []}

    discover.run = no_search
    try:
        async with httpx.AsyncClient(transport=transport) as client:
            out2 = await scout.run_once(router=FakeRouter(), client=client, catalog={})
    finally:
        discover.run = original_run
    assert "веб-поиск не дал результатов" in out2["message"], out2["message"]
    print("discover: недоступный поиск виден в сообщении разведки — OK")

    await db.close()
    print("discover: все проверки пройдены")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

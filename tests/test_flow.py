"""Сквозной тест без ключей и без Telegram: SQLite + заглушка нейросети + веб-API.

Запуск из корня проекта:  python -m tests.test_flow
"""
from __future__ import annotations

import asyncio
import os
import shutil
import tempfile

tmp = tempfile.mkdtemp()
os.environ.update({
    "LLM_MOCK": "1",
    "DATABASE_URL": f"sqlite+aiosqlite:///{tmp}/test.db",
    "WORKSPACE_DIR": f"{tmp}/workspace",
    "PROVIDERS_FILE": f"{tmp}/providers.json",
    "ENV_FILE": f"{tmp}/.env",
    "REQUIRE_PLAN_APPROVAL": "true",
    "APP_MASTER_KEY": "hLlGgIIcBmZ4qX5Tj6cbMJRuVVwRkKxfYTgADn4rG5c=",  # только тестовый ключ
    "NVIDIA_API_KEY": "k1,k2",
    "CLOUDFLARE_API_TOKEN": "", "CLOUDFLARE_ACCOUNT_ID": "",
})

from app import config, db, providers, tools  # noqa: E402

SEARCHES = []


async def fake_search(query, max_results=8):
    SEARCHES.append(query)
    return "Результаты поиска: 1. Пример https://example.com"

tools.web_search = fake_search
from app.llm import Router, parse_json  # noqa: E402
from app.orchestrator import Orchestrator  # noqa: E402


async def run_until_idle(orch: Orchestrator, limit: int = 200) -> int:
    peak = 0
    for _ in range(limit):
        started = await orch.tick()
        peak = max(peak, len(orch.jobs))
        if orch.jobs:
            await asyncio.gather(*list(orch.jobs.values()), return_exceptions=True)
        elif not started:
            return peak
    raise AssertionError("оркестратор не останавливается")


async def main() -> None:
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Вот ответ: {"a": 2} — готово') == {"a": 2}
    assert parse_json('<think>{нет}</think>{"a": 3}') == {"a": 3}
    assert parse_json("не json") is None

    open(os.environ["ENV_FILE"], "w").close()
    await db.init()
    from app import storage
    await storage.startup_sync()
    router = Router.from_config()
    lanes = sorted(router.lanes)
    assert "nvidia" in lanes and "nvidia#2" in lanes, lanes   # два ключа — две полосы
    assert "kilo" in lanes and "ovh" in lanes, lanes          # анонимные провайдеры
    assert "cloudflare" not in lanes                           # нет токена и account id
    assert os.path.exists(os.environ["PROVIDERS_FILE"])

    orch = Orchestrator(router)
    pid = await db.create_project("Сделать телеграм-бота для записи клиентов в салон")
    await run_until_idle(orch)
    p = await db.get_project(pid)
    assert p["status"] == "awaiting_approval", p["status"]
    tasks = await db.project_tasks(pid)
    assert [t["assignee"] for t in tasks] == ["analyst", "marketer", "cto", "developer"]
    assert tasks[3]["depends_on"] == [3]

    await db.update_project(pid, status="running")  # как кнопка «Утвердить»
    peak = await run_until_idle(orch)
    assert peak >= 2, f"независимые задачи должны идти параллельно (пик {peak})"
    assert SEARCHES == ["конкуренты салонов"], SEARCHES  # аналитик воспользовался поиском

    p = await db.get_project(pid)
    assert p["status"] == "done", p["status"]
    tasks = await db.project_tasks(pid)
    assert all(t["status"] == "done" for t in tasks)
    assert tasks[3]["revisions"] == 1, "QA должен был один раз вернуть на доработку"
    ws = os.environ["WORKSPACE_DIR"]
    assert os.path.exists(f"{ws}/project_{pid}/src/main.py")
    assert os.path.exists(f"{ws}/project_{pid}/evil.txt"), "путь ../ должен быть обезврежен"
    assert not os.path.exists(f"{ws}/evil.txt")
    assert os.path.exists(f"{ws}/project_{pid}/REPORT.md")
    assert os.path.exists(f"{ws}/project_{pid}.zip")
    notes = await db.pending_notifications(100)
    kinds = [n["kind"] for n in notes]
    assert kinds[0] == "approval" and kinds[-1] == "file", kinds

    # ---- веб-API ----
    from fastapi.testclient import TestClient
    from app.web import create_app
    client = TestClient(create_app(orch))
    assert "AI-компания" in client.get("/").text
    ov = client.get("/api/overview").json()
    assert ov["counts"]["done"] == 1
    d = client.get(f"/api/projects/{pid}").json()
    assert len(d["tasks"]) == 4 and "src/main.py" in d["files"]
    assert client.get(f"/api/projects/{pid}/files/src/main.py").json()["content"].startswith("print")
    assert client.get(f"/api/projects/{pid}/files/%2e%2e/%2e%2e/test.db").status_code == 404
    assert client.get(f"/api/projects/{pid}/archive").status_code == 200
    r = client.post("/api/projects", json={"goal": "Новая цель для проверки веб-панели"})
    new_id = r.json()["id"]
    assert client.post(f"/api/projects/{new_id}/stop").status_code == 200
    assert client.post(f"/api/projects/{new_id}/resume").status_code == 200
    assert client.post("/api/projects", json={"goal": "коротко"}).status_code == 400
    st = client.get("/api/providers").json()
    assert any(p["name"] == "kilo" and p["anonymous"] for p in st["providers"])
    routes = st["registry_routes"]
    routes["strong"] = routes["strong"][::-1]
    assert client.put("/api/providers/routes", json={"routes": routes}).status_code == 200
    assert providers.load()["routes"]["strong"][0] == routes["strong"][0]
    r = client.post("/api/providers", json={"name": "test-prov", "base_url": "https://example.com/v1",
                                            "api_key": "abc"})
    assert r.status_code == 200, r.text
    stored_key = await db.kv_get("secret:TEST_PROV_API_KEY")
    assert stored_key and stored_key.startswith("enc:v1:")
    assert "abc" not in stored_key
    assert "TEST_PROV_API_KEY=abc" not in open(os.environ["ENV_FILE"]).read()
    assert client.post("/api/providers/test-prov/keys", json={"api_key": "def"}).status_code == 200
    assert os.environ["TEST_PROV_API_KEY"] == "abc,def"
    assert client.put("/api/settings", json={"values": {"MAX_PARALLEL_TASKS": 7}}).status_code == 200
    assert config.MAX_PARALLEL_TASKS == 7
    await db.load_settings()
    assert config.MAX_PARALLEL_TASKS == 7

    # ---- перезапуск на «чистом» диске (как на Render): всё восстанавливается из базы ----
    shutil.rmtree(os.environ["WORKSPACE_DIR"])
    os.remove(os.environ["PROVIDERS_FILE"])
    del os.environ["TEST_PROV_API_KEY"]
    await db.kv_set("secret:LEGACY_TEST_KEY", "legacy-plaintext-test-value")
    os.environ.pop("LEGACY_TEST_KEY", None)
    providers._registry = None
    await storage.startup_sync()
    assert os.path.exists(f"{ws}/project_{pid}/src/main.py"), "файлы должны восстановиться из базы"
    assert os.path.exists(f"{ws}/project_{pid}/REPORT.md")
    assert "test-prov" in providers.load()["providers"], "реестр должен восстановиться из базы"
    assert os.environ["TEST_PROV_API_KEY"] == "abc,def", "ключи из панели должны восстановиться"
    migrated = await db.kv_get("secret:LEGACY_TEST_KEY")
    assert migrated and migrated.startswith("enc:v1:")
    assert "legacy-plaintext-test-value" not in migrated
    assert os.environ["LEGACY_TEST_KEY"] == "legacy-plaintext-test-value"
    assert client.get("/health").json()["ok"] is True

    # URL-токен не принимается; успешный вход переводит с заголовка на HttpOnly-cookie.
    from unittest.mock import patch
    with patch.object(config, "DASHBOARD_TOKEN", "test-dashboard-password"):
        secure_client = TestClient(create_app(orch), base_url="https://testserver")
        assert secure_client.get("/api/overview").status_code == 401
        assert secure_client.get("/api/overview?token=test-dashboard-password").status_code == 401
        login = secure_client.get("/api/overview", headers={"X-Token": "test-dashboard-password"})
        assert login.status_code == 200
        cookie = login.headers.get("set-cookie", "").lower()
        assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
        assert secure_client.get("/api/overview").status_code == 200

    # ---- адреса баз от хостингов ----
    from app.config import _normalize_db_url
    u, ssl = _normalize_db_url("postgres://u:p@aws-0-eu-central-1.pooler.supabase.com:5432/postgres?sslmode=require")
    assert u.startswith("postgresql+asyncpg://") and "sslmode" not in u and ssl

    print(f"Обращений к нейросети: {p['llm_calls']}, пик параллельных работ: {peak}")
    await db.close()
    shutil.rmtree(tmp)
    print("OK: все проверки пройдены")


if __name__ == "__main__":
    asyncio.run(main())

"""Автодеплой на подменённом HTTP: успех, откат по /health, падение сборки."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, deploy  # noqa: E402

SERVICE = "srv-test"
KEY = "rnd_test"


class FakeRender:
    def __init__(self, health_ok: bool = True, build: str = "live") -> None:
        self.health_ok = health_ok
        self.build = build
        self.list_calls = 0
        self.rollbacks: list[str] = []
        self.triggers = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/hook":
            self.triggers += 1
            return httpx.Response(200, text="ok")
        if path.endswith("/deploys") and request.method == "GET":
            self.list_calls += 1
            if self.list_calls == 1:  # до деплоя
                return httpx.Response(200, json=[{"deploy": {"id": "dep-1", "status": "live"}}])
            return httpx.Response(200, json=[
                {"deploy": {"id": "dep-2", "status": self.build}},
                {"deploy": {"id": "dep-1", "status": "deactivated"}},
            ])
        if path.endswith("/rollback") and request.method == "POST":
            self.rollbacks.append(json.loads(request.content)["deployId"])
            return httpx.Response(200, json={})
        if path == "/health":
            return httpx.Response(200, json={"ok": self.health_ok, "jobs": 0})
        return httpx.Response(404, json={"detail": path})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


async def success_case() -> None:
    fake = FakeRender(health_ok=True)
    async with fake.client() as client:
        res = await deploy.deploy_and_verify(client, service_id=SERVICE, api_key=KEY,
                                             hook="https://api.render.com/hook",
                                             health_url="https://svc.test/health",
                                             timeout=30, poll=0.01)
    assert res["status"] == "ok", res
    assert res["deploy_id"] == "dep-2", res
    assert res["previous"] == "dep-1", res
    assert fake.rollbacks == [], fake.rollbacks
    assert fake.triggers == 1
    print("деплой: успешная выкатка и проверка /health — OK")


async def rollback_case() -> None:
    fake = FakeRender(health_ok=False)
    async with fake.client() as client:
        res = await deploy.deploy_and_verify(client, service_id=SERVICE, api_key=KEY,
                                             hook="https://api.render.com/hook",
                                             health_url="https://svc.test/health",
                                             timeout=2, poll=0.01)
    assert res["status"] == "rolled_back", res
    assert fake.rollbacks == ["dep-1"], fake.rollbacks
    assert "откат" in res["message"].lower(), res
    print("деплой: /health не прошёл → откат на предыдущий деплой — OK")


async def failed_build_case() -> None:
    fake = FakeRender(build="build_failed")
    try:
        async with fake.client() as client:
            await deploy.deploy_and_verify(client, service_id=SERVICE, api_key=KEY,
                                           hook="https://api.render.com/hook",
                                           health_url="https://svc.test/health",
                                           timeout=2, poll=0.01)
    except RuntimeError as e:
        assert "сборка не удалась" in str(e), e
        assert fake.rollbacks == [], fake.rollbacks
        print("деплой: упавшая сборка не трогает текущую версию — OK")
        return
    raise AssertionError("ожидалась ошибка сборки")


def config_case() -> None:
    saved = (config.RENDER_API_KEY, config.RENDER_SERVICE_ID, config.DEPLOY_HEALTH_URL)
    config.RENDER_API_KEY, config.RENDER_SERVICE_ID, config.DEPLOY_HEALTH_URL = "", "", ""
    try:
        assert deploy.configured() is False
        assert set(deploy.missing()) == {"RENDER_API_KEY", "RENDER_SERVICE_ID", "DEPLOY_HEALTH_URL"}
        try:
            deploy.start()
        except ValueError as e:
            assert "не настроен" in str(e), e
        else:
            raise AssertionError("без настроек деплой должен быть выключен")
    finally:
        config.RENDER_API_KEY, config.RENDER_SERVICE_ID, config.DEPLOY_HEALTH_URL = saved
    print("деплой: без переменных окружения выключен и не падает — OK")


def main() -> None:
    asyncio.run(success_case())
    asyncio.run(rollback_case())
    asyncio.run(failed_build_case())
    config_case()
    print("deploy: все проверки пройдены")


if __name__ == "__main__":
    main()

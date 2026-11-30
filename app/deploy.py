"""Автодеплой на Render: Deploy Hook → ожидание live → проверка /health → откат.

Всё берётся из переменных окружения, в коде секретов нет:
* RENDER_DEPLOY_HOOK — ссылка Deploy Hook (если задана, деплой запускается ею);
* RENDER_API_KEY — ключ Render API (список деплоев, откат);
* RENDER_SERVICE_ID — srv-… идентификатор сервиса;
* DEPLOY_HEALTH_URL — публичный адрес /health этого сервиса;
* DEPLOY_TIMEOUT — сколько секунд ждать сборку (по умолчанию 900).

Если что-то не задано, автодеплой просто выключен: кнопка в панели сообщает,
чего не хватает, и ничего не трогает.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Optional

import httpx

from . import config

log = logging.getLogger("deploy")
API = "https://api.render.com/v1"

STATE: dict = {"status": "idle", "message": "", "started": 0.0, "finished": 0.0,
               "deploy_id": "", "previous": ""}
_lock = asyncio.Lock()
_task: Optional[asyncio.Task] = None


def configured() -> bool:
    return bool(config.RENDER_API_KEY and config.RENDER_SERVICE_ID and config.DEPLOY_HEALTH_URL)


def missing() -> list[str]:
    need = {"RENDER_API_KEY": config.RENDER_API_KEY,
            "RENDER_SERVICE_ID": config.RENDER_SERVICE_ID,
            "DEPLOY_HEALTH_URL": config.DEPLOY_HEALTH_URL}
    return [name for name, value in need.items() if not value]


def status() -> dict:
    return {**STATE, "enabled": configured(), "missing": missing(),
            "has_hook": bool(config.RENDER_DEPLOY_HOOK), "health_url": config.DEPLOY_HEALTH_URL,
            "timeout": config.DEPLOY_TIMEOUT}


def _deploy(obj) -> dict:
    return obj.get("deploy", obj) if isinstance(obj, dict) else {}


def _headers(api_key: str) -> dict:
    return {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}


async def deploys(client: httpx.AsyncClient, service_id: str, api_key: str) -> list[dict]:
    r = await client.get(f"{API}/services/{service_id}/deploys", params={"limit": 5},
                         headers=_headers(api_key))
    r.raise_for_status()
    return [_deploy(x) for x in (r.json() or [])]


async def live_deploy(client: httpx.AsyncClient, service_id: str, api_key: str) -> Optional[dict]:
    for d in await deploys(client, service_id, api_key):
        if d.get("status") == "live":
            return d
    return None


async def trigger(client: httpx.AsyncClient, service_id: str, api_key: str, hook: str) -> str:
    """Запускает сборку. Hook — если задан, иначе Render API. Возвращает id (может быть пустым)."""
    if hook:
        r = await client.get(hook)
        r.raise_for_status()
        return ""
    r = await client.post(f"{API}/services/{service_id}/deploys",
                          json={"clearCache": "do_not_clear"}, headers=_headers(api_key))
    r.raise_for_status()
    return str(_deploy(r.json()).get("id") or "")


async def wait_new_live(client: httpx.AsyncClient, service_id: str, api_key: str,
                        previous: str, timeout: float, poll: float) -> dict:
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        for d in await deploys(client, service_id, api_key):
            dep_id = str(d.get("id") or "")
            if not dep_id or dep_id == previous:
                continue
            state = str(d.get("status") or "")
            last = f"{dep_id}: {state}"
            if state == "live":
                return d
            if state in ("build_failed", "canceled", "pre_deploy_failed", "deactivated"):
                raise RuntimeError(f"сборка не удалась ({last})")
        await asyncio.sleep(poll)
    raise TimeoutError(f"деплой не стал live за {int(timeout)} с (последнее: {last or 'нет данных'})")


async def health(client: httpx.AsyncClient, url: str) -> tuple[bool, str]:
    try:
        r = await client.get(url)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    if r.status_code != 200:
        return False, f"HTTP {r.status_code}"
    try:
        body = r.json()
    except ValueError:
        return False, "ответ не JSON"
    ok = bool(body.get("ok")) if isinstance(body, dict) else False
    return ok, json.dumps(body, ensure_ascii=False)[:200]


async def wait_health(client: httpx.AsyncClient, url: str, timeout: float, poll: float) -> tuple[bool, str]:
    deadline = time.time() + timeout
    detail = "нет ответа"
    while time.time() < deadline:
        ok, detail = await health(client, url)
        if ok:
            return True, detail
        await asyncio.sleep(poll)
    return False, detail


async def rollback(client: httpx.AsyncClient, service_id: str, api_key: str, deploy_id: str) -> None:
    r = await client.post(f"{API}/services/{service_id}/rollback",
                          json={"deployId": deploy_id}, headers=_headers(api_key))
    r.raise_for_status()


async def deploy_and_verify(client: httpx.AsyncClient, *, service_id: str, api_key: str,
                            hook: str = "", health_url: str = "", timeout: float = 900,
                            poll: float = 5) -> dict:
    """Полный цикл: текущий live → деплой → live → health → при ошибке откат."""
    previous = await live_deploy(client, service_id, api_key)
    if not previous or not previous.get("id"):
        return {"status": "error", "message": "не найден текущий live-деплой — откатываться некуда"}
    prev_id = str(previous["id"])

    await trigger(client, service_id, api_key, hook)
    new = await wait_new_live(client, service_id, api_key, prev_id, timeout, poll)
    new_id = str(new.get("id") or "")
    ok, detail = await wait_health(client, health_url, min(timeout, 180), poll)

    if ok:
        return {"status": "ok", "message": f"новый деплой {new_id} live, /health в порядке: {detail}",
                "deploy_id": new_id, "previous": prev_id}

    try:
        await rollback(client, service_id, api_key, prev_id)
        tail = f"откатился на {prev_id}"
    except Exception as e:  # откат не удался — это важнее всего остального
        log.exception("откат не удался")
        tail = f"ОТКАТ НЕ УДАЛСЯ ({type(e).__name__}: {e}) — нужен ручной откат в Render"
    return {"status": "rolled_back", "message": f"/health не прошёл ({detail}). {tail}",
            "deploy_id": new_id, "previous": prev_id}


async def run() -> dict:
    """Выполняет деплой один раз (под замком) и уведомляет владельца."""
    global STATE
    async with _lock:
        STATE.update(status="running", message="выкатываю и проверяю", started=time.time(),
                     finished=0.0, deploy_id="", previous="")
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
                res = await deploy_and_verify(
                    client, service_id=config.RENDER_SERVICE_ID, api_key=config.RENDER_API_KEY,
                    hook=config.RENDER_DEPLOY_HOOK, health_url=config.DEPLOY_HEALTH_URL,
                    timeout=config.DEPLOY_TIMEOUT)
        except Exception as e:
            log.exception("деплой прерван")
            res = {"status": "error", "message": f"{type(e).__name__}: {e}"}
        STATE.update(status=res["status"], message=res.get("message", ""),
                     finished=time.time(), deploy_id=res.get("deploy_id", ""),
                     previous=res.get("previous", ""))
        outcome = STATE.copy()

    try:
        from . import db
        icon = {"ok": "✅", "rolled_back": "↩️", "error": "⛔"}.get(outcome["status"], "•")
        await db.notify(f"{icon} Автодеплой: {outcome['message']}")
    except Exception:
        log.warning("не удалось отправить уведомление о деплое", exc_info=True)
    return outcome


def start() -> dict:
    """Запускает деплой в фоне и сразу возвращает состояние."""
    global _task
    if not configured():
        raise ValueError("автодеплой не настроен: " + ", ".join(missing()))
    if STATE["status"] == "running":
        return status()
    STATE.update(status="running", message="запускаю", started=time.time(), finished=0.0)
    _task = asyncio.create_task(run())
    _task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
    return status()

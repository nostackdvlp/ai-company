"""Разведчик бесплатных провайдеров.

Раз в несколько часов (или по кнопке) проверяет каталог и уже подключённые
сервисы живым запросом:

* работает без ключа → провайдер добавляется в реестр и в конец маршрутов;
* требует ключ → создаётся задача владельцу (ссылка + 2–3 шага, без карты);
* 402 → помечается как «нужна оплата», тикет не создаётся;
* ошибка/мусор → помечается мёртвым, повторно не дёргается в этом запуске.

Никаких регистраций и обхода лимитов: только официальные бесплатные уровни.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

import httpx

from . import config, db, providers, storage
from .catalog import CATALOG

log = logging.getLogger("scout")

STATE: dict = {"status": "idle", "message": "", "started": 0.0, "finished": 0.0,
               "added": [], "tickets": [], "results": []}
_lock = asyncio.Lock()
_task: Optional[asyncio.Task] = None
MAX_MODELS_PER_PROVIDER = 2


def status() -> dict:
    return {**STATE, "enabled": config.SCOUT_ENABLED, "interval": config.SCOUT_INTERVAL,
            "budget": config.SCOUT_MAX_CANDIDATES}


def start(router=None) -> dict:
    """Запускает проверку в фоне (кнопка в панели)."""
    global _task
    if not config.SCOUT_ENABLED:
        raise ValueError("разведка выключена (SCOUT_ENABLED=0)")
    if STATE["status"] == "running":
        return status()
    STATE.update(status="running", message="запускаю проверку", started=time.time())
    _task = asyncio.create_task(run_once(router))
    _task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
    return status()


async def probe(client: httpx.AsyncClient, base_url: str, key: str = "",
                model: str = "") -> dict:
    """Проверяет провайдера: список моделей + короткий запрос. Возвращает состояние."""
    base = str(base_url or "").rstrip("/")
    if not base.startswith("http"):
        return {"state": "dead", "detail": "некорректный base_url", "models": [],
                "latency": 0, "model": ""}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    started = time.time()
    models: list[str] = []
    try:
        r = await client.get(f"{base}/models", headers=headers)
    except Exception as e:
        return {"state": "dead", "detail": f"{type(e).__name__}: {e}", "models": [],
                "latency": int((time.time() - started) * 1000), "model": ""}

    if r.status_code in (401, 403):
        return {"state": "needs_key", "detail": f"HTTP {r.status_code}: нужен ключ",
                "models": [], "latency": 0, "model": ""}
    if r.status_code == 402:
        return {"state": "needs_card", "detail": "HTTP 402: требуется оплата",
                "models": [], "latency": 0, "model": ""}
    if r.status_code == 200:
        try:
            data = r.json().get("data") or []
            models = [str(m.get("id")) for m in data if isinstance(m, dict) and m.get("id")]
        except ValueError:
            return {"state": "dead", "detail": "вместо JSON пришёл не-JSON ответ",
                    "models": [], "latency": 0, "model": ""}
    elif r.status_code == 404:
        models = []  # некоторые сервисы не отдают /models — проверим запросом
    else:
        return {"state": "dead", "detail": f"HTTP {r.status_code}", "models": [],
                "latency": 0, "model": ""}

    # Список моделей провайдера главнее догадки из каталога: имена меняются,
    # и «gpt-4o-mini» у шлюза может уже не существовать.
    if model and (not models or model in models):
        candidate = model
    else:
        candidate = models[0] if models else ""
    if not candidate:
        return {"state": "dead", "detail": "нет списка моделей и не задана модель для пробы",
                "models": models, "latency": 0, "model": ""}

    try:
        rr = await client.post(f"{base}/chat/completions",
                               headers={**headers, "Content-Type": "application/json"},
                               json={"model": candidate, "stream": False, "max_tokens": 8,
                                     "messages": [{"role": "user", "content": "ping"}]})
    except Exception as e:
        return {"state": "dead", "detail": f"{type(e).__name__}: {e}", "models": models,
                "latency": 0, "model": candidate}
    if rr.status_code in (401, 403):
        return {"state": "needs_key", "detail": f"HTTP {rr.status_code}: нужен ключ",
                "models": models, "latency": 0, "model": candidate}
    if rr.status_code == 402:
        return {"state": "needs_card", "detail": "HTTP 402: требуется оплата",
                "models": models, "latency": 0, "model": candidate}
    if rr.status_code != 200:
        return {"state": "dead", "detail": f"HTTP {rr.status_code}: {rr.text[:120]}",
                "models": models, "latency": 0, "model": candidate}
    try:
        choices = rr.json().get("choices") or []
        text = str((choices[0].get("message") or {}).get("content") or "") if choices else ""
    except (ValueError, AttributeError, IndexError):
        return {"state": "dead", "detail": "некорректный ответ модели", "models": models,
                "latency": 0, "model": candidate}
    if not text.strip():
        return {"state": "dead", "detail": "пустой ответ модели", "models": models,
                "latency": 0, "model": candidate}
    return {"state": "ok", "detail": f"ответила {candidate}", "models": models,
            "latency": int((time.time() - started) * 1000), "model": candidate}


async def _ticket(name: str, meta: dict) -> Optional[dict]:
    if await db.find_open_task(name):
        return None
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(meta.get("steps") or [], start=1))
    tid = await db.add_owner_task(kind="provider_key", provider=name,
                                  title=meta.get("title") or name, steps=steps,
                                  url=str(meta.get("signup_url") or ""))
    return {"id": tid, "provider": name, "title": meta.get("title") or name,
            "url": meta.get("signup_url") or ""}


def _add_provider(reg: dict, name: str, meta: dict, res: dict) -> None:
    models = [m for m in (res.get("models") or []) if ":" not in m][:MAX_MODELS_PER_PROVIDER] \
        or [res["model"]]
    reg["providers"][name] = {
        "title": meta.get("title") or name,
        "base_url": meta["base_url"].rstrip("/"),
        "key_env": f"{name.upper().replace('-', '_')}_API_KEY",
        "anonymous": True,
        "min_interval": max(3, round(res.get("latency", 0) / 500.0, 1)),
        "max_concurrent": 1,
        "enabled": True,
        "note": f"найден разведчиком {time.strftime('%d.%m.%Y')}: без ключа, "
                f"{res.get('latency', 0)} мс, моделей {len(res.get('models') or [])}",
    }
    for i, model in enumerate(models):
        tiers = ("fast", "code") if i == 0 else ("code",)
        for tier in tiers:
            spec = f"{name}:{model}"
            if spec not in reg["routes"][tier]:
                reg["routes"][tier].append(spec)


async def run_once(router=None, client: Optional[httpx.AsyncClient] = None,
                   catalog: Optional[dict] = None) -> dict:
    """Один проход по каталогу и уже подключённым провайдерам."""
    if not config.SCOUT_ENABLED:
        return {"status": "disabled", "message": "разведка выключена"}
    catalog = CATALOG if catalog is None else catalog
    own_client = client is None
    client = client or httpx.AsyncClient(timeout=config.SCOUT_TIMEOUT, follow_redirects=True)
    async with _lock:
        STATE.update(status="running", message="проверяю провайдеров", started=time.time(),
                     finished=0.0, added=[], tickets=[], results=[])
        reg = providers.load()
        results, added, tickets, broken = [], [], [], []
        changed = False
        try:
            items = list(catalog.items())[: max(1, config.SCOUT_MAX_CANDIDATES)]
            for name, meta in items:
                existing = reg["providers"].get(name)
                source = existing or meta
                base_url = providers.resolve_url(source) if existing else source.get("base_url", "")
                if not base_url:
                    results.append({"name": name, "title": source.get("title", name),
                                    "state": "skipped",
                                    "detail": "в base_url не хватает переменных окружения",
                                    "latency": 0})
                    continue
                keys = [k for k in providers.keys_for(source) if k]
                key = keys[0] if keys else ""
                # у уже настроенного провайдера берём модель из его маршрутов, а не из каталога
                route_models = [spec.split(":", 1)[1] for tier in providers.TIERS
                                for spec in reg["routes"].get(tier, [])
                                if str(spec).startswith(name + ":")]
                model = route_models[0] if existing and route_models else str(source.get("model") or "")
                res = await probe(client, base_url, key=key, model=model)
                results.append({"name": name, "title": source.get("title", name),
                                "state": res["state"], "detail": res["detail"],
                                "latency": res["latency"]})

                if res["state"] == "ok":
                    if existing:
                        if not existing.get("enabled", True):
                            existing["enabled"] = True
                            changed = True
                        existing["note"] = (f"проверено {time.strftime('%d.%m.%Y')}: работает, "
                                            f"{res['latency']} мс")[:240]
                        changed = True
                    else:
                        _add_provider(reg, name, meta, res)
                        added.append(name)
                        changed = True
                elif res["state"] in ("needs_key", "dead") and existing is not None:
                    # уже подключённый провайдер перестал отвечать: тикет не нужен,
                    # но владелец должен это увидеть
                    existing["note"] = (f"проверка {time.strftime('%d.%m.%Y')}: {res['state']} — "
                                        f"{res['detail']}")[:240]
                    changed = True
                    broken.append(name)
                elif res["state"] == "needs_key" and not keys:
                    if meta.get("card_required") or meta.get("no_ticket"):
                        # сервис просит карту — бесплатно им не воспользоваться, не тревожим владельца
                        results[-1]["detail"] += " · нужна карта, тикет не создан"
                    else:
                        ticket = await _ticket(name, meta)
                        if ticket:
                            tickets.append(ticket)
        finally:
            if own_client:
                await client.aclose()

        if changed:
            providers.save(reg)
            await storage.persist_registry()
            if router is not None:
                router.reload()
                try:
                    await router.validate_models()
                except Exception:
                    log.warning("не удалось сверить модели после разведки", exc_info=True)

        message = (f"проверено {len(results)}, новых провайдеров {len(added)}, "
                   f"задач {len(tickets)}" + (f", сломалось {len(broken)}" if broken else ""))
        STATE.update(status="idle", message=message, finished=time.time(),
                     added=added, tickets=tickets, broken=broken, results=results)

    if added or tickets or broken:
        try:
            lines = []
            if added:
                lines.append("🔌 Подключены без ключа: " + ", ".join(added))
            if broken:
                lines.append("⚠️ Перестали отвечать: " + ", ".join(broken))
            lines += [f"📝 Нужен ключ: {t['title']} — {t.get('url') or 'в панели'}" for t in tickets]
            await db.notify("\n".join(lines))
        except Exception:
            log.warning("не удалось отправить уведомление разведки", exc_info=True)
    return {"status": "idle", "message": message, "added": added, "tickets": tickets,
            "broken": broken, "results": results}

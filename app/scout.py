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
import re
import time
from typing import Optional

import httpx

from . import config, db, discover, providers, storage
from .catalog import CATALOG

log = logging.getLogger("scout")

STATE: dict = {"status": "idle", "message": "", "started": 0.0, "finished": 0.0,
               "added": [], "tickets": [], "results": []}
_lock = asyncio.Lock()
_task: Optional[asyncio.Task] = None
MAX_MODELS_PER_PROVIDER = 2
# Сколько моделей пробовать за одну проверку. Шлюзы отдают сотни: перебирать все
# нельзя, но и одной (первой, обычно платной) мало.
MAX_PROBE_MODELS = 4
_FREE_RE = re.compile(r"(?:^|[-_/:.])free(?:$|[-_/:.])", re.IGNORECASE)


def _res(state: str, detail: str, models=None, latency: int = 0, model: str = "",
         free_models=None) -> dict:
    return {"state": state, "detail": detail, "models": list(models or []),
            "free_models": list(free_models or []), "latency": latency, "model": model}


def _is_free_model(model: str, pricing=None) -> bool:
    """Бесплатная ли модель: явный `free` в ID или нулевая цена в /models."""
    if _FREE_RE.search(str(model or "")):
        return True
    if isinstance(pricing, dict):
        try:
            return float(pricing.get("input", 1)) == 0 and float(pricing.get("output", 1)) == 0
        except (TypeError, ValueError):
            return False
    return False


def _probe_order(models: list[str], hint: str = "", free_ids=()) -> list[str]:
    """Порядок моделей для пробы.

    Шлюзы (OpenRouter, Vercel и подобные) отдают сотни моделей, и первая в списке
    обычно платная: проба такой модели получает 402/403, а живой провайдер
    выглядел мёртвым. Поэтому сначала подсказка из каталога, затем бесплатные
    модели, и только потом остальные — с ограничением на число попыток.
    """
    free = set(free_ids)
    ordered: list[str] = []
    if hint and (not models or hint in models):
        ordered.append(hint)
    ordered += [m for m in models if m in free or _is_free_model(m)]
    ordered += list(models)
    out: list[str] = []
    for m in ordered:
        if m and m not in out:
            out.append(m)
    return out[:max(1, MAX_PROBE_MODELS)]


def status() -> dict:
    return {**STATE, "enabled": config.SCOUT_ENABLED, "interval": config.SCOUT_INTERVAL,
            "budget": config.SCOUT_MAX_CANDIDATES, "discovery": config.SCOUT_DISCOVERY_ENABLED}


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
    free_ids: set[str] = set()
    try:
        r = await client.get(f"{base}/models", headers=headers)
    except Exception as e:
        return _res("dead", f"{type(e).__name__}: {e}",
                    latency=int((time.time() - started) * 1000))

    if r.status_code in (401, 403):
        return _res("needs_key", f"HTTP {r.status_code}: нужен ключ")
    if r.status_code == 402:
        return _res("needs_card", "HTTP 402: требуется оплата")
    if r.status_code == 200:
        try:
            data = r.json().get("data") or []
        except ValueError:
            return _res("dead", "вместо JSON пришёл не-JSON ответ")
        for m in data:
            if not isinstance(m, dict) or not m.get("id"):
                continue
            mid = str(m["id"])
            models.append(mid)
            if _is_free_model(mid, m.get("pricing")):
                free_ids.add(mid)
    elif r.status_code == 404:
        models = []  # некоторые сервисы не отдают /models — проверим запросом
    else:
        return _res("dead", f"HTTP {r.status_code}")

    candidates = _probe_order(models, model, free_ids)
    if not candidates:
        return _res("dead", "нет списка моделей и не задана модель для пробы",
                    models=models, free_models=sorted(free_ids))

    errors: list[str] = []
    saw_card = False
    saw_hard = False
    for candidate in candidates:
        try:
            rr = await client.post(f"{base}/chat/completions",
                                   headers={**headers, "Content-Type": "application/json"},
                                   json={"model": candidate, "stream": False, "max_tokens": 64,
                                         "messages": [{"role": "user", "content": "ping"}]})
        except Exception as e:
            errors.append(f"{candidate}: {type(e).__name__}")
            saw_hard = True
            continue
        if rr.status_code == 401 or (rr.status_code == 403 and not key):
            # без ключа 403 — это отказ в доступе, а не «модель платная»
            return _res("needs_key", f"HTTP {rr.status_code}: нужен ключ",
                        models=models, free_models=sorted(free_ids), model=candidate)
        if rr.status_code == 403 and key and "customer_verification_required" in rr.text:
            # ключ принят, но аккаунт не верифицирован (нет карты): провайдер жив
            return _res("needs_card", "HTTP 403: нужна карта / верификация аккаунта",
                        models=models, free_models=sorted(free_ids), model=candidate)
        if rr.status_code == 402:
            saw_card = True
            errors.append(f"{candidate}: HTTP 402 оплата")
            continue
        if rr.status_code >= 500:
            saw_hard = True
            errors.append(f"{candidate}: HTTP {rr.status_code}")
            continue
        if rr.status_code != 200:
            # 400/403/404/422 — отказ по конкретной модели: провайдер жив, пробуем дальше
            errors.append(f"{candidate}: HTTP {rr.status_code} {rr.text[:60]}".strip())
            continue
        try:
            choices = rr.json().get("choices") or []
            msg = (choices[0].get("message") or {}) if choices else {}
            text = str(msg.get("content") or "")
        except (ValueError, AttributeError, IndexError):
            errors.append(f"{candidate}: некорректный ответ")
            saw_hard = True
            continue
        if not text.strip():
            think = msg.get("reasoning") or msg.get("reasoning_content") or ""
            if isinstance(think, str) and think.strip():
                # reasoning-модель потратила лимит на размышления, но ответила — она жива
                return _res("ok", f"ответила {candidate} (только reasoning)",
                            models=models, model=candidate,
                            latency=int((time.time() - started) * 1000),
                            free_models=sorted(free_ids))
            errors.append(f"{candidate}: пустой ответ")
            continue
        return _res("ok", f"ответила {candidate}", models=models, model=candidate,
                    latency=int((time.time() - started) * 1000),
                    free_models=sorted(free_ids))

    detail = "; ".join(errors)[:180] or "ни одна модель не ответила"
    if saw_card and not saw_hard:
        return _res("needs_card", f"HTTP 402: требуется оплата ({detail})",
                    models=models, free_models=sorted(free_ids))
    if saw_hard and len(errors) >= len(candidates):
        return _res("dead", detail, models=models, free_models=sorted(free_ids))
    return _res("model_error", f"провайдер отвечает, но бесплатной модели нет: {detail}",
                models=models, free_models=sorted(free_ids))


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
    # В маршруты идут только проверенная модель и модели с нулевой ценой из /models.
    # Раньше брались первые из списка — у шлюзов они платные, и провайдер,
    # подключённый как бесплатный, на деле тратил квоту на платные модели.
    picked: list[str] = []
    for m in [res.get("model") or ""] + list(res.get("free_models") or []):
        if m and ":" not in m and m not in picked:
            picked.append(m)
    models = picked[:MAX_MODELS_PER_PROVIDER] or [res["model"]]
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
        found_names: list[str] = []
        disc_note = ""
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
                elif res["state"] == "model_error":
                    # шлюз отвечает, но бесплатной модели в списке нет: провайдер жив,
                    # не помечаем сломанным и не создаём тикет на регистрацию
                    results[-1]["detail"] += " · бесплатной модели не нашлось"
                    if existing is not None:
                        existing["note"] = (f"проверка {time.strftime('%d.%m.%Y')}: "
                                            f"{res['detail']}")[:240]
                        changed = True
                elif res["state"] == "needs_key" and not keys:
                    if meta.get("card_required") or meta.get("no_ticket"):
                        # сервис просит карту — бесплатно им не воспользоваться, не тревожим владельца
                        results[-1]["detail"] += " · нужна карта, тикет не создан"
                    else:
                        ticket = await _ticket(name, meta)
                        if ticket:
                            tickets.append(ticket)

            # ---- поиск НОВЫХ провайдеров (разведчик 2.0) ----
            # Каталог — только сид-список. Модель предлагает кандидатов из веба, каждый
            # адрес проходит ту же живую проверку; ошибки поиска не ломают проверку каталога.
            if config.SCOUT_DISCOVERY_ENABLED and config.WEB_TOOLS_ENABLED and router is not None:
                try:
                    disc = await discover.run(router, client, probe)
                except Exception as e:
                    log.warning("поиск новых провайдеров не удался: %s", e)
                    disc = {}
                for cand in disc.get("candidates") or []:
                    results.append({"name": cand["name"], "title": cand["title"],
                                    "state": cand["state"], "latency": 0,
                                    "detail": f"поиск · {cand['detail']}"})
                for item in disc.get("verified") or []:
                    name, meta, res = item["name"], item["meta"], item["probe"]
                    if res["state"] == "ok":
                        _add_provider(reg, name, meta, res)
                        added.append(name)
                        changed = True
                    elif meta.get("card_required"):
                        continue  # без карты не воспользоваться — владельца не тревожим
                    else:
                        ticket = await _ticket(name, meta)
                        if ticket:
                            tickets.append(ticket)
                found_names = [i["name"] for i in disc.get("verified") or []]
                if disc.get("message"):
                    log.info("разведка, поиск новых: %s", disc["message"])
                if disc.get("status") not in ("ok", "disabled"):
                    disc_note = str(disc.get("message") or "")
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
                   f"задач {len(tickets)}" + (f", сломалось {len(broken)}" if broken else "")
                   + (f", найдено поиском {len(found_names)}" if found_names else "")
                   + (f" · {disc_note}" if disc_note else ""))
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

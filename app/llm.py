"""Маршрутизатор бесплатных нейросетевых API.

* Провайдеры и порядок моделей берутся из providers.json (см. providers.py).
* Каждый ключ провайдера — отдельная «полоса» со своей паузой между запросами и лимитом
  одновременных запросов. Несколько ключей = больше пропускная способность.
* Запрос уходит на первую по приоритету свободную модель; занятые и упёршиеся в лимит
  пропускаются. Если недоступны все — LLMUnavailable с временем следующей попытки.
* Ответы читаются потоком, поэтому длинная генерация не обрывается по таймауту.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Optional

import httpx

from . import config, db, providers

log = logging.getLogger("llm")

# Некоторые модели (например gpt-oss на Groq) иногда возвращают «вызов инструмента», даже когда
# инструментов в запросе нет. Провайдер отвечает 400 «Tool choice is none, but model called a tool».
# Такой запрос повторяется ещё раз с прямым запретом на вызов функций.
NO_TOOLS_HINT = ("Инструменты в этом запросе недоступны. Не вызывай функции и не возвращай вызов "
                 "инструмента — ответь обычным текстовым сообщением: ровно один JSON-объект.")


def _tool_call_rejected(text: str) -> bool:
    low = text.lower()
    return "called a tool" in low or "tool_use_failed" in low


def _too_large(text: str) -> bool:
    low = text.lower()
    return "too large" in low or "too_large" in low or "(413)" in low


def _fit_max_tokens(body: str, messages: list[dict], cap: int) -> int:
    """Сколько токенов вывода поместится в поминутный лимит провайдера.

    Groq сам указывает в ответе «Limit 8000, Requested 12000» — берём его цифру как
    верхнюю оценку объёма запроса (она включает и промпт, и зарезервированный вывод).
    Если чисел в ответе нет — грубая оценка по тексту (для русского ~3 символа на токен).
    """
    if not cap:
        return 0
    limit_match = re.search(r"[Ll]imit[: ]+(\d+)", body)
    if not limit_match:
        return cap
    limit = int(limit_match.group(1))
    request_match = re.search(r"[Rr]equested[: ]+(\d+)", body)
    requested = int(request_match.group(1)) if request_match else 0
    if not requested:
        requested = sum(len(str(m.get("content") or "")) for m in messages) // 3 + 300
    return max(256, min(cap, limit - requested - 200))


def _with_no_tools_hint(messages: list[dict]) -> list[dict]:
    """Копия запроса с добавленным в системное сообщение запретом на вызов инструментов."""
    out = [dict(m) for m in messages]
    if out and out[0].get("role") == "system":
        out[0]["content"] = f"{out[0].get('content', '')}\n\n{NO_TOOLS_HINT}"
    else:
        out.insert(0, {"role": "system", "content": NO_TOOLS_HINT})
    return out


class LLMUnavailable(Exception):
    def __init__(self, retry_at: float, detail: str = ""):
        super().__init__(detail or "все нейросети временно недоступны")
        self.retry_at = retry_at


class _RouteError(Exception):
    pass


@dataclass
class Lane:
    """Провайдер + один конкретный ключ."""
    provider: str
    idx: int
    key: str
    base_url: str
    min_interval: float
    max_concurrent: int
    last_call: float = 0.0
    inflight: int = 0
    lock: Optional[asyncio.Lock] = None  # создаётся внутри цикла событий

    @property
    def name(self) -> str:
        return self.provider if self.idx == 0 else f"{self.provider}#{self.idx + 1}"


@dataclass
class Route:
    lane: Lane
    model: str
    cooldown_until: float = 0.0
    strikes: int = 0
    last_error: str = ""
    ok: int = 0
    failed: int = 0
    retry_max_tokens: int = 0  # сколько вывода влезает — подсказка после ответа 413
    health: float = 1.0        # 0…1: насколько маршрут надёжен (успех поднимает, ошибка снижает)
    latency: float = 0.0       # среднее время ответа, с
    ttft: float = 0.0          # время до первого токена, с
    hard_fails: int = 0        # ошибки провайдера подряд (402/404/5xx) — считаются до вывода из тиров
    quarantined: bool = False  # выведен из тиров до успешной пробной проверки
    quarantine_until: float = 0.0
    probe_tries: int = 0       # сколько раз сторожа пытались вернуть маршрут (растёт пауза)

    @property
    def provider(self) -> str:
        return self.lane.provider

    @property
    def key(self) -> str:
        return f"{self.lane.name}:{self.model}"


class Router:
    def __init__(self) -> None:
        self.registry: dict = {}
        self.lanes: dict[str, Lane] = {}
        self.routes: dict[str, list[Route]] = {}
        self.all_routes: dict[str, Route] = {}
        self.missing: set[str] = set()       # "провайдер:модель", которых нет у провайдера
        self.available_models: dict[str, list[str]] = {}
        self.saved_quarantine: dict[str, dict] = {}  # выведенные маршруты из базы (переживают деплой)
        self.client: Optional[httpx.AsyncClient] = None

    @classmethod
    def from_config(cls) -> "Router":
        r = cls()
        r.reload()
        return r

    # ---------- построение маршрутов ----------

    def reload(self) -> None:
        """Перечитывает providers.json, сохраняя состояние (паузы, счётчики) существующих маршрутов."""
        self.registry = providers.load()
        old_routes, old_lanes = self.all_routes, self.lanes
        self.lanes, self.all_routes, self.routes = {}, {}, {}
        for name, p in self.registry["providers"].items():
            base_url = providers.resolve_url(p)
            if not p.get("enabled", True) or not base_url:
                continue
            for i, key in enumerate(providers.keys_for(p)):
                lane_name = name if i == 0 else f"{name}#{i + 1}"
                lane = old_lanes.get(lane_name)
                if lane is None or lane.key != key:
                    lane = Lane(name, i, key, base_url,
                                float(p.get("min_interval", 2)), int(p.get("max_concurrent", 1)))
                else:
                    lane.base_url = base_url
                    lane.min_interval = float(p.get("min_interval", 2))
                    lane.max_concurrent = int(p.get("max_concurrent", 1))
                self.lanes[lane_name] = lane
        for tier in providers.TIERS:
            lst = []
            for spec in self.registry["routes"].get(tier, []):
                provider, _, model = str(spec).partition(":")
                if spec in self.missing:
                    continue
                for lane in self.lanes.values():
                    if lane.provider != provider:
                        continue
                    key = f"{lane.name}:{model}"
                    route = self.all_routes.get(key) or old_routes.get(key) or Route(lane, model)
                    route.lane = lane
                    self._apply_saved_quarantine(route)
                    self.all_routes[key] = route
                    lst.append(route)
            self.routes[tier] = lst

    def summary(self) -> str:
        lines = []
        for tier, lst in self.routes.items():
            lines.append(f"{tier}: " + (", ".join(x.key for x in lst) or "— нет доступных моделей"))
        return "\n".join(lines)

    async def _client(self) -> httpx.AsyncClient:
        if self.client is None:
            self.client = httpx.AsyncClient(
                timeout=httpx.Timeout(config.LLM_TIMEOUT, connect=20),
                limits=httpx.Limits(max_connections=50),
            )
        return self.client

    async def validate_models(self) -> None:
        """Сверяет маршруты со списками моделей провайдеров и убирает отсутствующие."""
        if config.LLM_MOCK:
            return
        client = await self._client()
        seen = set()
        for lane in self.lanes.values():
            if lane.provider in seen:
                continue
            seen.add(lane.provider)
            try:
                resp = await client.get(f"{lane.base_url}/models", headers=_auth(lane), timeout=30)
                resp.raise_for_status()
                ids = []
                for m in resp.json().get("data", []):
                    mid = str(m.get("id", ""))
                    ids.append(mid[len("models/"):] if mid.startswith("models/") else mid)
                if ids:
                    self.available_models[lane.provider] = sorted(set(ids))
            except Exception as e:  # список недоступен — оставляем маршруты как есть
                log.warning("не удалось получить список моделей %s: %s", lane.provider, e)
        self.missing = set()
        for tier in providers.TIERS:
            for spec in self.registry["routes"].get(tier, []):
                provider, _, model = str(spec).partition(":")
                ids = self.available_models.get(provider)
                if ids is not None and model not in ids:
                    self.missing.add(spec)
        for spec in sorted(self.missing):
            log.warning("модель %s не найдена у провайдера — пропускаю", spec)
        self.reload()

    # ---------- запросы ----------

    def locked_routes(self, spec: str) -> list[Route]:
        """Resolve only the exact provider/model, even when not in global tiers."""
        provider, sep, model = spec.partition(":")
        if not sep or not provider or not model or model != model.strip():
            raise ValueError("Укажите модель в формате провайдер:идентификатор")
        result = []
        for lane in self.lanes.values():
            if lane.provider != provider:
                continue
            key = f"{lane.name}:{model}"
            route = self.all_routes.get(key)
            if route is None:
                route = Route(lane, model)
                self._apply_saved_quarantine(route)
                self.all_routes[key] = route
            result.append(route)
        return result

    async def chat(self, tier: str, messages: list[dict], model_lock: str | None = None) -> str:
        if config.LLM_MOCK:
            if model_lock:
                raise LLMUnavailable(time.time() + 60, "Тестовый режим не поддерживает строгий выбор модели")
            return mock_response(messages)
        routes = self.locked_routes(model_lock) if model_lock else (self.routes.get(tier) or self.routes.get("strong") or [])
        if not routes:
            raise LLMUnavailable(time.time() + 3600, f"Выбранная модель недоступна: {model_lock}" if model_lock else "нет ни одной доступной модели (проверьте ключи в .env)")
        errors: list[str] = []
        order = [r for r in self._dispatch_order(routes, time.time())
                 if r.cooldown_until <= time.time()]
        if order:
            try:
                text = await asyncio.wait_for(self._chat_order(order, messages, errors),
                                              timeout=max(1.0, config.LLM_CHAT_MAX_SEC))
            except asyncio.TimeoutError:
                errors.append(f"шаг не уложился в {config.LLM_CHAT_MAX_SEC:.0f} с — "
                              f"модели не успели ответить")
                text = None
            if text is not None:
                return text
        soonest = min((max(r.cooldown_until, r.quarantine_until) for r in routes),
                      default=time.time() + 600)
        raise LLMUnavailable(max(soonest, time.time() + 30), "; ".join(errors)[-1500:])

    async def _chat_order(self, order: list[Route], messages: list[dict],
                          errors: list[str]) -> Optional[str]:
        """Пробует маршруты по порядку и дублирует запрос, если первый молчит.

        Бесплатные провайдеры часто «думают» минуту-две перед первым токеном. Вместо
        того чтобы ждать до таймаута, через LLM_HEDGE_SEC тот же запрос уходит на
        следующую свободную модель; берём первый успешный ответ, остальные отменяем.
        """
        queue = list(order)
        tasks: dict[asyncio.Task, Route] = {}

        def start() -> None:
            route = queue.pop(0)
            tasks[asyncio.create_task(self._call(route, messages))] = route

        start()
        try:
            if config.LLM_HEDGE_SEC > 0 and queue:
                done, _ = await asyncio.wait(set(tasks), timeout=config.LLM_HEDGE_SEC)
                if not done:
                    start()
            while tasks:
                done, _ = await asyncio.wait(set(tasks), return_when=asyncio.FIRST_COMPLETED)
                winner: Optional[str] = None
                for task in done:
                    route = tasks.pop(task)
                    if task.cancelled():
                        continue
                    error = task.exception()
                    if error is None:
                        winner = task.result()
                        continue
                    errors.append(f"{route.key}: {error}")
                    fixed = await self._retry_route(route, str(error), messages, errors)
                    if fixed is not None:
                        winner = fixed
                if winner is not None:
                    for other in tasks:
                        other.cancel()
                    if tasks:
                        await asyncio.gather(*tasks, return_exceptions=True)
                    tasks.clear()
                    return winner
                if queue and len(tasks) < 2:  # держим не больше двух запросов сразу
                    start()
            return None
        finally:
            for task in list(tasks):
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
                tasks.clear()

    async def _retry_route(self, route: Route, error: str, messages: list[dict],
                           errors: list[str]) -> Optional[str]:
        """Повтор после ошибки, которая лечится изменением запроса (413, вызов инструмента)."""
        for retry_messages, budget in self._salvage(route, error, messages):
            try:
                return await self._call(route, retry_messages, max_tokens=budget)
            except _RouteError as e:
                errors.append(f"{route.key} (повтор): {e}")
        return None

    async def _wait_turn(self, lane: Lane) -> None:
        if lane.lock is None:
            lane.lock = asyncio.Lock()
        async with lane.lock:
            wait = lane.last_call + lane.min_interval - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
            lane.last_call = time.time()

    def free_slots(self) -> int:
        """Сколько запросов можно отправить прямо сейчас, не дожидаясь освобождения полос."""
        return sum(max(0, lane.max_concurrent - lane.inflight) for lane in self.lanes.values())

    def _salvage(self, route: Route, error: str, messages: list[dict]) -> list[tuple]:
        """Варианты повторного запроса для ошибок, которые лечатся изменением запроса, а не паузой.

        Модель «вызвала» несуществующий инструмент — повторяем с запретом на вызов функций.
        Запрос не влез в лимит провайдера (413) — повторяем с меньшим лимитом вывода
        (с учётом цифр из ответа провайдера, если он их прислал).
        """
        retries: list[tuple] = []
        budget = route.retry_max_tokens or config.LLM_SMALL_MAX_TOKENS
        if _tool_call_rejected(error):
            retries.append((_with_no_tools_hint(messages), None))
        if _too_large(error):
            retries.append((messages, budget))
        if _tool_call_rejected(error) and _too_large(error):
            retries.append((_with_no_tools_hint(messages), budget))
        return retries

    def _dispatch_order(self, routes: list[Route], now: float) -> list[Route]:
        """Порядок попыток: сначала наименее занятые полосы, затем занятые.

        Раньше побеждал первый маршрут из списка приоритетов, поэтому почти весь поток
        задач уходил в одну модель, а остальные провайдеры простаивали. Затем появился
        выбор по свободным полосам, но ненадёжный провайдер получал столько же работы,
        сколько рабочий: половина запросов падала и уходила на повтор.

        Теперь сначала идут маршруты с более высокой надёжностью (health), а внутри
        одного уровня — наименее занятые полосы без паузы между запросами. Надёжность
        квантуется, иначе одна модель с health=1.0 забрала бы весь поток, а остальные
        простаивали; в пределах уровня поток по-прежнему расходится по разным моделям.
        """
        ready = [r for r in routes if not r.quarantined and r.cooldown_until <= now]
        free = [r for r in ready if r.lane.inflight < r.lane.max_concurrent]
        busy = [r for r in ready if r not in free]

        def delay(r: Route) -> float:
            return max(0.0, r.lane.last_call + r.lane.min_interval - now)

        def tier(r: Route) -> int:
            return min(4, int(r.health * 4 + 0.5))

        free.sort(key=lambda r: (-tier(r), delay(r), r.lane.inflight, r.lane.last_call, r.key))
        busy.sort(key=lambda r: (-tier(r), r.lane.inflight, r.lane.last_call, r.key))
        return free + busy

    def _fail(self, route: Route, pause: float, error: str) -> None:
        route.cooldown_until = time.time() + pause
        route.last_error = error[:300]
        route.failed += 1
        # Маршрут, который часто падает, уходит вниз в порядке выбора, но не исчезает:
        # одного успеха достаточно, чтобы начать возвращаться наверх.
        route.health = max(0.05, route.health - 0.25)

    def _hard_fail(self, route: Route) -> bool:
        """Считает ошибки провайдера подряд и выводит маршрут из тиров после порога.

        Пауза перед проверкой растёт вдвое с каждой неудачной попыткой вернуть маршрут,
        поэтому мёртвый провайдер не дёргается вхолостую, а оживший возвращается сам.
        Возвращает True, если маршрут только что выведен из тиров (нужно сохранить в базе).
        """
        if not config.ROUTE_QUARANTINE_ENABLED:
            return False
        route.hard_fails += 1
        if route.hard_fails < config.ROUTE_QUARANTINE_AFTER:
            return False
        pause = min(config.ROUTE_PROBE_SEC * (2 ** route.probe_tries), config.ROUTE_PROBE_MAX_SEC)
        route.probe_tries += 1
        route.quarantined = True
        route.quarantine_until = time.time() + pause
        log.warning("маршрут %s выведен из тиров на %s с: %s", route.key, int(pause),
                    route.last_error)
        return True

    def _restore(self, route: Route) -> None:
        route.health = max(route.health, 0.5)
        route.quarantined = False
        route.quarantine_until = 0.0
        route.hard_fails = 0
        route.probe_tries = 0
        route.last_error = ""

    # ---------- карантин переживает перезапуск ----------

    def _apply_saved_quarantine(self, route: Route) -> None:
        """Возвращает маршруту сохранённое состояние карантина (после деплоя или перезагрузки)."""
        row = self.saved_quarantine.get(route.key)
        if not row or route.quarantined:
            return
        route.quarantined = True
        route.quarantine_until = float(row.get("retry_at") or 0)
        route.probe_tries = int(row.get("probe_tries") or 0)
        route.hard_fails = int(row.get("hard_fails") or config.ROUTE_QUARANTINE_AFTER)
        route.last_error = str(row.get("reason") or "")

    def _remember_quarantine(self, route: Route) -> None:
        self.saved_quarantine[route.key] = {
            "reason": route.last_error, "retry_at": route.quarantine_until,
            "probe_tries": route.probe_tries, "hard_fails": route.hard_fails,
        }

    async def _save_quarantine(self, route: Route) -> None:
        """Пишет выведенный маршрут в базу: причина и время следующей проверки."""
        self._remember_quarantine(route)
        try:
            await db.save_quarantined(route.key, route.provider, route.model, route.last_error,
                                      route.quarantine_until, route.probe_tries, route.hard_fails)
        except Exception:
            log.warning("не удалось сохранить карантин %s", route.key, exc_info=True)

    async def _drop_quarantine(self, route: Route) -> None:
        self.saved_quarantine.pop(route.key, None)
        try:
            await db.forget_quarantined(route.key)
        except Exception:
            log.warning("не удалось убрать карантин %s", route.key, exc_info=True)

    async def load_quarantine_state(self) -> None:
        """Поднимает карантин из базы при старте: после деплоя мёртвые маршруты не дёргаются заново."""
        if not config.ROUTE_QUARANTINE_ENABLED:
            return
        try:
            self.saved_quarantine = await db.load_quarantined()
        except Exception:
            log.warning("не удалось прочитать карантин маршрутов", exc_info=True)
            return
        for route in self.all_routes.values():
            self._apply_saved_quarantine(route)
        active = [r for r in self.all_routes.values() if r.quarantined]
        if active:
            soonest = min(r.quarantine_until for r in active)
            log.info("из базы восстановлено выведенных маршрутов: %s (ближайшая проверка через %s с)",
                     len(active), max(0, int(soonest - time.time())))

    async def _probe_route(self, route: Route) -> bool:
        """Короткий живой запрос к модели, выведенной из тиров."""
        lane = route.lane
        client = await self._client()
        try:
            resp = await client.post(
                f"{lane.base_url}/chat/completions",
                json={"model": route.model, "max_tokens": 8, "temperature": 0,
                      "messages": [{"role": "user", "content": "ping"}]},
                headers=_auth(lane), timeout=30)
        except httpx.HTTPError as e:
            route.last_error = f"проверка: {type(e).__name__}"
            return False
        if resp.status_code != 200:
            route.last_error = f"проверка: HTTP {resp.status_code} {resp.text[:120]}"
            return False
        return True

    async def quarantine_watchdog(self) -> None:
        """Фоновый сторож: пробует выведенные маршруты и возвращает те, что ожили."""
        if not config.ROUTE_QUARANTINE_ENABLED:
            return
        while True:
            await asyncio.sleep(max(10, config.ROUTE_QUARANTINE_CHECK))
            try:
                now = time.time()
                due = [r for r in list(self.all_routes.values())
                       if r.quarantined and r.quarantine_until <= now and not r.lane.inflight][:8]
                for route in due:
                    if await self._probe_route(route):
                        self._restore(route)
                        await self._drop_quarantine(route)
                        log.info("маршрут %s снова в работе", route.key)
                    else:
                        pause = min(config.ROUTE_PROBE_SEC * (2 ** route.probe_tries),
                                    config.ROUTE_PROBE_MAX_SEC)
                        route.probe_tries += 1
                        route.quarantine_until = time.time() + pause
                        await self._save_quarantine(route)
            except Exception:
                log.warning("проверка выведенных маршрутов не удалась", exc_info=True)

    async def _call(self, route: Route, messages: list[dict], max_tokens: Optional[int] = None) -> str:
        lane = route.lane
        lane.inflight += 1
        try:
            return await self._do_call(route, messages, max_tokens)
        finally:
            lane.inflight -= 1

    async def _do_call(self, route: Route, messages: list[dict],
                       max_tokens: Optional[int] = None) -> str:
        lane = route.lane
        await self._wait_turn(lane)
        client = await self._client()
        headers = _auth(lane)
        if lane.provider == "openrouter":
            headers["X-Title"] = "AI Company"
        payload = {
            "model": route.model, "messages": messages, "temperature": 0.4,
            "max_tokens": max_tokens or config.LLM_MAX_TOKENS, "stream": True,
        }
        parts: list[str] = []
        reasoning: list[str] = []
        usage: dict = {}
        stream_error = ""
        finish = ""
        started = time.time()
        first_at = 0.0
        budget = max(30.0, config.LLM_MAX_GEN_SEC)
        try:
            async with client.stream("POST", f"{lane.base_url}/chat/completions",
                                     json=payload, headers=headers) as resp:
                if resp.status_code != 200:
                    await resp.aread()
                else:
                    lines = resp.aiter_lines()
                    while True:
                        # Ждём строку не дольше, чем осталось от общего лимита. Пока нет первого
                        # токена — короткий таймаут, чтобы быстро уйти на другой маршрут; после
                        # первого токена — короткий idle: медленно капающий стрим не держит задачу.
                        left = budget - (time.time() - started)
                        if left <= 0:
                            raise httpx.ReadTimeout("ответ не уложился в лимит времени")
                        gap = config.LLM_IDLE_SEC if first_at else config.LLM_FIRST_TOKEN_SEC
                        try:
                            line = await asyncio.wait_for(lines.__anext__(),
                                                          timeout=min(left, max(1.0, gap)))
                        except StopAsyncIteration:
                            break
                        except asyncio.TimeoutError:
                            raise httpx.ReadTimeout(
                                "поток остановился" if first_at else "нет первого токена") from None
                        line = line.strip()
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            obj = json.loads(data)
                        except ValueError:
                            continue
                        if obj.get("error"):
                            stream_error = str(obj["error"])[:500]
                            break
                        if obj.get("usage"):
                            usage = obj["usage"]
                        for choice in obj.get("choices") or []:
                            delta = choice.get("delta") or {}
                            if delta and not first_at:
                                first_at = time.time()
                            content = delta.get("content")
                            if content:  # некоторые модели (Cloudflare) отдают JSON объектом, а не строкой
                                parts.append(content if isinstance(content, str)
                                             else json.dumps(content, ensure_ascii=False))
                            think = delta.get("reasoning_content") or delta.get("reasoning")
                            if isinstance(think, str) and len(reasoning) < 20000:
                                reasoning.append(think)
                            if choice.get("finish_reason"):
                                finish = choice["finish_reason"]
        except httpx.HTTPError as e:
            err = f"сеть: {type(e).__name__} {e}"
            self._fail(route, 60, err)
            await db.log_llm_call(lane.name, route.model, False, error=err)
            raise _RouteError(err)

        if resp.status_code == 200:
            text = "".join(parts)
            if stream_error:
                self._fail(route, 120, stream_error)
                await db.log_llm_call(lane.name, route.model, False, error=stream_error)
                raise _RouteError(f"ошибка в ответе: {stream_error[:200]}")
            if not text.strip() and reasoning:
                # модель «проразмышляла» весь лимит токенов — иногда готовый JSON есть в размышлениях
                think_text = "".join(reasoning)
                if parse_json(think_text[think_text.find("{"):] if "{" in think_text else ""):
                    text = think_text[think_text.find("{"):]
            await db.log_llm_call(lane.name, route.model, bool(text.strip()),
                                  int(usage.get("prompt_tokens") or 0),
                                  int(usage.get("completion_tokens") or len(text) // 3),
                                  error="" if text.strip() else f"пустой ответ (finish={finish or '?'})")
            if not text.strip():
                why = "ответ не уместился: модель потратила лимит на размышления" if finish == "length" \
                    else "пустой ответ"
                self._fail(route, 120, why)
                raise _RouteError(why)
            route.strikes = 0
            route.ok += 1
            took = time.time() - started
            route.latency = route.latency * 0.7 + took * 0.3 if route.latency else took
            if first_at:
                route.ttft = first_at - started
            route.health = min(1.0, route.health + 0.25)
            route.last_error = ""
            route.retry_max_tokens = 0
            route.hard_fails = 0
            if route.quarantined:
                self._restore(route)
                await self._drop_quarantine(route)
            return text

        body = resp.text[:800]
        status = resp.status_code
        await db.log_llm_call(lane.name, route.model, False, error=f"{status}: {body}")
        if status == 429:
            route.strikes += 1
            retry = _retry_after(resp)
            pause = retry if retry else min(60 * (2 ** (route.strikes - 1)), 3600)
            self._fail(route, max(pause, 20), f"лимит (429), пауза {int(pause)} с")
        elif status in (401, 403):
            self._fail(route, 3600, f"ключ не принят ({status})")
        elif status == 402:
            self._fail(route, 900, f"нужна оплата (402): {body[:150]}")
            if self._hard_fail(route):
                await self._save_quarantine(route)
        elif status == 404:
            self._fail(route, 6 * 3600, f"модель не найдена (404): {body[:150]}")
            if self._hard_fail(route):
                await self._save_quarantine(route)
        elif status in (400, 413, 422):
            if _tool_call_rejected(body):
                # не постоянная ошибка маршрута — короткая пауза, повтор делает chat()
                self._fail(route, 180, f"модель вызвала недоступный инструмент ({status}, tool_use_failed)")
            elif _too_large(body):
                # запрос не влез в лимит провайдера — повтор с меньшим лимитом вывода
                route.retry_max_tokens = _fit_max_tokens(body, messages, config.LLM_SMALL_MAX_TOKENS)
                self._fail(route, 120, f"запрос слишком большой ({status}): {body[:150]}")
            else:
                self._fail(route, 30 * 60, f"запрос отклонён ({status}): {body[:150]}")
        elif status >= 500:
            self._fail(route, 180, f"ошибка сервера {status}: {body[:150]}")
            if self._hard_fail(route):
                await self._save_quarantine(route)
        else:
            self._fail(route, 120, f"ошибка сервера {status}")
        raise _RouteError(route.last_error)

    # ---------- состояние для панели ----------

    def status(self) -> dict:
        now = time.time()
        tiers_of: dict[str, list[str]] = {}
        for tier, lst in self.routes.items():
            for r in lst:
                if r.quarantined:  # выведен из тиров — в панели не показываем как рабочий
                    continue
                tiers_of.setdefault(r.key, []).append(tier)
        routes = []
        for key, r in self.all_routes.items():
            if r.quarantined:
                state = "quarantined"
            elif r.cooldown_until > now:
                state = "cooldown"
            else:
                state = "busy" if r.lane.inflight else "ok"
            routes.append({
                "key": key, "provider": r.provider, "lane": r.lane.name, "model": r.model,
                "tiers": tiers_of.get(key, []),
                "state": state,
                "cooldown_left": max(0, int(max(r.cooldown_until, r.quarantine_until) - now)),
                "last_error": r.last_error, "ok": r.ok, "failed": r.failed,
                "health": round(r.health, 2), "latency": round(r.latency, 1),
                "ttft": round(r.ttft, 1), "quarantined": r.quarantined,
            })
        provs = []
        for name, p in self.registry.get("providers", {}).items():
            n_keys = len([k for k in providers.keys_for(p) if k])
            provs.append({
                "anonymous": bool(p.get("anonymous")) and not n_keys,
                "url_ok": providers.resolve_url(p) is not None,
                "name": name, "title": p.get("title", name), "base_url": p.get("base_url"),
                "key_env": p.get("key_env"), "keys": n_keys, "enabled": p.get("enabled", True),
                "note": p.get("note", ""), "min_interval": p.get("min_interval"),
                "max_concurrent": p.get("max_concurrent"),
                "inflight": sum(l.inflight for l in self.lanes.values() if l.provider == name),
                "models_available": len(self.available_models.get(name, [])),
            })
        return {"routes": routes, "providers": provs, "missing": sorted(self.missing),
                "registry_routes": self.registry.get("routes", {})}

    async def close(self) -> None:
        if self.client is not None:
            await self.client.aclose()


def _auth(lane: Lane) -> dict:
    return {"Authorization": f"Bearer {lane.key}"} if lane.key else {}


def _retry_after(resp: httpx.Response) -> Optional[float]:
    h = resp.headers.get("retry-after")
    if h:
        try:
            return float(h)
        except ValueError:
            pass
    m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', resp.text)
    if m:
        return float(m.group(1))
    return None


# ---------- JSON-ответы ----------

def parse_json(text: str) -> Optional[dict]:
    t = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    for candidate in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):
        if not candidate:
            continue
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    return None


async def complete_json(router: Router, tier: str, system: str, user: str, model_lock: str | None = None) -> dict:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    text = await router.chat(tier, messages, model_lock=model_lock) if model_lock else await router.chat(tier, messages)
    obj = parse_json(text)
    if obj is not None:
        return obj
    messages += [
        {"role": "assistant", "content": text[:6000]},
        {"role": "user", "content": "Ответ не является корректным JSON. Верни тот же ответ "
                                    "строго одним JSON-объектом, без пояснений и без ```."},
    ]
    text = await router.chat(tier, messages, model_lock=model_lock) if model_lock else await router.chat(tier, messages)
    obj = parse_json(text)
    if obj is None:
        raise ValueError(f"модель не вернула JSON: {text[:300]}")
    return obj


# ---------- заглушка для тестов (LLM_MOCK=1) ----------

def mock_response(messages: list[dict]) -> str:
    system = messages[0]["content"]
    user = messages[-1]["content"]
    if "[role=ceo_plan]" in system:
        return json.dumps({
            "title": "Тестовый проект",
            "summary": "Исследовать задачу, спроектировать и написать прототип.",
            "tasks": [
                {"id": 1, "title": "Анализ", "description": "Изучить задачу",
                 "assignee": "analyst", "depends_on": [], "deliverable": "Отчёт"},
                {"id": 2, "title": "Маркетинг", "description": "Позиционирование",
                 "assignee": "marketer", "depends_on": [], "deliverable": "Документ"},
                {"id": 3, "title": "Архитектура", "description": "Спроектировать решение",
                 "assignee": "cto", "depends_on": [1], "deliverable": "Документ"},
                {"id": 4, "title": "Прототип", "description": "Написать код",
                 "assignee": "developer", "depends_on": [3], "deliverable": "Код"},
            ],
        }, ensure_ascii=False)
    if "[role=qa_review]" in system:
        if "Предыдущие замечания QA" in user:
            return '{"verdict": "approve", "notes": "Исправлено, принято."}'
        return '{"verdict": "revise", "notes": "Добавьте обработку ошибок."}'
    if "[role=ceo_report]" in system:
        return '{"report": "## Итог\\nВсе задачи выполнены (тест)."}'
    if "[role=analyst]" in system and "ИНСТРУМЕНТЫ" in system and \
            not any(m["content"].startswith("Результат инструмента") for m in messages):
        return '{"action": "search", "query": "конкуренты салонов"}'
    if "[role=developer]" in system:
        return json.dumps({"result": "Написан прототип.", "files": [
            {"path": "src/main.py", "content": "print('hello')\n"},
            {"path": "../evil.txt", "content": "should be sanitized"},
        ]})
    return '```json\n{"result": "Готово (тестовый ответ)."}\n```'

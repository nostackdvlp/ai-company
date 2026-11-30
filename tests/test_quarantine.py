"""Проверка авто-карантина маршрутов: вывод из тиров и восстановление через базу.

После деплоя платформа не должна заново тратить попытки на мёртвых провайдеров,
поэтому выведенный маршрут хранится в базе вместе с причиной и временем проверки.
"""
from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="ai-company-quarantine-"))
DB = TMP / "quarantine.db"


def make_router():
    from app import llm
    router = llm.Router()
    lane = llm.Lane("prov", 0, "key", "https://example.invalid/v1", 0, 1)
    route = llm.Route(lane, "model-a")
    router.lanes[lane.name] = lane
    router.all_routes[route.key] = route
    router.routes["fast"] = [route]
    return router, route


async def main() -> None:
    from app import config, db, llm

    config.DATABASE_URL = f"sqlite+aiosqlite:///{DB}"
    config.DB_SSL = False
    config.ROUTE_QUARANTINE_ENABLED = True
    config.ROUTE_QUARANTINE_AFTER = 3
    config.ROUTE_PROBE_SEC = 600
    config.ROUTE_PROBE_MAX_SEC = 6 * 3600
    await db.init()

    router, route = make_router()
    route.last_error = "ошибка сервера 503: busy"
    route.hard_fails = config.ROUTE_QUARANTINE_AFTER - 1
    assert router._hard_fail(route) is True, "после третьей ошибки маршрут выводится из тиров"
    await router._save_quarantine(route)
    key, retry_at = route.key, route.quarantine_until
    assert router._dispatch_order(router.routes["fast"], retry_at - 1) == []

    saved = await db.load_quarantined()
    assert key in saved, saved
    assert saved[key]["retry_at"] == retry_at
    assert "503" in saved[key]["reason"]
    assert saved[key]["probe_tries"] == 1

    # «перезапуск»: новый роутер поднимает карантин из базы, не дожидаясь новых ошибок
    fresh, fresh_route = make_router()
    await fresh.load_quarantine_state()
    assert fresh_route.quarantined
    assert fresh_route.quarantine_until == retry_at
    assert fresh_route.probe_tries == 1
    assert fresh_route.last_error.startswith("ошибка сервера 503")
    assert fresh._dispatch_order(fresh.routes["fast"], retry_at - 1) == []
    state = [r for r in fresh.status()["routes"] if r["key"] == key][0]
    assert state["state"] == "quarantined", state
    assert state["tiers"] == [], state
    assert state["cooldown_left"] > 0, state

    # перечитали конфигурацию и создали новый объект маршрута — карантин всё равно на месте
    reloaded = llm.Route(fresh_route.lane, "model-a")
    fresh._apply_saved_quarantine(reloaded)
    assert reloaded.quarantined and reloaded.quarantine_until == retry_at

    # провайдер ожил: сторож вернул маршрут и убрал запись из базы
    fresh._restore(fresh_route)
    await fresh._drop_quarantine(fresh_route)
    assert await db.load_quarantined() == {}
    assert fresh.saved_quarantine == {}
    assert fresh._dispatch_order(fresh.routes["fast"], retry_at - 1) == [fresh_route]

    # выключенный карантин не поднимает старые записи
    await db.save_quarantined(key, "prov", "model-a", "404", retry_at, 2, 3)
    config.ROUTE_QUARANTINE_ENABLED = False
    off, off_route = make_router()
    await off.load_quarantine_state()
    assert not off_route.quarantined, "при выключенном карантине маршрут остаётся в работе"
    await db.close()

    print("quarantine persist: OK — причина и время проверки переживают перезапуск")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

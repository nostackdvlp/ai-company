"""Проверка плана и выбора маршрута: параллельность плана, выполнимость задач, health-скоринг.

План-цепочка из десяти задач выполнялся последовательно, хотя платформа держит 8 задач
одновременно, а в план попадали работы, которых платформа не умеет (ответ владельца,
браузер, стейджинг). Плюс ненадёжный провайдер получал столько же работы, сколько рабочий.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CAPS = {"human": False, "browser": False, "staging": False, "deploy": False, "code": False}


def task(seq, title, deps=(), description="", assignee="analyst"):
    return {"id": seq, "title": title, "description": description,
            "deliverable": "", "assignee": assignee, "depends_on": list(deps)}


# План в духе проекта #18: длинная цепочка и три невыполнимые задачи.
PLAN = [
    task(1, "UI/UX аудит текущей платформы"),
    task(2, "Исследование современных UI-трендов"),
    task(3, "Технические UI-рекомендации", [1, 2]),
    task(4, "Создание макетов", [3]),
    task(5, "Сбор обратной связи от владельца", [4],
         "Маркетолог проведёт презентацию макетов и соберёт комментарии владельца."),
    task(6, "Корректировка макетов согласно обратной связи", [5],
         "Аналитик доработает макеты, учитывая полученные комментарии."),
    task(7, "Разработка фронтенд-компонентов", [6, 3]),
    task(8, "Интеграция компонентов", [7]),
    task(9, "Визуальное и кросс-браузерное тестирование", [8],
         "Проверить адаптивность и работу в основных браузерах."),
    task(10, "Деплой на стейджинг", [9], "Вывести интерфейс в тестовую среду."),
]


def test_chain_depth() -> None:
    from app.orchestrator import _chain_depth
    assert _chain_depth(PLAN) == 9  # 1→3→4→5→6→7→8→9→10
    assert _chain_depth([task(1, "a"), task(2, "b"), task(3, "c", [1])]) == 2


def test_parallel_start() -> None:
    """Полностью последовательный план не может тянуть всю работу одной задачей."""
    from app.orchestrator import _parallel_start
    chain = [task(1, "a"), task(2, "b", [1]), task(3, "c", [2]), task(4, "d", [3])]
    assert _parallel_start(chain) == 1
    assert _parallel_start(PLAN) == 2


def test_capabilities_strip() -> None:
    from app.orchestrator import _apply_capabilities, _chain_depth
    kept, skipped = _apply_capabilities(PLAN, CAPS)
    assert [t["id"] for t in kept] == [1, 2, 3, 4, 6, 7, 8], [t["id"] for t in kept]
    assert sorted(t["id"] for t, _ in skipped) == [5, 9, 10]
    by_id = {t["id"]: t for t in kept}
    # 6 ждала снятую 5 — теперь ждёт 4, а 7 не ждёт снятую 5 через 6
    assert by_id[6]["depends_on"] == [4]
    assert by_id[7]["depends_on"] == [6, 3]
    assert _chain_depth(kept) == 6
    # исходный план не меняется
    assert PLAN[5]["depends_on"] == [5]


def test_requirements_task_survives() -> None:
    """«Согласовать требования с владельцем» — это работа аналитика, а не ожидание ответа."""
    from app.orchestrator import _missing_capability
    req = task(1, "Сбор требований", [],
               "Согласовать с владельцем список требований и зафиксировать его в requirements.md.")
    assert not _missing_capability(req, CAPS)
    ask = task(2, "Презентация макета владельцу", [], "Показать макет и собрать обратную связь.")
    assert _missing_capability(ask, CAPS)


def test_human_task_by_title_only() -> None:
    from app.orchestrator import _missing_capability
    assert _missing_capability(PLAN[4], CAPS)  # «обратная связь от владельца»
    assert _missing_capability(PLAN[8], CAPS)  # браузер
    assert _missing_capability(PLAN[9], CAPS)  # стейджинг
    assert not _missing_capability(PLAN[5], CAPS)  # правка макетов — можно
    assert not _missing_capability(PLAN[6], CAPS)  # код — можно
    # с настроенным деплоем задача про деплой остаётся
    deploy_task = task(11, "Задеплой интерфейс", [], "")
    assert _missing_capability(deploy_task, CAPS)
    assert not _missing_capability(deploy_task, {**CAPS, "deploy": True})


def make_router():
    from app import llm
    router = llm.Router()
    lane = llm.Lane("prov", 0, "key", "https://example.invalid/v1", 0, 1)
    router.lanes[lane.name] = lane
    router.registry = {"providers": {}, "routes": {}}
    return router, lane


def test_platform_brief_points_to_code_write() -> None:
    """Задача по платформе должна менять app/static/index.html через code_write."""
    from app.orchestrator import _platform_brief
    brief = _platform_brief()
    assert "app/static/index.html" in brief
    assert "code_write" in brief and "write" in brief


def test_point_edit() -> None:
    """Большой файл правится заменой фрагмента, а не перезаписью целиком."""
    from app import selfdev
    html = "<style>body{color:#111}</style>\n<div>a</div>"
    assert selfdev.apply_edit(html, "#111", "#222").startswith("<style>body{color:#222}")
    for bad, needle in ((html, "nope"), ("a a", "a")):
        try:
            selfdev.apply_edit(bad, needle, "x")
        except ValueError:
            continue
        raise AssertionError(f"ожидалась ошибка для {needle!r}")


def test_write_page_limit() -> None:
    """Большой файл одним куском обрывается — просим писать страницами."""
    from app import config, selfdev
    config.SELFDEV_PAGE_CHARS = 8000
    assert selfdev.page_error("x" * 100) == ""
    msg = selfdev.page_error("x" * 9000)
    assert "append" in msg and "8000" in msg, msg


def test_health_order() -> None:
    from app import llm
    router, lane = make_router()
    bad = llm.Route(lane, "z-bad")
    bad.health = 0.25
    good = llm.Route(lane, "a-good")
    good.health = 1.0
    router.routes["fast"] = [bad, good]
    order = router._dispatch_order(router.routes["fast"], 1_000_000.0)
    assert [r.model for r in order] == ["a-good", "z-bad"], order
    # после успехов ненадёжный маршрут возвращается наверх
    bad.health = 1.0
    good.health = 0.5
    order = router._dispatch_order(router.routes["fast"], 1_000_000.0)
    assert order[0] is bad, order


def test_hedge_wins_with_fast_route() -> None:
    from app import config, llm
    config.LLM_MOCK = False
    config.LLM_HEDGE_SEC = 0.05

    async def run() -> None:
        router, lane = make_router()
        slow = llm.Route(lane, "slow")
        fast = llm.Route(lane, "fast")
        fast.health = 0.5  # заведомо не первый в очереди
        router.routes["fast"] = [slow, fast]
        cancelled = []

        async def fake_call(route, messages, max_tokens=None):
            if route.model == "slow":
                try:
                    await asyncio.sleep(5)
                except asyncio.CancelledError:
                    cancelled.append(route.model)
                    raise
            return f"ok:{route.model}"

        router._call = fake_call  # type: ignore[method-assign]
        text = await router.chat("fast", [{"role": "user", "content": "привет"}])
        assert text == "ok:fast", text
        assert cancelled == ["slow"], cancelled

    asyncio.run(run())


def test_chat_budget() -> None:
    """Шаг не может длиться столько же, сколько четыре маршрута по отдельности."""
    from app import config, llm
    config.LLM_MOCK = False
    config.LLM_HEDGE_SEC = 0
    config.LLM_CHAT_MAX_SEC = 0.5

    async def run() -> float:
        router, lane = make_router()
        slow = llm.Route(lane, "slow")
        router.routes["fast"] = [slow]

        async def fake_call(route, messages, max_tokens=None):
            await asyncio.sleep(5)
            return "late"

        router._call = fake_call  # type: ignore[method-assign]
        started = time.monotonic()
        try:
            await router.chat("fast", [{"role": "user", "content": "x"}])
        except llm.LLMUnavailable:
            return time.monotonic() - started
        raise AssertionError("ожидалась ошибка LLMUnavailable по бюджету шага")

    took = asyncio.run(run())
    assert took < 3, took


def test_chat_falls_back_on_error() -> None:
    from app import config, llm
    config.LLM_MOCK = False
    config.LLM_HEDGE_SEC = 0.05

    async def run() -> None:
        router, lane = make_router()
        broken = llm.Route(lane, "broken")
        broken.health = 1.0
        fine = llm.Route(lane, "fine")
        fine.health = 0.5
        router.routes["fast"] = [broken, fine]

        async def fake_call(route, messages, max_tokens=None):
            if route.model == "broken":
                raise llm._RouteError("нет первого токена")
            return "ok:fine"

        router._call = fake_call  # type: ignore[method-assign]
        text = await router.chat("fast", [{"role": "user", "content": "привет"}])
        assert text == "ok:fine", text

        async def always_fail(route, messages, max_tokens=None):
            raise llm._RouteError("нет первого токена")

        router._call = always_fail  # type: ignore[method-assign]
        try:
            await router.chat("fast", [{"role": "user", "content": "привет"}])
        except llm.LLMUnavailable as e:
            assert "нет первого токена" in str(e)
        else:
            raise AssertionError("ожидалась ошибка LLMUnavailable")

    asyncio.run(run())


def main() -> None:
    test_chain_depth()
    test_parallel_start()
    test_capabilities_strip()
    test_human_task_by_title_only()
    test_requirements_task_survives()
    test_platform_brief_points_to_code_write()
    test_point_edit()
    test_write_page_limit()
    test_health_order()
    test_hedge_wins_with_fast_route()
    test_chat_falls_back_on_error()
    test_chat_budget()
    print("plan guard + route health: OK")


if __name__ == "__main__":
    main()
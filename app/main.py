"""Точка входа: база данных + оркестратор + Telegram-бот + веб-панель в одном процессе."""
from __future__ import annotations

import asyncio
import logging

from . import config, db, storage, tools
from .llm import Router
from .orchestrator import Orchestrator


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    log = logging.getLogger("main")

    await db.init()
    await storage.startup_sync()
    router = Router.from_config()
    await router.validate_models()
    # выведенные из тиров маршруты берём из базы: после деплоя не тратим попытки на мёртвых
    await router.load_quarantine_state()
    orchestrator = Orchestrator(router)
    jobs = [asyncio.create_task(orchestrator.run_forever()),
            asyncio.create_task(router.quarantine_watchdog())]
    sandbox = await tools.sandbox_status(force=True)
    log.info("Инструменты: интернет — %s, запуск кода — %s",
             "вкл" if config.WEB_TOOLS_ENABLED else "выкл",
             sandbox["detail"] if config.CODE_EXEC_ENABLED else "выкл")

    if config.TELEGRAM_BOT_TOKEN:
        from .bot import run_bot
        jobs.append(asyncio.create_task(run_bot()))
    else:
        log.warning("TELEGRAM_BOT_TOKEN не задан — Telegram-бот выключен")

    if config.WEB_PUBLIC and not config.DASHBOARD_TOKEN:
        log.error("Веб-панель доступна из интернета, но DASHBOARD_TOKEN не задан — панель заблокирована. "
                  "Задайте DASHBOARD_TOKEN (длинный пароль) в переменных окружения.")
    if config.WEB_ENABLED:
        import uvicorn
        from .web import create_app
        server = uvicorn.Server(uvicorn.Config(create_app(orchestrator), host=config.WEB_HOST,
                                               port=config.WEB_PORT, log_level="warning"))
        jobs.append(asyncio.create_task(server.serve()))
        log.info("Веб-панель: http://%s:%s", "localhost" if config.WEB_HOST == "127.0.0.1"
                 else config.WEB_HOST, config.WEB_PORT)

    try:
        await asyncio.gather(*jobs)
    finally:
        orchestrator.stop()
        await router.close()
        await tools.close()
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())

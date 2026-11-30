"""Быстрый замер кандидатов: три задачи разной тяжести, реальные лимиты ответа."""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from judge import runner, tasks as T  # noqa: E402


async def main() -> None:
    router = await runner._router()
    suite = {t["id"]: t for t in T.build()}
    for key in runner.CANDIDATES:
        route = router.all_routes.get(key)
        if route is None:
            print(f"{key:<55} маршрут не собран")
            continue
        for tid in ("route-01", "code-01", "plan-01"):
            task = suite[tid]
            started = time.perf_counter()
            try:
                text = await asyncio.wait_for(
                    router._call(route, runner._messages(task), max_tokens=task["max_tokens"]),
                    timeout=150)
                ok, detail = task["grade"](text)
                print(f"{key:<55} {tid:<9} {time.perf_counter()-started:6.1f}s "
                      f"{'ok ' if ok else 'FAIL'} {detail[:70]}", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"{key:<55} {tid:<9} {time.perf_counter()-started:6.1f}s "
                      f"ERR {type(e).__name__} {str(e)[:90]}", flush=True)
    await router.close()


if __name__ == "__main__":
    asyncio.run(main())

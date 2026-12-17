"""Действия владельца — общие для Telegram-бота и веб-панели."""
from __future__ import annotations

import shutil
from pathlib import Path

from . import config, db

FINISHED = ("done", "failed", "cancelled", "rejected")


async def create_project(goal: str, source: str = "telegram", model_lock: str | None = None) -> int:
    goal = goal.strip()
    if len(goal) < 10:
        raise ValueError("Опишите цель подробнее: что нужно получить в итоге?")
    pid = await db.create_project(goal, model_lock=model_lock)
    if model_lock:
        await db.log_event(pid, "owner", "model_lock", f"Только {model_lock}; резервные модели запрещены")
    await db.log_event(pid, "owner", "goal", f"[{source}] {goal}")
    return pid


async def approve(pid: int, source: str = "telegram") -> str:
    p = await db.get_project(pid)
    if not p or p["status"] != "awaiting_approval":
        raise ValueError("Решение уже принято или проект не найден.")
    await db.update_project(pid, status="running")
    await db.log_event(pid, "owner", "approve", f"план утверждён ({source})")
    if source != "telegram":
        await db.notify(f"✅ План проекта #{pid} утверждён в веб-панели.", project_id=pid)
    return "✅ План утверждён — команда приступила к работе."


async def reject(pid: int, source: str = "telegram") -> str:
    p = await db.get_project(pid)
    if not p or p["status"] != "awaiting_approval":
        raise ValueError("Решение уже принято или проект не найден.")
    await db.cancel_project_tasks(pid)
    await db.update_project(pid, status="rejected")
    await db.log_event(pid, "owner", "reject", f"план отклонён ({source})")
    return "↩️ План отклонён. Напишите цель заново, уточнив, что нужно изменить."


async def stop(pid: int, source: str = "telegram") -> str:
    p = await db.get_project(pid)
    if not p:
        raise ValueError("Проект не найден.")
    if p["status"] in FINISHED:
        raise ValueError("Проект уже не выполняется.")
    await db.cancel_project_tasks(pid)
    await db.update_project(pid, status="cancelled")
    await db.log_event(pid, "owner", "cancel", f"остановлен владельцем ({source})")
    return f"🚫 Проект #{pid} остановлен."


async def delete_project(pid: int, source: str = "web") -> str:
    """Убирает остановленный/отклонённый проект вместе с файлами и записями."""
    p = await db.get_project(pid)
    if not p:
        raise ValueError("Проект не найден.")
    if p["status"] not in ("cancelled", "rejected", "failed"):
        raise ValueError("Удалить можно только остановленный, отклонённый или упавший проект.")
    shutil.rmtree(Path(config.WORKSPACE_DIR) / f"project_{pid}", ignore_errors=True)
    await db.delete_project(pid)
    return f"Проект #{pid} удалён."


async def resume(pid: int, source: str = "web") -> str:
    """Повторный запуск остановленного/упавшего проекта: незавершённые задачи — снова в очередь."""
    p = await db.get_project(pid)
    if not p or p["status"] not in ("failed", "cancelled"):
        raise ValueError("Возобновить можно только остановленный проект.")
    tasks = await db.project_tasks(pid)
    if not tasks:
        await db.update_project(pid, status="planning", paused_until=0, llm_calls=0)
    else:
        for t in tasks:
            if t["status"] in ("cancelled", "failed"):
                await db.update_task(t["id"], status="pending", errors=0, not_before=0)
        await db.update_project(pid, status="running", paused_until=0, llm_calls=0)
    await db.log_event(pid, "owner", "resume", f"возобновлён ({source})")
    return f"▶️ Проект #{pid} возобновлён."

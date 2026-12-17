"""База данных: проекты, задачи, журнал, учёт запросов к нейросетям, исходящие уведомления.

Работает и с PostgreSQL (сервер), и с SQLite (локальные тесты).
Время хранится как Unix-время (секунды), чтобы не зависеть от часовых поясов СУБД.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Optional

from sqlalchemy import (
    Column, Float, ForeignKey, Integer, MetaData, String, Table, Text, Boolean,
    case, delete, insert, select, update, func,
)
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from . import config, migrations

log = logging.getLogger("db")

metadata = MetaData()

projects = Table(
    "projects", metadata,
    Column("id", Integer, primary_key=True),
    Column("goal", Text, nullable=False),
    Column("model_lock", Text, nullable=True),
    Column("title", String(300), default=""),
    # planning → awaiting_approval → running → done | failed | cancelled | rejected
    Column("status", String(30), nullable=False, default="planning"),
    Column("plan_summary", Text, default=""),
    Column("final_report", Text, default=""),
    Column("llm_calls", Integer, default=0),
    Column("paused_until", Float, default=0),
    Column("created_at", Float, default=time.time),
    Column("updated_at", Float, default=time.time),
)

tasks = Table(
    "tasks", metadata,
    Column("id", Integer, primary_key=True),
    Column("project_id", Integer, ForeignKey("projects.id"), index=True, nullable=False),
    Column("seq", Integer, nullable=False),          # номер внутри проекта (из плана CEO)
    Column("title", String(300), nullable=False),
    Column("description", Text, default=""),
    Column("deliverable", Text, default=""),
    Column("assignee", String(30), nullable=False),  # analyst | cto | developer | qa
    Column("depends_on", Text, default="[]"),        # JSON-список seq
    # pending → running → review → done | failed | cancelled
    Column("status", String(30), nullable=False, default="pending"),
    Column("result", Text, default=""),
    Column("review_notes", Text, default=""),
    Column("revisions", Integer, default=0),
    Column("errors", Integer, default=0),
    Column("not_before", Float, default=0),
    Column("created_at", Float, default=time.time),
    Column("updated_at", Float, default=time.time),
)

events = Table(
    "events", metadata,
    Column("id", Integer, primary_key=True),
    Column("project_id", Integer, index=True),
    Column("task_id", Integer, nullable=True),
    Column("actor", String(30)),
    Column("kind", String(30)),
    Column("content", Text),
    Column("created_at", Float, default=time.time),
)

llm_calls = Table(
    "llm_calls", metadata,
    Column("id", Integer, primary_key=True),
    Column("at", Float, default=time.time, index=True),
    Column("provider", String(30)),
    Column("model", String(120)),
    Column("ok", Boolean),
    Column("prompt_tokens", Integer, default=0),
    Column("completion_tokens", Integer, default=0),
    Column("error", Text, default=""),
)

outbox = Table(
    "outbox", metadata,
    Column("id", Integer, primary_key=True),
    Column("kind", String(30), default="text"),  # text | approval | file
    Column("project_id", Integer, nullable=True),
    Column("text", Text, default=""),
    Column("file_path", Text, default=""),
    Column("sent", Boolean, default=False, index=True),
    Column("created_at", Float, default=time.time),
)

settings = Table(
    "settings", metadata,
    Column("key", String(100), primary_key=True),
    Column("value", Text),
)

# Задачи владельцу: то, что агент не может сделать сам (регистрация, ключ, оплата).
owner_tasks = Table(
    "owner_tasks", metadata,
    Column("id", Integer, primary_key=True),
    Column("kind", String(30), default="provider_key"),
    Column("provider", String(60), default=""),
    Column("title", String(300), nullable=False),
    Column("steps", Text, default=""),
    Column("url", String(500), default=""),
    Column("status", String(20), default="open"),
    Column("created_at", Float, default=time.time),
    Column("updated_at", Float, default=time.time),
)

# Выведенные из тиров маршруты: переживают перезапуск, чтобы после деплоя платформа
# не тратила попытки на уже известных мёртвых провайдеров.
route_quarantine = Table(
    "route_quarantine", metadata,
    Column("key", String(200), primary_key=True),   # "провайдер[:N]:модель"
    Column("provider", String(60), default=""),
    Column("model", String(160), default=""),
    Column("reason", Text, default=""),            # последняя ошибка провайдера
    Column("retry_at", Float, default=0),           # когда сторожу снова пробовать
    Column("probe_tries", Integer, default=0),      # сколько раз пробовали вернуть
    Column("hard_fails", Integer, default=0),
    Column("updated_at", Float, default=time.time),
)

# Файлы проектов хранятся и на диске (рабочая копия), и в базе: на серверах вроде Render
# диск стирается при перезапуске, а база — нет.
files = Table(
    "files", metadata,
    Column("project_id", Integer, primary_key=True),
    Column("path", String(500), primary_key=True),
    Column("content", Text, default=""),
    Column("updated_at", Float, default=time.time),
)

engine: Optional[AsyncEngine] = None


async def init() -> None:
    global engine
    kwargs: dict = {"pool_pre_ping": True}
    if config.DATABASE_URL.startswith("sqlite"):
        kwargs["connect_args"] = {"timeout": 30}  # параллельные задачи пишут одновременно
    else:
        kwargs.update(pool_size=5, max_overflow=5, pool_recycle=300)
        # пулеры соединений (Supabase, PgBouncer) не дружат с кэшем подготовленных запросов
        kwargs["connect_args"] = {"statement_cache_size": 0}
        if config.DB_SSL:
            kwargs["connect_args"]["ssl"] = "require"
    engine = create_async_engine(config.DATABASE_URL, **kwargs)
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
    added = await migrations.ensure_schema(engine, metadata)
    if added:
        log.info("схема обновлена, добавлены колонки: %s", ", ".join(added))
    await load_settings()


# ---------- настройки, изменяемые из панели ----------

async def load_settings() -> None:
    for row in await fetch_all(select(settings)):
        if row["key"] in config.RUNTIME_SETTINGS:
            _apply_setting(row["key"], row["value"])


def _apply_setting(key: str, value: str) -> None:
    kind = config.RUNTIME_SETTINGS.get(key)
    if kind is bool:
        setattr(config, key, str(value).lower() in ("1", "true", "yes", "on"))
    elif kind is int:
        try:
            setattr(config, key, max(1, int(value)))
        except (TypeError, ValueError):
            pass


async def kv_get(key: str) -> Optional[str]:
    row = await fetch_one(select(settings.c.value).where(settings.c.key == key))
    return row["value"] if row else None


async def kv_set(key: str, value: str) -> None:
    async with engine.begin() as conn:
        res = await conn.execute(update(settings).where(settings.c.key == key).values(value=value))
        if res.rowcount == 0:
            await conn.execute(insert(settings).values(key=key, value=value))


async def kv_prefix(prefix: str) -> dict[str, str]:
    rows = await fetch_all(select(settings).where(settings.c.key.like(prefix + "%")))
    return {r["key"][len(prefix):]: r["value"] for r in rows}


async def save_setting(key: str, value) -> None:
    if key not in config.RUNTIME_SETTINGS:
        raise ValueError(f"неизвестная настройка {key}")
    value = str(value)
    await kv_set(key, value)
    _apply_setting(key, value)


# ---------- выведенные из тиров маршруты ----------

async def load_quarantined() -> dict[str, dict]:
    """Выведенные маршруты по ключу «провайдер[:N]:модель»."""
    return {r["key"]: r for r in await fetch_all(select(route_quarantine))}


async def save_quarantined(key: str, provider: str, model: str, reason: str,
                           retry_at: float, probe_tries: int, hard_fails: int) -> None:
    values = dict(provider=provider, model=model, reason=reason[:2000], retry_at=retry_at,
                  probe_tries=probe_tries, hard_fails=hard_fails, updated_at=time.time())
    async with engine.begin() as conn:
        res = await conn.execute(update(route_quarantine)
                                 .where(route_quarantine.c.key == key).values(**values))
        if res.rowcount == 0:
            await conn.execute(insert(route_quarantine).values(key=key, **values))


async def forget_quarantined(key: str) -> None:
    await execute(delete(route_quarantine).where(route_quarantine.c.key == key))


# ---------- файлы проектов ----------

async def save_file(project_id: int, path: str, content: str) -> None:
    async with engine.begin() as conn:
        res = await conn.execute(update(files).where(files.c.project_id == project_id, files.c.path == path)
                                 .values(content=content, updated_at=time.time()))
        if res.rowcount == 0:
            await conn.execute(insert(files).values(project_id=project_id, path=path, content=content,
                                                    updated_at=time.time()))


async def all_files() -> list[dict]:
    return await fetch_all(select(files))


def current_settings() -> dict:
    return {k: getattr(config, k) for k in config.RUNTIME_SETTINGS}


async def close() -> None:
    if engine is not None:
        await engine.dispose()


# ---------- общие помощники ----------

async def fetch_all(stmt) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        res = await conn.execute(stmt)
        return [dict(r._mapping) for r in res]


async def fetch_one(stmt) -> Optional[dict[str, Any]]:
    rows = await fetch_all(stmt)
    return rows[0] if rows else None


async def execute(stmt) -> Any:
    async with engine.begin() as conn:
        return await conn.execute(stmt)


async def insert_returning_id(table: Table, **values) -> int:
    async with engine.begin() as conn:
        res = await conn.execute(insert(table).values(**values).returning(table.c.id))
        return int(res.scalar_one())


# ---------- проекты ----------

async def create_project(goal: str, model_lock: str | None = None) -> int:
    now = time.time()
    return await insert_returning_id(projects, goal=goal, model_lock=model_lock, status="planning",
                                     created_at=now, updated_at=now)


async def get_project(pid: int) -> Optional[dict]:
    return await fetch_one(select(projects).where(projects.c.id == pid))


async def update_project(pid: int, **values) -> None:
    values["updated_at"] = time.time()
    await execute(update(projects).where(projects.c.id == pid).values(**values))


async def list_projects(limit: int = 10) -> list[dict]:
    return await fetch_all(select(projects).order_by(projects.c.id.desc()).limit(limit))


async def projects_with_status(*statuses: str) -> list[dict]:
    return await fetch_all(
        select(projects).where(projects.c.status.in_(statuses)).order_by(projects.c.id)
    )


async def bump_llm_calls(pid: int) -> int:
    await execute(update(projects).where(projects.c.id == pid)
                  .values(llm_calls=projects.c.llm_calls + 1))
    p = await get_project(pid)
    return int(p["llm_calls"]) if p else 0


# ---------- задачи ----------

async def add_task(project_id: int, seq: int, title: str, description: str,
                   deliverable: str, assignee: str, depends_on: list[int]) -> int:
    now = time.time()
    return await insert_returning_id(
        tasks, project_id=project_id, seq=seq, title=title, description=description,
        deliverable=deliverable, assignee=assignee, depends_on=json.dumps(depends_on),
        status="pending", created_at=now, updated_at=now,
    )


async def project_tasks(pid: int) -> list[dict]:
    rows = await fetch_all(select(tasks).where(tasks.c.project_id == pid).order_by(tasks.c.seq))
    for r in rows:
        try:
            r["depends_on"] = [int(x) for x in json.loads(r["depends_on"] or "[]")]
        except (ValueError, TypeError):
            r["depends_on"] = []
    return rows


async def get_task(tid: int) -> Optional[dict]:
    return await fetch_one(select(tasks).where(tasks.c.id == tid))


async def project_events(pid: int, limit: int = 200) -> list[dict]:
    return await fetch_all(select(events).where(events.c.project_id == pid)
                           .order_by(events.c.id.desc()).limit(limit))


async def project_messages(pid: int, limit: int = 20) -> list[dict]:
    """Сообщения владельца по ходу работы, от старых к новым."""
    rows = await fetch_all(select(events)
                           .where(events.c.project_id == pid, events.c.kind == "message")
                           .order_by(events.c.id.desc()).limit(limit))
    return list(reversed(rows))


# ---------- задачи владельцу ----------

async def add_owner_task(kind: str, provider: str, title: str, steps: str = "",
                         url: str = "") -> int:
    now = time.time()
    return await insert_returning_id(owner_tasks, kind=kind, provider=provider, title=title,
                                     steps=steps, url=url, status="open",
                                     created_at=now, updated_at=now)


async def open_tasks(limit: int = 50) -> list[dict]:
    return await fetch_all(select(owner_tasks).where(owner_tasks.c.status == "open")
                           .order_by(owner_tasks.c.id.desc()).limit(limit))


async def find_open_task(provider: str) -> Optional[dict]:
    return await fetch_one(select(owner_tasks)
                           .where(owner_tasks.c.provider == provider, owner_tasks.c.status == "open"))


async def close_owner_task(tid: int) -> None:
    await execute(update(owner_tasks).where(owner_tasks.c.id == tid)
                  .values(status="done", updated_at=time.time()))


async def delete_project(pid: int) -> None:
    """Удаляет проект со всеми задачами, событиями и файлами (безвозвратно)."""
    async with engine.begin() as conn:
        await conn.execute(delete(events).where(events.c.project_id == pid))
        await conn.execute(delete(tasks).where(tasks.c.project_id == pid))
        await conn.execute(delete(files).where(files.c.project_id == pid))
        await conn.execute(delete(projects).where(projects.c.id == pid))


async def project_counts() -> dict:
    rows = await fetch_all(select(projects.c.status, func.count().label("n")).group_by(projects.c.status))
    return {r["status"]: int(r["n"]) for r in rows}


async def update_task(tid: int, **values) -> None:
    values["updated_at"] = time.time()
    await execute(update(tasks).where(tasks.c.id == tid).values(**values))


async def cancel_project_tasks(pid: int) -> None:
    await execute(update(tasks)
                  .where(tasks.c.project_id == pid, tasks.c.status.in_(("pending", "running", "review")))
                  .values(status="cancelled", updated_at=time.time()))


# ---------- журнал ----------

async def log_event(project_id: Optional[int], actor: str, kind: str, content: str,
                    task_id: Optional[int] = None) -> None:
    await execute(insert(events).values(project_id=project_id, task_id=task_id, actor=actor,
                                        kind=kind, content=content[:20000], created_at=time.time()))


# ---------- учёт нейросетей ----------

async def log_llm_call(provider: str, model: str, ok: bool, prompt_tokens: int = 0,
                       completion_tokens: int = 0, error: str = "") -> None:
    await execute(insert(llm_calls).values(
        at=time.time(), provider=provider, model=model, ok=ok,
        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, error=error[:2000],
    ))


async def llm_usage_since(since: float) -> list[dict]:
    stmt = (
        select(
            llm_calls.c.provider, llm_calls.c.model,
            func.count().label("calls"),
            func.sum(case((llm_calls.c.ok.is_(True), 1), else_=0)).label("ok_calls"),
            func.coalesce(func.sum(llm_calls.c.prompt_tokens), 0).label("prompt_tokens"),
            func.coalesce(func.sum(llm_calls.c.completion_tokens), 0).label("completion_tokens"),
        )
        .where(llm_calls.c.at >= since)
        .group_by(llm_calls.c.provider, llm_calls.c.model)
        .order_by(llm_calls.c.provider, llm_calls.c.model)
    )
    return await fetch_all(stmt)


# ---------- уведомления владельцу ----------

async def notify(text: str, kind: str = "text", project_id: Optional[int] = None,
                 file_path: str = "") -> None:
    await execute(insert(outbox).values(kind=kind, project_id=project_id, text=text,
                                        file_path=file_path, sent=False, created_at=time.time()))


async def pending_notifications(limit: int = 20) -> list[dict]:
    return await fetch_all(select(outbox).where(outbox.c.sent.is_(False))
                           .order_by(outbox.c.id).limit(limit))


async def mark_sent(nid: int) -> None:
    await execute(update(outbox).where(outbox.c.id == nid).values(sent=True))

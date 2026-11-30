"""Обновление схемы существующей базы.

`metadata.create_all()` создаёт только отсутствующие таблицы и ничего не делает
с уже существующими. Поэтому перед стартом сверяем модели с базой и добавляем
недостающие колонки через `ALTER TABLE`. Так фичи, которые добавляют поле в
таблицу, работают и на старой базе (Supabase), а не только на чистой локальной.

Ограничения (сознательно):
* добавляются только колонки, которые можно создать безопасно — nullable или
  с простым литеральным DEFAULT; остальные пропускаются с предупреждением;
* не создаются/не удаляются таблицы, индексы и внешние ключи — это по-прежнему
  `create_all`, а сложные изменения делаются вручную;
* операция идемпотентна: повторный запуск ничего не добавляет.
"""
from __future__ import annotations

import logging

from sqlalchemy import ColumnDefault, MetaData, inspect, text

log = logging.getLogger("migrations")


def _column_sql(conn, column) -> str | None:
    """DDL для добавления колонки или None, если безопасно добавить нельзя."""
    try:
        type_sql = column.type.compile(conn.dialect)
    except Exception:  # неизвестный тип — пусть решает человек
        return None
    clause = f"ALTER TABLE {column.table.name} ADD COLUMN {column.name} {type_sql}"
    default = column.default
    if isinstance(default, ColumnDefault) and not callable(default.arg):
        value = default.arg
        if isinstance(value, str):
            clause += " DEFAULT '" + value.replace("'", "''") + "'"
        elif isinstance(value, bool):
            clause += " DEFAULT " + ("TRUE" if value else "FALSE")
        elif isinstance(value, (int, float)):
            clause += f" DEFAULT {value}"
        else:
            return None
    elif not column.nullable:
        # NOT NULL без простого DEFAULT: существующие строки нечем заполнить
        return None
    return clause


def _add_missing(conn, metadata: MetaData) -> list[str]:
    insp = inspect(conn)
    existing = set(insp.get_table_names())
    added: list[str] = []
    for table in metadata.sorted_tables:
        if table.name not in existing:
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for column in table.columns:
            if column.name in have or column.primary_key:
                continue
            ddl = _column_sql(conn, column)
            if ddl is None:
                log.warning("колонка %s.%s: нужна ручная миграция (NOT NULL без DEFAULT)",
                            table.name, column.name)
                continue
            conn.execute(text(ddl))
            added.append(f"{table.name}.{column.name}")
    return added


async def ensure_schema(engine, metadata: MetaData | None = None) -> list[str]:
    """Добавляет в существующие таблицы колонки, которых нет в базе."""
    if metadata is None:
        from . import db
        metadata = db.metadata
    async with engine.begin() as conn:
        return await conn.run_sync(_add_missing, metadata)

"""Проверка авто-миграций: новая колонка появляется в уже существующей базе."""
from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, Text, inspect, select
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="ai-company-migrations-"))
DB = TMP / "old.db"


def old_metadata() -> tuple[MetaData, Table]:
    meta = MetaData()
    things = Table("things", meta,
                   Column("id", Integer, primary_key=True),
                   Column("title", String(100), default=""))
    return meta, things


def new_metadata() -> MetaData:
    meta = MetaData()
    Table("things", meta,
          Column("id", Integer, primary_key=True),
          Column("title", String(100), default=""),
          Column("note", String(50), default="без заметки"),
          Column("amount", Integer, default=0),
          Column("flag", Boolean, default=False),
          Column("extra", Text, nullable=True),
          Column("broken", Text, nullable=False))  # такую добавить нельзя — нужна ручная миграция
    return meta


async def main() -> None:
    from app import migrations

    engine = create_async_engine(f"sqlite+aiosqlite:///{DB}")
    meta_old, things = old_metadata()
    async with engine.begin() as conn:
        await conn.run_sync(meta_old.create_all)
        await conn.execute(things.insert().values(id=1, title="старая строка"))
    await engine.dispose()

    engine = create_async_engine(f"sqlite+aiosqlite:///{DB}")
    added = await migrations.ensure_schema(engine, new_metadata())
    assert set(added) == {"things.note", "things.amount", "things.flag", "things.extra"}, added

    meta_new = new_metadata()
    again = await migrations.ensure_schema(engine, meta_new)
    assert again == [], f"повторный запуск не должен ничего менять: {again}"

    things_new = meta_new.tables["things"]
    async with engine.begin() as conn:
        cols = await conn.run_sync(lambda c: [x["name"] for x in inspect(c).get_columns("things")])
        assert "broken" not in cols, "NOT NULL без DEFAULT добавлять нельзя"
        row = (await conn.execute(select(things_new.c.id, things_new.c.title, things_new.c.note,
                                         things_new.c.amount, things_new.c.extra))).mappings().one()
        assert row["note"] == "без заметки", dict(row)
        assert row["amount"] == 0, dict(row)
        assert row["extra"] is None, dict(row)
    await engine.dispose()
    print("migrations: OK — колонки добавлены, значения по умолчанию на месте, повтор безопасен")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

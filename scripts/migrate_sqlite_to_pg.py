"""Перенос данных из SQLite в PostgreSQL.

Запуск из корня проекта:
    python -m scripts.migrate_sqlite_to_pg --sqlite mai_journal.db
    python -m scripts.migrate_sqlite_to_pg --sqlite mai_journal.db --pg postgresql+asyncpg://user:pass@localhost/db

PostgreSQL берётся из DB_URL в .env, если --pg не указан.
Таблицы создаются по моделям (db/models.py). Данные копируются с сохранением id,
затем счётчики id в PostgreSQL выставляются после максимального id.
Если в PostgreSQL уже есть данные, скрипт останавливается; --replace очищает таблицы перед переносом.
Исходная база SQLite не изменяется.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db.models  # noqa: E402,F401  (регистрирует таблицы)
from config import config  # noqa: E402
from db.engine import Base, add_missing_columns  # noqa: E402

CHUNK = 1000


async def migrate(sqlite_path: str, pg_url: str, replace: bool) -> None:
    if make_url(pg_url).get_backend_name() != "postgresql":
        raise SystemExit(f"Целевая база должна быть PostgreSQL, а не {make_url(pg_url).get_backend_name()}")
    path = Path(sqlite_path).resolve()
    if not path.is_file():
        raise SystemExit(f"Файл SQLite не найден: {path}")

    src = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}?mode=ro")
    dst = create_async_engine(pg_url)
    tables = Base.metadata.sorted_tables  # порядок с учётом внешних ключей

    try:
        async with dst.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(add_missing_columns)

            counts = {t.name: (await conn.execute(select(func.count()).select_from(t))).scalar() for t in tables}
            if any(counts.values()):
                if not replace:
                    busy = ", ".join(f"{k}={v}" for k, v in counts.items() if v)
                    raise SystemExit(f"В PostgreSQL уже есть данные ({busy}). Запусти с --replace, чтобы заменить их.")
                names = ", ".join(t.name for t in tables)
                await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
                print("PostgreSQL очищен (--replace).")

        async with src.connect() as sconn:
            src_columns = await sconn.run_sync(
                lambda c: {t: {col["name"] for col in inspect(c).get_columns(t)} for t in inspect(c).get_table_names()}
            )

            async with dst.begin() as dconn:
                for table in tables:
                    if table.name not in src_columns:
                        print(f"  {table.name}: нет в SQLite, пропускаю")
                        continue
                    cols = [c for c in table.columns if c.name in src_columns[table.name]]
                    rows = (await sconn.execute(select(*cols))).mappings().all()
                    for i in range(0, len(rows), CHUNK):
                        await dconn.execute(table.insert(), [dict(r) for r in rows[i:i + CHUNK]])
                    print(f"  {table.name}: перенесено {len(rows)}")

                    # Счётчик id после перенесённых строк, иначе следующая вставка упадёт на дубле
                    if "id" in table.columns and rows:
                        await dconn.execute(text(
                            f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                            f"(SELECT MAX(id) FROM {table.name}))"
                        ))
    finally:
        await src.dispose()
        await dst.dispose()
    print("Готово.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sqlite", required=True, help="путь к файлу SQLite, например mai_journal.db")
    parser.add_argument("--pg", default=config.db_url, help="адрес PostgreSQL (по умолчанию DB_URL из .env)")
    parser.add_argument("--replace", action="store_true", help="очистить таблицы PostgreSQL перед переносом")
    args = parser.parse_args()
    asyncio.run(migrate(args.sqlite, args.pg, args.replace))


if __name__ == "__main__":
    main()

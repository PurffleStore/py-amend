"""Copies the accounts of this computer into an empty PostgreSQL database: python -m app.migrate_to_postgres [path to accounts.db]

Set DATABASE_URL first. The SQLite file is only read. Everything is copied in one step, or nothing at all, and counted afterwards.
Sign-in sessions are not copied: everybody signs in once more, with the same password.
"""
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from app import db, store

# In this order, because later tables refer to earlier ones. True: the order in which rows were added matters and is kept.
TABLES = {"organisations": False, "users": True, "assignments": False, "corrections": True, "notices": False, "subscriptions": False, "processed": False}
NUMBERED = {"organisations": "number", "users": "rowid", "corrections": "rowid", "notices": "id"}       # columns that count on by themselves


class NotCopied(Exception):
    """Nothing was changed; the message says why."""


def _read(source: Path) -> dict[str, list[dict]]:
    if not source.is_file():
        raise NotCopied(f"There is no database at {source}.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / db.SQLITE_FILE          # a file from an older version is brought up to date, but not the original
        for part in ("", "-wal", "-journal"):         # what was not yet written into the file itself
            if (beside := source.with_name(source.name + part)).is_file():
                shutil.copyfile(beside, copy.with_name(copy.name + part))
        with db.sqlite_file(copy) as old:
            _check(old)
            return {table: [dict(row) for row in old.execute(f"SELECT {'rowid AS rowid, ' if keeps_order else ''}* FROM {table} ORDER BY rowid")]
                    for table, keeps_order in TABLES.items()}


def _check(old: sqlite3.Connection) -> None:
    with closing(old.cursor()) as cursor:
        if (state := cursor.execute("PRAGMA integrity_check").fetchone()[0]) != "ok":
            raise NotCopied(f"The SQLite database is damaged: {state}")
        lost = sorted({row["table"] for row in cursor.execute("PRAGMA foreign_key_check")} - {"sessions"})
    if lost:
        raise NotCopied(f"Rows in {', '.join(lost)} belong to an account or company that no longer exists. PostgreSQL does not accept them.")


def copy(source: Path) -> dict[str, int]:
    """Returns how many rows of each table were copied."""
    tables = _read(source)
    with db.database() as new:
        if filled := [table for table in TABLES if new.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()]:
            raise NotCopied(f"The PostgreSQL database already has data ({', '.join(filled)}). It is copied only into an empty one.")
        for table, rows in tables.items():
            if rows:
                columns = list(rows[0])
                new.executemany(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", [tuple(row.values()) for row in rows])
            if table in NUMBERED:
                new.execute(f"SELECT setval(pg_get_serial_sequence('{table}', '{NUMBERED[table]}'), COALESCE(MAX({NUMBERED[table]}), 0) + 1, false) FROM {table}")
            stored = [dict(row) for row in new.execute(f"SELECT {', '.join(rows[0]) if rows else '*'} FROM {table}")]
            key = lambda row: tuple(map(str, row.values()))
            if sorted(stored, key=key) != sorted(rows, key=key):
                raise NotCopied(f"The rows of {table} are not the same after copying.")
    return {table: len(rows) for table, rows in tables.items()}


def main() -> None:
    if len(sys.argv) > 2:
        sys.exit(__doc__)
    if not db.url():
        sys.exit("DATABASE_URL is not set. Set it to the address of the PostgreSQL database first.")
    source = Path(sys.argv[1]) if len(sys.argv) == 2 else store.DATA / db.SQLITE_FILE
    try:
        copied = copy(source)
    except NotCopied as error:
        sys.exit(f"Nothing was copied. {error}")
    finally:
        db.close()
    for table, count in copied.items():
        print(f"{table:<14} {count}")
    print("Copied and compared. The SQLite file was not changed.")


if __name__ == "__main__":
    main()

"""The database of companies, accounts, corrections and plans.

DATABASE_URL set: PostgreSQL, for example on Railway. Its tables are made and changed by the numbered files in app/migrations.
Not set: the SQLite file accounts.db next to the other data, for one computer.

Statements are written once for both, with ? for values. PostgreSQL also checks references between tables, SQLite does not.
"""
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg_pool import ConnectionPool

from app import store

SCHEMA = """
CREATE TABLE IF NOT EXISTS organisations (number INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, name TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, organisation_id TEXT NOT NULL REFERENCES organisations(id), email TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL, password_hash TEXT NOT NULL, failed_logins INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS assignments (user_id TEXT NOT NULL REFERENCES users(id), model_id TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY (user_id, model_id));
CREATE TABLE IF NOT EXISTS corrections (id TEXT PRIMARY KEY, organisation_id TEXT NOT NULL REFERENCES organisations(id), user_id TEXT, author TEXT NOT NULL,
    model_id TEXT NOT NULL, model_name TEXT NOT NULL, document_id TEXT NOT NULL, name TEXT NOT NULL, note TEXT NOT NULL, edits INTEGER NOT NULL, content_hash TEXT NOT NULL,
    status TEXT NOT NULL, reviewer TEXT NOT NULL DEFAULT '', review_note TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, reviewed TEXT);
CREATE TABLE IF NOT EXISTS notices (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL REFERENCES users(id), kind TEXT NOT NULL, title TEXT NOT NULL,
    body TEXT NOT NULL, entity_id TEXT, is_read INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS subscriptions (organisation_id TEXT PRIMARY KEY REFERENCES organisations(id), license_key TEXT UNIQUE NOT NULL, plan TEXT NOT NULL, status TEXT NOT NULL,
    email TEXT NOT NULL, recurrence TEXT NOT NULL, is_test INTEGER NOT NULL, purchased TEXT NOT NULL, checked TEXT NOT NULL, tried TEXT NOT NULL, problem TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS processed (document_id TEXT PRIMARY KEY, organisation_id TEXT NOT NULL REFERENCES organisations(id), created TEXT NOT NULL);
"""
# Added after the first release. Every account from before could do everything, so it becomes an administrator.
ROLES_UPGRADE = ("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'", "UPDATE users SET role = 'admin'",
                 "ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1", "ALTER TABLE users ADD COLUMN last_login TEXT",
                 "ALTER TABLE sessions ADD COLUMN model_id TEXT")
SCHEMA_VERSION = 1
SQLITE_FILE = "accounts.db"
MIGRATIONS = Path(__file__).parent / "migrations"
MIGRATION_LOCK = 7_310_226          # any fixed number: two servers starting together must not both change the tables
MAX_CONNECTIONS = 10
CONNECT_SECONDS = 10
START_SECONDS = 60          # a database that is deployed together with the application may be ready later
RETRY_SECONDS = 2
IntegrityError = (sqlite3.IntegrityError, psycopg.IntegrityError)
log = logging.getLogger("patterns")
_opening = threading.Lock()
_pools: dict[str, ConnectionPool] = {}


class Row(dict):
    """A row that is read by name and, like the rows of SQLite, by position."""

    def __getitem__(self, key):
        return list(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


def _rows(cursor: psycopg.Cursor):
    names = [column.name for column in cursor.description or ()]
    return lambda values: Row(zip(names, values))


class Postgres:
    """The few functions of a SQLite connection that this application uses, for PostgreSQL."""

    def __init__(self, connection: psycopg.Connection):
        self._connection = connection

    def execute(self, sql: str, values: Sequence = ()) -> psycopg.Cursor:
        try:
            return self._connection.execute(sql.replace("?", "%s"), values)
        except psycopg.DataError as error:         # for example a zero character, which SQLite accepts
            raise ValueError("This contains characters that cannot be stored.") from error

    def executemany(self, sql: str, rows: Iterable[Sequence]) -> None:
        with self._connection.cursor() as cursor:
            cursor.executemany(sql.replace("?", "%s"), rows)


Connection = sqlite3.Connection | Postgres


def url() -> str:
    return os.environ.get("DATABASE_URL", "").strip()


@contextmanager
def database() -> Iterator[Connection]:
    """One transaction: everything inside is stored together, or nothing when an error leaves the block."""
    if address := url():
        with _pool(address).connection() as connection:
            yield Postgres(connection)
    else:
        with sqlite_file(store.DATA / SQLITE_FILE) as db:
            yield db


def prepare() -> None:
    """At the start: waits for the database, makes missing tables, and stops the application when the database cannot be used."""
    give_up = time.monotonic() + START_SECONDS
    while True:
        try:
            with database() as db:
                db.execute("SELECT 1")
            break
        except psycopg.OperationalError:
            if time.monotonic() >= give_up:
                raise
            log.warning("The database does not answer yet; trying again.")
            time.sleep(RETRY_SECONDS)
    log.info("Database: %s", "PostgreSQL" if url() else "SQLite")


# --- PostgreSQL

def _pool(address: str) -> ConnectionPool:
    with _opening:
        if address not in _pools:
            if not address.startswith(("postgresql://", "postgres://")):
                raise ValueError("DATABASE_URL must start with postgresql://")
            migrate(address)
            _pools[address] = ConnectionPool(address, min_size=1, max_size=MAX_CONNECTIONS, open=True, check=ConnectionPool.check_connection,
                                             kwargs={"row_factory": _rows, "connect_timeout": CONNECT_SECONDS})
        return _pools[address]


def close() -> None:
    with _opening:
        while _pools:
            _pools.popitem()[1].close()


def migrate(address: str) -> list[str]:
    """Carries out the migrations that this database has not seen: all of them, or none when one fails."""
    done = []
    with psycopg.connect(address, connect_timeout=CONNECT_SECONDS) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        connection.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied TIMESTAMPTZ NOT NULL DEFAULT now())")
        known = {name for (name,) in connection.execute("SELECT name FROM schema_migrations")}
        for file in sorted(MIGRATIONS.glob("*.sql")):
            if file.name not in known:
                connection.execute(file.read_text("utf8"))
                connection.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (file.name,))
                done.append(file.name)
    return done


# --- SQLite

def _upgrade(db: sqlite3.Connection) -> None:
    """Adds what older databases lack: completely, or not at all when it is interrupted."""
    version = lambda: db.execute("PRAGMA user_version").fetchone()[0]
    if version() >= SCHEMA_VERSION:
        return
    db.execute("BEGIN IMMEDIATE")
    with db:
        if version() < SCHEMA_VERSION:          # another request may have done it while this one waited
            for step in ROLES_UPGRADE:
                db.execute(step)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


@contextmanager
def sqlite_file(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    try:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        _upgrade(db)
        with db:
            yield db
    finally:
        db.close()

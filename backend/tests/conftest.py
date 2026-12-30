"""The tests use a SQLite file of their own. With TEST_DATABASE_URL they use that PostgreSQL database instead, and EMPTY IT before every test."""
import os
from urllib.parse import urlsplit

import pytest

from app import db
from app.migrate_to_postgres import TABLES

TEST_DATABASE = os.environ.get("TEST_DATABASE_URL", "")
LOCAL = ("127.0.0.1", "localhost", "::1")
if TEST_DATABASE and urlsplit(TEST_DATABASE).hostname not in LOCAL:
    raise SystemExit("TEST_DATABASE_URL is emptied by the tests, so it must be on this computer.")


def on_postgres() -> bool:
    return bool(TEST_DATABASE)


on_sqlite_only = pytest.mark.skipif(on_postgres(), reason="about the SQLite file")


@pytest.fixture(autouse=True)
def own_database(monkeypatch):
    if not TEST_DATABASE:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        return
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE)
    with db.database() as connection:
        connection.execute(f"TRUNCATE sessions, {', '.join(TABLES)} RESTART IDENTITY")


@pytest.fixture(autouse=True)
def no_payment_settings(monkeypatch):
    """The tests must not depend on, or talk to, the Gumroad product of whoever runs them."""
    for name in ("GUMROAD_PRODUCT_ID", "GUMROAD_PRODUCT_URL", "PRO_PRICE_USD", "PREMIUM_PRICE_USD", "ADMIN_EMAIL", "ADMIN_PASSWORD",
                 "APP_COMPANY_NAME", "ALLOW_PUBLIC_SIGNUP", "COOKIE_SAMESITE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BILLING_ENFORCE", "false")          # the limits have their own tests in test_billing.py
    monkeypatch.setenv("GUMROAD_API_BASE", "http://127.0.0.1:9/v2")

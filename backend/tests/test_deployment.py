"""What differs between this computer and a server: settings, other addresses for the interface, long trainings, and the move to PostgreSQL."""
import importlib
import os
import sqlite3
import time
from contextlib import contextmanager

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import accounts, db, settings, store
from app.migrate_to_postgres import NotCopied, copy
from tests.conftest import on_postgres
from tests.test_api import PASSWORD, client, make_model, pdf, sign_up, visitor  # noqa: F401 (client is a fixture)
from tests.test_people import add_user, corrected_pdf, empty_model, working_user

SITE = "https://app.example.test"
KEY = "0123456789abcdef" * 2
NEWCOMER = {"company_name": "New", "full_name": "New Person", "email": "new@example.test", "password": PASSWORD}
LOGIN = {"email": "owner@example.test", "password": PASSWORD}


def elsewhere(app=None, scheme="https"):
    if app is None:
        from app.server import app
    return TestClient(app, base_url=f"{scheme}://testserver", client=("100.64.0.2", 50000), raise_server_exceptions=False)


@pytest.fixture
def with_frontend(client, monkeypatch):  # noqa: F811
    """The application as it starts with an interface at another address."""
    from app import server
    monkeypatch.setenv("FRONTEND_ORIGINS", f"{SITE}/, https://second.example.test")
    yield importlib.reload(server).app
    monkeypatch.delenv("FRONTEND_ORIGINS")
    importlib.reload(server)


# --- Name and health

def test_company_name_comes_from_the_settings(client, monkeypatch):  # noqa: F811
    asked = lambda: elsewhere().get("/api/config").json()
    assert asked() == {"company_name": "Pykara"}
    monkeypatch.setenv("APP_COMPANY_NAME", " Majema ")
    assert asked() == {"company_name": "Majema"}
    monkeypatch.setenv("APP_COMPANY_NAME", "")
    assert asked() == {"company_name": "Pykara"}


def test_health_includes_the_database(client, monkeypatch):  # noqa: F811
    assert elsewhere().get("/api/health").json() == {"status": "ok"}

    def broken():
        raise RuntimeError("no database")
    monkeypatch.setattr(db, "database", broken)
    assert elsewhere().get("/api/health").status_code == 500


# --- Settings

def test_mistakes_in_the_settings_stop_the_start(monkeypatch):
    for name, value in (("FRONTEND_ORIGINS", "*"), ("FRONTEND_ORIGINS", "app.example.test"), ("FRONTEND_ORIGINS", f"{SITE}/page"), ("COOKIE_SAMESITE", "all")):
        with monkeypatch.context() as here, pytest.raises(ValueError, match=name):
            here.setenv(name, value)
            settings.check()


def test_railway_needs_a_database_and_a_volume(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("RAILWAY_VOLUME_MOUNT_PATH", raising=False)
    monkeypatch.setattr(store, "DATA", tmp_path / "data" / "inside")
    settings.check()                                                              # this computer needs neither
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "production")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        settings.check()
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/x")
    with pytest.raises(RuntimeError, match="volume"):
        settings.check()
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path / "other"))      # attached, but the data would lie beside it
    with pytest.raises(RuntimeError, match="volume"):
        settings.check()
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path / "data"))
    settings.check()


def test_railway_host_names_are_known_only_there(monkeypatch):
    monkeypatch.setenv("PATTERN_HOSTS", "api.example.test")
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "x.up.railway.app")
    assert settings.host_names() == ["api.example.test"]
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "production")
    assert settings.host_names() == ["api.example.test", "healthcheck.railway.app", "x.up.railway.app"]


# --- Signing up and in from elsewhere

def test_signing_up_from_elsewhere_must_be_allowed(client, monkeypatch):  # noqa: F811
    assert elsewhere().post("/api/auth/signup", json=NEWCOMER).status_code == 403
    monkeypatch.setenv("ALLOW_PUBLIC_SIGNUP", "true")
    assert elsewhere().post("/api/auth/signup", json=NEWCOMER).status_code == 201


def test_nobody_can_pretend_to_be_this_computer(client):  # noqa: F811
    from app.server import app
    forged = TestClient(app, client=("127.0.0.1", 50000))                         # what a proxy header makes of an address
    assert forged.post("/api/auth/signup", json=NEWCOMER, headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403


def test_cookie_for_an_interface_on_another_domain(client, monkeypatch):  # noqa: F811
    cookie = lambda: elsewhere().post("/api/auth/login", json=LOGIN).headers["set-cookie"].lower()
    assert "samesite=strict" in cookie()
    monkeypatch.setenv("COOKIE_SAMESITE", "none")
    assert "samesite=none" in cookie() and "secure" in cookie()


# --- The interface at another address

def test_only_the_named_interface_may_use_the_api(with_frontend):
    person = elsewhere(with_frontend)
    for origin in (SITE, "https://second.example.test"):
        answer = person.post("/api/auth/login", json=LOGIN, headers={"Origin": origin})
        assert answer.status_code == 200
        assert (answer.headers["access-control-allow-origin"], answer.headers["access-control-allow-credentials"]) == (origin, "true")
    refused = person.post("/api/auth/login", json=LOGIN, headers={"Origin": "https://evil.example"})
    assert refused.status_code == 403 and "access-control-allow-origin" not in refused.headers


def test_browsers_may_ask_first(with_frontend):
    ask = lambda origin: elsewhere(with_frontend).options("/api/models", headers={
        "Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type,training-key"})
    assert ask(SITE).status_code == 200 and ask(SITE).headers["access-control-allow-origin"] == SITE
    assert ask("https://evil.example").status_code == 400


def test_refusals_and_failures_can_be_read_there(with_frontend, monkeypatch):
    person = elsewhere(with_frontend)
    assert person.get("/api/models", headers={"Origin": SITE}).headers["access-control-allow-origin"] == SITE            # 401

    def broken(*_):
        raise RuntimeError("broken")
    monkeypatch.setattr(accounts, "sign_in", broken)
    answer = person.post("/api/auth/login", json=LOGIN, headers={"Origin": SITE})
    assert answer.status_code == 500 and answer.headers["access-control-allow-origin"] == SITE


# --- Whether this address shows the interface

@pytest.mark.parametrize(("value", "status"), [("", 200), ("true", 200), ("false", 404), (" FALSE ", 404)])
def test_the_interface_can_be_left_to_another_address(client, monkeypatch, tmp_path, value, status):  # noqa: F811
    from app import server
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("the interface")
    monkeypatch.setattr(server, "__file__", str(tmp_path / "app" / "server.py"))          # its folder "web" is beside "app"
    source = server.__spec__.loader.get_code("app.server")
    monkeypatch.setenv("SERVE_INTERFACE", value)
    started = {"__name__": "app.server_again", "__file__": server.__file__}
    exec(source, started)
    person = elsewhere(started["app"])
    assert person.get("/").status_code == status
    assert person.get("/api/health").json() == {"status": "ok"}
    assert person.post("/api/auth/login", json=LOGIN).status_code == 200


@pytest.mark.parametrize(("address", "status"), [("/train", 200), ("/corrections/abc123", 200), ("/chunk-old.js", 404), ("/api", 404), ("/api/unknown", 404)])
def test_the_addresses_of_the_interface_show_the_start_page(tmp_path, address, status):
    from app.server import Interface
    (tmp_path / "index.html").write_text("the interface")
    site = FastAPI()
    site.mount("/", Interface(directory=tmp_path, html=True))
    answer = TestClient(site).get(address)
    assert answer.status_code == status
    assert (answer.text == "the interface") == (status == 200)


# --- Trainings whose connection is cut

def sample_form(name="Lesson"):
    return {"data": {"name": name}, "files": [("originals", pdf("01_original_solar_system.pdf")), ("processed", pdf("02_processed_solar_system.pdf"))], "headers": {"Training-Key": KEY}}


def test_the_end_of_a_training_can_be_asked_for(client):  # noqa: F811
    asked = lambda person=client: person.get(f"/api/training/{KEY}").json()
    assert asked()["state"] == "unknown"
    model = client.post("/api/models", **sample_form()).json()["info"]["id"]
    assert asked() == {"state": "done", "model": model, "status": None, "message": None}
    other = visitor()
    sign_up(other, "other@example.test")
    assert asked(other)["state"] == "unknown"                                     # another company learns nothing


def test_why_a_training_failed_can_be_asked_for(client):  # noqa: F811
    broken = sample_form() | {"files": [("originals", ("a.pdf", b"no pdf")), ("processed", ("b.pdf", b"no pdf"))]}
    direct = client.post("/api/models", **broken)
    asked = client.get(f"/api/training/{KEY}").json()
    assert (asked["state"], asked["status"], asked["message"]) == ("failed", 422, direct.json()["error"]["message"])


def test_the_key_of_a_training_is_checked(client):  # noqa: F811
    assert client.post(f"/api/models/{empty_model()}/train", json={"text": ""}, headers={"Training-Key": "x"}).status_code == 422


# --- A database that is ready later than the application

def database_that_answers_after(refusals, monkeypatch):
    calls = []

    @contextmanager
    def database():
        calls.append(1)
        if len(calls) <= refusals:
            raise psycopg.OperationalError("connection refused")
        yield sqlite3.connect(":memory:")

    monkeypatch.setattr(db, "database", database)
    monkeypatch.setattr(db, "RETRY_SECONDS", 0)
    return calls


def test_the_start_waits_for_the_database(monkeypatch):
    calls = database_that_answers_after(2, monkeypatch)
    db.prepare()
    assert len(calls) == 3


def test_the_start_fails_when_the_database_never_answers(monkeypatch):
    database_that_answers_after(10**6, monkeypatch)
    monkeypatch.setattr(db, "START_SECONDS", 0)
    with pytest.raises(psycopg.OperationalError):
        db.prepare()


# --- From SQLite to PostgreSQL

needs_postgres = pytest.mark.skipif(not on_postgres(), reason="needs TEST_DATABASE_URL")


@pytest.fixture
def old_file(tmp_path, monkeypatch):
    """A SQLite file with something in every table that is copied."""
    monkeypatch.setattr(store, "DATA", tmp_path)
    with monkeypatch.context() as here:
        here.delenv("DATABASE_URL")
        owner = visitor()
        sign_up(owner, LOGIN["email"])
        model = make_model(owner)["info"]["id"]
        _, worker = working_user(owner, model)
        assert worker.post(f"/api/documents/{corrected_pdf(worker, model)}/correction", json={"note": "Ünïcode"}).status_code == 201
        with db.database() as old:
            company = old.execute("SELECT id FROM organisations").fetchone()["id"]
            old.execute("INSERT INTO subscriptions VALUES (?, 'KEY-12345', 'pro', 'active', 'a@b.test', 'monthly', 1, '', '', '', '')", (company,))
            old.execute("INSERT INTO processed VALUES ('d', ?, '2026-12-01')", (company,))
            old.execute("UPDATE users SET locked_until = ?", (time.time() - 1000.123456,))
    return tmp_path / db.SQLITE_FILE


@needs_postgres
def test_everything_is_copied_and_goes_on(old_file):
    before = old_file.read_bytes()
    copied = copy(old_file)
    assert min(copied.values()) >= 1 and copied["users"] == 2 and old_file.read_bytes() == before
    with sqlite3.connect(old_file) as old, db.database() as new:
        assert new.execute("SELECT locked_until FROM users WHERE role = 'admin'").fetchone()[0] == old.execute("SELECT locked_until FROM users WHERE role = 'admin'").fetchone()[0]
    owner = elsewhere()
    assert owner.post("/api/auth/login", json=LOGIN).status_code == 200           # the same password
    assert owner.get("/api/corrections").json()[0]["note"] == "Ünïcode"
    assert next(p for p in owner.get("/api/people").json() if p["is_owner"])["email"] == LOGIN["email"]
    add_user(owner, "third@example.test")                                         # numbers go on after the copied ones
    with pytest.raises(NotCopied, match="already has data"):
        copy(old_file)


@needs_postgres
def test_nothing_is_copied_when_rows_have_lost_their_account(old_file):
    with sqlite3.connect(old_file) as old:
        old.execute("INSERT INTO assignments VALUES ('gone', 'm', '')")
    with pytest.raises(NotCopied, match="assignments"):
        copy(old_file)
    with db.database() as new:
        assert new.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


@needs_postgres
def test_tables_are_made_once():
    assert db.migrate(os.environ["DATABASE_URL"]) == []


@needs_postgres
def test_text_that_postgres_cannot_store_is_refused(client):  # noqa: F811
    assert elsewhere().post("/api/auth/login", json={"email": "a\0@b.test", "password": "x"}).status_code == 422

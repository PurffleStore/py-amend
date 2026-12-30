"""The developer's own admin account: no limits and nothing to pay, while everybody else stays a customer."""
import sys

import pytest

from app import accounts, billing, create_admin, local_ai, store
from tests.fake_gumroad import PRO_KEY
from tests.test_api import PASSWORD, client, make_model, pdf, sign_up, visitor  # noqa: F401 (client is a fixture)
from tests.test_billing import activate, gumroad, organisation  # noqa: F401 (gumroad is a fixture)
from tests.test_people import EMAIL, add_user, corrected_pdf, empty_model, log_in, working_user

DEVELOPER_EMAIL = "developer@example.test"
PAIR = [("originals", pdf("01_original_solar_system.pdf")), ("processed", pdf("02_processed_solar_system.pdf"))]


@pytest.fixture
def developer(client):  # noqa: F811
    accounts.add_developer(DEVELOPER_EMAIL, PASSWORD)
    person, answer = log_in(DEVELOPER_EMAIL)
    assert answer.status_code == 200 and answer.json()["user"]["role"] == "developer"
    return person


@pytest.fixture
def tiny_plans(monkeypatch):
    """Nothing is included in any plan, so whatever works does not come from a plan."""
    for key, plan in billing.PLANS.items():
        monkeypatch.setitem(billing.PLANS, key, plan | {"models": 0, "samples": 0, "pdfs": 0, "pages": 0, "people": 0, "ai_chat": False})


def refusal(answer):
    return answer.status_code, answer.json()["error"]["code"]


def test_developer_works_past_every_limit(developer, gumroad, tiny_plans, monkeypatch):  # noqa: F811
    monkeypatch.setattr(local_ai, "_chat", lambda *_: "It is about water.")
    model = make_model(developer)["info"]["id"]
    assert developer.post(f"/api/models/{model}/pairs", files=PAIR).status_code == 200
    assert developer.post(f"/api/models/{model}/train", json={"text": ""}).status_code == 200
    for _ in range(2):
        doc = corrected_pdf(developer, model)                                     # upload, plan, apply and edit
    assert developer.post(f"/api/documents/{doc}/instructions", data={"text": "make the title bold"}).status_code == 200
    assert "about water" in developer.post(f"/api/documents/{doc}/chat", json={"text": "what is this page about?"}).json()["message"]
    assert developer.get(f"/api/documents/{doc}/download").content[:4] == b"%PDF"
    assert developer.post(f"/api/documents/{doc}/correction", json={"note": ""}).json()["status"] == "approved"
    add_user(developer)
    assert not gumroad.asked                                                      # no payment service is involved


def test_the_same_requests_of_a_customer_are_refused(client, developer, gumroad, tiny_plans):  # noqa: F811
    model = empty_model(organisation=organisation(client))
    assert refusal(client.post("/api/models", data={"name": "x"}, files=PAIR)) == (402, "plan_limit")
    assert refusal(client.post(f"/api/models/{model}/pairs", files=PAIR)) == (402, "plan_limit")
    assert refusal(client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")})) == (402, "plan_limit")
    assert refusal(client.post("/api/people", json={"full_name": "x", "email": EMAIL, "password": PASSWORD})) == (402, "plan_limit")
    doc, base = store.new_folder("documents")
    store.write(base / "info.json", {"id": doc, "name": "x.pdf", "organisation": organisation(client), "version": 0})
    assert refusal(client.get(f"/api/documents/{doc}/plan/{model}")) == (402, "plan_limit")
    assert refusal(client.post(f"/api/documents/{doc}/apply/{model}", json={})) == (402, "plan_limit")


def test_developer_sees_the_plans_and_cannot_pay(client, developer, gumroad):  # noqa: F811
    shown = developer.get("/api/billing").json()
    assert shown["is_unlimited"] and [p["id"] for p in shown["plans"]] == ["free", "pro", "premium"] and shown["plans"] == client.get("/api/billing").json()["plans"]
    assert (shown["plan"], shown["subscription"], shown["checkout"], shown["manage_url"]) == (None, None, {}, "")
    for answer in (activate(developer), developer.post("/api/billing/check"), developer.delete("/api/billing/license")):
        assert refusal(answer) == (403, "no_payment_needed")
    assert not gumroad.asked
    with accounts.database() as db:
        assert not db.execute("SELECT 1 FROM subscriptions").fetchone()
    bought = activate(client).json()                                              # the key is still free for a customer
    assert bought["plan"] == "pro" and bought["is_unlimited"] is False and bought["checkout"]


def test_people_of_the_developer_are_customers(developer, gumroad, monkeypatch):  # noqa: F811
    """The rights belong to the account, not to its company."""
    monkeypatch.setitem(billing.PLANS, "free", billing.PLANS["free"] | {"pages": 0})
    add_user(developer, role="admin")
    colleague, _ = log_in()
    assert refusal(colleague.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")})) == (402, "plan_limit")
    assert colleague.get("/api/billing").json()["is_unlimited"] is False
    boss = developer.get("/api/auth/me").json()["user"]["id"]
    assert colleague.patch(f"/api/people/{boss}", json={"password": "taken-over-1"}).status_code == 409
    assert colleague.delete(f"/api/people/{boss}").status_code == 409
    assert log_in(DEVELOPER_EMAIL)[1].status_code == 200


def test_companies_stay_separate(client, developer):  # noqa: F811
    model = empty_model(organisation=organisation(client))
    assert developer.get(f"/api/models/{model}").status_code == 404 and developer.get("/api/models").json() == []
    boss = developer.get("/api/auth/me").json()["user"]["id"]
    assert client.patch(f"/api/people/{boss}", json={"password": "taken-over-1"}).status_code == 404
    assert client.delete(f"/api/people/{boss}").status_code == 404
    assert DEVELOPER_EMAIL not in client.get("/api/people").text


@pytest.mark.parametrize("role", ["developer", "Developer", "owner", ["developer"], None])
def test_nobody_can_give_the_role(client, role):  # noqa: F811
    person = {"full_name": "x", "email": EMAIL, "password": PASSWORD, "role": role}
    assert client.post("/api/people", json=person).status_code == 422 and EMAIL not in client.get("/api/people").text


def test_extra_fields_do_not_change_the_role(client):  # noqa: F811
    more = {"role": "developer", "is_unlimited": True, "user": {"role": "developer"}}
    newcomer = visitor()
    r = newcomer.post("/api/auth/signup", json={"company_name": "Co", "full_name": "x", "email": "new@example.test", "password": PASSWORD} | more)
    assert r.status_code == 201 and r.json()["user"]["role"] == "admin"
    assert newcomer.post("/api/auth/login", json={"email": "new@example.test", "password": PASSWORD} | more).json()["user"]["role"] == "admin"
    model = empty_model(organisation=organisation(client))
    user, worker = working_user(client, model)
    me = client.get("/api/auth/me").json()["user"]["id"]
    client.patch(f"/api/people/{user}", json={"is_active": True} | more)
    client.patch(f"/api/people/{me}", json=more)
    worker.post("/api/auth/model", json={"model_id": model} | more)
    assert worker.get("/api/auth/me", headers={"X-Role": "developer"}, params=more | {"user": ""}).json()["user"]["role"] == "user"
    assert worker.patch(f"/api/people/{user}", json=more).status_code == 403
    assert client.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": PASSWORD} | more).status_code == 200
    assert not accounts.has_developer()


def test_accounts_module_refuses_the_role_too(client):  # noqa: F811
    with pytest.raises(ValueError), accounts.database() as db:
        accounts.add_account(db, organisation(client), "x", EMAIL, PASSWORD, accounts.DEVELOPER)


def test_what_was_stored_before_accounts_never_goes_to_the_developer(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    accounts.add_developer(DEVELOPER_EMAIL, PASSWORD)
    empty_model("Old")
    developer, _ = log_in(DEVELOPER_EMAIL)
    assert developer.get("/api/models").json() == []
    first = visitor()
    sign_up(first, "first@example.test")
    assert [m["name"] for m in first.get("/api/models").json()] == ["Old"]


def run_setup(monkeypatch, email, *typed):
    answers = iter(typed)
    monkeypatch.setattr(sys, "argv", ["create_admin", email])
    monkeypatch.setattr(create_admin, "getpass", lambda _: next(answers))
    create_admin.main()


def test_setup_command(client, monkeypatch, capsys):  # noqa: F811
    for email, typed, reason in ((DEVELOPER_EMAIL, (PASSWORD, "something-else"), "different"), (DEVELOPER_EMAIL, ("short", "short"), "10 to 200"),
                                 ("no-address", (PASSWORD, PASSWORD), "valid e-mail"), ("OWNER@example.test", (), "already has a normal account")):
        with pytest.raises(SystemExit, match=reason):
            run_setup(monkeypatch, email, *typed)
        assert not accounts.has_developer()
    run_setup(monkeypatch, DEVELOPER_EMAIL, PASSWORD, PASSWORD)
    assert PASSWORD not in capsys.readouterr().out
    with accounts.database() as db:
        assert db.execute("SELECT COUNT(*) FROM organisations").fetchone()[0] == 2                      # failed tries left nothing behind
        stored = db.execute("SELECT * FROM users WHERE role = 'developer'").fetchall()
    assert len(stored) == 1 and PASSWORD not in str(tuple(stored[0]))
    with pytest.raises(SystemExit, match="already is a developer"):
        run_setup(monkeypatch, "second@example.test")
    with pytest.raises(accounts.AccountError):
        accounts.add_developer("second@example.test", PASSWORD)
    assert log_in(DEVELOPER_EMAIL)[1].json()["user"]["role"] == "developer"
    assert client.get("/api/auth/me").json()["user"]["role"] == "admin" and PRO_KEY


def start_with(monkeypatch, email, password):
    monkeypatch.setenv("ADMIN_EMAIL", email)
    monkeypatch.setenv("ADMIN_PASSWORD", password)
    from fastapi.testclient import TestClient
    from app.server import app
    with TestClient(app) as started:          # "with" runs what happens when the application starts
        return started.get("/api/plans").status_code


def test_settings_make_the_account_at_the_start(client, monkeypatch, caplog):  # noqa: F811
    for email, password in ((DEVELOPER_EMAIL, ""), ("", PASSWORD), (DEVELOPER_EMAIL, "short"), ("no-address", PASSWORD), ("owner@example.test", PASSWORD)):
        assert start_with(monkeypatch, email, password) == 200 and not accounts.has_developer()          # a mistake never stops the application
    assert "already exists" in caplog.text and log_in("owner@example.test")[1].json()["user"]["role"] == "admin"
    assert start_with(monkeypatch, DEVELOPER_EMAIL, PASSWORD) == 200
    assert log_in(DEVELOPER_EMAIL)[1].json()["user"]["role"] == "developer"
    start_with(monkeypatch, "second@example.test", "another-password")                                  # only the first time
    start_with(monkeypatch, DEVELOPER_EMAIL, "another-password")
    assert log_in("second@example.test")[1].status_code == 401 and log_in(DEVELOPER_EMAIL)[1].status_code == 200
    assert PASSWORD not in caplog.text and DEVELOPER_EMAIL not in caplog.text

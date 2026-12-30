"""Administrators, users, assigned models, and corrections sent for training."""
import sqlite3

import pytest
from fastapi.routing import APIRoute

from app import accounts, store
from tests.conftest import on_sqlite_only
from tests.test_api import PASSWORD, client, make_model, pdf, sign_up, visitor  # noqa: F401 (client is a fixture)

EMAIL = "worker@example.test"


def add_user(admin, email=EMAIL, role="user"):
    r = admin.post("/api/people", json={"full_name": "Worker", "email": email, "password": PASSWORD, "role": role})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def log_in(email=EMAIL, password=PASSWORD):
    person = visitor()
    r = person.post("/api/auth/login", json={"email": email, "password": password})
    return person, r


def empty_model(name="Model", organisation=None):
    identifier, base = store.new_folder("models")
    store.write(base / "info.json", {"id": identifier, "name": name, "created": store.now(), "pairs": [["secret.pdf", "b.pdf"]], "instructions": "private"}
                | ({"organisation": organisation} if organisation else {}))
    return identifier


def working_user(admin, model):
    user = add_user(admin)
    assert admin.put(f"/api/people/{user}/models/{model}").status_code == 200
    worker, _ = log_in()
    r = worker.post("/api/auth/model", json={"model_id": model})
    assert r.status_code == 200 and r.json()["model"]["id"] == model
    return user, worker


def corrected_pdf(worker, model):
    doc = worker.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    assert worker.get(f"/api/documents/{doc}/plan/{model}").status_code == 200
    assert worker.post(f"/api/documents/{doc}/apply/{model}", json={"texts": {}}).status_code == 200
    recolour(worker, doc, "#00aa00")
    return doc


def recolour(worker, doc, color):
    title = next(e for e in worker.get(f"/api/documents/{doc}").json()["elements"] if e["kind"] == "text")
    assert worker.post(f"/api/documents/{doc}/edit", json={"element": title["id"], "changes": {"color": color}}).status_code == 200


def test_user_chooses_one_model_per_sign_in(client):
    first, second, hidden = empty_model("Savings"), empty_model("Current"), empty_model("Not assigned")
    user = add_user(client)
    worker, r = log_in()
    assert r.json()["user"]["role"] == "user" and r.json()["model"] is None
    assert worker.get("/api/auth/models").json() == [] and worker.get("/api/models").status_code == 403
    for model in (first, second):
        client.put(f"/api/people/{user}/models/{model}")
    assert {m["name"] for m in worker.get("/api/auth/models").json()} == {"Savings", "Current"}
    choose = lambda person, model: person.post("/api/auth/model", json={"model_id": model})
    assert choose(worker, hidden).status_code == 404
    assert choose(worker, first).status_code == 200
    shown = worker.get("/api/models")
    assert [m["name"] for m in shown.json()] == ["Savings"] and "private" not in shown.text and "secret" not in shown.text
    assert choose(worker, second).status_code == 409                             # only after signing out
    worker.post("/api/auth/logout")
    worker, _ = log_in()
    assert choose(worker, second).json()["model"]["name"] == "Current"
    client.delete(f"/api/people/{user}/models/{second}")                          # withdrawn: ends at once
    assert worker.get("/api/models").status_code == 403 and worker.get("/api/auth/me").json()["model"] is None


def test_users_reach_no_administration(client):
    """Asked from the list of routes, so an address added later is covered too."""
    from app.server import admin
    model = empty_model()
    _, worker = working_user(client, model)
    for route in admin.routes:
        path = route.path.replace("{model_id}", model).replace("{side}", "original")
        for name in ("page", "pair", "rule_id", "user_id", "correction_id"):
            path = path.replace("{%s}" % name, "0")
        for method in route.methods if isinstance(route, APIRoute) else ():
            files = {"files": [("originals", pdf("01_original_solar_system.pdf")), ("processed", pdf("02_processed_solar_system.pdf"))], "data": {"name": "x"}}
            body = files if path.endswith("/pairs") or path == "/api/models" else {"json": {"text": "", "full_name": "a", "email": "a@b.test", "password": PASSWORD}}
            r = worker.request(method, path, **({} if method in ("GET", "DELETE") else body))
            assert r.status_code == 403, (method, path, r.status_code, r.text)


def test_users_reach_only_their_own_pdfs(client):
    model, other_model = empty_model(), empty_model("Other")
    user, worker = working_user(client, model)
    own = worker.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    admins = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    assert worker.get(f"/api/documents/{own}").status_code == 200 and client.get(f"/api/documents/{own}").status_code == 200
    assert worker.get(f"/api/documents/{admins}").status_code == 404
    assert worker.get(f"/api/documents/{own}/plan/{other_model}").status_code == 404
    client.put(f"/api/people/{user}/models/{other_model}")
    elsewhere, _ = log_in()
    elsewhere.post("/api/auth/model", json={"model_id": other_model})
    assert elsewhere.get(f"/api/documents/{own}").status_code == 404              # made with the other model


def test_managing_people(client):
    user = add_user(client)
    assert client.post("/api/people", json={"full_name": "x", "email": EMAIL, "password": PASSWORD}).status_code == 409
    assert client.post("/api/people", json={"full_name": "x", "email": "y@example.test", "password": "short"}).status_code == 422
    assert client.post("/api/people", json={"full_name": "x", "email": "y@example.test", "password": PASSWORD, "role": "boss"}).status_code == 422
    people = {p["email"]: p for p in client.get("/api/people").json()}
    owner = people["owner@example.test"]
    assert owner["is_owner"] and owner["role"] == "admin" and not people[EMAIL]["is_owner"] and "password" not in str(people)
    worker, _ = log_in()
    assert client.patch(f"/api/people/{user}", json={"is_active": False}).status_code == 200
    assert worker.get("/api/auth/me").status_code == 401
    assert "switched off" in log_in()[1].json()["error"]["message"] and "switched off" not in log_in(password="wrong")[1].text
    client.patch(f"/api/people/{user}", json={"is_active": True, "password": "another-password"})
    assert log_in()[1].status_code == 401 and log_in(password="another-password")[1].status_code == 200
    second = add_user(client, "admin2@example.test", "admin")
    admin2, _ = log_in("admin2@example.test")
    assert admin2.delete(f"/api/people/{owner['id']}").status_code == 409         # the owner always stays
    assert admin2.patch(f"/api/people/{owner['id']}", json={"password": "stolen-password"}).status_code == 409
    assert client.delete(f"/api/people/{owner['id']}").status_code == 409
    assert client.put(f"/api/people/{second}/models/{empty_model()}").status_code == 409
    assert client.delete(f"/api/people/{user}").status_code == 200
    assert log_in(password="another-password")[1].status_code == 401


def test_companies_manage_only_their_own_people(client):
    user, model = add_user(client), empty_model()
    other = visitor()
    sign_up(other, "other@example.test")
    assert [p["email"] for p in other.get("/api/people").json()] == ["other@example.test"]
    assert other.patch(f"/api/people/{user}", json={"password": "stolen-password"}).status_code == 404
    assert other.delete(f"/api/people/{user}").status_code == 404
    theirs = empty_model("Theirs", other.get("/api/auth/me").json()["organisation"]["id"])
    assert other.put(f"/api/people/{user}/models/{theirs}").status_code == 404
    assert client.put(f"/api/people/{user}/models/{theirs}").status_code == 404
    assert other.put(f"/api/people/{user}/models/{model}").status_code == 404


def test_corrected_pdf_becomes_a_training_sample(client):
    model = make_model(client)["info"]["id"]
    user, worker = working_user(client, model)
    assert client.get("/api/notices").json() == {"items": [], "unread": 0}
    doc = corrected_pdf(worker, model)
    sent = worker.post(f"/api/documents/{doc}/correction", json={"note": " Green title "}).json()
    assert (sent["status"], sent["note"], sent["edits"], sent["author"]) == ("submitted", "Green title", 1, "Worker")
    assert worker.post(f"/api/documents/{doc}/correction", json={}).status_code == 409                       # the same version again
    recolour(worker, doc, "#0000cc")
    newer = worker.post(f"/api/documents/{doc}/correction", json={}).json()
    assert [c["id"] for c in client.get("/api/corrections").json()] == [newer["id"]]                         # takes the place of the waiting one
    assert not (store.DATA / "corrections" / sent["id"]).exists()

    told = client.get("/api/notices").json()
    assert told["unread"] == 1 and told["items"][0]["entity_id"] == newer["id"] and "Worker" in told["items"][0]["title"]
    client.post("/api/notices/read")
    assert client.get("/api/notices").json()["unread"] == 0

    changes = client.get(f"/api/corrections/{newer['id']}/changes").json()
    assert [c["title"] for c in changes] == ["Text colour changed"] and changes[0]["after"] == "#0000cc"
    assert client.get(f"/api/corrections/{newer['id']}/corrected/0.png").status_code == 200
    worker.post(f"/api/documents/{doc}/undo")                                     # what was sent stays as it was
    assert client.get(f"/api/corrections/{newer['id']}").json()["sizes"]["corrected"]

    assert worker.post(f"/api/corrections/{newer['id']}/approve", json={}).status_code == 403
    assert len(client.get(f"/api/models/{model}").json()["pairs"]) == 1
    assert client.post(f"/api/corrections/{newer['id']}/approve", json={"note": "Thanks"}).json()["status"] == "approved"
    assert client.post(f"/api/corrections/{newer['id']}/approve", json={}).status_code == 409
    assert len(client.get(f"/api/models/{model}").json()["pairs"]) == 1           # accepting alone changes no model
    assert worker.get("/api/notices").json()["items"][0]["body"].endswith("Thanks")

    trained = client.post(f"/api/models/{model}/train", json={"text": ""}).json()
    assert [p["names"] for p in trained["pairs"]][1] == ["03_new_water_cycle.pdf", "corrected by Worker"]
    assert worker.get("/api/corrections").json()[0]["status"] == "trained"
    base = store.DATA / "models" / model
    assert (base / "pair1_processed.pdf").read_bytes() == (store.DATA / "corrections" / newer["id"] / "corrected.pdf").read_bytes()


def test_administrators_add_their_corrected_pdf_without_review(client):
    model = make_model(client)["info"]["id"]
    doc = corrected_pdf(client, model)
    first = client.post(f"/api/documents/{doc}/correction", json={"note": "Mine"}).json()
    assert (first["status"], first["model_id"]) == ("approved", model) and client.get("/api/notices").json()["unread"] == 0
    recolour(client, doc, "#0000cc")
    newer = client.post(f"/api/documents/{doc}/correction", json={}).json()
    assert [c["id"] for c in client.get("/api/corrections").json()] == [newer["id"]]                         # one sample per PDF until it is trained
    trained = client.post(f"/api/models/{model}/train", json={"text": ""}).json()
    assert len(trained["pairs"]) == 2 and client.get("/api/corrections").json()[0]["status"] == "trained"
    plain = client.post("/api/documents", files={"file": ("x.pdf", (store.DATA / "documents" / doc / "v0.pdf").read_bytes(), "application/pdf")}).json()["id"]
    assert client.post(f"/api/documents/{plain}/correction", json={}).status_code == 422                     # no model made it


def test_results_that_are_right_can_be_sent_as_they_are(client):
    model = make_model(client)["info"]["id"]
    user, worker = working_user(client, model)
    ids = []
    for person in (worker, client):
        doc = person.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
        assert person.post(f"/api/documents/{doc}/correction", json={}).status_code == 422                   # not processed yet
        assert person.post(f"/api/documents/{doc}/apply/{model}", json={"texts": {}}).status_code == 200
        sent = person.post(f"/api/documents/{doc}/correction", json={}).json()
        assert sent["edits"] == 0 and client.get(f"/api/corrections/{sent['id']}/changes").json() == []
        assert person.post(f"/api/documents/{doc}/correction", json={}).status_code == 409                   # once is enough
        ids.append((sent["id"], sent["status"]))
    assert [s for _, s in ids] == ["submitted", "approved"] and "nothing corrected" in client.get("/api/notices").json()["items"][0]["body"]
    client.post(f"/api/corrections/{ids[0][0]}/approve", json={})
    trained = client.post(f"/api/models/{model}/train", json={"text": ""}).json()
    assert len(trained["pairs"]) == 3 and trained["pairs"][1]["names"][1].startswith("checked by")


def test_failed_training_keeps_model_and_correction(client, monkeypatch):
    from app import training
    model = make_model(client)["info"]["id"]
    _, worker = working_user(client, model)
    doc = corrected_pdf(worker, model)
    correction = worker.post(f"/api/documents/{doc}/correction", json={}).json()["id"]
    client.post(f"/api/corrections/{correction}/approve", json={})
    with monkeypatch.context() as broken:
        broken.setattr(training, "train", lambda _: 1 / 0)
        assert client.post(f"/api/models/{model}/train", json={"text": "x"}).status_code == 500
    info = client.get("/api/models").json()[0]
    assert len(info["pairs"]) == 1 and info["instructions"] == "" and client.get("/api/corrections").json()[0]["status"] == "approved"
    assert client.post(f"/api/corrections/{correction}/reject", json={}).json()["status"] == "rejected"       # can still be turned down


def test_corrections_stay_with_their_author_and_company(client):
    model = make_model(client)["info"]["id"]
    user, worker = working_user(client, model)
    doc = corrected_pdf(worker, model)
    correction = worker.post(f"/api/documents/{doc}/correction", json={}).json()["id"]
    colleague = add_user(client, "colleague@example.test")
    client.put(f"/api/people/{colleague}/models/{model}")
    other, _ = log_in("colleague@example.test")
    other.post("/api/auth/model", json={"model_id": model})
    company = visitor()
    sign_up(company, "other@example.test")
    for person in (other, company):
        assert person.get("/api/corrections").json() == []
        for path in ("", "/changes", "/corrected/0.png"):
            assert person.get(f"/api/corrections/{correction}{path}").status_code == 404
    assert company.post(f"/api/corrections/{correction}/approve", json={}).status_code == 404
    client.delete(f"/api/people/{user}")
    assert client.get(f"/api/corrections/{correction}").json()["author"] == "Worker"
    client.delete(f"/api/models/{model}")
    assert client.post(f"/api/corrections/{correction}/approve", json={}).status_code == 404
    assert client.post(f"/api/corrections/{correction}/reject", json={}).status_code == 200


@on_sqlite_only
def test_accounts_from_before_become_administrators(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    db = sqlite3.connect(tmp_path / "accounts.db")
    db.executescript("""
        CREATE TABLE organisations (number INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, name TEXT NOT NULL, created TEXT NOT NULL);
        CREATE TABLE users (id TEXT PRIMARY KEY, organisation_id TEXT NOT NULL REFERENCES organisations(id), email TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL, password_hash TEXT NOT NULL, failed_logins INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0, created TEXT NOT NULL);
        CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires REAL NOT NULL);""")
    db.execute("INSERT INTO organisations (id, name, created) VALUES ('o', 'Old', '')")
    db.execute("INSERT INTO users (id, organisation_id, email, full_name, password_hash, created) VALUES ('u', 'o', 'old@example.test', 'Old', ?, '')",
               (accounts._hash_password(PASSWORD),))
    db.commit()
    db.close()
    person, r = log_in("old@example.test")
    assert r.status_code == 200 and r.json()["user"]["role"] == "admin"
    add_user(person)
    assert {p["email"]: p["role"] for p in person.get("/api/people").json()} == {"old@example.test": "admin", EMAIL: "user"}


@pytest.mark.parametrize("body", [{"note": "x" * 1001}, {"note": None}])
def test_note_is_checked(client, body):
    model = empty_model()
    _, worker = working_user(client, model)
    doc = worker.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    assert worker.post(f"/api/documents/{doc}/correction", json=body).status_code == 422

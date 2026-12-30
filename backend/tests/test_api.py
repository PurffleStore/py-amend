from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import store
from tests.conftest import on_postgres

SAMPLES = Path("samples")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    signed_in = visitor()
    sign_up(signed_in, "owner@example.test")
    return signed_in


def visitor():
    from app.server import app
    return TestClient(app, raise_server_exceptions=False)


PASSWORD = "only-for-tests"


def sign_up(client, email):
    r = client.post("/api/auth/signup", json={"company_name": "Test company", "full_name": "Test Person", "email": email, "password": PASSWORD})
    assert r.status_code == 201, r.text


def pdf(name):
    return name, (SAMPLES / name).read_bytes(), "application/pdf"


def make_model(client):
    r = client.post("/api/models", data={"name": "Lesson"}, files=[("originals", pdf("01_original_solar_system.pdf")), ("processed", pdf("02_processed_solar_system.pdf"))])
    assert r.status_code == 200, r.text
    return r.json()


def test_train_then_apply(client):
    m = make_model(client)
    titles = {c["title"] for c in m["pairs"][0]["changes"] if c["status"] == "learned"}
    assert {"Font size changed", "Text colour changed"} <= titles
    doc = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()
    plan = client.get(f"/api/documents/{doc['id']}/plan/{m['info']['id']}").json()
    assert len(plan["questions"]) == 3
    texts = {q["key"]: "Water moves in a circle." for q in plan["questions"]}
    done = client.post(f"/api/documents/{doc['id']}/apply/{m['info']['id']}", json={"texts": texts}).json()
    assert done["info"]["version"] == 1
    labels = [e["label"] for e in client.get(f"/api/documents/{doc['id']}").json()["elements"]]
    assert "“KEY IDEA”" in labels and labels.count("“Water moves in a circle.”") == 3
    assert client.get(f"/api/documents/{doc['id']}/download").content[:4] == b"%PDF"
    assert client.get(f"/api/documents/{doc['id']}/v1/0.png").status_code == 200


def test_switching_a_rule_off_and_choosing_another_reading(client):
    m = make_model(client)
    rule = next(r for r in m["rules"] if r["alternatives"])
    url = f"/api/models/{m['info']['id']}/rules/{rule['id']}"
    assert not next(r for r in client.patch(url, json={"enabled": False}).json()["rules"] if r["id"] == rule["id"])["enabled"]
    assert next(r for r in client.patch(url, json={"alternative": 0}).json()["rules"] if r["id"] == rule["id"])["what"] == rule["alternatives"][0]["what"]
    assert client.patch(url, json={"alternative": 99}).status_code == 422


def test_manual_tools(client):
    doc = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    url = f"/api/documents/{doc}"
    get = lambda: client.get(url).json()
    title = next(e for e in get()["elements"] if "Water Cycle" in e["label"])
    assert client.post(url + "/edit", json={"element": title["id"], "changes": {"color": "#ff0000", "font": "Georgia", "text": "Rain"}}).status_code == 200
    fields = {f["name"]: f["value"] for f in next(e for e in get()["elements"] if e["label"] == "“Rain”")["fields"]}
    assert (fields["color"], fields["font"]) == ("#ff0000", "Georgia")
    kinds = {"text": {"text": "Hello"}, "box": {"fill": "#00ff00"}, "line": {}, "link": {"target": "https://example.org"}, "field": {}, "highlight": {}}
    for kind, options in kinds.items():
        import json
        r = client.post(url + "/insert", data={"page": 0, "kind": kind, "options": json.dumps({"left": 80, "top": 500} | options)})
        assert r.status_code == 200, (kind, r.text)
    found = {e["kind"] for e in get()["elements"]}
    assert {"link", "field", "annotation", "shape"} <= found
    page = next(e for e in get()["elements"] if e["kind"] == "page")
    assert client.post(url + "/edit", json={"element": page["id"], "changes": {"background": "#ffffee", "rotation": 90}}).status_code == 200
    assert client.post(url + "/pages", data={"order": "1,1"}).status_code == 200
    assert len(get()["sizes"]) == 2
    client.post(url + "/undo")
    assert len(get()["sizes"]) == 1


def test_bad_input(client):
    assert client.post("/api/documents", files={"file": ("x.pdf", b"not a pdf", "application/pdf")}).status_code == 422
    assert client.get("/api/models/..%2F..%2Fx").status_code == 404          # encoded: the client itself would shorten "../"
    assert client.get("/api/models/" + "0" * 32).status_code == 404
    doc = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    assert client.post(f"/api/documents/{doc}/edit", json={"element": 2, "changes": {"color": "red; x"}}).status_code == 422
    assert client.post(f"/api/documents/{doc}/undo", headers={"origin": "https://evil.example"}).status_code == 403
    r = client.post(f"/api/documents/{doc}/insert", data={"page": 0, "kind": "link", "options": '{"target":"javascript:alert(1)"}'})
    assert r.status_code == 422 and r.json()["error"]["message"]


def test_picture_tools_and_appending_a_pdf(client):
    import json

    import numpy
    import pymupdf
    doc = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    url = f"/api/documents/{doc}"
    get = lambda: client.get(url).json()
    before = {e["id"] for e in get()["elements"] if e["kind"] == "image"}
    red = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 50))
    red.set_rect(red.irect, (255, 0, 0))
    r = client.post(url + "/insert", data={"page": 0, "kind": "image", "options": json.dumps({"left": 100, "top": 600, "width": 100})},
                    files={"picture": ("red.png", red.tobytes("png"), "image/png")})
    assert r.status_code == 200, r.text

    def added():
        images = [e for e in get()["elements"] if e["kind"] == "image"]
        assert len(images) == len(before) + 1
        return min(images, key=lambda e: abs(e["box"][0] - 100) + abs(e["box"][1] - 600))

    def middle():
        with pymupdf.open(stream=client.get(url + "/download").content) as out:
            x0, y0, x1, y1 = added()["box"]
            return numpy.array(out[0].get_pixmap().pixel(int((x0 + x1) / 2), int((y0 + y1) / 2)))

    assert numpy.allclose(added()["box"], [100, 600, 200, 650], atol=1)
    assert numpy.allclose(middle(), [255, 0, 0], atol=6)
    r = client.post(url + "/edit", json={"element": added()["id"], "changes": {"crop_left": 20, "crop_right": 30}, "action": "crop"})
    assert r.status_code == 200, r.text
    box = added()["box"]
    assert abs(box[2] - box[0] - 50) < 1 and abs(box[3] - box[1] - 50) < 1
    r = client.post(url + "/edit", json={"element": added()["id"], "changes": {}, "action": "greyscale"})
    assert r.status_code == 200, r.text
    assert numpy.ptp(middle()) <= 3
    r = client.post(url + "/pages", files={"append": pdf("01_original_solar_system.pdf")})
    assert r.status_code == 200, r.text
    with pymupdf.open(SAMPLES / "01_original_solar_system.pdf") as other:
        assert len(get()["sizes"]) == 1 + len(other)


def test_training_on_changed_rotated_text(client):
    """Found on a real textbook: the result could not be stored when the rotation of a text had changed."""
    import pymupdf

    def lesson(size, turn):
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((60, 60), "Ordinary text of the page, long enough to count as the main text here", fontsize=11)
            page.insert_text((40, 400), "Margin label", fontsize=size, rotate=turn)
            return doc.tobytes()

    r = client.post("/api/models", data={"name": "Rotated"}, files=[("originals", ("a.pdf", lesson(12, 90), "application/pdf")),
                                                                    ("processed", ("b.pdf", lesson(18, 270), "application/pdf"))])
    assert r.status_code == 200, r.text
    assert {"Font size changed", "Rotation changed"} <= {c["title"] for c in r.json()["pairs"][0]["changes"]}


def test_every_tool_changes_the_pdf(client):
    import json
    with open("samples/01_original_solar_system.pdf", "rb") as f:
        doc = client.post("/api/documents", files={"file": ("a.pdf", f, "application/pdf")}).json()["id"]
    area = {"left": 60, "top": 100, "width": 200, "height": 60}
    tools = {"field": area | {"size": 14, "color": "#112233", "fill": "#ffffcc", "stroke": "#ff0000", "align": "center", "limit": 3}, "button": area | {"page": 1}, "enlarge": area,
             "numbers": {}, "watermark": {"text": "Draft"}, "blank": {}, "bookmarks": {"text": "1 Start"}}
    for kind, options in tools.items():
        answer = client.post(f"/api/documents/{doc}/insert", data={"page": 0, "kind": kind, "options": json.dumps(options)})
        assert answer.status_code == 200, (kind, answer.text)
    import pymupdf
    with pymupdf.open(stream=client.get(f"/api/documents/{doc}/download").content) as result:
        box = next(w for w in result[0].widgets() if w.field_type_string == "Text")
        assert (box.text_fontsize, box.text_maxlen) == (14, 3)
        assert {w.field_name for p in result for w in p.widgets()} >= {"Button", "Clickable area", "Close"}
        assert result.get_toc() == [[1, "Start", 1]] and "Draft" in result[0].get_text()
        assert len(result) >= 3
    wrong = client.post(f"/api/documents/{doc}/insert", data={"page": 0, "kind": "button", "options": json.dumps(area | {"page": 99})})
    assert wrong.status_code in (400, 422)


def test_correcting_a_processed_pdf_leaves_other_text_alone(client):
    """A second round of edits used to reuse the first round's font names, so other text changed its font."""
    import pymupdf
    model = make_model(client)["info"]["id"]
    doc = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    url = f"/api/documents/{doc}"
    plan = client.get(f"{url}/plan/{model}").json()
    assert client.post(f"{url}/apply/{model}", json={"texts": {q["key"]: "Key text." for q in plan["questions"]}}).status_code == 200

    def fonts():
        with pymupdf.open(stream=client.get(url + "/download").content) as out:
            return sorted((s["text"], s["font"], round(s["bbox"][2] - s["bbox"][0])) for page in out for b in page.get_text("dict")["blocks"]
                          for line in b.get("lines", []) for s in line["spans"] if s["text"].strip())

    before = fonts()
    count = sum(e["kind"] == "text" for e in client.get(url).json()["elements"])
    assert count > 5
    for n in range(count):
        element = [e for e in client.get(url).json()["elements"] if e["kind"] == "text"][n]
        left = next(f["value"] for f in element["fields"] if f["name"] == "left")
        r = client.post(url + "/edit", json={"element": element["id"], "changes": {"left": left + 3}})
        assert r.status_code == 200, r.text
        assert fonts() == before, element["label"]
        client.post(url + "/undo")


def test_resource_names_already_on_the_page_are_kept():
    import pymupdf

    from engine.fonts import add_resource
    with pymupdf.open() as doc:
        page = doc.new_page()
        first, second = doc.get_new_xref(), doc.get_new_xref()
        for xref in (first, second):
            doc.update_object(xref, "<<>>")
        assert add_resource(doc, page, "XObject", "LI5", f"{first} 0 R") == "LI5"
        assert add_resource(doc, page, "XObject", "LI5", f"{first} 0 R") == "LI5"
        other = add_resource(doc, page, "XObject", "LI5", f"{second} 0 R")
        assert other != "LI5"
        assert doc.xref_get_key(page.xref, "Resources/XObject/LI5")[1] == f"{first} 0 R"
        assert doc.xref_get_key(page.xref, f"Resources/XObject/{other}")[1] == f"{second} 0 R"
        half = "<</Type/ExtGState/ca 0.50/CA 0.50>>"
        assert add_resource(doc, page, "ExtGState", "LG50", half) == add_resource(doc, page, "ExtGState", "LG50", half) == "LG50"


def test_copied_pages_are_pages_of_their_own(client):
    """Strict readers refuse a file that lists the same page object twice."""
    import json
    import re

    import pymupdf
    doc = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    url = f"/api/documents/{doc}"
    area = {"left": 80, "top": 600, "width": 200, "height": 40}
    for kind, options in (("blank", {}), ("field", area), ("button", area | {"top": 660, "page": 2})):
        r = client.post(url + "/insert", data={"page": 0, "kind": kind, "options": json.dumps(options)})
        assert r.status_code == 200, (kind, r.text)
    # a field written by another program is one object: field and place on the page together
    with pymupdf.open(stream=client.get(url + "/download").content) as foreign:
        page, widget = foreign[0], pymupdf.Widget()
        widget.field_type, widget.field_name, widget.rect = pymupdf.PDF_WIDGET_TYPE_TEXT, "foreign", pymupdf.Rect(80, 720, 280, 750)
        page.add_widget(widget)
        doc = client.post("/api/documents", files={"file": ("f.pdf", foreign.tobytes(), "application/pdf")}).json()["id"]
    url = f"/api/documents/{doc}"
    assert client.post(url + "/pages", data={"order": "1,2,1,1"}).status_code == 200
    with pymupdf.open(stream=client.get(url + "/download").content) as out:
        assert len({page.xref for page in out}) == len(out) == 4
        assert out[0].get_text() == out[2].get_text() == out[3].get_text() != out[1].get_text()
        look = [out[n].get_pixmap().samples for n in (0, 2, 3)]
        assert look[0] == look[1] == look[2]
        numbers = lambda text: [int(n) for n in re.findall(r"(\d+) 0 R", text)]
        places = {n: [w.xref for w in out[n].widgets()] for n in (0, 2, 3)}
        assert len(places[0]) >= 3 and len({x for xs in places.values() for x in xs}) == 3 * len(places[0])
        for n, xrefs in places.items():
            for xref in xrefs:
                assert " null" not in out.xref_object(xref, compressed=True)      # some readers then show no field
                parent = numbers(out.xref_get_key(xref, "Parent")[1])[0]
                assert xref in numbers(out.xref_get_key(parent, "Kids")[1])
                assert numbers(out.xref_get_key(xref, "P")[1]) == [out[n].xref]
        assert len({w.field_name for w in out[0].widgets()}) == len(places[0])
        # what is typed on one page shows on its copies, as on enlarged pages
        first = next(w for w in out[0].widgets() if w.field_name == "foreign")
        assert out.xref_get_key(first.xref, "T")[0] == "null"
        form = numbers(out.xref_get_key(out.pdf_catalog(), "AcroForm")[1])
        fields = numbers(out.xref_get_key(form[0], "Fields")[1] if form else out.xref_get_key(out.pdf_catalog(), "AcroForm/Fields")[1])
        assert len(fields) == len(set(fields)) and first.xref not in fields


def test_copied_page_keeps_what_it_inherits():
    """Size, fonts and rotation may be stored with a group of pages instead of with the page."""
    import pymupdf

    from engine.pages import arrange_pages
    with pymupdf.open() as doc:
        for word in ("one", "two"):
            doc.new_page(width=300, height=400).insert_text((40, 60), word)
        root = int(doc.xref_get_key(doc.pdf_catalog(), "Pages")[1].split()[0])
        group = doc.get_new_xref()
        first = doc[0].xref
        resources = doc.xref_get_key(first, "Resources")[1]
        doc.update_object(group, f"<</Type/Pages/Parent {root} 0 R/Count 1/Kids[{first} 0 R]/MediaBox[0 0 300 400]/Resources {resources}>>")
        for key, value in (("Resources", "null"), ("MediaBox", "null"), ("Parent", f"{group} 0 R")):
            doc.xref_set_key(first, key, value)
        doc.xref_set_key(root, "Kids", f"[{group} 0 R {doc[1].xref} 0 R]")
        source = doc.tobytes()
    with pymupdf.open(stream=source) as doc:
        look = doc[0].get_pixmap().samples
        arrange_pages(doc, [1, 0, 0])
        with pymupdf.open(stream=doc.tobytes(garbage=3)) as out:
            assert [p.get_text().strip() for p in out] == ["two", "one", "one"]
            assert out[1].get_pixmap().samples == out[2].get_pixmap().samples == look


def test_nothing_is_reachable_without_signing_in(client):
    """Asked from the list of routes, so an address added later is covered too."""
    from fastapi.routing import APIRoute

    from app.server import admin, api
    addresses = [(method, route.path) for route in (*api.routes, *admin.routes) if isinstance(route, APIRoute) for method in route.methods]
    assert len(addresses) >= 35
    doc = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    for method, path in addresses:
        path = path.replace("{document_id}", doc).replace("{model_id}", "0" * 32).replace("{side}", "original")
        for name in ("page", "version", "pair"):
            path = path.replace("{%s}" % name, "0")
        r = visitor().request(method, path.replace("{rule_id}", "x"))
        assert r.status_code in (401, 422), (method, path, r.status_code)      # 422: refused before anything is read
        assert "%PDF" not in r.text and "water" not in r.text
        if method == "GET":
            assert r.status_code == 401, path
    assert visitor().get("/").status_code == 200                               # the front page stays open


def test_companies_do_not_see_each_other(client):
    model = make_model(client)["info"]["id"]
    doc = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    other = visitor()
    sign_up(other, "other@example.test")
    assert other.get("/api/models").json() == [] and len(client.get("/api/models").json()) == 1
    own = other.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    for path in (f"/api/models/{model}", f"/api/documents/{doc}", f"/api/documents/{doc}/download", f"/api/documents/{doc}/v0/0.png",
                 f"/api/models/{model}/pairs/0/original/0.png", f"/api/documents/{own}/plan/{model}"):
        assert other.get(path).status_code == 404, path
    assert other.delete(f"/api/models/{model}").status_code == 404
    assert other.post(f"/api/documents/{doc}/undo").status_code == 404
    assert client.get(f"/api/models/{model}").status_code == 200


def test_earlier_models_belong_to_the_first_company(client):
    model = make_model(client)["info"]["id"]
    info = store.DATA / "models" / model / "info.json"
    store.write(info, {k: v for k, v in store.read(info).items() if k != "organisation"})
    other = visitor()
    sign_up(other, "other@example.test")
    assert [m["id"] for m in client.get("/api/models").json()] == [model]
    assert other.get("/api/models").json() == [] and other.get(f"/api/models/{model}").status_code == 404


def test_signing_in_and_out(client, monkeypatch):
    from app import accounts
    me = client.get("/api/auth/me").json()
    assert (me["user"]["email"], me["organisation"]["name"]) == ("owner@example.test", "Test company")
    with accounts.database() as db:
        stored = str([tuple(row.values() if isinstance(row, dict) else row) for table in ("users", "sessions") for row in db.execute(f"SELECT * FROM {table}")]).encode()
    if not on_postgres():
        stored += (store.DATA / "accounts.db").read_bytes()
    assert PASSWORD.encode() not in stored and client.cookies["formera_session"].encode() not in stored
    token = client.cookies["formera_session"]
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401
    assert visitor().get("/api/models", headers={"cookie": f"formera_session={token}"}).status_code == 401     # ended on the server too
    login = lambda email, password: client.post("/api/auth/login", json={"email": email, "password": password})
    r = login(" Owner@Example.test ", PASSWORD)
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert login("nobody@example.test", PASSWORD).json() == login("owner@example.test", "wrong").json()         # does not tell which accounts exist
    assert client.get("/api/models").status_code == 200
    later = accounts.time.time() + accounts.SESSION_SECONDS + 1
    monkeypatch.setattr(accounts.time, "time", lambda: later)
    assert client.get("/api/models").status_code == 401                         # expired


def test_too_many_wrong_passwords_lock_the_account(client, monkeypatch):
    from app import accounts
    login = lambda password: visitor().post("/api/auth/login", json={"email": "owner@example.test", "password": password})
    for _ in range(accounts.MAX_FAILED_LOGINS):
        assert login("wrong").status_code == 401
    assert "Too many" in login(PASSWORD).json()["error"]["message"]
    later = accounts.time.time() + accounts.LOCK_MINUTES * 60 + 1
    monkeypatch.setattr(accounts.time, "time", lambda: later)
    assert login(PASSWORD).status_code == 200


def test_sign_up_checks_and_password_change(client):
    details = {"company_name": "A", "full_name": "B", "email": "new@example.test", "password": PASSWORD}
    post = lambda **change: visitor().post("/api/auth/signup", json=details | change)
    for change in ({"password": "short"}, {"password": "x" * 201}, {"email": "no-address"}, {"company_name": "  "}, {"full_name": ""}):
        r = post(**change)
        assert r.status_code == 422 and r.json()["error"]["message"], change
    assert post(email="OWNER@example.test").status_code == 409
    second = visitor()
    second.post("/api/auth/login", json={"email": "owner@example.test", "password": PASSWORD})
    change = lambda current, new: client.post("/api/auth/password", json={"current_password": current, "new_password": new})
    assert change("wrong", "another-password").status_code == 400
    assert change(PASSWORD, "short").status_code == 422
    assert change(PASSWORD, "another-password").status_code == 200
    assert second.get("/api/auth/me").status_code == 401                        # signed out everywhere
    login = lambda password: client.post("/api/auth/login", json={"email": "owner@example.test", "password": password}).status_code
    assert (login(PASSWORD), login("another-password")) == (401, 200)


def test_training_tells_how_far_it_is(client, monkeypatch):
    from app import training
    idle = {"model": None, "done": 0, "total": 0, "step": ""}
    assert client.get("/api/training").json() == idle
    other, seen, compare = visitor(), [], training.analyse
    sign_up(other, "other@example.test")

    def watched(*files):
        seen.append((client.get("/api/training").json(), other.get("/api/training").json()))
        return compare(*files)
    monkeypatch.setattr(training, "analyse", watched)
    model = make_model(client)["info"]["id"]
    assert seen == [({"model": model, "done": 0, "total": 3, "step": "Comparing sample 1 of 1"}, idle)]      # not shown to other companies
    assert client.get("/api/training").json() == idle
    monkeypatch.setattr(training, "analyse", lambda *_: 1 / 0)
    assert client.post(f"/api/models/{model}/train", json={"text": ""}).status_code == 500
    assert client.get("/api/training").json() == idle                          # also after a failure

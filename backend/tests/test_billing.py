"""Plans, their limits, and the license keys of Gumroad that lift them."""
from datetime import datetime, timedelta, timezone

import pytest

from app import accounts, billing, local_ai, store
from tests.fake_gumroad import PREMIUM_KEY, PRO_KEY, PRODUCT, FakeGumroad, purchase
from tests.test_api import PASSWORD, client, make_model, pdf, sign_up, visitor  # noqa: F401
from tests.test_people import empty_model, working_user


@pytest.fixture
def gumroad(monkeypatch):
    fake = FakeGumroad()
    monkeypatch.setenv("GUMROAD_API_BASE", fake.address)
    monkeypatch.setenv("GUMROAD_PRODUCT_ID", PRODUCT)
    monkeypatch.setenv("GUMROAD_PRODUCT_URL", "https://seller.example.test/l/amend/")
    monkeypatch.delenv("BILLING_ENFORCE")
    yield fake
    fake.stop()


def organisation(person):
    return person.get("/api/auth/me").json()["organisation"]["id"]


def activate(person, key=PRO_KEY):
    return person.post("/api/billing/license", json={"license_key": key})


def make_old(hours=13, field="checked"):
    with accounts.database() as db:
        db.execute(f"UPDATE subscriptions SET {field} = ?", ((datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds"),))


def test_buying_and_activating_a_plan(client, gumroad):  # noqa: F811
    before = client.get("/api/billing").json()
    assert before["plan"] == "free" and before["subscription"] is None and before["is_enforced"]
    assert before["checkout"]["premium"] == "https://seller.example.test/l/amend?variant=Premium&monthly=true&wanted=true&email=owner%40example.test"
    after = activate(client, f"  {PRO_KEY} ").json()
    assert after["plan"] == "pro" and after["subscription"]["is_paying"] and after["subscription"]["is_test"]
    assert PRO_KEY not in str(after) and after["subscription"]["key"].endswith("CCCCCCCC")
    assert gumroad.asked[-1] == {"product_id": PRODUCT, "license_key": PRO_KEY, "increment_uses_count": "false"}
    gumroad.sold[PRO_KEY] = purchase("Premium")                                   # moved to another tier on Gumroad: the key stays
    assert client.post("/api/billing/check").json()["plan"] == "premium"
    assert client.delete("/api/billing/license").json()["plan"] == "free"
    assert activate(client, PREMIUM_KEY).json()["plan"] == "premium"


def test_keys_that_activate_nothing(client, gumroad):  # noqa: F811
    assert activate(client, "x y").status_code == 422 and not gumroad.asked
    assert activate(client, "99999999-UNKNOWN").status_code == 422
    activate(client)
    for state in ({"refunded": True}, {"chargebacked": True}, {"disputed": True}, {"subscription_ended_at": "2026-12-01"}, {"subscription_failed_at": "2026-12-01"}):
        gumroad.sold[PREMIUM_KEY] = purchase("Premium", **state)
        assert activate(client, PREMIUM_KEY).status_code == 409, state
    gumroad.sold[PREMIUM_KEY] = purchase("Premium", product_id="another-product")
    assert activate(client, PREMIUM_KEY).status_code == 422
    gumroad.is_broken = True
    assert activate(client, PREMIUM_KEY).status_code == 502
    assert client.get("/api/billing").json()["plan"] == "pro"                     # none of them replaced the working key
    gumroad.is_broken = False
    other = visitor()
    sign_up(other, "other@example.test")
    assert activate(other).status_code == 409 and other.get("/api/billing").json()["plan"] == "free"
    client.delete("/api/billing/license")
    assert activate(other).json()["plan"] == "pro"                                # free again after it was removed


def test_a_subscription_is_followed(client, gumroad):  # noqa: F811
    activate(client)
    asked = len(gumroad.asked)
    client.get("/api/billing")
    assert len(gumroad.asked) == asked                                            # not asked again so soon
    gumroad.sold[PRO_KEY] = purchase("Pro", subscription_cancelled_at="2026-12-28")
    make_old()
    now = client.get("/api/billing").json()
    assert now["plan"] == "pro" and now["subscription"]["status"] == "cancelled"  # paid until the period ends
    gumroad.is_broken = True
    make_old()
    for _ in range(3):
        now = client.get("/api/billing").json()
    assert now["plan"] == "pro" and "could not be reached" in now["subscription"]["problem"] or "unexpected" in now["subscription"]["problem"]
    assert len(gumroad.asked) == asked + 2                                        # tried once, not at every request
    gumroad.is_broken = False
    gumroad.sold[PRO_KEY] = purchase("Pro", refunded=True)
    make_old(field="tried")
    assert client.get("/api/billing").json()["plan"] == "free"
    del gumroad.sold[PRO_KEY]
    assert client.post("/api/billing/check").json()["subscription"]["status"] == "invalid"


def test_limits_follow_the_plan(client, gumroad, monkeypatch):  # noqa: F811
    small = billing.PLANS["free"] | {"pdfs": 1, "samples": 1}
    monkeypatch.setitem(billing.PLANS, "free", small)
    pair = [("originals", pdf("01_original_solar_system.pdf")), ("processed", pdf("02_processed_solar_system.pdf"))]
    model = make_model(client)["info"]["id"]
    again = lambda: client.post("/api/models", data={"name": "Second"}, files=pair)
    refused = again()
    assert refused.status_code == 402 and refused.json()["error"]["message"] == "The Free plan includes 1 model. A larger plan allows more."
    assert len(client.get("/api/models").json()) == 1
    assert client.post(f"/api/models/{model}/pairs", files=pair).status_code == 402
    assert client.post(f"/api/models/{model}/train", json={"text": ""}).status_code == 200                   # the same samples again is no extra
    new = lambda: client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    first, second = new(), new()
    process = lambda doc: client.post(f"/api/documents/{doc}/apply/{model}", json={}).status_code
    with monkeypatch.context() as broken:
        broken.setattr(billing, "log", billing.log)
        broken.setattr("app.training.execute", lambda *_: 1 / 0)
        assert process(first) == 500 and client.get("/api/billing").json()["used"]["pdfs"] == 0             # a failure costs nothing
    assert process(first) == 200 and process(first) == 200                        # the same PDF counts once
    assert process(second) == 402 and client.get(f"/api/documents/{second}/plan/{model}").status_code == 402
    assert client.get(f"/api/documents/{first}/plan/{model}").status_code == 200
    person = lambda n: client.post("/api/people", json={"full_name": "x", "email": f"p{n}@example.test", "password": PASSWORD}).status_code
    assert person(1) == 201 and person(2) == 402
    monkeypatch.setitem(small, "pages", 0)
    assert client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).status_code == 402
    assert activate(client).json()["used"] == {"models": 1, "pdfs": 1, "people": 2}
    assert process(second) == 200 and person(2) == 201 and new() and again().status_code == 200
    client.delete("/api/billing/license")
    assert client.get("/api/models").status_code == 200 and process(first) == 200 and process(new_doc := second) == 200 and new_doc      # what was made stays usable


def test_the_ai_of_the_chat_needs_a_plan(client, gumroad, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(local_ai, "_chat", lambda *a: calls.append(a) or "It is about water.")
    doc = client.post("/api/documents", files={"file": pdf("03_new_water_cycle.pdf")}).json()["id"]
    say = lambda text: client.post(f"/api/documents/{doc}/chat", json={"text": text}).json()
    assert "plan does not include" in say("what is this page about?")["message"] and "plan does not include" in say("sing a song")["message"] and not calls
    assert say("make the title bold")["applied"]
    activate(client)
    assert "about water" in say("what is this page about?")["message"] and calls


@pytest.mark.parametrize("setting", [None, "", "true"])
def test_free_limits_apply_before_payment_is_set_up(client, monkeypatch, setting):  # noqa: F811
    monkeypatch.delenv("BILLING_ENFORCE") if setting is None else monkeypatch.setenv("BILLING_ENFORCE", setting)
    now = client.get("/api/billing").json()
    assert now["is_enforced"] and not now["is_set_up"] and now["plan"] == "free" and now["checkout"] == {}
    assert activate(client).status_code == 503
    company, free = organisation(client), billing.PLANS["free"]
    billing.check_model(company, free["samples"])                                 # the last allowed value of each limit, then one more
    billing.check_pages(company, free["pages"])
    for n in range(free["pdfs"]):
        assert billing.count_pdf(company, f"pdf{n}")
    empty_model(organisation=company)
    person = lambda n: client.post("/api/people", json={"full_name": "x", "email": f"p{n}@example.test", "password": PASSWORD}).status_code
    assert person(1) == 201 and person(2) == 402
    for beyond in (lambda: billing.check_model(company, 1), lambda: billing.check_samples(company, free["samples"] + 1),
                   lambda: billing.check_pages(company, free["pages"] + 1), lambda: billing.count_pdf(company, "one more")):
        with pytest.raises(accounts.AccountError) as refused:
            beyond()
        assert refused.value.status == 402
    assert not billing.may_ask_ai(company)


def test_limits_can_be_switched_off_on_purpose(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("BILLING_ENFORCE", "false")
    assert client.get("/api/billing").json()["is_enforced"] is False
    empty_model(organisation=organisation(client))
    billing.check_model(organisation(client), 50)
    assert billing.may_ask_ai(organisation(client))


def test_who_sees_what(client, gumroad):  # noqa: F811
    assert [p["id"] for p in visitor().get("/api/plans").json()] == ["free", "pro", "premium"]
    assert visitor().get("/api/billing").status_code == 401
    _, worker = working_user(client, empty_model(organisation=organisation(client)))
    assert worker.get("/api/billing").status_code == 403 and activate(worker).status_code == 403


def test_settings_file(tmp_path, monkeypatch):
    from app import _read_settings
    path = tmp_path / ".env"
    path.write_text("# note\nPATTERN_TEST_A = one \nPATTERN_TEST_B=\"two=2\"\n#PATTERN_TEST_C=x\n", "utf-8")
    monkeypatch.setenv("PATTERN_TEST_A", "kept")
    monkeypatch.setenv("PATTERN_TEST_B", "")
    monkeypatch.delenv("PATTERN_TEST_B")
    _read_settings(path)
    import os
    assert (os.environ["PATTERN_TEST_A"], os.environ["PATTERN_TEST_B"]) == ("kept", "two=2") and "PATTERN_TEST_C" not in os.environ
    assert store

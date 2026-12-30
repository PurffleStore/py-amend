"""Plans, and the Gumroad membership that pays for them.

A company buys a tier of one Gumroad membership and activates it here with the license key from its receipt. Every key is
checked with Gumroad's license API (no access token needed) and checked again regularly, so refunds, failed renewals and ended
subscriptions are noticed. No card data ever comes near this application.
"""
import logging
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx

from app import accounts, settings, store
from app.accounts import DEVELOPER, AccountError
from app.db import IntegrityError, database

FREE, PRO, PREMIUM = "free", "pro", "premium"
# None: no limit. The prices are only shown here; what is charged is set on Gumroad, so keep them the same.
PLANS = {
    FREE: {"name": "Free", "price": 0, "for": "To try it with your own PDFs", "models": 1, "samples": 3, "pdfs": 10, "pages": 30, "people": 2, "ai_chat": False},
    PRO: {"name": "Pro", "price": 19, "for": "For a team that finishes PDFs every week", "models": 10, "samples": 15, "pdfs": 300, "pages": 200, "people": 10, "ai_chat": True},
    PREMIUM: {"name": "Premium", "price": 49, "for": "For publishers with many titles and people", "models": None, "samples": None, "pdfs": None, "pages": None, "people": None, "ai_chat": True},
}
PAYING = ("active", "cancelled")              # cancelled: paid until Gumroad reports the end
CHECK_AGAIN = timedelta(hours=12)
RETRY = timedelta(minutes=15)                 # after Gumroad could not be reached
LIBRARY = "https://app.gumroad.com/library"
KEY = re.compile(r"^[A-Za-z0-9-]{8,100}$")
TIMEOUT = httpx.Timeout(10.0)
log = logging.getLogger("patterns")
_counting = threading.Lock()


class Unreachable(Exception):
    """Gumroad gave no usable answer; the last known state stays."""


def _setting(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def product_id() -> str:
    return _setting("GUMROAD_PRODUCT_ID")


def is_set_up() -> bool:
    return bool(product_id() and _setting("GUMROAD_PRODUCT_URL"))


def is_enforced(role: str | None = None) -> bool:
    """Limits apply unless they are switched off on purpose; a missing payment set-up must not give everything away.
    They never apply to the developer. Without a role the answer is the one for customers."""
    return role != DEVELOPER and _setting("BILLING_ENFORCE", "true").lower() != "false"


def plans() -> list[dict]:
    def price(key: str, usual: int) -> float:
        try:
            return float(_setting(f"{key.upper()}_PRICE_USD") or usual)
        except ValueError:
            return usual
    return [{"id": key} | plan | {"price": price(key, plan["price"]) if key != FREE else 0} for key, plan in PLANS.items()]


# --- Gumroad

def _status(purchase: dict) -> str:
    if purchase.get("refunded") or purchase.get("chargebacked") or (purchase.get("disputed") and not purchase.get("dispute_won")):
        return "revoked"
    if purchase.get("subscription_ended_at"):
        return "ended"
    if purchase.get("subscription_failed_at"):
        return "past_due"
    return "cancelled" if purchase.get("subscription_cancelled_at") else "active"


def _tier(purchase: dict) -> str:
    """Gumroad names the bought tier in "variants", for example "(Premium)"."""
    bought = str(purchase.get("variants") or "").lower()
    for key in (PREMIUM, PRO):
        if re.search(rf"\b{PLANS[key]['name'].lower()}\b", bought):
            return key
    log.warning("Gumroad tier %r is not known; treated as %s", bought, PRO)
    return PRO


def _verify(key: str) -> dict | None:
    """The purchase behind a license key; None when Gumroad does not know the key for this product."""
    url = _setting("GUMROAD_API_BASE", "https://api.gumroad.com/v2").rstrip("/") + "/licenses/verify"
    try:
        answer = httpx.post(url, data={"product_id": product_id(), "license_key": key, "increment_uses_count": "false"}, timeout=TIMEOUT)
        body = answer.json()
    except (httpx.HTTPError, ValueError) as error:
        raise Unreachable("Gumroad could not be reached.") from error
    if answer.status_code == 404 and isinstance(body, dict) and body.get("success") is False:
        return None
    purchase = body.get("purchase") if answer.status_code == 200 and isinstance(body, dict) and body.get("success") else None
    if not isinstance(purchase, dict):
        raise Unreachable("Gumroad gave an unexpected answer.")
    return purchase if purchase.get("product_id", product_id()) == product_id() else None


def _facts(purchase: dict) -> dict:
    return {"plan": _tier(purchase), "status": _status(purchase), "email": purchase.get("email") or "", "recurrence": purchase.get("recurrence") or "",
            "is_test": int(bool(purchase.get("test"))), "purchased": purchase.get("sale_timestamp") or purchase.get("created_at") or "", "checked": store.now(), "tried": store.now(), "problem": ""}


# --- The subscription of a company

def _stored(organisation_id: str) -> dict | None:
    with database() as db:
        found = db.execute("SELECT * FROM subscriptions WHERE organisation_id = ?", (organisation_id,)).fetchone()
    return dict(found) if found else None


def _change(row: dict, facts: dict) -> dict:
    with database() as db:
        # Only the key that was checked: it may have been replaced or removed meanwhile.
        db.execute(f"UPDATE subscriptions SET {', '.join(f'{k} = ?' for k in facts)} WHERE organisation_id = ? AND license_key = ?",
                   (*facts.values(), row["organisation_id"], row["license_key"]))
    return _stored(row["organisation_id"])


def _check(row: dict) -> dict | None:
    try:
        purchase = _verify(row["license_key"])
    except Unreachable as error:
        return _change(row, {"tried": store.now(), "problem": str(error)})
    if purchase is None:
        return _change(row, {"status": "invalid", "checked": store.now(), "tried": store.now(), "problem": ""})
    return _change(row, _facts(purchase))


def _current(organisation_id: str) -> dict | None:
    """The subscription, asked again at Gumroad when the last answer is old."""
    row = _stored(organisation_id)
    if not row or not product_id():
        return row
    age = lambda moment: datetime.now(timezone.utc) - datetime.fromisoformat(row[moment])
    return _check(row) if age("checked") > CHECK_AGAIN and (not row["problem"] or age("tried") > RETRY) else row


def _plan_of(row: dict | None) -> str:
    return row["plan"] if row and row["status"] in PAYING else FREE


def activate(caller: dict, key: str) -> None:
    key = key.strip()
    if not is_set_up():
        raise AccountError(503, "not_set_up", "Payment is not set up on this server yet.")
    if not KEY.match(key):
        raise AccountError(422, "invalid_key", "That does not look like a Gumroad license key.")
    in_use = AccountError(409, "key_in_use", "This license key is already used by another company.")
    with database() as db:
        if db.execute("SELECT 1 FROM subscriptions WHERE license_key = ? AND organisation_id <> ?", (key, caller["organisation_id"])).fetchone():
            raise in_use
    try:
        purchase = _verify(key)
    except Unreachable as error:
        raise AccountError(502, "gumroad", f"{error} Try again in a minute.") from error
    if purchase is None:
        raise AccountError(422, "unknown_key", f"Gumroad does not know this license key for {settings.APP_NAME}. Check that you copied all of it.")
    facts = _facts(purchase)
    if facts["status"] not in PAYING:          # checked before storing, so a dead key never replaces a working one
        raise AccountError(409, "not_paid", {"revoked": "This purchase was refunded or charged back", "ended": "This subscription has ended", "past_due": "The last payment of this subscription failed"}[facts["status"]]
                           + ", so it cannot activate a plan.")
    values = {"organisation_id": caller["organisation_id"], "license_key": key} | facts
    try:
        with database() as db:
            db.execute(f"INSERT INTO subscriptions ({', '.join(values)}) VALUES ({', '.join('?' * len(values))}) "
                       f"ON CONFLICT (organisation_id) DO UPDATE SET {', '.join(f'{k} = excluded.{k}' for k in values)}", tuple(values.values()))
    except IntegrityError as error:    # another company was faster
        raise in_use from error


def check_now(organisation_id: str) -> None:
    row = _stored(organisation_id)
    if row and is_set_up():
        _check(row)


def remove(organisation_id: str) -> None:
    """Frees the key, for example for another company. The subscription at Gumroad goes on."""
    with database() as db:
        db.execute("DELETE FROM subscriptions WHERE organisation_id = ?", (organisation_id,))


# --- Limits

def _month() -> str:
    return store.now()[:7]


def _used(organisation_id: str) -> dict:
    with database() as db:
        pdfs = db.execute("SELECT COUNT(*) FROM processed WHERE organisation_id = ? AND created LIKE ?", (organisation_id, f"{_month()}%")).fetchone()[0]
        everyone = db.execute("SELECT COUNT(*) FROM users WHERE organisation_id = ?", (organisation_id,)).fetchone()[0]
    return {"models": sum(accounts.owns(organisation_id, info) for info in store.list_info("models")), "pdfs": pdfs, "people": everyone}


def _allowed(organisation_id: str) -> dict:
    return PLANS[_plan_of(_current(organisation_id))]


def _refuse(plan: dict, what: str) -> None:
    raise AccountError(402, "plan_limit", f"The {plan['name']} plan includes {what}. A larger plan allows more.")


def _number(n: int, thing: str) -> str:
    return f"{n} {thing}{'' if n == 1 else 's'}"


def check_model(organisation_id: str, samples: int, role: str | None = None) -> None:
    """Before a new model with this many samples."""
    if is_enforced(role):
        plan = _allowed(organisation_id)
        if plan["models"] is not None and _used(organisation_id)["models"] >= plan["models"]:
            _refuse(plan, _number(plan["models"], "model"))
        check_samples(organisation_id, samples, role)


def check_samples(organisation_id: str, samples: int, role: str | None = None) -> None:
    if is_enforced(role):
        plan = _allowed(organisation_id)
        if plan["samples"] is not None and samples > plan["samples"]:
            _refuse(plan, f"{_number(plan['samples'], 'sample')} for each model")


def check_person(organisation_id: str, role: str | None = None) -> None:
    if is_enforced(role):
        plan = _allowed(organisation_id)
        if plan["people"] is not None and _used(organisation_id)["people"] >= plan["people"]:
            _refuse(plan, _number(plan["people"], "account"))


def check_pages(organisation_id: str, pages: int, role: str | None = None) -> None:
    if is_enforced(role):
        plan = _allowed(organisation_id)
        if plan["pages"] is not None and pages > plan["pages"]:
            _refuse(plan, f"PDFs of up to {_number(plan['pages'], 'page')}; this one has {pages}")


def may_ask_ai(organisation_id: str, role: str | None = None) -> bool:
    return not is_enforced(role) or _allowed(organisation_id)["ai_chat"]


def count_pdf(organisation_id: str, document_id: str, role: str | None = None, only_check: bool = False) -> bool:
    """Counts a PDF for this month, once however often it is processed. True when it was counted now."""
    plan = _allowed(organisation_id) if is_enforced(role) else None
    with _counting, database() as db:          # two at the same moment must not both take the last place
        if db.execute("SELECT 1 FROM processed WHERE document_id = ?", (document_id,)).fetchone():
            return False
        used = db.execute("SELECT COUNT(*) FROM processed WHERE organisation_id = ? AND created LIKE ?", (organisation_id, f"{_month()}%")).fetchone()[0]
        if plan and plan["pdfs"] is not None and used >= plan["pdfs"]:
            _refuse(plan, f"{_number(plan['pdfs'], 'processed PDF')} a month")
        if not only_check:
            db.execute("INSERT INTO processed (document_id, organisation_id, created) VALUES (?, ?, ?)", (document_id, organisation_id, store.now()))
    return not only_check


def uncount_pdf(document_id: str) -> None:
    """After processing failed."""
    with database() as db:
        db.execute("DELETE FROM processed WHERE document_id = ?", (document_id,))


def overview(caller: dict) -> dict:
    if caller["role"] == DEVELOPER:            # the plans to look at, and nothing that leads to a payment
        return {"is_unlimited": True, "is_set_up": is_set_up(), "is_enforced": is_enforced(), "plan": None, "plans": plans(), "used": _used(caller["organisation_id"]),
                "subscription": None, "manage_url": "", "checkout": {}}
    row = _current(caller["organisation_id"])
    shown = None
    if row:
        shown = {k: row[k] for k in ("plan", "status", "email", "recurrence", "purchased", "checked", "problem")} | {
            "is_paying": row["status"] in PAYING, "is_test": bool(row["is_test"]), "key": "••••••••" + row["license_key"][-8:] if len(row["license_key"]) > 16 else "••••••••"}
    return {"is_unlimited": False, "is_set_up": is_set_up(), "is_enforced": is_enforced(), "plan": _plan_of(row), "plans": plans(), "used": _used(caller["organisation_id"]),
            "subscription": shown, "manage_url": LIBRARY, "checkout": {key: _checkout(caller, key) for key in (PRO, PREMIUM)} if is_set_up() else {}}


def _checkout(caller: dict, plan: str) -> str:
    """Gumroad's payment form with the tier and the buyer's e-mail address filled in."""
    query = urlencode({"variant": PLANS[plan]["name"], "monthly": "true", "wanted": "true", "email": caller["email"]})
    return f"{_setting('GUMROAD_PRODUCT_URL').rstrip('/')}?{query}"

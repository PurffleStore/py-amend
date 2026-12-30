"""Companies, their accounts and sign-in sessions, in the database (app/db.py).

Passwords are stored only as scrypt hashes, session tokens only as SHA-256 hashes.
"""
import base64
import hashlib
import hmac
import re
import secrets
import time
import uuid

from app import store
from app.db import Connection, IntegrityError, database

SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}
SALT_BYTES = 16
TOKEN_BYTES = 32
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 200
MAX_NAME_LENGTH = 120
MAX_EMAIL_LENGTH = 254
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 5
SESSION_SECONDS = 12 * 3600
ADMIN, USER = "admin", "user"
# Whoever runs this application: an administrator without plan limits or payment. Only app.create_admin gives this role; no address of the API can.
DEVELOPER = "developer"
ADMINISTRATORS = (ADMIN, DEVELOPER)
DEVELOPER_NAME = "Developer"


class AccountError(Exception):
    """Refused; the message is meant for the person at the screen."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    derived = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)
    return f"{base64.b64encode(salt).decode()}${base64.b64encode(derived).decode()}"


def _is_password(password: str, stored: str) -> bool:
    salt, expected = (base64.b64decode(v) for v in stored.split("$"))
    return hmac.compare_digest(hashlib.scrypt(password.encode(), salt=salt, **SCRYPT), expected)


# Checked when the e-mail is unknown, so the response time does not tell which accounts exist.
_UNKNOWN_USER_HASH = _hash_password(secrets.token_urlsafe(TOKEN_BYTES))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _email(value: str) -> str:
    return value.strip().casefold()


def _name(value: str, label: str) -> str:
    name = value.strip()
    if not 1 <= len(name) <= MAX_NAME_LENGTH:
        raise ValueError(f"{label} needs 1 to {MAX_NAME_LENGTH} characters.")
    return name


def _new_password(password: str) -> str:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f"The password needs {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters.")
    return _hash_password(password)


def add_account(db: Connection, organisation_id: str, full_name: str, email: str, password: str, role: str) -> str:
    if role not in (ADMIN, USER):
        raise ValueError("The role must be administrator or user.")
    return _store_account(db, organisation_id, full_name, email, password, role)


def _store_account(db: Connection, organisation_id: str, full_name: str, email: str, password: str, role: str) -> str:
    full_name, email = _name(full_name, "The name"), _email(email)
    if len(email) > MAX_EMAIL_LENGTH or not EMAIL.match(email):
        raise ValueError("This is not a valid e-mail address.")
    identifier = uuid.uuid4().hex
    try:
        db.execute("INSERT INTO users (id, organisation_id, email, full_name, password_hash, role, created) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (identifier, organisation_id, email, full_name, _new_password(password), role, store.now()))
    except IntegrityError as error:
        raise AccountError(409, "conflict", "An account with this e-mail address already exists.") from error
    return identifier


def sign_up(company: str, full_name: str, email: str, password: str) -> None:
    """Registers a new company with this person as its administrator and owner."""
    company = _name(company, "The company name")
    with database() as db:
        add_account(db, _add_organisation(db, company), full_name, email, password, ADMIN)


def _add_organisation(db: Connection, name: str) -> str:
    identifier = uuid.uuid4().hex
    db.execute("INSERT INTO organisations (id, name, created) VALUES (?, ?, ?)", (identifier, name, store.now()))
    return identifier


def has_developer() -> bool:
    with database() as db:
        return _has_developer(db)


def _has_developer(db: Connection) -> bool:
    return db.execute("SELECT 1 FROM users WHERE role = ?", (DEVELOPER,)).fetchone() is not None


def add_developer(email: str, password: str) -> None:
    """The one developer account, in a company of its own, so nobody else's administrators can reach it. Never call this for a request."""
    with database() as db:
        organisation = _add_organisation(db, DEVELOPER_NAME)          # writing first locks the database, so two at once cannot both pass the check
        if _has_developer(db):
            raise AccountError(409, "conflict", "There already is a developer account.")
        _store_account(db, organisation, DEVELOPER_NAME, email, password, DEVELOPER)


def sign_in(email: str, password: str) -> str:
    """Starts a session and returns its secret token."""
    with database() as db:
        user = db.execute("SELECT * FROM users WHERE email = ?", (_email(email),)).fetchone()
    if user and user["locked_until"] > time.time():
        raise AccountError(401, "sign_in_failed", f"Too many failed attempts. Try again in {LOCK_MINUTES} minutes.")
    is_correct = len(password) <= MAX_PASSWORD_LENGTH and _is_password(password, user["password_hash"] if user else _UNKNOWN_USER_HASH)
    if not user or not is_correct:
        if user:
            _count_failure(user["id"])
        raise AccountError(401, "sign_in_failed", "The e-mail address or password is not correct.")
    if not user["is_active"]:
        raise AccountError(401, "sign_in_failed", "This account is switched off. Ask your administrator.")
    token = secrets.token_urlsafe(TOKEN_BYTES)
    with database() as db:
        db.execute("UPDATE users SET failed_logins = 0, locked_until = 0, last_login = ? WHERE id = ?", (store.now(), user["id"]))
        db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
        db.execute("INSERT INTO sessions (token_hash, user_id, expires) VALUES (?, ?, ?)", (_token_hash(token), user["id"], time.time() + SESSION_SECONDS))
    return token


def _count_failure(user_id: str) -> None:
    with database() as db:
        db.execute("UPDATE users SET failed_logins = failed_logins + 1 WHERE id = ?", (user_id,))
        db.execute("UPDATE users SET failed_logins = 0, locked_until = ? WHERE id = ? AND failed_logins >= ?",
                   (time.time() + LOCK_MINUTES * 60, user_id, MAX_FAILED_LOGINS))


def caller(token: str | None) -> dict:
    """Who a session belongs to, and for users the model it works with; none when it was not chosen yet or the access was withdrawn."""
    with database() as db:
        found = db.execute("""SELECT u.id, u.full_name, u.email, u.role, o.id AS organisation_id, o.name AS organisation_name, a.model_id
                              FROM sessions s JOIN users u ON u.id = s.user_id JOIN organisations o ON o.id = u.organisation_id
                              LEFT JOIN assignments a ON a.user_id = u.id AND a.model_id = s.model_id
                              WHERE s.token_hash = ? AND s.expires > ? AND u.is_active = 1""", (_token_hash(token or ""), time.time())).fetchone()
    if not found:
        raise AccountError(401, "not_signed_in", "Please sign in.")
    return dict(found)


def choose_model(token: str, user: dict, model_id: str) -> None:
    """The model stays fixed until signing out, so everything done in a session belongs to one model."""
    if user["model_id"] and user["model_id"] != model_id:
        raise AccountError(409, "model_chosen", "To work with another model, sign out and sign in again.")
    with database() as db:
        if not db.execute("SELECT 1 FROM assignments WHERE user_id = ? AND model_id = ?", (user["id"], model_id)).fetchone():
            raise store.NotFound("This model does not exist.")
        db.execute("UPDATE sessions SET model_id = ? WHERE token_hash = ?", (model_id, _token_hash(token)))


def sign_out(token: str | None) -> None:
    with database() as db:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token or ""),))


def change_password(user_id: str, current: str, new: str) -> None:
    with database() as db:
        stored = db.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()["password_hash"]
    if len(current) > MAX_PASSWORD_LENGTH or not _is_password(current, stored):
        raise AccountError(400, "wrong_password", "Your current password is not correct.")
    set_password(user_id, new)


def set_password(user_id: str, new: str) -> None:
    """Also ends every session of the account."""
    password_hash = _new_password(new)
    with database() as db:
        db.execute("UPDATE users SET password_hash = ?, failed_logins = 0, locked_until = 0 WHERE id = ?", (password_hash, user_id))
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def find_user(email: str) -> str | None:
    with database() as db:
        found = db.execute("SELECT id FROM users WHERE email = ?", (_email(email),)).fetchone()
    return found["id"] if found else None


def owns(organisation_id: str, info: dict) -> bool:
    """Whether a stored model or PDF belongs to this company. What was stored before accounts existed belongs to the first one."""
    owner = info.get("organisation")
    if owner:
        return owner == organisation_id
    with database() as db:
        first = db.execute("""SELECT id FROM organisations WHERE id NOT IN (SELECT organisation_id FROM users WHERE role = ?)
                              ORDER BY number LIMIT 1""", (DEVELOPER,)).fetchone()
    return first is not None and first["id"] == organisation_id

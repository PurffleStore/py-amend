"""Messages of the application to one person, shown behind the bell."""
from app import store
from app.accounts import ADMINISTRATORS
from app.db import Connection, database

CORRECTION_SUBMITTED = "correction_submitted"      # entity: the correction
CORRECTION_REVIEWED = "correction_reviewed"        # entity: the correction
MODEL_ASSIGNED = "model_assigned"                  # entity: the model
MAX_LISTED = 50


def tell(db: Connection, user_id: str, kind: str, title: str, body: str, entity_id: str) -> None:
    db.execute("INSERT INTO notices (user_id, kind, title, body, entity_id, created) VALUES (?, ?, ?, ?, ?, ?)", (user_id, kind, title, body, entity_id, store.now()))


def tell_admins(db: Connection, organisation_id: str, kind: str, title: str, body: str, entity_id: str) -> None:
    for admin in db.execute("SELECT id FROM users WHERE organisation_id = ? AND role IN (?, ?) AND is_active = 1", (organisation_id, *ADMINISTRATORS)).fetchall():
        tell(db, admin["id"], kind, title, body, entity_id)


def of(user_id: str) -> dict:
    with database() as db:
        found = db.execute("SELECT id, kind, title, body, entity_id, is_read, created FROM notices WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, MAX_LISTED)).fetchall()
        unread = db.execute("SELECT COUNT(*) FROM notices WHERE user_id = ? AND is_read = 0", (user_id,)).fetchone()[0]
    return {"items": [dict(n) | {"is_read": bool(n["is_read"])} for n in found], "unread": unread}


def mark_read(user_id: str) -> None:
    with database() as db:
        db.execute("UPDATE notices SET is_read = 1 WHERE user_id = ?", (user_id,))

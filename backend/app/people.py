"""The accounts of a company, and which models each user may work with. Only administrators get here."""
from app import accounts, notices, store
from app.accounts import ADMINISTRATORS, AccountError
from app.db import Connection, database

SHOWN = "id, full_name, email, role, is_active, last_login"


def _owner(db: Connection, organisation_id: str) -> str:
    """Whoever signed the company up. This account always stays, so a company never loses its last administrator."""
    return db.execute("SELECT id FROM users WHERE organisation_id = ? ORDER BY rowid LIMIT 1", (organisation_id,)).fetchone()["id"]


def _find(db: Connection, organisation_id: str, user_id: str) -> dict:
    found = db.execute(f"SELECT {SHOWN} FROM users WHERE id = ? AND organisation_id = ?", (user_id, organisation_id)).fetchone()
    if not found:
        raise store.NotFound("This account does not exist.")
    return found


def _changeable(db: Connection, caller: dict, user_id: str) -> dict:
    found = _find(db, caller["organisation_id"], user_id)
    if user_id == caller["id"]:
        raise AccountError(409, "own_account", "Your own account cannot be changed here. The account menu has “Change password”.")
    if user_id == _owner(db, caller["organisation_id"]):
        raise AccountError(409, "owner", "The account that signed the company up cannot be changed by others.")
    return found


def everyone(organisation_id: str) -> list[dict]:
    with database() as db:
        owner = _owner(db, organisation_id)
        models: dict[str, list[str]] = {}
        for row in db.execute("SELECT a.user_id, a.model_id FROM assignments a JOIN users u ON u.id = a.user_id WHERE u.organisation_id = ?", (organisation_id,)):
            models.setdefault(row["user_id"], []).append(row["model_id"])
        found = db.execute(f"SELECT {SHOWN} FROM users WHERE organisation_id = ? ORDER BY lower(full_name)", (organisation_id,)).fetchall()
    return [dict(u) | {"is_active": bool(u["is_active"]), "is_owner": u["id"] == owner, "model_ids": models.get(u["id"], [])} for u in found]


def add(caller: dict, full_name: str, email: str, password: str, role: str) -> str:
    with database() as db:
        return accounts.add_account(db, caller["organisation_id"], full_name, email, password, role)


def set_active(caller: dict, user_id: str, is_active: bool) -> None:
    with database() as db:
        _changeable(db, caller, user_id)
        db.execute("UPDATE users SET is_active = ? WHERE id = ?", (int(is_active), user_id))
        if not is_active:
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def reset_password(caller: dict, user_id: str, password: str) -> None:
    with database() as db:
        _changeable(db, caller, user_id)
    accounts.set_password(user_id, password)


def delete(caller: dict, user_id: str) -> None:
    """Removes the account and its access. PDFs and corrections stay with the company."""
    with database() as db:
        _changeable(db, caller, user_id)
        db.execute("UPDATE corrections SET user_id = NULL WHERE user_id = ?", (user_id,))
        for table in ("sessions", "assignments", "notices"):
            db.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
        db.execute("DELETE FROM users WHERE id = ?", (user_id,))


def assign(caller: dict, user_id: str, model: dict) -> None:
    with database() as db:
        if _find(db, caller["organisation_id"], user_id)["role"] in ADMINISTRATORS:
            raise AccountError(409, "administrator", "Administrators can already use every model.")
        added = db.execute("INSERT INTO assignments (user_id, model_id, created) VALUES (?, ?, ?) ON CONFLICT DO NOTHING", (user_id, model["id"], store.now())).rowcount
        if added:
            notices.tell(db, user_id, notices.MODEL_ASSIGNED, "You can use a new model", f"“{model['name']}” is on your list the next time you sign in.", model["id"])


def withdraw(caller: dict, user_id: str, model_id: str) -> None:
    with database() as db:
        _find(db, caller["organisation_id"], user_id)
        db.execute("DELETE FROM assignments WHERE user_id = ? AND model_id = ?", (user_id, model_id))


def models_of(user_id: str) -> list[str]:
    with database() as db:
        return [row["model_id"] for row in db.execute("SELECT model_id FROM assignments WHERE user_id = ?", (user_id,))]


def forget_model(model_id: str) -> None:
    """After a model was deleted."""
    with database() as db:
        db.execute("DELETE FROM assignments WHERE model_id = ?", (model_id,))

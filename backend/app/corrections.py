"""Results that users corrected, or found right as they are, and sent to the administrators as extra training samples.

Sending keeps a copy of the PDF as it is at that moment. Only an administrator can accept it, and a model changes only when
an administrator trains it: submitted -> approved -> trained, or rejected.
"""
import hashlib
import shutil

import pymupdf

from app import notices, store
from app.accounts import ADMINISTRATORS, AccountError
from app.db import database
from engine.learn import analyse

SUBMITTED, APPROVED, REJECTED, TRAINED = "submitted", "approved", "rejected", "trained"
SIDES = ("original", "generated", "corrected")
MAX_NOTE = 1000
SHOWN = "id, document_id, model_id, model_name, name, author, note, edits, status, reviewer, review_note, created, reviewed"


def submit(caller: dict, document_id: str, note: str) -> dict:
    """Users ask an administrator. What an administrator sends needs no review: it is a sample of the next training."""
    is_admin = caller["role"] in ADMINISTRATORS
    source = store.folder("documents", document_id)
    info = store.read(source / "info.json")
    model_id = info.get("model")
    if not model_id or (not is_admin and model_id != caller["model_id"]):
        raise ValueError("Only a PDF that the model processed can be sent.")
    edits = info["version"] - 1                    # version 1 is what the model made; none: the person found it right
    corrected = source / f"v{info['version']}.pdf"
    content_hash = hashlib.sha256(corrected.read_bytes()).hexdigest()
    model = store.read(store.folder("models", model_id) / "info.json")
    identifier, target = store.new_folder("corrections")
    try:
        for side, path in zip(SIDES, (source / "v0.pdf", source / "v1.pdf", corrected)):
            shutil.copyfile(path, target / f"{side}.pdf")
        with database() as db:
            if db.execute("SELECT 1 FROM corrections WHERE document_id = ? AND content_hash = ?", (document_id, content_hash)).fetchone():
                raise AccountError(409, "already_sent", "This version was already sent. Change the PDF before you send it again.")
            replaced = [row["id"] for row in db.execute("SELECT id FROM corrections WHERE document_id = ? AND (status = ? OR (? AND status = ?))", (document_id, SUBMITTED, is_admin, APPROVED))]
            for old in replaced:                   # not trained yet: the newer version takes its place
                db.execute("DELETE FROM corrections WHERE id = ?", (old,))
                db.execute("DELETE FROM notices WHERE entity_id = ?", (old,))
            db.execute("""INSERT INTO corrections (id, organisation_id, user_id, author, model_id, model_name, document_id, name, note, edits, content_hash, status, created)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (identifier, caller["organisation_id"], caller["id"], caller["full_name"], model_id, model["name"], document_id, info["name"],
                        note.strip(), edits, content_hash, APPROVED if is_admin else SUBMITTED, store.now()))
            if not is_admin:
                notices.tell_admins(db, caller["organisation_id"], notices.CORRECTION_SUBMITTED, f"{caller['full_name']} sent a PDF for training",
                                    f"{info['name']}, for the model “{model['name']}”{'' if edits else ', with nothing corrected'}. It waits for your review.", identifier)
    except Exception:
        store.remove("corrections", identifier)
        raise
    for old in replaced:
        store.remove("corrections", old)
    return get(caller, identifier)


def _visible(caller: dict) -> tuple[str, list[str]]:
    """Administrators see every correction of their company, users their own for the model they work with."""
    if caller["role"] in ADMINISTRATORS:
        return "organisation_id = ?", [caller["organisation_id"]]
    return "organisation_id = ? AND user_id = ? AND model_id = ?", [caller["organisation_id"], caller["id"], caller["model_id"]]


def listed(caller: dict) -> list[dict]:
    where, values = _visible(caller)
    with database() as db:
        return [dict(c) for c in db.execute(f"SELECT {SHOWN} FROM corrections WHERE {where} ORDER BY created DESC, rowid DESC", values)]


def get(caller: dict, correction_id: str) -> dict:
    where, values = _visible(caller)
    with database() as db:
        found = db.execute(f"SELECT {SHOWN} FROM corrections WHERE id = ? AND {where}", [correction_id, *values]).fetchone()
    if not found:
        raise store.NotFound("This correction does not exist.")
    base = store.folder("corrections", correction_id)
    return dict(found) | {"sizes": {side: _sizes(base / f"{side}.pdf") for side in SIDES}}


def _sizes(path) -> list[tuple[float, float]]:
    with pymupdf.open(path) as doc:
        sizes = []
        for page in doc:
            page.set_rotation(0)                   # page pictures are shown without rotation too
            sizes.append((page.rect.width, page.rect.height))
        return sizes


def changes(caller: dict, correction_id: str) -> list[dict]:
    """What the person changed in the result of the model. Compared once, on request: long PDFs take a while."""
    if not get(caller, correction_id)["edits"]:
        return []
    base = store.folder("corrections", correction_id)
    stored = base / "changes.json"
    if not stored.exists():
        found = analyse(str(base / "generated.pdf"), str(base / "corrected.pdf")).changes
        store.write(stored, [c.as_dict() for c in found if c.status != "consequence"])
    return store.read(stored)


def review(caller: dict, correction_id: str, is_accepted: bool, note: str) -> dict:
    """Accepting puts the PDF among the samples of the next training. Until then it can still be turned down."""
    before = get(caller, correction_id)
    if is_accepted:
        store.folder("models", before["model_id"])  # refuses when the model was deleted meanwhile
    allowed = (SUBMITTED,) if is_accepted else (SUBMITTED, APPROVED)
    with database() as db:
        done = db.execute(f"UPDATE corrections SET status = ?, reviewer = ?, review_note = ?, reviewed = ? WHERE id = ? AND status IN ({', '.join('?' * len(allowed))})",
                          (APPROVED if is_accepted else REJECTED, caller["full_name"], note.strip(), store.now(), correction_id, *allowed)).rowcount
        if not done:
            raise AccountError(409, "already_reviewed", "This correction was already reviewed.")
        author = db.execute("SELECT user_id FROM corrections WHERE id = ?", (correction_id,)).fetchone()["user_id"]
        if author:
            title = "Your PDF was accepted for training" if is_accepted else "Your PDF was not accepted for training"
            notices.tell(db, author, notices.CORRECTION_REVIEWED, title, f"{before['name']}. {note.strip()}".strip(), correction_id)
    return get(caller, correction_id)


def approved_for(model_id: str) -> list[dict]:
    with database() as db:
        return [dict(c) for c in db.execute("SELECT id, name, author, edits FROM corrections WHERE model_id = ? AND status = ? ORDER BY reviewed", (model_id, APPROVED))]


def mark_trained(correction_ids: list[str]) -> None:
    with database() as db:
        db.executemany("UPDATE corrections SET status = ? WHERE id = ?", [(TRAINED, c) for c in correction_ids])

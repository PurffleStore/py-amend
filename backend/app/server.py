"""The web application: the interface and the API. On this computer only, unless it is started with app.share or deployed (DEPLOYMENT.md)."""
import json
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

import pymupdf
from fastapi import APIRouter, Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import accounts, assistant, auth, billing, changes, corrections, create_admin, db, instructions, notices, people, settings, store, tools, training
from app.accounts import ADMINISTRATORS
from engine.guidance import MAX_INSTRUCTIONS

MAX_BYTES = 100 * 1024 * 1024
HOSTS = ["127.0.0.1", "localhost", "testserver", *settings.host_names()]          # more names: PATTERN_HOSTS, also set by app.share
FRONTENDS = settings.frontend_origins()
PREFLIGHT_SECONDS = 600
WEB = Path(__file__).parent.parent / "web"
UNEXPECTED = "Something went wrong while working on this PDF. The details are in the server log."
MAX_OUTCOMES = 100          # trainings whose end is remembered
log = logging.getLogger("patterns")


@asynccontextmanager
async def _started(_: FastAPI):
    settings.check()
    db.prepare()
    if result := create_admin.from_settings():
        log.warning(result)          # a warning, because the usual start command does not show less important messages
    yield


app = FastAPI(title=settings.APP_NAME, lifespan=_started)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)
api = APIRouter(dependencies=[Depends(auth.authorised)])          # administrators, and users in the model they chose
admin = APIRouter(dependencies=[Depends(auth.admin_only)])        # models, training and people
_changing_samples = threading.Lock()                              # two administrators adding samples must not take the same number


@app.middleware("http")
async def same_origin_only(request: Request, call_next):
    """Other websites open in the same browser must not be able to change anything here."""
    origin = request.headers.get("origin")
    if request.method != "GET" and origin and origin.split("://")[-1] != request.headers.get("host") and origin.lower() not in FRONTENDS:
        return _error(403, "forbidden", "Requests from other websites are not accepted.")
    return await call_next(request)


if FRONTENDS:          # added last, so that refusals can be read there too
    app.add_middleware(CORSMiddleware, allow_origins=FRONTENDS, allow_credentials=True, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Content-Type", "Training-Key"], max_age=PREFLIGHT_SECONDS)


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status)


@app.exception_handler(store.NotFound)
def not_found(_, error):
    return _error(404, "not_found", str(error))


@app.exception_handler(accounts.AccountError)
def account_refused(_, error):
    return _error(error.status, error.code, str(error))


@app.exception_handler(ValueError)
def invalid(_, error):
    return _error(422, "invalid", str(error))


@app.exception_handler(HTTPException)
def http_error(_, error):
    return _error(error.status_code, "invalid", str(error.detail))


@app.exception_handler(Exception)
def unexpected(request, error):
    log.exception("Request failed: %s %s", request.method, request.url.path, exc_info=error)
    answer = _error(500, "internal", UNEXPECTED)
    origin = request.headers.get("origin", "")
    if origin.lower() in FRONTENDS:          # this answer is made outside the CORS middleware
        answer.headers.update({"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Credentials": "true", "Vary": "Origin"})
    return answer


def _pdf(upload: UploadFile) -> bytes:
    data = upload.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "The file is larger than 100 MB.")
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                raise HTTPException(422, f"{upload.filename} is password protected. Remove the password first.")
            if not len(doc):
                raise ValueError("empty")
    except (RuntimeError, ValueError) as error:
        raise HTTPException(422, f"{upload.filename} is not a readable PDF.") from error
    return data


def _name(upload: UploadFile) -> str:
    return Path(upload.filename or "document.pdf").name[:120]


Sample = tuple[bytes, bytes, str, str]          # original and processed PDF, and their names


def _samples(originals: list[UploadFile], processed: list[UploadFile]) -> list[Sample]:
    if not originals or len(originals) != len(processed):
        raise HTTPException(422, "Every original PDF needs its processed version.")
    return [(_pdf(o), _pdf(p), _name(o), _name(p)) for o, p in zip(originals, processed)]


def _add_pairs(base: Path, info: dict, samples: list[Sample]) -> None:
    for original, processed, *names in samples:
        n = len(info["pairs"])
        (base / f"pair{n}_original.pdf").write_bytes(original)
        (base / f"pair{n}_processed.pdf").write_bytes(processed)
        info["pairs"].append(names)
    store.write(base / "info.json", info)


def _corrected(correction: dict) -> Sample:
    base = store.folder("corrections", correction["id"])
    return (base / "original.pdf").read_bytes(), (base / "corrected.pdf").read_bytes(), correction["name"], f"{'corrected' if correction['edits'] else 'checked'} by {correction['author']}"


def _learn_more(caller: dict, model_id: str, samples: list[Sample], instructions: str | None) -> dict:
    """Trains a model with new samples and the accepted corrections of users. When it fails, the model stays as it was."""
    with _changing_samples:
        base = store.folder("models", model_id)
        before = store.read(base / "info.json")
        accepted = corrections.approved_for(model_id)
        fresh = [c for c in accepted if c["id"] not in before.get("corrections", [])]
        info = json.loads(json.dumps(before)) | {"corrections": before.get("corrections", []) + [c["id"] for c in fresh]}
        if instructions is not None:
            info["instructions"] = instructions.strip()
        if samples or fresh:
            billing.check_samples(caller["organisation_id"], len(before["pairs"]) + len(samples) + len(fresh), caller["role"])
        try:
            _add_pairs(base, info, samples + [_corrected(c) for c in fresh])
            trained = training.train(model_id)
        except Exception:
            store.write(base / "info.json", before)
            raise
        corrections.mark_trained([c["id"] for c in accepted])
        return trained


_outcomes: OrderedDict[str, dict] = OrderedDict()          # how the trainings that were given a key ended; the newest last


def _reason(error: Exception) -> tuple[int, str]:
    """The same status and message as in the direct answer."""
    if isinstance(error, HTTPException):
        return error.status_code, str(error.detail)
    if isinstance(error, accounts.AccountError):
        return error.status, str(error)
    if isinstance(error, store.NotFound):
        return 404, str(error)
    return (422, str(error)) if isinstance(error, ValueError) else (500, UNEXPECTED)


def _remembered(key: str | None, caller: dict, train: Callable[[], dict]) -> dict:
    """Trains, and keeps how it ended: training takes minutes, and servers in between cut a connection that is silent for so long."""
    if key is None:
        return train()
    outcome = _outcomes[key] = {"organisation": caller["organisation_id"], "state": "running", "model": None, "status": None, "message": None}
    while len(_outcomes) > MAX_OUTCOMES:
        _outcomes.popitem(last=False)
    try:
        trained = train()
    except Exception as error:
        status, message = _reason(error)
        outcome.update(state="failed", status=status, message=message)
        raise
    outcome.update(state="done", model=trained["info"]["id"])
    return trained


TrainingKey = Annotated[str | None, Header(pattern=r"^[0-9a-f]{32}$")]


@app.get("/api/health")
def health():
    """For the server that runs the application: it works and reaches its database."""
    with db.database() as connection:
        connection.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/api/config")
def config():
    """Whose name the interface carries; needed before signing in."""
    return {"company_name": settings.company_name()}


@app.get("/api/plans")
def plans():
    """For the front page, so also without signing in."""
    return billing.plans()


class License(BaseModel):
    license_key: str = Field(min_length=1, max_length=200)


@admin.get("/api/billing")
def billing_overview(caller: dict = Depends(auth.signed_in)):
    return billing.overview(caller)


@admin.post("/api/billing/license")
def activate_license(body: License, caller: dict = Depends(auth.customers_only)):
    billing.activate(caller, body.license_key)
    return billing.overview(caller)


@admin.post("/api/billing/check")
def check_license(caller: dict = Depends(auth.customers_only)):
    billing.check_now(caller["organisation_id"])
    return billing.overview(caller)


@admin.delete("/api/billing/license")
def remove_license(caller: dict = Depends(auth.customers_only)):
    billing.remove(caller["organisation_id"])
    return billing.overview(caller)


@api.get("/api/models")
def models(caller: dict = Depends(auth.signed_in)):
    if caller["role"] not in ADMINISTRATORS:                 # which samples and instructions a model has is not for users
        info = store.read(store.folder("models", caller["model_id"]) / "info.json")
        return [{k: info[k] for k in ("id", "name", "created")} | {"pairs": []}]
    return [info for info in store.list_info("models") if accounts.owns(caller["organisation_id"], info)]


@admin.post("/api/models")
def create_model(name: str = Form(..., min_length=1, max_length=80), originals: list[UploadFile] = File(...), processed: list[UploadFile] = File(...),
                 instructions: str = Form("", max_length=MAX_INSTRUCTIONS), training_key: TrainingKey = None, caller: dict = Depends(auth.signed_in)):
    return _remembered(training_key, caller, lambda: _create_model(caller, name, _samples(originals, processed), instructions))


def _create_model(caller: dict, name: str, samples: list[Sample], instructions: str) -> dict:
    with _changing_samples:
        billing.check_model(caller["organisation_id"], len(samples), caller["role"])
        identifier, base = store.new_folder("models")
        store.write(base / "info.json", {"id": identifier, "name": name.strip(), "created": store.now(), "organisation": caller["organisation_id"], "pairs": []})      # counts from now on
    try:
        _add_pairs(base, {"id": identifier, "name": name.strip(), "created": store.now(), "organisation": caller["organisation_id"], "pairs": [],
                          "instructions": instructions.strip()}, samples)
        return training.train(identifier)
    except Exception:
        store.remove("models", identifier)          # a model that never finished training is of no use
        raise


@admin.get("/api/models/{model_id}")
def model(model_id: str):
    return training.detail(model_id)


@admin.post("/api/models/{model_id}/pairs")
def add_pair(model_id: str, originals: list[UploadFile] = File(...), processed: list[UploadFile] = File(...),
             instructions: str | None = Form(None, max_length=MAX_INSTRUCTIONS), training_key: TrainingKey = None, caller: dict = Depends(auth.signed_in)):
    return _remembered(training_key, caller, lambda: _learn_more(caller, model_id, _samples(originals, processed), instructions))


class Instructions(BaseModel):
    text: str = Field("", max_length=MAX_INSTRUCTIONS)


@admin.post("/api/instructions")
def read_instructions(body: Instructions):
    return training.instructions_read(body.text)


@admin.get("/api/training")
def training_progress(caller: dict = Depends(auth.signed_in)):
    """How far the training of this company is; nothing is running when done and total are 0."""
    now = training.progress()
    if not now or not accounts.owns(caller["organisation_id"], now):
        return {"model": None, "done": 0, "total": 0, "step": ""}
    return {k: now[k] for k in ("model", "done", "total", "step")}


@admin.get("/api/training/{key}")
def training_outcome(key: str, caller: dict = Depends(auth.signed_in)):
    """How a training ended, for whoever lost the connection to it."""
    known = _outcomes.get(key)
    if not known or known["organisation"] != caller["organisation_id"]:
        return {"state": "unknown", "model": None, "status": None, "message": None}
    return {k: known[k] for k in ("state", "model", "status", "message")}


@admin.post("/api/models/{model_id}/train")
def train_again(model_id: str, body: Instructions, training_key: TrainingKey = None, caller: dict = Depends(auth.signed_in)):
    """Learns again: with other instructions, or with the corrections accepted since the last training."""
    return _remembered(training_key, caller, lambda: _learn_more(caller, model_id, [], body.text))


@admin.delete("/api/models/{model_id}")
def delete_model(model_id: str):
    store.remove("models", model_id)
    people.forget_model(model_id)
    return {"deleted": True}


class RuleChange(BaseModel):
    enabled: bool | None = None
    alternative: int | None = None


@admin.patch("/api/models/{model_id}/rules/{rule_id}")
def change_rule(model_id: str, rule_id: str, body: RuleChange):
    return training.change_rule(model_id, rule_id, body.enabled, body.alternative)


@api.post("/api/documents")
def upload(file: UploadFile = File(...), caller: dict = Depends(auth.signed_in)):
    data = _pdf(file)
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        billing.check_pages(caller["organisation_id"], len(doc), caller["role"])
    identifier, base = store.new_folder("documents")
    (base / "v0.pdf").write_bytes(data)
    info = {"id": identifier, "name": _name(file), "created": store.now(), "organisation": caller["organisation_id"], "version": 0,
            "user": caller["id"], "for_model": caller["model_id"]}
    store.write(base / "info.json", info)
    return info


@api.get("/api/documents/{document_id}")
def document(document_id: str):
    return tools.elements(document_id)


@api.get("/api/documents/{document_id}/plan/{model_id}")
def plan(document_id: str, model_id: str, caller: dict = Depends(auth.signed_in)):
    billing.count_pdf(caller["organisation_id"], document_id, caller["role"], only_check=True)      # said before the work, not after it
    return training.prepare(model_id, document_id)


@api.post("/api/documents/{document_id}/instructions")
def read_wishes(document_id: str, text: str = Form("", max_length=MAX_INSTRUCTIONS), only: bool = Form(False), reference: UploadFile | None = File(None),
                caller: dict = Depends(auth.signed_in)):
    """What is wanted for this PDF, in words and as markings in a second PDF. Nothing is changed yet."""
    instructions.keep(document_id, text, only, _pdf(reference) if reference else None)
    return _wishes(document_id, billing.may_ask_ai(caller["organisation_id"], caller["role"]))


def _wishes(document_id: str, may_ask_ai: bool) -> dict | None:
    analysis = instructions.analyse(document_id, may_ask_ai)
    return instructions.shown(analysis) if analysis else None


class Texts(BaseModel):
    texts: dict[str, str] = {}
    accepted: list[str] = []          # uncertain places the user wants edited as well


@api.post("/api/documents/{document_id}/apply/{model_id}")
def apply(document_id: str, model_id: str, body: Texts, caller: dict = Depends(auth.signed_in)):
    is_counted = billing.count_pdf(caller["organisation_id"], document_id, caller["role"])
    try:
        return training.apply_model(model_id, document_id, body.texts, body.accepted)
    except Exception:
        if is_counted:
            billing.uncount_pdf(document_id)
        raise


class Edit(BaseModel):
    element: int
    action: str = "change"
    changes: dict = {}


@api.post("/api/documents/{document_id}/edit")
def edit(document_id: str, body: Edit):
    return {"notes": tools.edit(document_id, body.element, body.changes, body.action)}


class ElementChange(BaseModel):
    element: int
    changes: dict | None                                      # None removes the element


class NewThing(BaseModel):
    kind: str
    page: int = Field(0, ge=0)
    options: dict = {}
    file: int | None = Field(None, ge=0)                      # number of the uploaded file it needs


class Changes(BaseModel):
    edits: list[ElementChange] = Field([], max_length=2000)
    additions: list[NewThing] = Field([], max_length=200)


@api.post("/api/documents/{document_id}/changes")
def apply_all(document_id: str, body: str = Form(..., alias="changes"), files: list[UploadFile] = File([])):
    """All changes the user collected, in one step."""
    try:
        wanted = Changes.model_validate_json(body)
    except ValidationError as error:
        raise ValueError("The changes could not be read.") from error
    if not wanted.edits and not wanted.additions:
        raise ValueError("There is nothing to apply.")
    additions = []
    for a in wanted.additions:
        if a.file is not None and a.file >= len(files):
            raise ValueError("A file is missing.")
        upload = files[a.file] if a.file is not None else None
        if a.kind == "append" and upload is None:
            raise ValueError("Choose the PDF to append.")
        additions.append(changes.Addition(a.kind, a.page, a.options, None if upload is None else _pdf(upload) if a.kind == "append" else upload.file.read(MAX_BYTES)))
    return {"notes": changes.apply_all(document_id, {e.element: e.changes for e in wanted.edits}, additions)}


@api.post("/api/documents/{document_id}/insert")
def insert(document_id: str, page: int = Form(...), kind: str = Form(...), options: str = Form("{}"), picture: UploadFile | None = File(None)):
    return {"notes": tools.insert(document_id, page, kind, json.loads(options), picture.file.read(MAX_BYTES) if picture else None)}


@api.post("/api/documents/{document_id}/pages")
def pages(document_id: str, order: str = Form(""), append: UploadFile | None = File(None)):
    return {"notes": tools.pages(document_id, tools.page_numbers(order), _pdf(append) if append else None)}


class ChatMessage(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    page: int = Field(0, ge=0)
    element: int | None = None


@api.post("/api/documents/{document_id}/chat")
def chat(document_id: str, body: ChatMessage, caller: dict = Depends(auth.signed_in)):
    return assistant.answer(document_id, body.text, body.page, body.element, billing.may_ask_ai(caller["organisation_id"], caller["role"]))


@api.post("/api/documents/{document_id}/undo")
def undo(document_id: str):
    tools.undo(document_id)
    return {"undone": True}


def _render(path: Path, page: int) -> Response:
    with pymupdf.open(training.file_of(path)) as doc:
        if not 0 <= page < len(doc):
            raise store.NotFound("This page does not exist.")
        doc[page].set_rotation(0)
        return Response(doc[page].get_pixmap(dpi=110).tobytes("png"), media_type="image/png", headers={"Cache-Control": "no-store"})


@admin.get("/api/models/{model_id}/pairs/{pair}/{side}/{page}.png")
def pair_page(model_id: str, pair: int, side: str, page: int):
    if side not in ("original", "processed", "replay"):
        raise store.NotFound("This view does not exist.")
    return _render(store.folder("models", model_id) / f"pair{pair}_{side}.pdf", page)


@api.get("/api/documents/{document_id}/v{version}/{page}.png")
def document_page(document_id: str, version: int, page: int):
    return _render(store.folder("documents", document_id) / f"v{version}.pdf", page)


@api.get("/api/documents/{document_id}/download")
def download(document_id: str):
    base = store.folder("documents", document_id)
    info = store.read(base / "info.json")
    return FileResponse(base / f"v{info['version']}.pdf", media_type="application/pdf", filename=f"{Path(info['name']).stem}_processed.pdf")


class Note(BaseModel):
    note: str = Field("", max_length=corrections.MAX_NOTE)


@api.post("/api/documents/{document_id}/correction", status_code=201)
def send_correction(document_id: str, body: Note, caller: dict = Depends(auth.signed_in)):
    """Asks the administrators to use this corrected PDF for training, or adds it when an administrator sends it. Nothing is trained by this."""
    return corrections.submit(caller, document_id, body.note)


@api.get("/api/corrections")
def list_corrections(caller: dict = Depends(auth.signed_in)):
    return corrections.listed(caller)


@api.get("/api/corrections/{correction_id}")
def correction(correction_id: str, caller: dict = Depends(auth.signed_in)):
    return corrections.get(caller, correction_id)


@api.get("/api/corrections/{correction_id}/changes")
def correction_changes(correction_id: str, caller: dict = Depends(auth.signed_in)):
    return corrections.changes(caller, correction_id)


@api.get("/api/corrections/{correction_id}/{side}/{page}.png")
def correction_page(correction_id: str, side: str, page: int, caller: dict = Depends(auth.signed_in)):
    corrections.get(caller, correction_id)
    if side not in corrections.SIDES:
        raise store.NotFound("This view does not exist.")
    return _render(store.folder("corrections", correction_id) / f"{side}.pdf", page)


@admin.post("/api/corrections/{correction_id}/approve")
def approve_correction(correction_id: str, body: Note, caller: dict = Depends(auth.signed_in)):
    return corrections.review(caller, correction_id, True, body.note)


@admin.post("/api/corrections/{correction_id}/reject")
def reject_correction(correction_id: str, body: Note, caller: dict = Depends(auth.signed_in)):
    return corrections.review(caller, correction_id, False, body.note)


@api.get("/api/notices")
def my_notices(caller: dict = Depends(auth.signed_in)):
    return notices.of(caller["id"])


@api.post("/api/notices/read")
def notices_read(caller: dict = Depends(auth.signed_in)):
    notices.mark_read(caller["id"])
    return {"read": True}


class NewPerson(BaseModel):
    full_name: str
    email: str
    password: str
    role: Literal["admin", "user"] = "user"


class PersonChange(BaseModel):
    is_active: bool | None = None
    password: str | None = None


@admin.get("/api/people")
def list_people(caller: dict = Depends(auth.signed_in)):
    return people.everyone(caller["organisation_id"])


@admin.post("/api/people", status_code=201)
def add_person(body: NewPerson, caller: dict = Depends(auth.signed_in)):
    billing.check_person(caller["organisation_id"], caller["role"])
    return {"id": people.add(caller, body.full_name, body.email, body.password, body.role)}


@admin.patch("/api/people/{user_id}")
def change_person(user_id: str, body: PersonChange, caller: dict = Depends(auth.signed_in)):
    if body.password is not None:
        people.reset_password(caller, user_id, body.password)
    if body.is_active is not None:
        people.set_active(caller, user_id, body.is_active)
    return {"changed": True}


@admin.delete("/api/people/{user_id}")
def delete_person(user_id: str, caller: dict = Depends(auth.signed_in)):
    people.delete(caller, user_id)
    return {"deleted": True}


@admin.put("/api/people/{user_id}/models/{model_id}")
def assign_model(user_id: str, model_id: str, caller: dict = Depends(auth.signed_in)):
    people.assign(caller, user_id, store.read(store.folder("models", model_id) / "info.json"))
    return {"assigned": True}


@admin.delete("/api/people/{user_id}/models/{model_id}")
def withdraw_model(user_id: str, model_id: str, caller: dict = Depends(auth.signed_in)):
    people.withdraw(caller, user_id, model_id)
    return {"withdrawn": True}


class Interface(StaticFiles):
    """The built interface. Its own addresses, such as /train, are not files: the start page answers them."""

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as error:
            address = scope["path"]
            is_page = not Path(address).suffix and address != "/api" and not address.startswith("/api/")
            if error.status_code != 404 or not is_page:
                raise
            return await super().get_response("index.html", scope)


app.include_router(auth.router)
app.include_router(api)
app.include_router(admin)
if not settings.is_interface_served():
    log.info("SERVE_INTERFACE is false, so only the API is served.")
elif WEB.is_dir():
    app.mount("/", Interface(directory=WEB, html=True), name="web")
else:
    log.warning("The interface is not built, so only the API is served. Build it with “npm run build” in the folder frontend.")

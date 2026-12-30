"""Sign-up, sign-in and sign-out, and the check that every other address of the API goes through."""
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from app import accounts, people, settings, store
from app.accounts import ADMINISTRATORS, DEVELOPER, AccountError

SESSION_COOKIE = "formera_session"          # an earlier name of the application; another one would sign everybody out
THIS_COMPUTER = ("127.0.0.1", "::1", "testclient")
OWNED = {"model_id": "models", "document_id": "documents"}       # parts of an address that name something a company owns
router = APIRouter(prefix="/api/auth")


def signed_in(request: Request) -> dict:
    return accounts.caller(request.cookies.get(SESSION_COOKIE))


def _reaches(caller: dict, area: str, info: dict) -> bool:
    """Administrators reach everything of their company; users only the model they chose and their own PDFs made with it."""
    if not accounts.owns(caller["organisation_id"], info):
        return False
    if caller["role"] in ADMINISTRATORS:
        return True
    if area == "models":
        return info["id"] == caller["model_id"]
    return info.get("user") == caller["id"] and info.get("for_model") == caller["model_id"]


def authorised(request: Request, caller: dict = Depends(signed_in)) -> dict:
    """An administrator, or a user who chose a model; and everything named in the address is theirs. Otherwise it "does not exist"."""
    if caller["role"] not in ADMINISTRATORS and not caller["model_id"]:
        raise AccountError(403, "model_required", "You have no access to this model at the moment. Sign out, sign in again and choose a model.")
    for parameter, area in OWNED.items():
        identifier = request.path_params.get(parameter)
        if identifier is not None and not _reaches(caller, area, store.read(store.folder(area, identifier) / "info.json")):
            raise store.NotFound(f"This {area[:-1]} does not exist.")
    return caller


def admin_only(caller: dict = Depends(authorised)) -> dict:
    if caller["role"] not in ADMINISTRATORS:
        raise AccountError(403, "forbidden", "Only administrators can do this.")
    return caller


def customers_only(caller: dict = Depends(admin_only)) -> dict:
    """For everything about paying: the developer account never pays."""
    if caller["role"] == DEVELOPER:
        raise AccountError(403, "no_payment_needed", "The developer account has unlimited access. It needs no plan and no payment.")
    return caller


class SignIn(BaseModel):
    email: str
    password: str


class SignUp(SignIn):
    company_name: str
    full_name: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class ModelChoice(BaseModel):
    model_id: str


def _session(caller: dict) -> dict:
    model = store.read(store.folder("models", caller["model_id"]) / "info.json") if caller["model_id"] else None
    return {"user": {k: caller[k] for k in ("id", "full_name", "email", "role")},
            "organisation": {"id": caller["organisation_id"], "name": caller["organisation_name"]},
            "model": {"id": model["id"], "name": model["name"]} if model else None}


def _start(request: Request, response: Response, email: str, password: str) -> dict:
    token = accounts.sign_in(email, password)
    # HttpOnly keeps the token from scripts, "strict" keeps other sites from using it. "secure" only over https: this computer itself also uses http.
    same_site = settings.cookie_same_site()
    response.set_cookie(SESSION_COOKIE, token, max_age=accounts.SESSION_SECONDS, httponly=True, samesite=same_site,
                        secure=same_site == "none" or request.url.scheme == "https", path="/api")
    return _session(accounts.caller(token))


def _may_sign_up(request: Request) -> bool:
    """On this computer, or everywhere when the settings allow it. A forwarded request comes from elsewhere, whatever address it claims."""
    if settings.is_sign_up_public():
        return True
    return request.client is not None and request.client.host in THIS_COMPUTER and "x-forwarded-for" not in request.headers


@router.post("/signup", status_code=201)
def sign_up(body: SignUp, request: Request, response: Response):
    # Otherwise anybody on the network could register a company. People of an existing company get their account from an administrator.
    if not _may_sign_up(request):
        raise AccountError(403, "sign_up_elsewhere", f"A new company can only sign up on the computer that runs {settings.APP_NAME}. Ask your administrator for an account.")
    accounts.sign_up(body.company_name, body.full_name, body.email, body.password)
    return _start(request, response, body.email, body.password)


@router.post("/login")
def login(body: SignIn, request: Request, response: Response):
    return _start(request, response, body.email, body.password)


def _forget(response: Response) -> None:
    same_site = settings.cookie_same_site()
    response.delete_cookie(SESSION_COOKIE, path="/api", httponly=True, samesite=same_site, secure=same_site == "none")


@router.post("/logout")
def logout(request: Request, response: Response):
    accounts.sign_out(request.cookies.get(SESSION_COOKIE))
    _forget(response)
    return {"signed_out": True}


@router.get("/me")
def me(caller: dict = Depends(signed_in)):
    return _session(caller)


@router.get("/models")
def my_models(caller: dict = Depends(signed_in)):
    """What a user can choose from after signing in."""
    allowed = set(people.models_of(caller["id"]))
    return [{"id": m["id"], "name": m["name"]} for m in store.list_info("models") if m["id"] in allowed]


@router.post("/model")
def choose_model(body: ModelChoice, request: Request, caller: dict = Depends(signed_in)):
    accounts.choose_model(request.cookies[SESSION_COOKIE], caller, body.model_id)
    return me(signed_in(request))


@router.post("/password")
def change_password(body: PasswordChange, response: Response, caller: dict = Depends(signed_in)):
    accounts.change_password(caller["id"], body.current_password, body.new_password)
    _forget(response)
    return {"signed_out": True}

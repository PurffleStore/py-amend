"""Settings for where the application runs and whose name it carries. The rest of the settings are read where they are used; .env.example lists all of them."""
import os
import re
from pathlib import Path

from app import store

APP_NAME = "Py-Amend"                    # shown to people; the interface has the same name in frontend/src/app/core/brand.ts
DEFAULT_COMPANY = "Pykara"
HEALTHCHECK_HOST = "healthcheck.railway.app"          # the host name with which Railway asks whether a new version works
ORIGIN = re.compile(r"^https?://[^/\s*]+$")
SAME_SITE = ("strict", "lax", "none")


def _setting(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _list(name: str) -> list[str]:
    return [part.strip() for part in _setting(name).split(",") if part.strip()]


def company_name() -> str:
    return _setting("APP_COMPANY_NAME", DEFAULT_COMPANY)


def is_on_railway() -> bool:
    return bool(_setting("RAILWAY_ENVIRONMENT_ID") or _setting("RAILWAY_ENVIRONMENT_NAME"))


def host_names() -> list[str]:
    """The names under which the application answers, besides this computer."""
    railway = [HEALTHCHECK_HOST, *_list("RAILWAY_PUBLIC_DOMAIN"), *_list("RAILWAY_PRIVATE_DOMAIN")] if is_on_railway() else []
    return [*_list("PATTERN_HOSTS"), *railway]


def frontend_origins() -> list[str]:
    """Other addresses that serve the interface, for example the one at Hostinger. Only these may use the API from another address."""
    origins = [origin.rstrip("/").lower() for origin in _list("FRONTEND_ORIGINS")]
    if wrong := [origin for origin in origins if not ORIGIN.match(origin)]:
        raise ValueError(f"FRONTEND_ORIGINS needs complete addresses such as https://app.example.com, not {wrong[0]!r}.")
    return origins


def cookie_same_site() -> str:
    """strict also works when the interface is on another subdomain of the same domain. none is for different domains, and many browsers block it."""
    value = _setting("COOKIE_SAMESITE", "strict").lower()
    if value not in SAME_SITE:
        raise ValueError(f"COOKIE_SAMESITE must be one of {', '.join(SAME_SITE)}.")
    return value


def is_sign_up_public() -> bool:
    return _setting("ALLOW_PUBLIC_SIGNUP", "false").lower() == "true"


def is_interface_served() -> bool:
    """false when the interface is only used at another address, for example at Hostinger; then this address has the API alone."""
    return _setting("SERVE_INTERFACE", "true").lower() != "false"


def check() -> None:
    """Refuses to start where everything would be lost with the next deployment, instead of losing it."""
    frontend_origins(), cookie_same_site()
    if not is_on_railway():
        return
    if not _setting("DATABASE_URL"):
        raise RuntimeError("DATABASE_URL is missing. Add a PostgreSQL database in Railway and set DATABASE_URL to ${{Postgres.DATABASE_URL}}.")
    volume = _setting("RAILWAY_VOLUME_MOUNT_PATH")
    if not volume or not store.DATA.resolve().is_relative_to(Path(volume).resolve()):
        raise RuntimeError(f"The data folder {store.DATA} is not on a volume. Attach one to this service in Railway (mount path /data) and do not set PATTERN_DATA: models and PDFs are kept there.")

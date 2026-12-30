"""Files on disk: one folder per model (example pairs, learned model, assets) and per processed document."""
import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from engine.files import replace_file

# On Railway the attached volume, because everything else is gone after the next deployment.
DATA = Path(os.environ.get("PATTERN_DATA") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or Path(__file__).parent.parent / "data")
os.environ.setdefault("PATTERN_FONTS", str(DATA / "fonts"))          # read by engine/fonts.py
ID = re.compile(r"^[0-9a-f]{32}$")


class NotFound(Exception):
    pass


def new_folder(area: str) -> tuple[str, Path]:
    identifier = uuid.uuid4().hex
    path = DATA / area / identifier
    path.mkdir(parents=True)
    return identifier, path


def folder(area: str, identifier: str) -> Path:
    path = DATA / area / identifier
    if not ID.match(identifier) or not path.is_dir():
        raise NotFound(f"This {area[:-1]} does not exist.")
    return path


def read(path: Path) -> dict:
    if not path.exists():
        raise NotFound("Nothing has been stored here yet.")
    return json.loads(path.read_text("utf8"))


def write(path: Path, value) -> None:
    """Replace in one step, so an interrupted write never leaves half a file."""
    partial = path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
    partial.write_text(json.dumps(value, ensure_ascii=False), "utf8")
    replace_file(partial, path)


def list_info(area: str) -> list[dict]:
    base = DATA / area
    found = [read(p / "info.json") for p in base.iterdir() if (p / "info.json").exists()] if base.is_dir() else []
    return sorted(found, key=lambda i: i["created"], reverse=True)


def remove(area: str, identifier: str) -> None:
    shutil.rmtree(folder(area, identifier))


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

"""The web application. Settings can be kept in a file named .env in the project folder (see .env.example)."""
import os
from pathlib import Path


def _read_settings(path: Path) -> None:
    """Lines like NAME=value; what is already set in the environment wins."""
    if not path.is_file():
        return
    for line in path.read_text("utf-8-sig").splitlines():
        name, found, value = line.partition("=")
        if found and not name.lstrip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


_read_settings(Path(os.environ.get("PATTERN_SETTINGS", Path(__file__).parent.parent / ".env")))

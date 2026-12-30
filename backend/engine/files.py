"""Replacing files safely on Windows."""
import os
import time
from pathlib import Path

WAITS = (0.05, 0.1, 0.2, 0.4, 0.8, 1.5, 3.0)     # seconds; virus scanners hold a new file for a moment


def replace_file(new: Path, old: Path) -> None:
    for wait in WAITS:
        try:
            os.replace(new, old)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(new, old)                          # still locked: a real problem, so the error is shown

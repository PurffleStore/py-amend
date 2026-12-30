"""Carries out what `app.instructions` understood, together with what a model learned, in one processed PDF.

What has a place of its own (text boxes, removals, highlights) is done first, on a copy of the uploaded pages, so places
need no conversion and enlarged pages show the result. Then the model works. Wishes in words come last, so that they win
over what the model does.
"""
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf

from app import assistant, changes, store, tools
from app.instructions import ENLARGE, HIGHLIGHT, LAST, REMOVE, UNDER, Analysis, Job, analyse
from engine.execute import execute
from engine.extract import extract
from engine.forms import FormWriter
from engine.guidance import apply_guidance
from engine.marks import Marks
from engine.plan import Plan
from engine.scene import Box, Element, Scene, area, overlap_1d
from engine.segment import _center_in
from engine.zoomlinks import read_zooms

ORIGIN = "FormeraOrigin"     # on a page while it is worked on: its number in the uploaded PDF. An earlier name of the application, like the marks in engine/zoomlinks.py
STANDARD_ZOOM = "zoom_by_instructions"
CLOSE_SIZE, CLOSE_EDGE = 26.0, 8.0       # points
FRAME_MARGIN = 30.0, 50.0    # points free beside and above an enlarged part


@dataclass
class Start:
    """The PDF the model works on."""
    scene: Scene
    analysis: Analysis | None
    marks: Marks | None = None                                # areas to enlarge; None: the model decides
    fields: frozenset[str] = frozenset()                      # text boxes that were asked for


@contextmanager
def started(document_id: str, model: dict, assets: Path) -> Iterator[Start]:
    """The uploaded PDF, or a copy with the wishes that have a place, and the model limited to what is wanted."""
    path, analysis = store.folder("documents", document_id) / "v0.pdf", analyse(document_id)
    if analysis is None:
        yield Start(extract(path), None)
        return
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / "start.pdf"
        fields = _prepare(path, copy, analysis.jobs)
        marks: Marks = {}
        for job in analysis.jobs:
            if job.task == ENLARGE:
                marks.setdefault(job.page, []).append(job.outline)
        scene = extract(copy)
        _limit(model, analysis, scene, marks, assets, Path(folder))
        yield Start(scene, analysis, marks or None, fields)


def _prepare(path: Path, copy: Path, jobs: list[Job]) -> frozenset[str]:
    """Removals, highlights and text boxes at places in the uploaded PDF. Returns the names of the new text boxes."""
    scene = extract(path)
    plan = Plan(fixed={e.id for e in scene.elements})
    for job in jobs:
        if job.task == REMOVE:
            _remove(scene, plan, job)
    source = path
    if plan.targets:
        source = copy.with_name("removed.pdf")
        execute(scene, plan, source, None)
    with pymupdf.open(source) as doc:
        before = _names(doc)
        for number, page in enumerate(doc):
            doc.xref_set_key(page.xref, ORIGIN, str(number))
        for job in jobs:
            if job.task == HIGHLIGHT:
                _highlight(doc, scene, job)
        for job in jobs:
            if job.task == "field":
                tools.DOCUMENT_TOOLS["field"](doc, job.page, job.box, {})
        doc.save(copy, garbage=3, deflate=True)
    with pymupdf.open(copy) as doc:                           # new fields are listed on their pages only in the saved file
        return frozenset(_names(doc) - before)


def _names(doc: pymupdf.Document) -> set[str]:
    return {w.field_name for page in doc for w in page.widgets() if w.field_name}


def _share(a: Box, b: Box) -> float:
    return max(0.0, overlap_1d(a[0], a[2], b[0], b[2])) * max(0.0, overlap_1d(a[1], a[3], b[1], b[3])) / max(area(a), 0.01)


def _remove(scene: Scene, plan: Plan, job: Job) -> None:
    """Whole elements under the marking; of a text that is only partly marked, the marked words."""
    for e in scene.on_page(job.page, "text", "image", "shape"):
        if _share(e.bbox, job.box) > UNDER:
            plan.set(e, "present", False)
        elif e.kind == "text" and (words := _marked_words(e, job.box)):
            left = " ".join(w.text for line in e.lines for w in line.words if id(w) not in words)
            plan.set(e, "text", left)


def _marked_words(e: Element, box: Box) -> set[int]:
    return {id(w) for line in e.lines for w in line.words if box[0] <= (w.x + w.x1) / 2 <= box[2] and box[1] <= w.baseline - 0.3 * w.style["size"] <= box[3]}


def _highlight(doc: pymupdf.Document, scene: Scene, job: Job) -> None:
    page = doc[job.page]
    for e in scene.on_page(job.page, "text"):
        for line in e.lines:
            words = [w for w in line.words if id(w) in _marked_words(e, job.box)]
            if words:
                mark = page.add_highlight_annot(pymupdf.Rect(min(w.x for w in words), line.bbox[1], max(w.x1 for w in words), line.bbox[3]))
                mark.update()


def _limit(model: dict, analysis: Analysis, scene: Scene, marks: Marks, assets: Path, folder: Path) -> None:
    """Changes the rules of a model that was just read, for this PDF only."""
    rules, limits = model["rules"], analysis.limits
    zoom = [r for r in rules if r["type"] in ("derive", "button") and r["enabled"]]
    if analysis.is_only:
        for rule in rules:
            rule["enabled"] = False
    if marks:
        limits = replace(limits, skip=[key for key in limits.skip if key != "zoom"])
        if any(r["type"] == "derive" for r in zoom):
            for rule in zoom:
                rule["enabled"] = True
        else:
            for rule in zoom:
                rule["enabled"] = False
            rules += _standard_zoom(scene.page_sizes[min(marks)], folder)
    apply_guidance(model, limits, assets)
    if (limits.even_buttons or limits.balanced) and not any(r["type"] == "derive" and r["enabled"] for r in rules):
        analysis.ignored.append({"text": "Buttons of equal size" if limits.even_buttons else "Balanced enlarged content", "why": "No enlarged pages are made in this PDF, so there are no buttons to size and no content to place. Mark the areas in a reference PDF, or use a model that learned them."})


def _standard_zoom(size: tuple[float, float], folder: Path) -> list[dict]:
    """Enlarged pages for a model that never saw any: as large as possible, with a close button."""
    width, height = size
    cross, picture = [width - CLOSE_EDGE - CLOSE_SIZE, CLOSE_EDGE, width - CLOSE_EDGE, CLOSE_EDGE + CLOSE_SIZE], folder / "close.png"
    with pymupdf.open() as doc:
        page = doc.new_page(width=CLOSE_SIZE, height=CLOSE_SIZE)
        middle = CLOSE_SIZE / 2
        page.draw_circle((middle, middle), middle - 1, color=(0.6, 0.6, 0.6), fill=(0.9, 0.9, 0.9))
        for a, b in (((-4, -4), (4, 4)), ((-4, 4), (4, -4))):
            page.draw_line((middle + a[0], middle + a[1]), (middle + b[0], middle + b[1]), width=1.5)
        page.get_pixmap(dpi=300, alpha=True).save(picture)
    common = {"role": None, "kind": "page", "property": "present", "alternatives": [], "slots": [], "warning": "", "enabled": True, "looks": tools.standard_look()}
    return [common | {"id": STANDARD_ZOOM, "type": "derive", "where": "Marked places", "what": "enlarge on a new page", "size": [width, height], "at": "end", "center": [0.5, 0.5], "clickable": True,
                      "button": "Clickable area", "policy": {"frame": [width - 2 * FRAME_MARGIN[0], height - 2 * FRAME_MARGIN[1]], "band": [0.0, 1.0]}},
            common | {"id": f"{STANDARD_ZOOM}_close", "type": "button", "where": "Enlarged pages", "what": "add a close button", "when": "always", "leads": "source", "asset": str(picture), "box": cross,
                      "button": "Close"}]


def fields_on_enlarged_pages(path: Path, names: frozenset[str]) -> None:
    """The text boxes that were asked for also appear where their place is enlarged."""
    if not names:
        return
    with pymupdf.open(path) as doc:
        zooms, forms = read_zooms(doc), FormWriter(doc, None)
        for zoom in zooms:
            if zoom.source is None:
                continue
            there = {w.field_name for w in doc[zoom.page].widgets()}
            for xref, box in [(w.xref, tuple(w.rect)) for w in doc[zoom.source].widgets() if w.field_name in names - there and _center_in(tuple(w.rect), zoom.area)]:
                forms.copy_place(xref, zoom.page, zoom.there(box), zoom.scale)
        content = doc.tobytes(garbage=3, deflate=True)
    path.write_bytes(content)


# ---------------------------------------------------------------------------
# Wishes in words, after the model
# ---------------------------------------------------------------------------

def finish(document_id: str, jobs: list[Job]) -> list[str]:
    """Does the wishes in words on version 1, which stays one version. Returns what was not possible."""
    base, notes = store.folder("documents", document_id), []
    wishes = sorted((j for j in jobs if j.task == "request"), key=lambda j: LAST.index(j.request.action) + 1 if j.request.action in LAST else 0)
    try:
        for job in wishes:
            if job.request.action != "delete_page" and (why := _do(document_id, job)):
                notes.append(f"“{job.said}”: {why}")
        gone = {n for j in wishes if j.request.action == "delete_page" and (n := _place(document_id, j.request.page)) is not None}
        if gone:
            _delete(document_id, gone)
    except ValueError as error:
        raise ValueError(f"The instructions could not be carried out: {error}") from error
    finally:
        _as_one_version(base)
    return notes


def _origins(document_id: str) -> list[int | None]:
    """For every page: its number in the uploaded PDF, or None when it was made since."""
    with pymupdf.open(tools.current(document_id)) as doc:
        values = [doc.xref_get_key(page.xref, ORIGIN) for page in doc]
    return [int(value) if kind == "int" else None for kind, value in values]


def _place(document_id: str, said: int | None) -> int | None:
    """Where a page of the uploaded PDF, counted from 1 (-1: the last), is now."""
    origins = _origins(document_id)
    wanted = max((n for n in origins if n is not None), default=0) if said is not None and said < 0 else (said or 1) - 1
    return origins.index(wanted) if wanted in origins else None


def _do(document_id: str, job: Job) -> str | None:
    request, moved = job.request, {}
    for name in ("page", "target_page"):
        said = getattr(request, name)
        if said is not None and not (name == "target_page" and request.action == "move_page"):
            place = _place(document_id, said)
            if place is None:
                return "This page is no longer in the PDF."
            moved[name] = place + 1
    kept = [at for at, origin in enumerate(_origins(document_id)) if origin is not None]
    return assistant.carry_out(document_id, request.model_copy(update=moved), job.said, kept)


def _delete(document_id: str, gone: set[int]) -> None:
    """Pages, and the enlarged pages of their parts."""
    zooms = tools.elements(document_id)["zooms"]
    gone |= {z["page"] for z in zooms if z["source"] in gone}
    pages = {e["id"] for e in tools.elements(document_id)["elements"] if e["kind"] == "page" and e["page"] in gone}
    changes.apply_all(document_id, dict.fromkeys(pages), [])


def _as_one_version(base: Path) -> None:
    """Everything done while processing is the first version, so one undo leads back to the upload."""
    info = store.read(base / "info.json")
    with pymupdf.open(base / f"v{info['version']}.pdf") as doc:
        for page in doc:
            doc.xref_set_key(page.xref, ORIGIN, "null")
        content = doc.tobytes(garbage=3, deflate=True)
    (base / "v1.pdf").write_bytes(content)
    for number in range(2, info["version"] + 1):
        (base / f"v{number}.pdf").unlink(missing_ok=True)
    store.write(base / "info.json", {k: v for k, v in info.items() if k != "updated"} | {"version": 1})

"""Keeps enlarged pages up to date after the PDF was edited.

The rules, in short:
- An enlarged page shows what its button covers on the original page. Moving or resizing that button changes the area; text or
  a picture that grows out of the area by an edit is followed.
- Everything inside the area is drawn again when it changed. What was made by hand on the enlarged page stays: things added
  there, things moved, resized or removed there. Those that belong to a place in the content move along with it.
- Text boxes in the area have a second place on the enlarged page, which shares what is typed.
- A page whose content was put in another order by hand keeps that order: changes are made to its elements one by one.
- Nothing is changed on a page whose relation to a button is not certain.
"""
import logging
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pymupdf

from engine.cutoff import cut_note, cut_pictures, with_borders
from engine.derive import jumps_in
from engine.execute import edit_page
from engine.expand import TEXT_MARKS, _only, mark_crop, page_drawings, place_for, show_part
from engine.extract import extract
from engine.fonts import add_resource
from engine.forms import FormWriter
from engine.plan import Plan
from engine.scene import Box, Element, Scene, contains, touches, union
from engine.segment import Part, _center_in, fit_scale, iou
from engine.zoomlinks import CROP_MARK, LEAST_PAGE_MARGIN, Zoom, forget_zoom, read_zooms, same_picture, write_zoom

log = logging.getLogger("patterns")

MOVED = 0.2                  # points; smaller differences are rounding
LEAST_AREA = 5.0             # points
EXACT, LOOSE = 0.75, 3.0     # how far a copy may be from its place, times the scale: made by this program, or by another one
COMPARE_SCALE = 1.5          # pixels per point when content is compared
VISIBLE_DIFFERENCE = 12      # of 255
SAME_SIZE = 0.05             # share by which letter sizes of copies may differ
SAME_FIELD_PLACE = 0.4
DIFFERENT_GREY = 40          # of 255, for spots of four by four points
SAME_LOOK = 0.002            # share of a page that may look different when it is drawn again
REARRANGED = 0.3             # share of the content that stands in other places
PHOTO_COVERS = 0.6           # overlap of a picture with the place of the whole area
# What a text says and how it looks is the same on both pages; place and size are each page's own.
SHARED = {"text": ("text", "font", "bold", "italic", "color", "opacity"), "shape": ("fill", "stroke", "opacity"), "image": ("opacity",)}


@dataclass
class Outcome:
    updated: list[int] = field(default_factory=list)      # enlarged pages that were changed, by their number in the new file
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# What stands where
# ---------------------------------------------------------------------------

@dataclass
class _Compared:
    """An enlarged page beside the area it was made from."""
    copies: dict[int, int] = field(default_factory=dict)       # element of the enlarged page -> element of the source page
    changed: dict[int, int] = field(default_factory=dict)      # the same for copies that were changed by hand
    own: list[int] = field(default_factory=list)               # made on the enlarged page
    missing: list[int] = field(default_factory=list)           # elements of the area that the enlarged page does not show


def _belongs(e: Element, box: Box) -> bool:
    return _center_in(e.bbox, box) if e.kind == "text" else touches(e.bbox, box, -0.5)


def _near(a: float, b: float, limit: float) -> bool:
    return abs(a - b) <= limit


class _Copies:
    """Finds the source element an element of the enlarged page is a copy of."""

    def __init__(self, source: Scene, zoom: Zoom, page_size, limit: float):
        self.zoom, self.size, self.limit = zoom, page_size, limit * max(1.0, zoom.scale)
        self.content = source.on_page(zoom.source, "text", "image", "shape") if zoom.source is not None else []
        self.words = defaultdict(list)
        for e in self.content:
            if e.kind == "text":
                for line in e.lines:
                    for w in line.words:
                        self.words[w.text].append((e, w))

    def _place(self, x: float, y: float) -> tuple[float, float]:
        return x * self.zoom.scale + self.zoom.move[0], y * self.zoom.scale + self.zoom.move[1]

    def word_at(self, word, any_look: bool = False) -> Element | None:
        def fits(w) -> bool:
            x, y = self._place(w.x, w.baseline)
            if not _near(y, word.baseline, self.limit) or not _near(w.style["size"] * self.zoom.scale, word.style["size"], SAME_SIZE * word.style["size"] + 0.1):
                return False
            if not any_look and any(w.style[k] != word.style[k] for k in ("font", "bold", "italic", "color", "opacity")):
                return False
            if w.text == word.text:
                return _near(x, word.x, self.limit)
            at_edge = word.x1 > self.size[0] - 2 * word.style["size"] or word.x < 2 * word.style["size"]
            return at_edge and word.text in w.text and x - self.limit <= word.x <= self._place(w.x1, 0)[0] + self.limit      # cut by the edge of the page
        for e, w in self.words.get(word.text, ()):
            if fits(w):
                return e
        if word.x1 > self.size[0] - 2 * word.style["size"] or word.x < 2 * word.style["size"]:
            return next((e for pairs in self.words.values() for e, w in pairs if fits(w)), None)
        return None

    def of(self, e: Element, any_look: bool = False) -> Element | None:
        if e.kind == "text":
            found = [self.word_at(w, any_look) for line in e.lines for w in line.words]
            return max(found, key=lambda f: sum(f is o for o in found)) if found and all(found) else None
        same_kind = [s for s in self.content if s.kind == e.kind]
        if e.kind == "image":
            return next((s for s in same_kind if s.props.get("pixels") and e.props.get("pixels") and same_picture(s, e) and self._same_box(s.raw["full"], e.raw["full"])), None)
        other_look = lambda s: sum(s.props.get(k) != e.props.get(k) for k in SHARED["shape"])
        here = [s for s in same_kind if self._same_box(s.bbox, e.bbox) and (any_look or not other_look(s))]
        return min(here, key=lambda s: (other_look(s), sum(abs(a - b) for a, b in zip(self.zoom.there(s.bbox), e.bbox))), default=None)      # outlines often lie on each other

    def _same_box(self, source: Box, there: Box) -> bool:
        return all(_near(a, b, self.limit + 0.5) for a, b in zip(self.zoom.there(source), there))

    def shows(self, e: Element, shown: list[Element]) -> bool:
        """Whether any visible bit of this source element is on the enlarged page."""
        page = (0.0, 0.0, *self.size)
        if e.kind != "text":
            place = self.zoom.there(e.bbox)
            if not touches(place, page, -1):
                return True                                   # beyond the edge of the page: nothing was taken away by hand
            return any(self.of(o, True) is e for o in shown if o.kind == e.kind)
        expected = [(w.text, *self._place(w.x, w.baseline)) for line in e.lines for w in line.words]
        expected = [v for v in expected if 0 < v[1] < self.size[0] - 4 and 0 < v[2] < self.size[1]]
        there = [w for o in shown if o.kind == "text" for line in o.lines for w in line.words]
        return not expected or any(w.text == t and _near(w.x, x, self.limit) and _near(w.baseline, y, self.limit) for t, x, y in expected for w in there)


def _compare(before: Scene, zoom: Zoom, enlarged: Scene, page: int, limit: float, after: dict[int, Element | None] | None = None) -> _Compared:
    """`after`: what the source elements are now, for hand-changed copies that already have the new wording."""
    finder = _Copies(before, zoom, enlarged.page_sizes[page], limit)
    result, shown = _Compared(), [e for e in enlarged.on_page(page, "text", "image", "shape") if not _is_blank(e)]
    rest = []
    for e in shown:
        source = finder.of(e)
        if source:
            result.copies[e.id] = source.id
        else:
            rest.append(e)
    missing = [e for e in finder.content if _belongs(e, zoom.area) and not finder.shows(e, shown)]
    in_place = [e for e in finder.content if _belongs(e, zoom.area) and e not in missing]
    for e in rest:
        same_place = finder.of(e, any_look=True)              # another colour or font, at the same place
        twin = same_place if same_place in in_place and same_place.id not in result.copies.values() else _twin(e, missing, zoom, after or {})
        if twin:
            result.changed[e.id] = twin.id
            if twin in missing:
                missing.remove(twin)
        else:
            result.own.append(e.id)
    result.missing = [e.id for e in missing]
    return result


def _is_blank(e: Element) -> bool:
    """What MuPDF leaves behind where a picture was taken off."""
    return e.kind == "image" and bool(e.props.get("pixels")) and tuple(e.props["pixels"].size) == (1, 1)


def _twin(e: Element, missing: list[Element], zoom: Zoom, after: dict[int, Element | None]) -> Element | None:
    """The source element that `e` was, before somebody moved or changed it on the enlarged page."""
    distance = lambda s: sum(abs(a - b) for a, b in zip(zoom.there(s.bbox), e.bbox))
    same_kind = [s for s in missing if s.kind == e.kind]
    if e.kind == "text":
        alike = [s for s in same_kind if e.text == s.text or (after.get(s.id) and after[s.id].text == e.text)]
    elif e.kind == "image":
        alike = [s for s in same_kind if e.props.get("pixels") and s.props.get("pixels") and same_picture(s, e)]
    else:
        alike = [s for s in same_kind if all(s.props.get(k) == e.props.get(k) for k in ("shape", "fill", "stroke"))]
    alike = alike or [s for s in same_kind if iou(zoom.there(s.bbox), e.bbox) > 0.3]
    return min(alike, key=distance, default=None)


def _counterparts(before: Scene, page: int, after: Scene, new_page: int) -> dict[int, Element | None]:
    """What became of every element of the source page. None: it is gone."""
    result: dict[int, Element | None] = {}
    old, new = before.on_page(page, "text", "image", "shape"), after.on_page(new_page, "text", "image", "shape")
    left = list(new)
    content = lambda e: e.text if e.kind == "text" else e.props["pixels"].digest if e.kind == "image" and e.props.get("pixels") else e.props.get("shape")
    close = lambda a, b: sum(abs(x - y) for x, y in zip(a.bbox, b.bbox))
    steps = [lambda a, b: content(a) == content(b) and close(a, b) < 1 and all(a.props.get(k) == b.props.get(k) for k in SHARED[a.kind]),
             lambda a, b: a.kind != "shape" and content(a) == content(b),
             lambda a, b: iou(a.bbox, b.bbox) > 0.3 or (_near(a.bbox[0], b.bbox[0], 2) and _near(a.bbox[1], b.bbox[1], 4)),
             lambda a, b: a.kind == "shape" and all(a.props.get(k) == b.props.get(k) for k in ("shape", "fill", "stroke"))]
    for fits in steps:
        for e in old:
            if e.id not in result:
                match = min((n for n in left if n.kind == e.kind and fits(e, n)), key=lambda n: close(e, n), default=None)
                if match:
                    result[e.id] = match
                    left.remove(match)
    open_ = [e for e in old if e.id not in result]
    for kind in ("text", "image", "shape"):                   # one edit at a time: a single one left on both sides is the edited one
        a, b = [e for e in open_ if e.kind == kind], [n for n in left if n.kind == kind]
        if len(a) == len(b) == 1:
            result[a[0].id] = b[0]
    return {e.id: result.get(e.id) for e in old}


# ---------------------------------------------------------------------------
# Edits made on the enlarged page
# ---------------------------------------------------------------------------

def also_on_source(scene: Scene, zooms: list[Zoom], e: Element, changes: dict) -> tuple[Element, dict, bool] | None:
    """The element of the original page a change on an enlarged page is also meant for: wording and look, not place or size.

    Returns that element, the changes for it, and whether the enlarged page then needs no change of its own."""
    zoom = next((z for z in zooms if z.page == e.page and z.source is not None), None)
    shared = {k: v for k, v in changes.items() if k in SHARED.get(e.kind, ()) and v != e.props.get(k)}
    if zoom is None or not shared:
        return None
    compared = _compare(scene, zoom, scene, zoom.page, LOOSE)
    source = scene.by_id.get(compared.copies.get(e.id, compared.changed.get(e.id)))
    if source is None:
        return None
    wanted = {k: v for k, v in shared.items() if source.props.get(k) == e.props.get(k)}      # already different there: changed by hand before
    return (source, wanted, e.id in compared.copies and wanted.keys() == changes.keys()) if wanted else None


# ---------------------------------------------------------------------------
# Synchronising
# ---------------------------------------------------------------------------

def synchronise(before: Path, after: Path, is_everywhere: bool = False, expected: set[int] = frozenset()) -> Outcome:
    """Brings the enlarged pages of `after` up to date; the file is changed. `before` has a record for every relation.

    `is_everywhere`: the edit was made on every page by itself, so the enlarged pages have it already.
    `expected`: enlarged pages that were removed on purpose, together with their buttons."""
    outcome = Outcome()
    with tempfile.TemporaryDirectory(dir=after.parent, prefix="sync-", ignore_cleanup_errors=True) as folder:
        work, scenes = Path(folder) / "work.pdf", _Scenes(before)
        with pymupdf.open(before) as old, pymupdf.open(after) as new:
            earlier, now = {z.id: z for z in read_zooms(old)}, read_zooms(new)
            if not earlier:
                return outcome
            _tell_deleted(outcome, old, {i: z for i, z in earlier.items() if z.page not in expected}, {z.id for z in now})
            edited, jumps = _Scenes(after), jumps_in(new)
            jobs = [job for zoom in now if zoom.id in earlier and (job := _job(old, new, earlier[zoom.id], zoom, jumps, scenes, edited, is_everywhere, outcome))]
            if not jobs:
                return outcome
            new.save(work, garbage=0)                         # object numbers stay, so the records in `jobs` stay right
        for job in jobs:
            _carry_out(job, work, scenes, Path(folder), outcome)
        done = after.with_suffix(".synced.pdf")
        with pymupdf.open(work) as doc:
            doc.save(done, garbage=3, deflate=True)
        after.write_bytes(done.read_bytes())
        done.unlink()
    outcome.updated.sort()
    return outcome


class _Scenes:
    """Pages of one file, read when needed."""

    def __init__(self, path: Path):
        self.path, self._read = path, {}

    def page(self, number: int) -> Scene:
        if number not in self._read:
            self._read[number] = extract(self.path, {number})
        return self._read[number]


@dataclass
class _Job:
    was: Zoom
    zoom: Zoom                                # as it is to be; `move` and `scale` are found when it is drawn
    is_redrawn: bool                          # False: only the record changed
    is_deleted: bool = False
    is_button_moved: bool = False


def _tell_deleted(outcome: Outcome, old, earlier: dict[str, Zoom], left: set[str]) -> None:
    for zoom in earlier.values():
        if zoom.id not in left and zoom.source is not None:
            outcome.notes.append(f"Enlarged page {zoom.page + 1} was deleted. A button on page {zoom.source + 1} that opened it now leads nowhere: remove it or let it open another page.")


def _annot_box(doc: pymupdf.Document, page: int, xref: int | None) -> Box | None:
    if xref is None or xref not in {x for x, _, _ in doc[page].annot_xrefs()}:
        return None
    x0, y0, x1, y1 = (float(v) for v in doc.xref_get_key(xref, "Rect")[1].strip("[]").split())
    sheet = doc[page]
    turned = sheet.rotation
    sheet.set_rotation(0)
    box = tuple((pymupdf.Rect(x0, y0, x1, y1) * sheet.transformation_matrix).normalize())
    sheet.set_rotation(turned)
    return box


Jumps = dict[int, list[tuple[Box, int, int]]]     # page -> what leads to other pages there: box, target, object number


def _opens(jumps: Jumps, xref: int, page: int, target: int) -> bool:
    return any(x == xref and t == target for _, t, x in jumps.get(page, ()))


def _job(old, new, was: Zoom, zoom: Zoom, jumps: Jumps, scenes: _Scenes, edited: _Scenes, is_everywhere: bool, outcome: Outcome) -> _Job | None:
    name = f"Enlarged page {zoom.page + 1}"
    if zoom.source is None:
        outcome.notes.append(f"The page that {name.lower()} was made from was deleted, so {name.lower()} stays as it is.")
        return _Job(was, zoom, False, True)
    if was.source is None:
        return None
    limits = (0.0, 0.0, *_size(new, zoom.source))
    box_then, box = _annot_box(old, was.source, was.opener), _annot_box(new, zoom.source, zoom.opener)
    if zoom.opener and (box is None or not _opens(jumps, zoom.opener, zoom.source, zoom.page)):
        outcome.notes.append(f"{name} has lost its button on page {zoom.source + 1}. The page was kept; delete it with “Page order” if you do not need it.")
        zoom, box = replace(zoom, opener=None), None
        is_lost = True
    else:
        is_lost = False
    if zoom.opener is None:
        found = _new_opener(jumps, zoom)
        if found:
            zoom, box_then, box = found[0], found[1], found[1]
            is_lost = True                                    # the record has to be written
    if box and box_then and any(abs(a - b) > MOVED for a, b in zip(box, box_then)):
        shown = _on_page(tuple(b + i for b, i in zip(box, zoom.inset)), limits)
        return _Job(was, replace(zoom, area=shown), True, is_button_moved=True)
    if not is_everywhere and _differs(old, was, new, zoom):
        return _Job(was, replace(zoom, area=_followed(scenes.page(was.source), was, edited.page(zoom.source), zoom, box, limits)), True)
    return _Job(was, zoom, False) if is_lost else None


def _size(doc, page: int) -> tuple[float, float]:
    box = doc[page].cropbox
    return box.width, box.height


def _new_opener(jumps: Jumps, zoom: Zoom) -> tuple[Zoom, Box] | None:
    """A button drawn on the area later, that opens the page, takes the place of the lost one."""
    for box, target, xref in jumps.get(zoom.source, ()):
        if target == zoom.page and iou(box, zoom.area) > 0.5:
            return replace(zoom, opener=xref, inset=tuple(a - b for a, b in zip(zoom.area, box))), box
    return None


def _on_page(box: Box, limits: Box) -> Box:
    x0, y0 = min(max(box[0], 0.0), limits[2] - LEAST_AREA), min(max(box[1], 0.0), limits[3] - LEAST_AREA)
    return x0, y0, min(max(box[2], x0 + LEAST_AREA), limits[2]), min(max(box[3], y0 + LEAST_AREA), limits[3])


def _followed(before: Scene, was: Zoom, after: Scene, zoom: Zoom, box: Box | None, limits: Box) -> Box:
    """The area with those of its elements that were wholly inside and became larger."""
    base = _on_page(tuple(b + i for b, i in zip(box, zoom.inset)), limits) if box else zoom.area
    now = _counterparts(before, was.source, after, zoom.source)
    inside = [now[e.id].bbox for e in before.on_page(was.source, "text", "image", "shape") if now.get(e.id) and contains(was.area, e.bbox, 3.0) and _center_in(now[e.id].bbox, was.area)]
    return _on_page(union([base, *inside]), limits)


# -- has the content changed? --------------------------------------------------

def _marks(doc, page: int, box: Box) -> list[tuple]:
    sheet = doc[page]
    return sorted((a.type[1], tuple(round(v, 1) for v in a.rect), str(a.colors), round(a.opacity, 2)) for a in sheet.annots() if a.type[1] in TEXT_MARKS and touches(tuple(a.rect), box))


@dataclass
class _Field:
    xref: int
    name: str
    box: Box
    look: tuple


def _fields(doc, page: int) -> list[_Field]:
    """Everything on a page that takes input; buttons are not."""
    return [_Field(w.xref, w.field_name or "", tuple(w.rect), (w.field_type_string, str(w.fill_color), str(w.border_color), str(w.text_color), w.text_font, round(w.text_fontsize or 0, 2), w.border_width,
                                                               w.text_maxlen, doc.xref_get_key(w.xref, "Q")[1]))
            for w in doc[page].widgets() if w.field_type != pymupdf.PDF_WIDGET_TYPE_BUTTON]


def _differs(old, was: Zoom, new, zoom: Zoom) -> bool:
    if old[was.source].read_contents() != new[zoom.source].read_contents():
        a, b = (np.frombuffer(p.samples, np.uint8).astype(int) for p in (_colors(old, was.source, was.area), _colors(new, zoom.source, was.area)))
        if a.shape != b.shape or int(np.abs(a - b).max(initial=0)) > VISIBLE_DIFFERENCE:
            return True
    if _marks(old, was.source, was.area) != _marks(new, zoom.source, was.area):
        return True
    inside = lambda doc, page: Counter((f.name, tuple(round(v, 1) for v in f.box), f.look) for f in _fields(doc, page) if _center_in(f.box, was.area))
    return inside(old, was.source) != inside(new, zoom.source)


def _colors(doc, page: int, box: Box) -> pymupdf.Pixmap:
    sheet = doc[page]
    turned = sheet.rotation
    sheet.set_rotation(0)
    pix = sheet.get_pixmap(matrix=pymupdf.Matrix(COMPARE_SCALE, COMPARE_SCALE), clip=pymupdf.Rect(box), annots=False, colorspace=pymupdf.csRGB, alpha=False)
    sheet.set_rotation(turned)
    return pix


# -- drawing it again -----------------------------------------------------------

def _carry_out(job: _Job, work: Path, scenes: _Scenes, folder: Path, outcome: Outcome) -> None:
    """One enlarged page. When it fails, the file is as it was before this page, and the user is told."""
    number, is_updated = job.zoom.page, False
    attempt = folder / f"page{number}.pdf"
    try:
        if job.is_redrawn:
            is_updated = _Refresh(job, work, scenes, folder, outcome.notes).run(attempt)
        else:
            with pymupdf.open(work) as doc:
                forget_zoom(doc, number) if job.is_deleted else write_zoom(doc, job.zoom)
                doc.save(attempt, garbage=0)
    except Exception:                                         # the user's own edit must not be lost because of its consequence
        log.exception("Enlarged page %s could not be updated", number + 1)
        outcome.notes.append(f"Enlarged page {number + 1} could not be updated and still shows the earlier content. Please check it.")
        return
    work.write_bytes(attempt.read_bytes())
    attempt.unlink()
    if is_updated:
        outcome.updated.append(number)


def _is_same(a: Element, b: Element) -> bool:
    return all(_near(x, y, MOVED) for x, y in zip(a.bbox, b.bbox)) and all(a.props.get(k) == b.props.get(k) for k in SHARED[a.kind]) and not _other_picture(a, b)


def _other_picture(a: Element, b: Element) -> bool:
    pictures = [e.props.get("pixels") for e in (a, b)]
    return a.kind == "image" and all(pictures) and pictures[0].digest != pictures[1].digest


def _has_marked_crop(doc, page: int) -> bool:
    return any(doc.xref_get_key(xref, CROP_MARK)[1] == "true" for xref, _ in page_drawings(doc, doc[page]))


def _look_difference(a: Path, b: Path, page: int) -> float:
    """Share of the page that looks different."""
    views = []
    for path in (a, b):
        with pymupdf.open(path) as doc:
            pix = doc[page].get_pixmap(colorspace=pymupdf.csGRAY, alpha=False, annots=False)
            pix.shrink(2)                                     # so that edges drawn a little differently do not count
            views.append(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride).astype(int))
    if views[0].shape != views[1].shape:
        return 1.0
    return float((np.abs(views[0] - views[1]) > DIFFERENT_GREY).mean())


class _Unchangeable(Exception):
    """The enlarged page cannot be drawn again without damage."""


class _Refresh:
    def __init__(self, job: _Job, work: Path, scenes: _Scenes, folder: Path, notes: list[str]):
        self.was, self.zoom, self.work, self.folder, self.notes = job.was, job.zoom, work, folder, notes
        self.is_button_moved = job.is_button_moved
        self.scenes, self.before = scenes, scenes.page(job.was.source)
        self.source = extract(work, {job.zoom.source})
        self.after = _counterparts(self.before, job.was.source, self.source, job.zoom.source)
        with pymupdf.open(scenes.path) as old:
            self.old_fields = _fields(old, job.was.source)

    def run(self, target: Path) -> bool:
        """Writes the file with the new page. False: nothing on it had to change."""
        whole = extract(self.work, {self.zoom.page})
        self.zoom.is_arranged = self.was.is_arranged or self._is_rearranged(whole) or not self._looks_the_same_when_drawn_again()
        if self.zoom.is_arranged:
            return self._change_in_place(whole, target)
        self._draw_again(whole, target)
        return True

    def _is_rearranged(self, whole: Scene) -> bool:
        """Whether much of the content stands elsewhere on a page that another program made, so that it was put there by hand."""
        with pymupdf.open(self.work) as doc:
            if _has_marked_crop(doc, self.zoom.page):
                return False
        finder = _Copies(self.before, self.was, whole.page_sizes[self.zoom.page], LOOSE)
        there = [w for e in whole.on_page(self.zoom.page, "text") for line in e.lines for w in line.words]
        elsewhere = Counter(w.text for w in there if finder.word_at(w, True) is None)
        content = Counter(w.text for e in finder.content if e.kind == "text" and _belongs(e, self.was.area) for line in e.lines for w in line.words)
        found = _compare(self.before, self.was, whole, self.zoom.page, LOOSE, self.after)
        moved = sum(iou(self.was.there(self.before.by_id[s].bbox), whole.by_id[i].bbox) < 0.5 for i, s in found.changed.items())
        return sum((elsewhere & content).values()) > REARRANGED * sum(content.values()) or moved > REARRANGED * (len(found.copies) + len(found.changed))

    def _looks_the_same_when_drawn_again(self) -> bool:
        """Tried once on a page that another program made: drawn again without any change, it has to look as it did."""
        earlier = self.scenes.path
        with pymupdf.open(earlier) as doc:
            if _has_marked_crop(doc, self.was.page):
                return True
        attempt = self.folder / "trial.pdf"
        trial = _Refresh(_Job(self.was, replace(self.was), True), earlier, self.scenes, self.folder, [])
        page = extract(earlier, {self.was.page})
        if self._photo(page, _compare(self.before, self.was, page, self.was.page, LOOSE)) is not None:
            return True                                       # letters look sharper than in a picture of them
        try:
            trial._draw_again(page, attempt, is_trial=True)
        except _Unchangeable:
            return False
        return _look_difference(earlier, attempt, self.was.page) <= SAME_LOOK

    def _draw_again(self, whole: Scene, target: Path, is_trial: bool = False) -> None:
        page = self.zoom.page
        crop, is_marked, rest, bare = self._without_crop(whole)
        limit = EXACT if is_marked else LOOSE
        full, own = _compare(self.before, self.was, whole, page, limit, self.after), _compare(self.before, self.was, rest, page, limit, self.after)
        photo = None if is_marked else self._photo(whole, full)
        if photo is not None:                                 # one picture taken of the whole area is the copy of all of it
            full.missing, own.copies[photo] = [], -1
            own.own = [i for i in own.own if i != photo]
        elif not is_marked and len(full.missing) > len(full.copies) + len(full.changed):
            raise _Unchangeable("shows its content in another way")
        cut_before = [] if is_trial else self._cut_before()
        # A picture written into the page has no data to compare and cannot be changed by hand: in our own copy it is as it was.
        changed = {s for i, s in full.changed.items() if not (is_marked and whole.by_id[i].kind == "image" and not whole.by_id[i].props.get("pixels"))}
        hidden = [self.after[i].id for i in {*full.missing} - set(cut_before) | changed if self.after.get(i)]
        with pymupdf.open(self.work) as doc:
            if not is_trial:                                  # pictures the area shows only a piece of
                cut = cut_pictures(doc, self.source, self.zoom.source, self.zoom.area, hidden)
                hidden += cut
                self._tell_cut(cut, {self.after[i].id for i in cut_before if self.after.get(i) and i not in full.copies.values()})
            self._fit(doc, hidden)
        with pymupdf.open(bare) as doc:
            if crop is None and (stuck := [i for i in own.copies if rest.by_id[i].kind == "image" and not rest.by_id[i].raw.get("xref")]):
                raise _Unchangeable(f"{len(stuck)} picture(s) written into the page cannot be taken off")
            turned = doc[page].rotation
            doc[page].set_rotation(0)
            drawing = self._draw_crop(doc, hidden, is_trial)
            plan = self._plan(rest, own)
            if crop:
                _set_drawing(doc, page, crop, drawing)
                if plan.targets:
                    edit_page(doc, rest, plan, page, self.notes)
            else:
                self._put_between(doc, rest, own, plan, drawing)
            self._update_fields(doc)
            doc[page].set_rotation(turned)
            write_zoom(doc, self.zoom)
            doc.save(target, garbage=0)

    # -- the copy ---------------------------------------------------------------

    def _cut_before(self) -> list[int]:
        """Pictures that are not on the enlarged page because the area cut through them; they come back when it takes them whole."""
        with pymupdf.open(self.scenes.path) as doc:
            return cut_pictures(doc, self.before, self.was.source, self.was.area)

    def _tell_cut(self, cut: list[int], known: set[int]) -> None:
        count = sum(self.source.by_id[i].kind == "image" and i not in known for i in cut)
        if count:
            self.notes.append(cut_note(count, self.zoom.page))

    def _photo(self, whole: Scene, full: _Compared) -> int | None:
        if full.copies or not full.missing:
            return None
        place = self.was.there(self.was.area)
        return next((e.id for e in whole.on_page(self.zoom.page, "image") if e.id in full.own and iou(e.bbox, place) > PHOTO_COVERS), None)

    def _without_crop(self, whole: Scene) -> tuple[str | None, bool, Scene, Path]:
        """Name of the drawing that holds the enlarged copy (None when the copy is part of the page), whether it was marked, and the page without it."""
        page, bare = self.zoom.page, self.folder / "bare.pdf"
        with pymupdf.open(self.work) as doc:
            drawings = page_drawings(doc, doc[page])
            marked = [name for xref, name in drawings if doc.xref_get_key(xref, CROP_MARK)[1] == "true"]
        copies = _compare(self.before, self.was, whole, page, LOOSE, self.after)
        for name in marked or [name for _, name in drawings]:
            with pymupdf.open(self.work) as doc:
                _set_drawing(doc, page, name, _empty_drawing(doc))
                doc.save(bare, garbage=0)
            rest = extract(bare, {page})
            if marked or self._holds_only_copies(whole, rest, copies):
                return name, bool(marked), rest, bare
        bare.write_bytes(self.work.read_bytes())
        return None, False, whole, bare

    @staticmethod
    def _holds_only_copies(whole: Scene, rest: Scene, compared: _Compared) -> bool:
        """Whether the drawing is an enlarged copy made by an earlier version of this program, and nothing else."""
        place = lambda e: (e.kind, e.text, *(round(v) for v in e.bbox))
        left = Counter(place(e) for e in rest.elements)
        gone = []
        for e in whole.elements:
            if left[place(e)]:
                left[place(e)] -= 1
            elif e.kind in ("text", "image", "shape"):
                gone.append(e.id)
        return bool(gone) and all(i in compared.copies for i in gone)

    def _fit(self, doc, hidden: list[int]) -> None:
        """Scale and place of the area on the enlarged page. An area that kept its size also keeps its scale."""
        zoom, was = self.zoom, self.was
        (w, h), (w0, h0) = ((a[2] - a[0], a[3] - a[1]) for a in (zoom.area, was.area))
        if all(abs(a - b) <= MOVED for a, b in zip(zoom.area, was.area)):
            return
        scene = Scene(self.source.path, self.source.page_sizes, self.source.elements)
        scale, center = zoom.scale, zoom.center
        if not zoom.is_filling:
            x0, y0, x1, y1 = was.there(was.area)
            center = (x0 + x1) / 2, (y0 + y1) / 2
        if abs(w - w0) > 0.5 or abs(h - h0) > 0.5:
            p, size = zoom.padding, scene.page_sizes[zoom.page]
            around = (zoom.area[0] - p, zoom.area[1] - p, zoom.area[2] + p, zoom.area[3] + p)
            frame = tuple(min(f, s) for f, s in zip(zoom.frame, size))
            scale = fit_scale(around, frame) if zoom.is_filling else min(scale, fit_scale(around, tuple(s - LEAST_PAGE_MARGIN for s in size)))
        scale, cx, cy = place_for(doc, scene, Part(zoom.source, zoom.area, hidden), scale, replace(zoom, center=center))
        zoom.scale, zoom.move = scale, (cx - w / 2 * scale - zoom.area[0] * scale, cy - h / 2 * scale - zoom.area[1] * scale)

    def _draw_crop(self, doc, hidden: list[int], is_trial: bool) -> int:
        """The new enlarged copy as a drawing the size of the page. Returns its object number."""
        zoom = self.zoom
        with pymupdf.open(self.work) as original:
            if hidden:                                        # taken out one by one, so that nothing next to them is lost
                plan = Plan(fixed={e.id for e in self.source.elements})
                for i in hidden:
                    plan.set(self.source.by_id[i], "present", False)
                edit_page(original, self.source, plan, zoom.source, [])
            # Elements that touch the area stay whole in the copy; the clip cuts them where the area ends.
            part = Part(zoom.source, zoom.area, hidden)
            with _only(original, self.source, part, with_marks=True) as single:
                sheet, real = doc.new_page(-1), doc[zoom.page]
                for key in ("MediaBox", "CropBox"):
                    if key == "MediaBox" or real.cropbox != real.mediabox:
                        r = real.mediabox if key == "MediaBox" else real.cropbox * ~pymupdf.Matrix(1, 0, 0, -1, 0, real.mediabox.y1)
                        r = pymupdf.Rect(r).normalize()
                        doc.xref_set_key(sheet.xref, key, f"[{r.x0:.4f} {r.y0:.4f} {r.x1:.4f} {r.y1:.4f}]")
                sheet = doc.reload_page(sheet)
                a = zoom.there(zoom.area)
                show_part(sheet, single, zoom.area, zoom.scale, ((a[0] + a[2]) / 2, (a[1] + a[3]) / 2), None if is_trial else with_borders(self.source, part.page, part.box, part.hidden))
                drawing = mark_crop(doc, sheet)
                doc.delete_page(-1)
        return drawing

    def _put_between(self, doc, scene: Scene, own: _Compared, plan: Plan, drawing: int) -> None:
        """First time on a page made by another program: the copy so far is taken off, the new one lies where it lay."""
        page = self.zoom.page
        lowest = min((scene.by_id[i].z for i in own.copies), default=0)
        others = [scene.by_id[i] for i in (*own.own, *own.changed)]
        has_ground = any(e.kind == "page" and e.page == page and e.raw.get("background_drawn") for e in scene.elements) or any(e.z < lowest and touches(e.bbox, self.zoom.there(self.zoom.area)) for e in others)
        if has_ground:
            edit_page(doc, scene, plan, page, self.notes, drawing, {e.id for e in others if e.z >= lowest and plan.targets.get(e.id, {}).get("present") is not False})
            return
        if plan.targets:
            edit_page(doc, scene, plan, page, self.notes)
        name = add_resource(doc, doc[page], "XObject", CROP_MARK, f"{drawing} 0 R")
        pymupdf.TOOLS._insert_contents(doc[page], f"q /{name} Do Q".encode(), 0)

    # -- a page in an order of its own ---------------------------------------------

    def _change_in_place(self, whole: Scene, target: Path) -> bool:
        """Every changed element of the area is changed where it stands on the enlarged page."""
        was, zoom, page = self.was, self.zoom, self.zoom.page
        found = _compare(self.before, was, whole, page, LOOSE, self.after)
        twins = {source: whole.by_id[i] for i, source in (*found.changed.items(), *found.copies.items())}
        free = [whole.by_id[i] for i in found.own]
        plan, undone = Plan(fixed={e.id for e in whole.elements}), 0
        for then in self.before.on_page(was.source, "text", "image", "shape"):
            now = self.after[then.id]
            if not _belongs(then, was.area) or (now and _is_same(then, now)):
                continue
            e = twins.get(then.id) or next((f for f in free if then.kind == f.kind == "text" and then.text in f.text), None)
            if e is None:
                undone += then.id not in found.missing        # what was taken off there by hand needs no change
            elif now is None:
                if e.kind == "text" and e.text != then.text:
                    plan.set(e, "text", e.text.replace(then.text, "", 1).strip())
                else:
                    plan.set(e, "present", False)
            else:
                undone += not self._take_over(plan, e, then, now) or _other_picture(then, now)
                size = e.width / then.width if then.width else zoom.scale
                left, top = (e.bbox[k] + (now.bbox[k] - then.bbox[k]) * size for k in (0, 1))
                self._shift(plan, e, left, top, 1.0 if e.kind == "text" else now.width / then.width if then.width else 1.0)
                if "text" in plan.targets.get(e.id, {}):
                    plan.set(e, "left", left)                 # said, because shorter words would else follow a guessed alignment
        known = {n.id for n in self.after.values() if n}
        undone += sum(n.id not in known and _belongs(n, was.area) for n in self.source.on_page(zoom.source, "text", "image", "shape"))
        name = f"Page {page + 1} is an enlarged page with an order of its own, made by hand"
        if self.is_button_moved:
            self.notes.append(f"{name}. It was kept as it is, although its button on page {zoom.source + 1} covers another area now. To replace it, draw a new “Zoom view” there.")
        if undone:
            self.notes.append(f"{name}. {undone} change(s) on page {zoom.source + 1} could not be made there too. Please check page {page + 1}.")
        with pymupdf.open(self.work) as doc:
            if plan.targets:
                edit_page(doc, whole, plan, page, self.notes)
            write_zoom(doc, replace(zoom, area=was.area))     # what it shows, wherever the button is
            doc.save(target, garbage=0)
        return bool(plan.targets)

    @staticmethod
    def _take_over(plan: Plan, e: Element, then: Element, now: Element) -> bool:
        """The changes of wording and look from `then` to `now`, on the copy `e`. False: it has other words, which stay."""
        is_kept = False
        for prop in SHARED[e.kind]:
            old, new, there = (x.props.get(prop) for x in (then, now, e))
            if new == old or there == new:
                continue
            if there == old:
                plan.set(e, prop, new)
            elif prop == "text" and old and old in there:
                plan.set(e, prop, there.replace(old, new, 1))
            elif prop == "text":
                is_kept = True
        return not is_kept

    # -- what was made by hand on the enlarged page -------------------------------

    def _plan(self, scene: Scene, own: _Compared) -> Plan:
        """Changes to what stands on the enlarged page beside the copy."""
        plan, was, zoom, size = Plan(fixed={e.id for e in scene.elements}), self.was, self.zoom, self.zoom.scale / self.was.scale
        lost, kept_wording = 0, 0
        for i in own.copies:                                  # drawn again with the new copy
            plan.set(scene.by_id[i], "present", False)
        for i, source_id in own.changed.items():
            e, then, now = scene.by_id[i], self.before.by_id[source_id], self.after.get(source_id)
            if now is None or not _belongs(now, zoom.area):
                plan.set(e, "present", False)
                lost += now is not None
                continue
            kept_wording += not self._take_over(plan, e, then, now)
            there, before = zoom.there(now.bbox), was.there(then.bbox)
            self._shift(plan, e, e.bbox[0] + there[0] - before[0], e.bbox[1] + there[1] - before[1], size)
        shown = was.there(was.area)
        strays = 0
        for e in (scene.by_id[i] for i in own.own):
            if (zoom.move, zoom.scale) != (was.move, was.scale) and contains(shown, e.bbox, 1.0) and not (e.kind == "text" and e.props["rotation"]):
                place = was.back(e.bbox)
                if _center_in(place, zoom.area):
                    there = zoom.there(place)
                    self._shift(plan, e, there[0], there[1], size)
                else:
                    strays += 1
        if lost:
            self.notes.append(f"{lost} element(s) changed by hand on enlarged page {zoom.page + 1} are gone from it, because its button no longer covers their original.")
        if kept_wording:
            self.notes.append(f"Text on enlarged page {zoom.page + 1} had other words than the original, so it was kept. Change it there if needed.")
        self._tell_strays(strays)
        return plan

    def _tell_strays(self, count: int) -> None:
        if count:
            self.notes.append(f"{count} thing(s) you added on enlarged page {self.zoom.page + 1} belonged to content that is no longer shown. They were kept where they are; please check them.")

    @staticmethod
    def _shift(plan: Plan, e: Element, left: float, top: float, size: float) -> None:
        if abs(left - e.bbox[0]) > MOVED:
            plan.set(e, "left", left)
        if abs(top - e.bbox[1]) > MOVED:
            plan.set(e, "top", top)
        if abs(size - 1) > 0.005:
            if e.kind == "text":
                plan.set(e, "size", e.props["size"] * size)
            else:
                plan.set(e, "width", e.width * size)
                plan.set(e, "height", e.height * size)

    def _update_fields(self, doc) -> None:
        """Text boxes of the area on the enlarged page, and everything a user put on it as a field or a mark."""
        was, zoom, page = self.was, self.zoom, self.zoom.page
        now, there = _fields(doc, zoom.source), _fields(doc, page)
        open_ = list(now)
        forms = FormWriter(doc, None) if now or there else None
        handled: set[int] = set()
        for then in self.old_fields:
            same = [f for f in open_ if f.name == then.name]
            f = min(same, key=lambda f: sum(abs(a - b) for a, b in zip(f.box, then.box)), default=None)
            if f:
                open_.remove(f)
            twin = next((t for t in there if t.name == then.name and t.xref not in handled and iou(t.box, was.there(then.box)) > SAME_FIELD_PLACE), None)
            if twin:
                handled.add(twin.xref)
            if twin and (f is None or not _center_in(f.box, zoom.area)):
                self._drop(doc, forms, twin.xref)
            elif twin and f.look != then.look:
                self._drop(doc, forms, twin.xref)
                forms.copy_place(f.xref, page, zoom.there(f.box), zoom.scale)
            elif twin:
                self._place(doc, twin.xref, twin.box, tuple(t + a - b for t, a, b in zip(twin.box, zoom.there(f.box), was.there(then.box))))
            elif f and _center_in(f.box, zoom.area) and not _center_in(then.box, was.area):
                self._add_copy(forms, there, f)
        for f in open_:
            if _center_in(f.box, zoom.area):
                self._add_copy(forms, there, f)
        self._carry_along(doc, handled)

    def _add_copy(self, forms: FormWriter, there: list[_Field], f: _Field) -> None:
        box = self.zoom.there(f.box)
        if not any(iou(t.box, box) > 0.3 for t in there):     # somebody already put one there
            forms.copy_place(f.xref, self.zoom.page, box, self.zoom.scale)

    def _carry_along(self, doc, handled: set[int]) -> None:
        """Text boxes and marks that exist only on the enlarged page keep their place in the content."""
        was, zoom = self.was, self.zoom
        if (zoom.move, zoom.scale) == (was.move, was.scale):
            return
        shown, strays = was.there(was.area), 0
        sheet = doc[zoom.page]
        added = [(w.xref, tuple(w.rect)) for w in sheet.widgets() if w.field_type != pymupdf.PDF_WIDGET_TYPE_BUTTON and w.xref not in handled]
        twins = {f.name for f in _fields(doc, zoom.source)}
        added = [(x, b) for x, b in added if next((f.name for f in _fields(doc, zoom.page) if f.xref == x), "") not in twins]
        added += [(a.xref, tuple(a.rect)) for a in sheet.annots() if a.type[1] not in ("Widget", "Link", "Popup")]
        for xref, box in added:
            if contains(shown, box, 6.0):
                place = was.back(box)
                if _center_in(place, zoom.area):
                    self._place(doc, xref, box, zoom.there(place))
                else:
                    strays += 1
        self._tell_strays(strays)

    def _place(self, doc, xref: int, old: Box, new: Box) -> None:
        if all(abs(a - b) <= MOVED for a, b in zip(old, new)):
            return
        to_pdf = ~doc[self.zoom.page].transformation_matrix
        r = pymupdf.Rect(new) * to_pdf
        doc.xref_set_key(xref, "Rect", f"[{r.x0:.2f} {r.y0:.2f} {r.x1:.2f} {r.y1:.2f}]")
        kind, value = doc.xref_get_key(xref, "QuadPoints")
        if kind == "array":
            was = pymupdf.Rect(old) * to_pdf
            sx, sy = r.width / max(was.width, 0.01), r.height / max(was.height, 0.01)
            numbers = [float(v) for v in value.strip("[]").split()]
            moved = [r.x0 + (v - was.x0) * sx if n % 2 == 0 else r.y0 + (v - was.y0) * sy for n, v in enumerate(numbers)]
            doc.xref_set_key(xref, "QuadPoints", "[" + " ".join(f"{v:.2f}" for v in moved) + "]")

    def _drop(self, doc, forms: FormWriter, xref: int) -> None:
        page = doc.page_xref(self.zoom.page)
        kept = [x for x, _, _ in doc[self.zoom.page].annot_xrefs() if x != xref]
        doc.xref_set_key(page, "Annots", "[" + " ".join(f"{x} 0 R" for x in kept) + "]")
        forms.drop_place(xref)


# ---------------------------------------------------------------------------
# Drawings used by a page
# ---------------------------------------------------------------------------

def _empty_drawing(doc) -> int:
    xref = doc.get_new_xref()
    doc.update_object(xref, "<</Type/XObject/Subtype/Form/BBox[0 0 1 1]>>")
    doc.update_stream(xref, b" ", new=True)
    return xref


def _set_drawing(doc, page: int, name: str, drawing: int) -> None:
    """Lets `name` stand for another drawing on this page only; a copied page may share its resources."""
    xref = doc.page_xref(page)
    for key in ("Resources", "Resources/XObject"):
        kind, value = doc.xref_get_key(xref, key)
        if kind == "xref":
            doc.xref_set_key(xref, key, doc.xref_object(int(value.split()[0]), compressed=True))
    doc.xref_set_key(xref, f"Resources/XObject/{name}", f"{drawing} 0 R")


def add_fields(path: Path, page: int) -> None:
    """The text boxes of the area on an enlarged page that was just made."""
    with pymupdf.open(path) as doc:
        zoom = next(z for z in read_zooms(doc) if z.page == page)
        inside = [f for f in _fields(doc, zoom.source) if _center_in(f.box, zoom.area)]
        if not inside:
            return
        forms = FormWriter(doc, None)
        for f in inside:
            forms.copy_place(f.xref, page, zoom.there(f.box), zoom.scale)
        content = doc.tobytes(garbage=3, deflate=True)
    path.write_bytes(content)

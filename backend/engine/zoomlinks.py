"""Which page shows which area of another page enlarged, and which button decides on that area.

The relation is written into the enlarged page itself (its /PieceInfo, the place PDF reserves for data of one program), with
references to the page and the button. So it stays right when pages are reordered, and after the content of both pages changed.
For PDFs without such a record it is recognised by what the pages show. What cannot be recognised with confidence is reported
as unclear and never guessed.
"""
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
import pymupdf

from engine.derive import SAME_SPOT, ShownPart, _repeats, jumps_in
from engine.extract import extract
from engine.scene import Box, Scene, area, touches, union
from engine.segment import fit_scale, iou

# An earlier name of the application. It is written in every PDF processed so far, so it must stay: otherwise their enlarged pages are no longer recognised.
RECORD = "PieceInfo/Formera/Private"
CROP_MARK = "FormeraZoom"    # on the drawing that holds the enlarged copy
LINK_MARGIN = 5.0            # points a clickable area reaches beyond the part
PAGE_MARGIN = (60.0, 100.0)  # free width and height the zoom tool leaves on an enlarged page
LEAST_PAGE_MARGIN = 20.0
NEAR_FIT = 0.12              # a scale this close to the largest possible one was meant to fill the page
FEW_WORDS = 4                # with fewer words in common, the pages also have to look alike
ALIKE = 0.75                 # correlation of two pictures of the same content
SHARED_HINT = 0.4            # share of a page's words from which a page may be an enlarged one after all
HINT_WORDS = 3
LEAST_SCALE = 0.95           # an enlarged page never shows its content clearly smaller
FROM_BUTTON = 0.5            # share of an enlarged page's words that must lie under its button
DETACHED_SCALE = 1.1         # a page that repeats content beside its button must at least show it larger
COMPARE_PIXELS = 160
MAX_GUESSES = 12


@dataclass
class Zoom:
    """page = source * scale + move, inside `area` of the source page."""
    page: int
    source: int | None           # None: that page was deleted
    area: Box                    # what is shown, in points from the top left of the unrotated source page
    scale: float
    move: tuple[float, float]
    frame: tuple[float, float]   # largest size of the enlarged copy
    center: tuple[float, float]
    is_filling: bool = True      # shown as large as the frame allows, else at a size chosen by hand
    opener: int | None = None    # object number of the button whose place decides on the area
    inset: Box = (0.0, 0.0, 0.0, 0.0)       # base area minus the box of that button, side by side
    padding: float = 0.0
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    is_recorded: bool = False
    is_arranged: bool = False    # its content was put in another order or size by hand, so one enlarged copy cannot stand for it

    def there(self, box: Box) -> Box:
        """A place on the source page, on the enlarged page."""
        (mx, my), s = self.move, self.scale
        return box[0] * s + mx, box[1] * s + my, box[2] * s + mx, box[3] * s + my

    def back(self, box: Box) -> Box:
        (mx, my), s = self.move, self.scale
        return (box[0] - mx) / s, (box[1] - my) / s, (box[2] - mx) / s, (box[3] - my) / s


@dataclass
class Links:
    zooms: list[Zoom]
    unclear: list[tuple[int, Box, int, int]]     # page, box, target page, object number of the button


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------

def _values(doc: pymupdf.Document, xref: int, key: str) -> list[float]:
    return [float(v) for v in re.findall(r"-?\d*\.?\d+", doc.xref_get_key(xref, f"{RECORD}/{key}")[1])]


def _reference(doc: pymupdf.Document, xref: int, key: str) -> int | None:
    kind, value = doc.xref_get_key(xref, f"{RECORD}/{key}")
    return int(value.split()[0]) if kind == "xref" else None


def read_zooms(doc: pymupdf.Document) -> list[Zoom]:
    """The relations written into the pages of a document."""
    numbers = {doc.page_xref(i): i for i in range(len(doc))}
    found = []
    for xref, page in numbers.items():
        if doc.xref_get_key(xref, RECORD)[0] != "dict":
            continue
        area_, move, frame, center, inset = (_values(doc, xref, k) for k in ("Area", "Move", "Frame", "Center", "Inset"))
        scale, padding = _values(doc, xref, "Scale"), _values(doc, xref, "Padding")
        if [len(v) for v in (area_, move, frame, center, inset, scale)] != [4, 2, 2, 2, 4, 1] or scale[0] <= 0:
            continue                                          # not written by this version of the program
        found.append(Zoom(page, numbers.get(_reference(doc, xref, "Source")), tuple(area_), scale[0], tuple(move), tuple(frame), tuple(center),
                          doc.xref_get_key(xref, f"{RECORD}/Filling")[1] == "true", _reference(doc, xref, "Opener"), tuple(inset), padding[0] if padding else 0.0,
                          doc.xref_get_key(xref, f"{RECORD}/Id")[1], True,
                          doc.xref_get_key(xref, f"{RECORD}/Arranged")[1] == "true"))
    return sorted(found, key=lambda z: z.page)


def write_zoom(doc: pymupdf.Document, zoom: Zoom) -> None:
    page = doc.page_xref(zoom.page)
    _own_piece_info(doc, page)
    numbers = lambda values: "[" + " ".join(f"{v:.4f}" for v in values) + "]"
    refers = "".join(f"/{key} {xref} 0 R" for key, xref in (("Source", doc.page_xref(zoom.source) if zoom.source is not None else None), ("Opener", zoom.opener)) if xref)
    doc.xref_set_key(page, "PieceInfo/Formera", f"<</LastModified({pymupdf.get_pdf_now()})/Private<</Id({zoom.id}){refers}/Area{numbers(zoom.area)}/Scale {zoom.scale:.6f}"
                     f"/Move{numbers(zoom.move)}/Frame{numbers(zoom.frame)}/Center{numbers(zoom.center)}/Inset{numbers(zoom.inset)}/Padding {zoom.padding:.2f}"
                     f"/Filling {'true' if zoom.is_filling else 'false'}{'/Arranged true' if zoom.is_arranged else ''}>>>>")


def forget_zoom(doc: pymupdf.Document, page: int) -> None:
    doc.xref_set_key(doc.page_xref(page), "PieceInfo/Formera", "null")


def _own_piece_info(doc: pymupdf.Document, page: int) -> None:
    """Data of other programs stays; entries can only be added to a dictionary written in place."""
    kind, value = doc.xref_get_key(page, "PieceInfo")
    if kind == "xref":
        doc.xref_set_key(page, "PieceInfo", doc.xref_object(int(value.split()[0]), compressed=True))
    elif kind != "dict":
        doc.xref_set_key(page, "PieceInfo", "<<>>")


# ---------------------------------------------------------------------------
# Recognising
# ---------------------------------------------------------------------------

_known: dict[str, tuple[tuple, Links]] = {}
MAX_KNOWN = 32


def links_of(path: Path, scene: Scene | None = None) -> Links:
    """All relations of a file. Files are never changed once written, so the answer is kept."""
    stat = path.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    known = _known.get(str(path))
    if known and known[0] == stamp:
        return known[1]
    links = _find(path, scene)
    if len(_known) >= MAX_KNOWN:
        _known.pop(next(iter(_known)), None)
    _known[str(path)] = (stamp, links)
    return links


def _find(path: Path, scene: Scene | None) -> Links:
    with pymupdf.open(path) as doc:
        zooms = read_zooms(doc)
        linked = {z.page for z in zooms}
        openers: dict[int, list[tuple[int, Box, int]]] = {}
        for page, jumps in sorted(jumps_in(doc).items()):
            for box, target, xref in jumps:
                if target != page and target not in linked:
                    openers.setdefault(target, []).append((page, box, xref))
        if not openers:
            return Links(zooms, [])
        if scene is None:
            scene = extract(path, {page for target, places in openers.items() for page in (target, *(p for p, _, _ in places))})
        unclear = []
        for target in sorted(openers):
            places = [p for p in openers[target] if p[0] not in linked]        # a way back leads from an enlarged page
            fitting = [(z, z_iou) for page, box, xref in places if (z := _overlaid(doc, scene, page, box, xref, target)) for z_iou in [_covers(scene, z)]]
            zoom = max(fitting, key=lambda f: f[1])[0] if fitting else next((z for page, _, _ in places if (z := _beside(doc, scene, page, target))), None)
            if zoom:
                zooms.append(zoom)
                linked.add(target)
            else:
                unclear += [(page, box, target, xref) for page, box, xref in places if _may_be_zoom(scene, page, box, target)]
        return Links(sorted(zooms, key=lambda z: z.page), [u for u in unclear if u[0] not in linked])


def _covers(scene: Scene, zoom: Zoom) -> float:
    """How well the area is what the enlarged page shows, to choose between several buttons."""
    content = [e.bbox for e in scene.on_page(zoom.page, "text", "image")]
    return iou(zoom.there(zoom.area), union(content)) if content else 0.0


def _confirmed(doc, scene: Scene, part: ShownPart | None, shown: Box) -> bool:
    if part is None or not part.exact or part.scale <= 0:
        return False
    in_common = Counter(w.text for e in scene.on_page(part.page, "text") for line in e.lines for w in line.words)
    return len(in_common) >= FEW_WORDS or _looks_alike(doc, part.source, shown, part.page, part.scale, part.move)


def _overlaid(doc, scene: Scene, page: int, box: Box, xref: int, target: int) -> Zoom | None:
    """The usual case: the button lies on the content it enlarges."""
    width, height = scene.page_sizes[page]
    visible = (max(0.0, box[0]), max(0.0, box[1]), min(width, box[2]), min(height, box[3]))
    if area(visible) < 1:
        return None
    part = _repeats(scene, page, visible, target)
    if not _confirmed(doc, scene, part, visible):
        part = _by_picture(doc, scene, page, visible, target)
    if part is None or part.scale < LEAST_SCALE or not _is_from(scene, page, visible, target):
        return None
    inner = tuple(b + m for b, m in zip(box, (LINK_MARGIN, LINK_MARGIN, -LINK_MARGIN, -LINK_MARGIN)))
    shown = [e.bbox for e in scene.on_page(page, "text", "image") if touches(e.bbox, visible) and _is_on(scene, e, part)]
    base = inner if area(inner) > 0 and inner[0] < inner[2] and all(touches(b, inner) and _within(b, inner) for b in shown) else box
    if base is inner:                                         # letters may reach past the edge a little
        base = tuple(pick(a, b) for pick, a, b in zip((min, min, max, max), inner, union([inner, *shown])))
    base = (max(0.0, base[0]), max(0.0, base[1]), min(width, base[2]), min(height, base[3]))
    return _zoom(scene, part, base, xref, tuple(a - b for a, b in zip(base, box)))


def _words(scene: Scene, page: int, inside: Box | None = None) -> Counter:
    return Counter(w.text.lower() for e in scene.on_page(page, "text") for line in e.lines for w in line.words
                   if inside is None or touches((w.x, w.baseline, w.x1, w.baseline), inside, SAME_SPOT))


def _is_from(scene: Scene, page: int, box: Box, target: int) -> bool:
    """A close button repeats nothing of the page it leads to; an enlarging one covers what that page shows."""
    here = _words(scene, target)
    return sum((_words(scene, page, box) & here).values()) >= FROM_BUTTON * sum(here.values())


def _beside(doc, scene: Scene, page: int, target: int) -> Zoom | None:
    """A small button next to the content: the area is found by what both pages show."""
    width, height = scene.page_sizes[page]
    part = _repeats(scene, page, (0.0, 0.0, width, height), target)
    if part is None or not part.exact or part.scale < DETACHED_SCALE:
        return None
    shown = [e.bbox for e in scene.on_page(page, "text", "image") if _is_on(scene, e, part)]
    if not shown:
        return None
    x0, y0, x1, y1 = union(shown)
    found = (max(0.0, x0 - 2), max(0.0, y0 - 2), min(width, x1 + 2), min(height, y1 + 2))
    return _zoom(scene, part, found, None, (0.0, 0.0, 0.0, 0.0)) if _confirmed(doc, scene, part, found) else None


def _is_on(scene: Scene, element, part: ShownPart) -> bool:
    """Whether the enlarged page shows this element where the relation says."""
    (mx, my), s = part.move, part.scale
    place = tuple(v * s + (mx, my)[i % 2] for i, v in enumerate(element.bbox))
    return any(iou(e.bbox, place) > 0.5 and (element.kind == "image" or e.text[:20] == element.text[:20]) for e in scene.on_page(part.page, element.kind))


def _within(inner: Box, outer: Box) -> bool:
    return outer[0] - 1 <= inner[0] and outer[1] - 1 <= inner[1] and inner[2] <= outer[2] + 1 and inner[3] <= outer[3] + 1


def _zoom(scene: Scene, part: ShownPart, shown: Box, opener: int | None, inset: Box) -> Zoom:
    width, height = scene.page_sizes[part.page]
    zoom = Zoom(part.page, part.source, shown, part.scale, part.move, (width, height), (width / 2, height / 2), opener=opener, inset=inset)
    x0, y0, x1, y1 = zoom.there(shown)
    zoom.frame = tuple(max(size - margin, min(extent, size - LEAST_PAGE_MARGIN)) for size, margin, extent in zip((width, height), PAGE_MARGIN, (x1 - x0, y1 - y0)))
    zoom.center = (x0 + x1) / 2, (y0 + y1) / 2
    zoom.is_filling = abs(fit_scale(shown, zoom.frame) - part.scale) < NEAR_FIT * part.scale
    return zoom


def _may_be_zoom(scene: Scene, page: int, box: Box, target: int) -> bool:
    """The page repeats some of what the button lies on, or is only a picture: worth telling the user about."""
    here = _words(scene, target)
    if here:
        common = sum((_words(scene, page, box) & here).values())
        return common >= HINT_WORDS and common >= SHARED_HINT * sum(here.values())
    covers_content = any(touches(e.bbox, box, -2) for e in scene.on_page(page, "text", "image", "shape"))
    return covers_content and bool(scene.on_page(target, "image", "shape"))


# -- by looking ---------------------------------------------------------------

def _grey(doc, page: int, box: Box, scale: float) -> np.ndarray:
    sheet = doc[page]
    turned = sheet.rotation
    sheet.set_rotation(0)
    pix = sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=pymupdf.Rect(box), annots=False, colorspace=pymupdf.csGRAY, alpha=False)
    sheet.set_rotation(turned)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]


def _correlation(a: np.ndarray, b: np.ndarray) -> float:
    size = (COMPARE_PIXELS, max(8, round(COMPARE_PIXELS * a.shape[0] / a.shape[1])))
    a, b = (cv2.GaussianBlur(cv2.resize(v, size, interpolation=cv2.INTER_AREA), (5, 5), 0).astype(float) for v in (a, b))
    a, b = a - a.mean(), b - b.mean()
    spread = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum()) / spread if spread > 1 else 0.0


def _looks_alike(doc, source: int, shown: Box, target: int, scale: float, move) -> bool:
    return _alikeness(doc, source, shown, target, scale, move) >= ALIKE


def _alikeness(doc, source: int, shown: Box, target: int, scale: float, move) -> float:
    there = pymupdf.Rect(*(v * scale + move[i % 2] for i, v in enumerate(shown))) & doc[target].rect
    if there.width < 4 or there.height < 4:
        return 0.0
    here = tuple((v - move[i % 2]) / scale for i, v in enumerate(there))
    resolution = 2 * COMPARE_PIXELS / there.width
    return _correlation(_grey(doc, source, here, resolution * scale), _grey(doc, target, tuple(there), resolution))


def _by_picture(doc, scene: Scene, page: int, box: Box, target: int) -> ShownPart | None:
    """Pages whose words do not settle it: tried are the ways to lay equal pictures, or all that is drawn, on each other."""
    guesses = []
    for here in scene.on_page(page, "image"):
        for there in scene.on_page(target, "image"):
            if touches(here.bbox, box) and here.width > 1 and here.props.get("pixels") and there.props.get("pixels") and same_picture(here, there):
                scale = _wide(there) / _wide(here)
                guesses.append((scale, (there.raw["full"][0] - here.raw["full"][0] * scale, there.raw["full"][1] - here.raw["full"][1] * scale)))
    if not scene.on_page(target, "text"):
        ink = _ink_box(_grey(doc, page, box, 2.0), box), _ink_box(_without_buttons(doc, target, scene.page_sizes[target]), (0.0, 0.0, *scene.page_sizes[target]))
        if None not in ink and min(ink[0][2] - ink[0][0], ink[0][3] - ink[0][1]) >= 4:
            here, there = ink
            wide, high = (there[2] - there[0]) / (here[2] - here[0]), (there[3] - there[1]) / (here[3] - here[1])
            if abs(wide - high) <= 0.05 * max(wide, high):
                scale = (wide + high) / 2
                guesses.append((scale, (there[0] - here[0] * scale, there[1] - here[1] * scale)))
    best = max(((_alikeness(doc, page, box, target, *g), g) for g in guesses[:MAX_GUESSES]), default=(0.0, None))
    return ShownPart(target, page, box, *best[1]) if best[0] >= ALIKE else None


def _wide(image) -> float:
    return image.raw["full"][2] - image.raw["full"][0]


def same_picture(a, b) -> bool:
    """The same stored picture, whatever part of it is visible."""
    return a.props["pixels"].digest.split("-")[0] == b.props["pixels"].digest.split("-")[0]


def _without_buttons(doc, page: int, size) -> np.ndarray:
    grey = _grey(doc, page, (0.0, 0.0, *size), 2.0).copy()
    paper = np.bincount(grey.ravel(), minlength=256).argmax()
    for box in button_boxes(doc, page):
        x0, y0, x1, y1 = (max(0, round(2 * v)) for v in box)
        grey[y0:y1, x0:x1] = paper
    return grey


def button_boxes(doc, page: int) -> list[Box]:
    """Where a click on this page leads somewhere: the close button and arrows of an enlarged page."""
    sheet = doc[page]
    return [tuple(link["from"]) for link in sheet.get_links()] + [tuple(w.rect) for w in sheet.widgets() if w.field_type == pymupdf.PDF_WIDGET_TYPE_BUTTON]


def _ink_box(grey: np.ndarray, place: Box) -> Box | None:
    paper = np.bincount(grey.ravel(), minlength=256).argmax()
    ink = np.abs(grey.astype(int) - int(paper)) > 24
    rows, cols = np.flatnonzero(ink.any(axis=1)), np.flatnonzero(ink.any(axis=0))
    if not len(rows):
        return None
    return place[0] + cols[0] / 2, place[1] + rows[0] / 2, place[0] + (cols[-1] + 1) / 2, place[1] + (rows[-1] + 1) / 2


def with_records(source: Path, target: Path, zooms: list[Zoom]) -> None:
    """A copy whose relations are all written down. Object numbers stay the same."""
    with pymupdf.open(source) as doc:
        for zoom in zooms:
            if not zoom.is_recorded:
                write_zoom(doc, zoom)
        doc.save(target, garbage=0)

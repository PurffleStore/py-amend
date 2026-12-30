"""What a client marked in a copy of the PDF: frames, pen loops, highlights and written notes, by their place in the PDF itself.

The copy may have annotations, markings that were printed into its pages, or be a scan of paper somebody drew on. What a marking asks for is not decided here."""
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np
import pymupdf

from engine import scans
from engine.marks import AREA_TYPES, Outline, _outlines
from engine.scene import Box, overlap_1d, touches, union
from engine.segment import iou

ALIKE = 0.6                  # share of words two pages must have in common to be the same page
FEW_WORDS = 4                # with fewer words a page is recognised by its number and shape
SCALE = 2                    # pixels per point when pages are compared
VISIBLE = 48                 # of 255; paler differences come from another way of drawing the page
JOIN = 7                     # pixels between strokes that belong to one marking
MIN_WIDTH, MIN_HEIGHT = 15.0, 7.0       # points
MOST_CHANGED = 0.3           # of a page; more is another page or a scan, not a marking
FILLED = 0.5                 # share of its box a highlight covers
NOTE_REACH = 70.0            # points between a note and the marking it is about
SAME_MARK = 9.0              # points between the lines of one highlighted text
TEXT_TYPES = {"Highlight": "highlight", "Underline": "highlight", "Squiggly": "highlight", "StrikeOut": "strike"}
NOTE_TYPES = ("FreeText", "Text")
COLORS = {"red": (224, 32, 32), "green": (30, 142, 62), "blue": (26, 86, 219), "yellow": (255, 235, 0), "orange": (255, 140, 0), "purple": (123, 44, 191), "pink": (255, 105, 180),
          "black": (0, 0, 0), "grey": (128, 128, 128)}


@dataclass
class Mark:
    page: int                    # of the PDF to be processed
    box: Box
    kind: str                    # frame | highlight | strike
    color: str = ""
    note: str = ""
    outline: Outline = field(default_factory=list)


@dataclass
class Note:
    page: int
    box: Box
    text: str


@dataclass
class Reference:
    marks: list[Mark] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)          # not about one marking
    unreadable: list[int] = field(default_factory=list)      # pages that differ too much to tell markings apart
    unknown: list[int] = field(default_factory=list)         # pages that show no page of the PDF
    loose: list[int] = field(default_factory=list)           # scanned pages with a pen stroke that surrounds nothing


@dataclass
class Placement:
    """place in the PDF = place in the copy * scale + move"""
    scale: float = 1.0
    move: tuple[float, float] = (0.0, 0.0)

    def of(self, box: Box) -> Box:
        return tuple(v * self.scale + self.move[i % 2] for i, v in enumerate(box))

    def point(self, p: tuple[float, float]) -> tuple[float, float]:
        return p[0] * self.scale + self.move[0], p[1] * self.scale + self.move[1]


def words_of(page: pymupdf.Page) -> list[tuple[str, Box]]:
    page.set_rotation(0)
    flags = pymupdf.TEXTFLAGS_WORDS & ~pymupdf.TEXT_PRESERVE_IMAGES
    return [(w[4], tuple(w[:4])) for w in page.get_text("words", flags=flags)]


def placement(there: list[tuple[str, Box]], here: list[tuple[str, Box]], size_there, size_here) -> Placement:
    """How content of one page lies on another page that shows the same, from the words that both have exactly once."""
    a, b = ({w: box for w, box in words if n[w] == 1} for words in (there, here) for n in [Counter(w for w, _ in words)])
    common = [w for w in a if w in b]
    if len(common) >= 3:
        p, q = (np.array([[(v[w][0] + v[w][2]) / 2, (v[w][1] + v[w][3]) / 2] for w in common]) for v in (a, b))
        spread = np.abs(p - np.median(p, axis=0)).sum()
        scale = float(np.abs(q - np.median(q, axis=0)).sum() / spread) if spread > 1 else 1.0
        scale = 1.0 if abs(scale - 1) < 0.01 else scale
        move = np.median(q - p * scale, axis=0)
        return Placement(scale, (float(move[0]), float(move[1])))
    ratio = size_here[0] / size_there[0], size_here[1] / size_there[1]
    if abs(ratio[0] - ratio[1]) < 0.02 * ratio[0]:
        return Placement(1.0 if abs(ratio[0] - 1) < 0.01 else ratio[0])
    return Placement(1.0, ((size_here[0] - size_there[0]) / 2, (size_here[1] - size_there[1]) / 2))      # the same content on larger paper


def _size(page: pymupdf.Page) -> tuple[float, float]:
    return page.rect.width, page.rect.height


def read_reference(main: Path, copy: Path) -> Reference:
    result = Reference()
    with pymupdf.open(main) as doc, pymupdf.open(copy) as marked:
        ours = [words_of(p) for p in doc]
        scanned = scans.ScanReader(doc)
        for number in range(len(marked)):
            sheet = marked[number]
            words = words_of(sheet)
            has_annotations = any(a.type[1] in (*AREA_TYPES, *TEXT_TYPES, *NOTE_TYPES) for a in sheet.annots())
            if not has_annotations and scanned.pages and scans.is_picture(sheet):
                if scan := scanned.read(sheet, number):
                    _attach([Mark(scan.page, o.box, "frame", _named_color(o.color), "", o.outline) for o in scan.loops], [], result)
                    if scan.has_loose_strokes:
                        result.loose.append(number)
                    continue
                if len(scanned.pages) == len(doc):            # no page is a picture itself, which would be compared below
                    result.unknown.append(number)
                    continue
            page = _same_page(doc, sheet, number, words, ours, len(marked))
            if page is None:
                if has_annotations or words or sheet.get_images() or sheet.get_drawings():
                    result.unknown.append(number)
                continue
            fit = placement(words, ours[page], _size(sheet), _size(doc[page]))
            marks, notes = _annotations(doc[page], sheet, page, fit)
            drawn = _printed(doc[page], sheet, page, fit, words, ours[page])
            if drawn is None:
                if not marks and not notes:
                    result.unreadable.append(number)
            else:
                marks += [m for m in drawn[0] if not any(iou(m.box, k.box) > 0.5 for k in marks)]
                notes += [n for n in drawn[1] if not any(touches(n.box, k.box) for k in notes)]          # the words of a note are also words of the page
            _attach(marks, notes, result)
    result.marks.sort(key=lambda m: (m.page, round(m.box[1] / 10), m.box[0]))
    return result


def own_marks(path: Path) -> list[Mark]:
    """Markings in the PDF itself."""
    result = Reference()
    with pymupdf.open(path) as doc:
        for number, page in enumerate(doc):
            page.set_rotation(0)
            marks, notes = _annotations(None, page, number, Placement())
            _attach(marks, notes, result)
    return result.marks


def _same_page(doc, sheet, number: int, words, ours, count: int) -> int | None:
    here = Counter(w for w, _ in words)
    if sum(here.values()) >= FEW_WORDS:
        def alike(k: int) -> float:
            there = Counter(w for w, _ in ours[k])
            return sum((here & there).values()) / max(1, sum(there.values()))
        best = max(range(len(doc)), key=lambda k: (round(alike(k), 2), k == number, -k))
        if alike(best) >= ALIKE:
            return best
        if len(ours[number]) >= FEW_WORDS if number < len(doc) else True:
            return None
    if count != len(doc) or number >= len(doc):
        return None
    a, b = _size(sheet), _size(doc[number])
    return number if abs(a[0] / a[1] - b[0] / b[1]) < 0.02 * b[0] / b[1] else None


# -- annotations ------------------------------------------------------------------

def _named_color(color) -> str:
    if color is None or not len(color):
        return ""
    rgb = np.array(color if len(color) == 3 else [color[0]] * 3) * 255
    return min(COLORS, key=lambda name: float(np.abs(rgb - COLORS[name]).sum()))


def _annotations(own: pymupdf.Page | None, sheet: pymupdf.Page, page: int, fit: Placement) -> tuple[list[Mark], list[Note]]:
    known = [(a.type[1], tuple(a.rect)) for a in own.annots()] if own else []
    marks, notes = [], []
    for a in sheet.annots():
        name, rect = a.type[1], tuple(a.rect)
        if any(name == n and iou(fit.of(rect), r) > 0.9 for n, r in known):
            continue                                          # was in the PDF already, so the client did not add it
        said = " ".join((a.info.get("content") or "").split())
        color = _named_color(a.colors.get("stroke") or a.colors.get("fill"))
        if name in NOTE_TYPES:
            said = said or " ".join(a.get_text().split())
            if said:
                notes.append(Note(page, fit.of(rect), said))
        elif name in TEXT_TYPES:
            marks.append(Mark(page, fit.of(rect), TEXT_TYPES[name], color, said))
        elif name in AREA_TYPES:
            for outline in _outlines(a):
                xs, ys = zip(*outline)
                box = min(xs), min(ys), max(xs), max(ys)
                marks.append(Mark(page, fit.of(box), "frame", color, said, [fit.point(p) for p in outline]))
    return _joined(marks), notes


def _joined(marks: list[Mark]) -> list[Mark]:
    """The lines of one highlighted text are one marking."""
    result: list[Mark] = []
    for m in sorted(marks, key=lambda m: (m.box[1], m.box[0])):
        last = next((k for k in result if m.kind != "frame" and (k.kind, k.color) == (m.kind, m.color) and (not m.note or not k.note or m.note == k.note)
                     and overlap_1d(k.box[0], k.box[2], m.box[0], m.box[2]) > 0 and -SAME_MARK * 3 < m.box[1] - k.box[3] < SAME_MARK), None)
        if last:
            last.box, last.note = union([last.box, m.box]), last.note or m.note
        else:
            result.append(m)
    return result


# -- markings that are part of the page ---------------------------------------------

def _pixels(page: pymupdf.Page, matrix: pymupdf.Matrix, clip: pymupdf.Rect, size: tuple[int, int]) -> np.ndarray:
    pix = page.get_pixmap(matrix=matrix, clip=clip, annots=False, alpha=False, colorspace=pymupdf.csRGB)
    pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3].reshape(pix.height, pix.width, 3)
    return cv2.resize(pixels, size, interpolation=cv2.INTER_AREA).astype(int)


def _printed(own: pymupdf.Page, sheet: pymupdf.Page, page: int, fit: Placement, words, ours) -> tuple[list[Mark], list[Note]] | None:
    """Drawings and words the copy has and the PDF has not. None: the pages differ everywhere."""
    width, height = _size(own)
    there = pymupdf.Rect(-fit.move[0] / fit.scale, -fit.move[1] / fit.scale, (width - fit.move[0]) / fit.scale, (height - fit.move[1]) / fit.scale)
    inside = there & sheet.rect
    if inside.is_empty:
        return None
    place = pymupdf.Rect(fit.of(tuple(inside)))
    size = max(1, round(place.width * SCALE)), max(1, round(place.height * SCALE))
    a = _pixels(own, pymupdf.Matrix(SCALE, SCALE), place, size)
    b = _pixels(sheet, pymupdf.Matrix(SCALE * fit.scale, SCALE * fit.scale), inside, size)
    changed = (np.abs(a - b).max(axis=2) > VISIBLE).astype(np.uint8)
    changed = cv2.morphologyEx(changed, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))       # edges of letters drawn a little differently
    if changed.mean() > MOST_CHANGED:
        return None
    notes = _new_words(words, ours, page, fit)
    for n in notes:
        x0, y0, x1, y1 = (round((v - place[i % 2]) * SCALE) for i, v in enumerate(n.box))
        changed[max(0, y0 - 3):y1 + 3, max(0, x0 - 3):x1 + 3] = 0
    joined = cv2.morphologyEx(changed, cv2.MORPH_CLOSE, np.ones((JOIN, JOIN), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    marks = []
    for k in range(1, count):
        x, y, w, h, _ = stats[k].tolist()
        if w < MIN_WIDTH * SCALE or h < MIN_HEIGHT * SCALE:
            continue
        own_pixels = (labels == k) & (changed > 0)
        color = _named_color(np.median(b[own_pixels], axis=0) / 255) if own_pixels.any() else ""
        box = place.x0 + x / SCALE, place.y0 + y / SCALE, place.x0 + (x + w) / SCALE, place.y0 + (y + h) / SCALE
        is_filled = own_pixels.sum() > FILLED * w * h
        if not is_filled and h < MIN_WIDTH * SCALE:
            continue
        contour = max(cv2.findContours((labels == k).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea)
        outline = [(place.x0 + float(px) / SCALE, place.y0 + float(py) / SCALE) for (px, py), in contour.tolist()] if not is_filled else []
        marks.append(Mark(page, box, "highlight" if is_filled else "frame", color, "", outline))
    return _joined(marks), notes


def _new_words(words, ours, page: int, fit: Placement) -> list[Note]:
    left = Counter(w for w, _ in ours)
    lines: list[tuple[Box, list[str]]] = []
    for word, box in words:
        if left[word] > 0:
            left[word] -= 1
            continue
        box = fit.of(box)
        last = lines[-1] if lines else None
        if last and overlap_1d(last[0][0] - 40, last[0][2] + 40, box[0], box[2]) > 0 and box[1] - last[0][3] < 0.8 * (box[3] - box[1]) and box[3] > last[0][1]:
            lines[-1] = union([last[0], box]), [*last[1], word]
        else:
            lines.append((box, [word]))
    return [Note(page, box, " ".join(said)) for box, said in lines]


def _attach(marks: list[Mark], notes: list[Note], result: Reference) -> None:
    """Every note goes to the nearest marking without one of its own; the others stand for themselves."""
    def gap(a: Box, b: Box) -> float:
        return max(0.0, -overlap_1d(a[0], a[2], b[0], b[2])) + max(0.0, -overlap_1d(a[1], a[3], b[1], b[3]))
    for note in notes:
        near = min(marks, key=lambda m: (gap(m.box, note.box) > NOTE_REACH, bool(m.note), gap(m.box, note.box)), default=None)
        if near and gap(near.box, note.box) <= NOTE_REACH:
            near.note = f"{near.note} {note.text}".strip()
        else:
            result.notes.append(note)
    result.marks += [replace(m, outline=m.outline or _corners(m.box)) for m in marks]


def _corners(box: Box) -> Outline:
    x0, y0, x1, y1 = box
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

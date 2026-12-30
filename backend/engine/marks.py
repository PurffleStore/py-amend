"""Areas a person marked on the page (pen loops, drawn frames) and what of the page belongs to each of them.

Whether marks mean anything is not decided here: `engine.derive` learns it from the example, by comparing the marked
areas with the parts that got a page of their own.
"""
from collections import Counter

import cv2
import numpy as np
import pymupdf

from engine.scene import Box, Element, Scene, area, overlap_1d, union
from engine.segment import INK_LEVEL, Part, _background, _left_out, _pixels, _reading_order, _render, _slice, _trim

AREA_TYPES = ("Ink", "Square", "Circle", "Polygon", "PolyLine")      # annotations that can surround an area
MIN_MARK = 15.0              # points; smaller strokes are ticks or slips of the pen, not loops
BELONGS = 0.5                # share of an element that must lie inside a mark
RUNNING_LINES = 5
SLIVER = 0.2                 # a picture nobody marked that covers less of the part than this only reaches into it

Outline = list[tuple[float, float]]
Marks = dict[int, list[Outline]]


def _outlines(annot: pymupdf.Annot) -> list[Outline]:
    if annot.type[1] == "Ink":
        found = [[(float(x), float(y)) for x, y in stroke] for stroke in annot.vertices or []]
    elif annot.type[1] in ("Polygon", "PolyLine") and annot.vertices:
        found = [[(float(x), float(y)) for x, y in annot.vertices]]
    else:
        r = annot.rect
        found = [[(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]]
    return [o for o in found if min(_extent(o)) >= MIN_MARK]


def _extent(outline: Outline) -> tuple[float, float]:
    xs, ys = zip(*outline)
    return max(xs) - min(xs), max(ys) - min(ys)


def read_marks(path: str, types: list[str] | None = None) -> Marks:
    """Marked areas per page, limited to some annotation types when given."""
    marks: Marks = {}
    with pymupdf.open(path) as doc:
        for number, page in enumerate(doc):
            page.set_rotation(0)
            outlines = [o for a in page.annots() if a.type[1] in (types or AREA_TYPES) for o in _outlines(a)]
            if outlines:
                marks[number] = outlines
    return marks


def mark_types(path: str) -> list[str]:
    """Annotation types that surround an area, the most frequent first."""
    with pymupdf.open(path) as doc:
        counted = Counter(a.type[1] for page in doc for a in page.annots() if a.type[1] in AREA_TYPES and _outlines(a))
    return [name for name, _ in counted.most_common()]


def marked_parts(scene: Scene, marks: Marks, band: list[float]) -> list[Part]:
    """One part per mark. Whole texts and pictures are taken, never the piece the pen happened to surround."""
    return [part for page in sorted(marks) if page < len(scene.page_sizes) for part in _parts_of_page(scene, page, marks[page], band)]


def _inside(outline: Outline, shape) -> np.ndarray:
    mask = np.zeros(shape, np.uint8)
    cv2.fillPoly(mask, [np.array(outline).round().astype(np.int32)], 1)
    return mask.astype(bool)


def _parts_of_page(scene: Scene, page: int, outlines: list[Outline], band: list[float]) -> list[Part]:
    with pymupdf.open(scene.path) as doc:
        doc[page].set_rotation(0)
        pixels = _render(doc, page)
    ink = np.abs(pixels - _background(pixels)).max(axis=2) > INK_LEVEL
    content = scene.on_page(page, "text", "image", "shape")
    running = {e.id for e in _left_out(content, band, scene.page_sizes[page][1], ink)}
    masks = [_inside(o, ink.shape) for o in outlines]
    owner: dict[int, int] = {}
    for e in content:
        covered = [m[_slice(e.bbox, ink.shape)] for m in masks]
        shares = [float(a.mean()) if a.size else 0.0 for a in covered]
        best = int(np.argmax(shares))
        if e.id not in running and shares[best] >= BELONGS:
            owner[e.id] = best
    parts = []
    for k, mask in enumerate(masks):
        own = [e for e in content if owner.get(e.id) == k]
        if not own:                                           # a word or a line of a longer text was marked: the whole text is taken
            own = [e for e in content if e.kind == "text" and e.id not in running and e.id not in owner and _covered(_box_of(outlines[k]), e.bbox) >= BELONGS]
            owner.update((e.id, k) for e in own)
        box = union([_visible(e, ink) for e in own]) if own else _trim(ink & mask, (0, 0, ink.shape[1], ink.shape[0]))
        if box is None:
            continue                                          # nothing but empty paper was marked
        writable = [e.bbox for e in scene.on_page(page, "field") if e.props["field_type"] != "Button" and (spot := mask[_slice(e.bbox, ink.shape)]).size and spot.mean() >= BELONGS]
        box = union([box, *writable])                         # a text box lies above its line
        width, height = scene.page_sizes[page]                # pictures may continue on the facing page
        box = max(0.0, box[0]), max(0.0, box[1]), min(width, box[2]), min(height, box[3])
        # A background or frame reaching beyond the mark stays; text and everything of another mark does not.
        hidden = [e.id for e in content if own and owner.get(e.id) != k and (e.kind == "text" or e.id in owner or e.id in running)]
        hidden += [e.id for e in content if own and e.kind == "image" and e.id not in owner and e.id not in hidden and _is_sliver(e.bbox, box)]
        texts = [e for e in own if e.kind == "text"]
        is_running = len(texts) == len(own) and sum(len(t.lines) for t in texts) >= RUNNING_LINES
        parts.append(Part(page, tuple(float(v) for v in box), hidden, is_running))
    return _reading_order(parts)


def _visible(e: Element, ink: np.ndarray) -> Box:
    """A picture without its empty border."""
    return (e.kind == "image" and _trim(ink, _pixels(e.bbox, ink.shape))) or e.bbox


def _box_of(outline: Outline) -> Box:
    xs, ys = zip(*outline)
    return min(xs), min(ys), max(xs), max(ys)


def _covered(a: Box, b: Box) -> float:
    """How much of `a` lies in `b`."""
    return max(0.0, overlap_1d(a[0], a[2], b[0], b[2])) * max(0.0, overlap_1d(a[1], a[3], b[1], b[3])) / max(area(a), 0.01)


def _is_sliver(picture: Box, part: Box) -> bool:
    inter = max(0.0, overlap_1d(picture[0], picture[2], part[0], part[2])) * max(0.0, overlap_1d(picture[1], picture[3], part[1], part[3]))
    return inter < SLIVER * area(part)

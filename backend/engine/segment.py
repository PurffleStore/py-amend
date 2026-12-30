"""Divides a page into the parts a person would show one at a time.

The page is cut along empty strips. Which cuts are worth making is a trade-off (few parts, large enough parts, wide
gaps, parts that start with a heading) whose weights are not fixed here: `fit` finds the ones that best reproduce the
parts in the training example.
"""
import math
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import pymupdf

from engine.scene import Box, Element, Scene, area, overlap_1d, touches

INK_LEVEL = 12               # colour difference from the page background that counts as content
MIN_GAP = 1
FRAME_SHADOW = 4.0           # frames may touch each other with their soft edges
MAX_CUTS = 7                 # widest empty strips considered per direction
MAX_CROSSING = 0.3           # a cut may run through at most this share of content (a picture reaching into the gap)
MAX_NARROW = 3
FRAME_EDGE = 12              # points from the edge in which the line of a frame is looked for
MAX_DEPTH = 5
MAX_NODES = 1200
MIN_PART = 40                # points; anything smaller is not a part of its own
SAME_PART = 0.6              # overlap (intersection over union) from which two parts count as the same
TRIALS = 3000
VOTERS = 25
PADDING = 5.0


@dataclass
class Layer:
    """What is left to divide on one page, as a map of its content."""
    ink: np.ndarray
    headings: list[Box]


@dataclass
class Part:
    page: int
    box: Box                     # in the coordinates of the original page
    hidden: list[int] = field(default_factory=list)      # elements inside the box that belong to another part
    running_text: bool = False


def _background(pixels: np.ndarray) -> np.ndarray:
    """The most common colour along the edges of the page."""
    edge = np.concatenate([pixels[:4].reshape(-1, 3), pixels[-4:].reshape(-1, 3), pixels[:, :4].reshape(-1, 3), pixels[:, -4:].reshape(-1, 3)])
    colors, counts = np.unique(edge, axis=0, return_counts=True)
    return colors[counts.argmax()]


def _render(doc: pymupdf.Document, page: int) -> np.ndarray:
    pix = doc[page].get_pixmap(dpi=72, annots=False)
    pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3].reshape(pix.height, pix.width, 3).astype(int)
    pixels[-1:], pixels[:, -1:] = pixels[-2:-1], pixels[:, -2:-1]       # the last row and column are only partly covered by the page
    return pixels


def _slice(box: Box, shape) -> tuple[slice, slice]:
    return (slice(max(0, math.floor(box[1])), min(shape[0], math.ceil(box[3]))), slice(max(0, math.floor(box[0])), min(shape[1], math.ceil(box[2]))))


def _encloses(ink: np.ndarray, picture: Box, text: Box) -> bool:
    """A frame has content on at least three sides of the text inside it; a picture that text runs beside does not."""
    rows, cols = _slice(picture, ink.shape)
    y0, y1, x0, x1 = (int(v) for v in (text[1], text[3], text[0], text[2]))
    sides = [ink[rows.start:y0, x0:x1], ink[y1:rows.stop, x0:x1], ink[y0:y1, cols.start:x0], ink[y0:y1, x1:cols.stop]]
    along = [s.any(axis=0).mean() if i < 2 else s.any(axis=1).mean() for i, s in enumerate(sides) if s.size]
    return sum(v > 0.5 for v in along) >= 3


def _is_frame(ink: np.ndarray, box: Box) -> bool:
    rows, cols = _slice(box, ink.shape)
    inside = ink[rows, cols]
    sides = [inside[:FRAME_EDGE].any(axis=0), inside[-FRAME_EDGE:].any(axis=0), inside[:, :FRAME_EDGE].any(axis=1), inside[:, -FRAME_EDGE:].any(axis=1)]
    return sum(s.size > 0 and s.mean() > 0.7 for s in sides) >= 3


def _outside(e: Element, band: list[float], height: float) -> bool:
    middle = (e.bbox[1] + e.bbox[3]) / 2
    return middle < band[0] * height or middle > band[1] * height


def _left_out(content: list[Element], band: list[float], height: float, ink: np.ndarray) -> list[Element]:
    """Running headers and footers. A picture reaching up from the page content is not one, nor is text it surrounds."""
    outside = [e for e in content if _outside(e, band, height)]
    pictures = [e for e in content if e.kind == "image" and e not in outside]
    attached = [e for e in outside if e.kind == "image" and any(touches(e.bbox, p.bbox) for p in pictures)]
    without_text = ink.copy()
    for e in content:
        if e.kind == "text":
            without_text[_slice(_grown(e.bbox, 1), ink.shape)] = False
    surrounded = [e for e in outside if e.kind == "text" and any(_center_in(e.bbox, p.bbox) and _encloses(without_text, p.bbox, e.bbox) for p in pictures + attached)]
    kept = {e.id for e in attached + surrounded}
    return [e for e in outside if e.id not in kept]


class PageView:
    """One page prepared for dividing: running headers left out, overlapping pictures lifted off, content mapped."""

    def __init__(self, scene: Scene, page: int, band: list[float]):
        self.page, self.scene = page, scene
        self.size = scene.page_sizes[page]
        content = [e for e in scene.on_page(page, "text", "image", "shape")]
        with pymupdf.open(scene.path) as doc:
            doc[page].set_rotation(0)
            pixels = _render(doc, page)
        ink = np.abs(pixels - _background(pixels)).max(axis=2) > INK_LEVEL
        self.outside = _left_out(content, band, self.size[1], ink)
        skip = {e.id for e in self.outside}
        inside = [e for e in content if e.id not in skip]
        texts = [e for e in inside if e.kind == "text"]
        sizes = sorted(e.props["size"] for e in texts for _ in e.lines) or [10.0]
        self.body = sizes[len(sizes) // 2]
        self.headings = [e for e in texts if e.props["size"] > 1.2 * self.body]
        self.texts, self.others = texts, [e for e in inside if e.kind != "text"]
        with pymupdf.open(scene.path) as doc:
            doc[page].set_rotation(0)
            background = _background(pixels)
            for e in self.outside:
                ink[_slice(_grown(e.bbox, 1), ink.shape)] = False
            bare = ink.copy()
            for e in texts:
                bare[_slice(_grown(e.bbox, 1), ink.shape)] = False
            self.bare = bare
            self.lifted = []                                # (picture, texts lying on it without being framed by it)
            for e in self.others:
                if e.kind == "image" and area(e.bbox) > 0.08 * self.size[0] * self.size[1]:
                    on_it = [t for t in texts if _center_in(t.bbox, e.bbox)]
                    loose = [t for t in on_it if not _encloses(bare, e.bbox, t.bbox)]
                    if sum(len(t.lines) for t in loose) >= 4:
                        self.lifted.append((e, loose))
            if self.lifted:
                for e, _ in self.lifted:
                    doc[page].delete_image(e.raw["xref"])
                rest = np.abs(_render(doc, page) - background).max(axis=2) > INK_LEVEL
                for e in self.outside:
                    rest[_slice(_grown(e.bbox, 1), rest.shape)] = False
                self.rest = rest
            else:
                self.rest = ink
        for e in texts:                                     # never cut through a paragraph
            self.rest[_slice(e.bbox, self.rest.shape)] = True
        loose = {p.id for p, _ in self.lifted}
        for t in texts:                                     # nor through the innermost frame around it
            frames = [e for e in self.others if e.id not in loose and _center_in(t.bbox, e.bbox) and _encloses(bare, e.bbox, t.bbox)]
            if frames:
                inner = min(frames, key=lambda e: area(e.bbox))
                self.rest[_slice(_grown(inner.bbox, -FRAME_SHADOW), self.rest.shape)] = True
        frames = [e for e in self.others if e.id not in loose and min(e.width, e.height) > 30 and _is_frame(bare, e.bbox)]
        for e in frames:                                    # nor through an empty frame or a picture that fills its box
            if not any(f is not e and _center_in(f.bbox, e.bbox) and 0.7 * area(e.bbox) < area(f.bbox) < area(e.bbox) for f in frames):
                self.rest[_slice(_grown(e.bbox, -FRAME_SHADOW), self.rest.shape)] = True
        self.root = _trim(self.rest, (0, 0, self.rest.shape[1], self.rest.shape[0]))
        self.graph: dict[tuple, list] = {}
        if self.root:
            self._explore(self.root)

    def _explore(self, box, depth: int = 0) -> None:
        """All parts reachable by cutting along empty strips. Independent of the weights, so it is done once."""
        if box in self.graph:
            return
        x0, y0, x1, y1 = box
        self.graph[box] = cuts = []
        if depth >= MAX_DEPTH or len(self.graph) > MAX_NODES:
            return
        region = self.rest[y0:y1, x0:x1]
        for axis in (0, 1):
            crossing = region.mean(axis=1 - axis)           # share of the cut that would run through content
            candidates = [(start, length, 0.0) for start, length in _runs(crossing == 0) if length >= MIN_GAP]
            candidates = sorted(candidates, key=lambda r: -r[1])[:MAX_CUTS]
            if not candidates:
                candidates = _narrow_places(crossing)
            for start, length, crossed in candidates:
                at = start + length // 2
                if crossed and self._through_text(box, axis, at):
                    continue
                first = (x0, y0, x1, y0 + at) if axis == 0 else (x0, y0, x0 + at, y1)
                second = (x0, y0 + at, x1, y1) if axis == 0 else (x0 + at, y0, x1, y1)
                parts = [_trim(self.rest, first), _trim(self.rest, second)]
                if all(p and max(p[2] - p[0], p[3] - p[1]) >= MIN_PART for p in parts):
                    cuts.append((length, crossed, *parts))
        for _, _, a, b in cuts:
            self._explore(a, depth + 1)
            self._explore(b, depth + 1)

    def _through_text(self, box, axis: int, at: int) -> bool:
        line = box[1 - axis] + at
        return any(t.bbox[1 - axis] < line < t.bbox[3 - axis] and overlap_1d(t.bbox[axis], t.bbox[axis + 2], box[axis], box[axis + 2]) > 0 for t in self.texts)

    def text_size(self, box) -> float:
        """Typical size of the text in this part: enlarging has to make it readable."""
        sizes = sorted(t.props["size"] for t in self.texts if _center_in(t.bbox, box) for _ in t.lines)
        return sizes[len(sizes) // 2] if sizes else 2 * self.body

    def starts_with_heading(self, box) -> bool:
        return any(_center_in(h.bbox, box) and h.bbox[1] < box[1] + 0.25 * (box[3] - box[1]) and h.bbox[0] < box[0] + 0.4 * (box[2] - box[0]) for h in self.headings)

    def only_running_text(self, box) -> bool:
        """Nothing but paragraphs: no pictures, lines or boxes belong to it."""
        texts = [t for t in self.texts if _center_in(t.bbox, box)]
        lifted = {p.id for p, _ in self.lifted}
        other = [e for e in self.others if e.id not in lifted and _center_in(e.bbox, box)]
        return not other and sum(len(t.lines) for t in texts) >= 5

    def divide(self, w: dict) -> list[Part]:
        weights = {k: np.array(v) for k, v in w["weights"].items()}
        votes = Counter(self.solve(weights, w["frame"], w["smallest"]))
        return self._parts(votes.most_common(1)[0][0])

    def solve(self, w: dict[str, np.ndarray], frame, smallest: float) -> list[tuple]:
        """The cheapest division for every set of weights at once: element i of each array belongs to set i."""
        count = len(w["scale"])
        if not self.root:
            return [()] * count
        costs: dict[tuple, np.ndarray] = {}
        choices: dict[tuple, np.ndarray] = {}

        def cheapest(box) -> np.ndarray:
            if box not in costs:
                cost = w["part"] + w["size"] * np.maximum(0.0, np.log(w["scale"] / (fit_scale(box, frame) * self.text_size(box))))
                if self.starts_with_heading(box):
                    cost = cost - w["heading"]
                if min(box[2] - box[0], box[3] - box[1]) < smallest:
                    cost = cost + 1000.0
                choice = np.full(count, -1)
                for i, (gap, crossed, a, b) in enumerate(self.graph.get(box, ())):
                    other = cheapest(a) + cheapest(b) + w["cut"] * w["gap"] / (w["gap"] + gap) + w["cross"] * crossed
                    better = other < cost - 1e-9
                    cost, choice = np.where(better, other, cost), np.where(better, i, choice)
                costs[box], choices[box] = cost, choice
            return costs[box]

        def chosen(box, i: int) -> tuple:
            cut = choices[box][i]
            return (box,) if cut < 0 else chosen(self.graph[box][cut][2], i) + chosen(self.graph[box][cut][3], i)

        cheapest(self.root)
        return [chosen(self.root, i) for i in range(count)]

    def _parts(self, boxes: tuple) -> list[Part]:
        lifted_ids = [p.id for p, _ in self.lifted]
        parts = [Part(self.page, tuple(float(v) for v in b), list(lifted_ids), self.only_running_text(b)) for b in boxes]
        for picture, _ in self.lifted:
            shown = _trim(self.bare, _pixels(picture.bbox, self.bare.shape))
            if shown:
                parts.append(Part(self.page, tuple(float(v) for v in shown), [t.id for t in self.texts if _center_in(t.bbox, shown) and not _encloses(self.bare, picture.bbox, t.bbox)]))
        for p in parts:
            p.hidden += [e.id for e in self.outside]
        return _reading_order(parts)


def _reading_order(parts: list[Part]) -> list[Part]:
    """Top to bottom; parts standing next to each other left to right."""
    rest, result = sorted(parts, key=lambda p: (p.box[1], p.box[0])), []
    while rest:
        first = rest[0]
        beside = [p for p in rest if overlap_1d(p.box[1], p.box[3], first.box[1], first.box[3]) > 0.5 * min(p.box[3] - p.box[1], first.box[3] - first.box[1])]
        chosen = min(beside, key=lambda p: p.box[0])
        result.append(chosen)
        rest.remove(chosen)
    return result


def _grown(b: Box, by: float) -> Box:
    return b[0] - by, b[1] - by, b[2] + by, b[3] + by


def _center_in(inner: Box, outer: Box) -> bool:
    x, y = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] <= x <= outer[2] and outer[1] <= y <= outer[3]


def _pixels(b: Box, shape) -> tuple[int, int, int, int]:
    rows, cols = _slice(b, shape)
    return cols.start, rows.start, cols.stop, rows.stop


def _runs(flags: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate([[0], flags.astype(np.int8), [0]])))
    return [(int(a), int(b - a)) for a, b in zip(edges[::2], edges[1::2])]


def _narrow_places(crossing: np.ndarray) -> list[tuple[int, int, float]]:
    """Where content reaches across the whole height or width, the few lines that cut through the least of it."""
    found: list[tuple[int, int, float]] = []
    for start, length in _runs((crossing > 0) & (crossing <= MAX_CROSSING)):
        at = start + int(np.argmin(crossing[start:start + length]))
        found.append((at, 1, float(crossing[at])))
    return sorted(found, key=lambda f: f[2])[:MAX_NARROW]


def _trim(ink: np.ndarray, box) -> tuple[int, int, int, int] | None:
    x0, y0, x1, y1 = box
    region = ink[y0:y1, x0:x1]
    rows, cols = np.flatnonzero(region.any(axis=1)), np.flatnonzero(region.any(axis=0))
    if not len(rows):
        return None
    return int(x0 + cols[0]), int(y0 + rows[0]), int(x0 + cols[-1] + 1), int(y0 + rows[-1] + 1)


def fit_scale(box: Box, frame) -> float:
    return min(frame[0] / max(1.0, box[2] - box[0]), frame[1] / max(1.0, box[3] - box[1]))


def iou(a: Box, b: Box) -> float:
    inter = max(0.0, overlap_1d(a[0], a[2], b[0], b[2])) * max(0.0, overlap_1d(a[1], a[3], b[1], b[3]))
    return inter / max(1e-6, area(a) + area(b) - inter)


def agreement(found: list[Part], wanted: list[Box], pages: list[int] | None = None) -> tuple[int, float]:
    """Parts found again, and a score that also rewards coming close and not making extra parts.

    `pages` tells on which page each wanted part is, when they are not all on the page of `found`."""
    if pages is not None:
        scores = [agreement([p for p in found if p.page == n], [b for b, at in zip(wanted, pages) if at == n]) for n in sorted(set(pages))]
        return sum(s[0] for s in scores), sum(s[1] for s in scores)
    best = [max((iou(p.box, b) for p in found), default=0.0) for b in wanted]
    extra = sum(max((iou(p.box, b) for b in wanted), default=0.0) < SAME_PART for p in found)
    return sum(v >= SAME_PART for v in best), sum(best) + 0.5 * sum(v >= SAME_PART for v in best) - 0.35 * extra


def fit(views: list[tuple[PageView, list[Box]]], frame: tuple[float, float], size: float) -> dict:
    """Weights that reproduce the example's parts best. The search is seeded, so training twice gives the same model."""
    generator = np.random.default_rng(7)
    draw = lambda low, high, digits: np.round(generator.uniform(low, high, TRIALS), digits)
    w = {"scale": np.round(size * draw(0.75, 1.5, 3), 3), "part": np.ones(TRIALS), "size": draw(0.5, 14, 2), "cut": draw(0, 4, 2), "gap": draw(2, 30, 1),
         "heading": draw(0, 2, 2), "cross": draw(1, 30, 1)}
    total = np.zeros(TRIALS)
    smallest = 0.6 * min(min(b[2] - b[0], b[3] - b[1]) for _, wanted in views for b in wanted)
    for view, wanted in views:
        known: dict[tuple, float] = {}
        for i, boxes in enumerate(view.solve(w, frame, smallest)):
            if boxes not in known:
                known[boxes] = agreement(view._parts(boxes), wanted)[1]
            total[i] += known[boxes]
    best = np.argsort(-total, kind="stable")[:VOTERS]       # one winner would fit the example's accidents; the best ones vote
    return {"frame": [float(v) for v in frame], "smallest": round(smallest, 1), "weights": {k: [float(x) for x in v[best]] for k, v in w.items()}}

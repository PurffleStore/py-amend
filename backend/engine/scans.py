"""Scanned copies: which page of the PDF a picture of a page shows, how it lies on it, and the areas somebody surrounded with a pen.

A scan has no words and may be turned, smaller and paler than the page. It is recognised by details both pictures share."""
from dataclasses import dataclass, field
from functools import cached_property

import cv2
import numpy as np
import pymupdf

from engine.scene import Box

FULL_PAGE = 0.85             # share of a page its picture covers when the page is a scan
SCALE = 2.0                  # pixels per point of the PDF's page when strokes are looked for
FIND_SIZE = 1400             # pixels of the longer side when pages are recognised
DETAILS = 3000               # points that are compared per page
CLEARLY = 0.75               # a detail fits when the second best place is this much worse
FITS = 4.0                   # pixels a detail may be off its place
STRONGEST = 500              # details for a quick look at every page
CLOSEST = 4                  # pages that are compared thoroughly after that; pages of one book can be very alike
ENOUGH = 25                  # details in place: fewer is another page
SIZES = 0.3, 3.0             # a scan is never shown smaller or larger than this on the page
SKEW = 0.03                  # a scan keeps its proportions up to this
STROKE = 8.0                 # points; wider dark places are no pen strokes
PRINTED, DRAWN = 10, 14      # of 255: how much darker than its surroundings print and pen strokes are
BESIDE_PRINT = 2.25          # points around print where a scan may show the print itself
SHORTEST = 12.0              # points; smaller specks are dirt
PAPER_EDGE = 8.0             # points along the edge of the scan; what lies completely there is its shadow
CLEAR_PRINT = 60             # of 255: print that every scan shows
SHOWN = 0.8                  # share of the page's clear print that has to be in the scan; less is another page with some of the same content
PRINT_GROWS = 1.6            # times as dark as in the PDF that print may be in a scan
AREA_SCALE = 1               # pixels per point when areas are looked for
GAPS = (1.0, 3.0, 6.0, 10.0)             # points; half the gap in a loop that is still closed, the smallest first
# Two ends of strokes are joined up to so many points apart, when the cosines of the angles at which the straighter and the other one point past each other are at least these.
LINKS = (50.0, 0.7, 0.2), (60.0, 0.7, 0.7), (250.0, 0.95, 0.95)
OFF_PAGE = 30.0              # points from the edge of the page where a stroke that points to it was drawn on beyond the paper
OUTWARD = 0.5                # least cosine of the angle between such a stroke and the way out
LOOK_BACK = 12               # pixels along a stroke that tell where its end points
SMALLEST = 7.5               # points; half the width of the narrowest area
WIDE = 15.0                  # points; from this half width on an area counts without looking at what is in it
FILLS = 0.5                  # share of the length of a narrower one that print takes up; otherwise it is only the space between two loops
DRAWN_AROUND = 0.75          # share of the edge of such a narrower area that has to be drawn
NEAR_EDGE = 3.0              # points
LONG_STROKE = 100.0          # points; a stroke of this extent was meant to surround something
COLORFUL, DARK = 40, 90      # of 255: difference between the colours of a coloured pen; brightness of a black one


@dataclass
class Loop:
    outline: list[tuple[float, float]]
    box: Box
    color: tuple[float, float, float]        # 0 to 1


@dataclass
class Scan:
    page: int
    loops: list[Loop] = field(default_factory=list)
    has_loose_strokes: bool = False          # a long stroke that surrounds nothing


def is_picture(page: pymupdf.Page) -> bool:
    """Whether the whole page is one picture."""
    whole = page.rect
    return any(abs(pymupdf.Rect(i["bbox"]) & whole) >= FULL_PAGE * abs(whole) for i in page.get_image_info())


def _pixels(page: pymupdf.Page, scale: float) -> np.ndarray:
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), annots=False, alpha=False, colorspace=pymupdf.csRGB)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3].reshape(pix.height, pix.width, 3)


class _Details:
    """Points of a page that can be found again in another picture of it; places are points of the page."""

    def __init__(self, page: pymupdf.Page):
        scale = FIND_SIZE / max(page.rect.width, page.rect.height)
        points, self.looks = cv2.SIFT_create(DETAILS).detectAndCompute(cv2.cvtColor(_pixels(page, scale), cv2.COLOR_RGB2GRAY), None)
        order = sorted(range(len(points)), key=lambda k: -points[k].response)
        self.places = np.float32([points[k].pt for k in order]).reshape(-1, 2) / scale
        self.looks = self.looks[order] if order else np.zeros((0, 128), np.float32)
        self.tolerance = FITS / scale


class ScanReader:
    """Reads the scanned pages of a copy of `doc`. Pages must not be shown rotated."""

    def __init__(self, doc: pymupdf.Document):
        self.doc = doc
        self._known: dict[int, _Details] = {}

    @cached_property
    def pages(self) -> list[int]:
        """Pages that are pictures themselves are compared directly, not here."""
        return [n for n, page in enumerate(self.doc) if not is_picture(page)]

    def _details(self, page: int) -> _Details:
        if page not in self._known:
            self.doc[page].set_rotation(0)
            self._known[page] = _Details(self.doc[page])
        return self._known[page]

    def read(self, sheet: pymupdf.Page, number: int) -> Scan | None:
        """`number`: its place in the copy. None when the picture shows no page of the PDF."""
        there = _Details(sheet)
        alike = {n: len(_pairs(there.looks[:STRONGEST], self._details(n).looks[:STRONGEST])) for n in self.pages}
        candidates = sorted(alike, key=lambda n: (-alike[n], abs(n - number)))[:CLOSEST]
        if number in alike and number not in candidates:
            candidates.append(number)
        fits = [(count, page, fit) for page in candidates for count, fit in [_fit(there, self._details(page))] if fit is not None and count >= ENOUGH]
        for _, page, fit in sorted(fits, key=lambda f: -f[0]):
            if scan := _strokes(self.doc[page], sheet, page, fit):
                return scan
        return None


def _pairs(there: np.ndarray, here: np.ndarray) -> list[cv2.DMatch]:
    """Details of the scan and the page that look the same. One of the page is found at most once."""
    found: dict[int, cv2.DMatch] = {}
    if min(len(there), len(here)) < 2:
        return []
    for first, second in cv2.BFMatcher().knnMatch(there, here, k=2):
        if first.distance < CLEARLY * second.distance and (first.trainIdx not in found or first.distance < found[first.trainIdx].distance):
            found[first.trainIdx] = first
    return list(found.values())


def _fit(there: _Details, here: _Details) -> tuple[int, np.ndarray | None]:
    """How many details agree on one way to lay the scan on the page, and that way."""
    pairs = _pairs(there.looks, here.looks)
    if len(pairs) < ENOUGH:
        return 0, None
    a = np.float32([there.places[m.queryIdx] for m in pairs])
    b = np.float32([here.places[m.trainIdx] for m in pairs])
    rough, inside = cv2.estimateAffinePartial2D(a, b, ransacReprojThreshold=here.tolerance, maxIters=5000)
    if rough is None or not _is_plausible(rough):
        return 0, None
    near = inside.ravel() > 0
    exact, _ = cv2.estimateAffine2D(a[near], b[near], ransacReprojThreshold=here.tolerance)      # scanners stretch paper a little
    return int(near.sum()), exact if exact is not None and _is_plausible(exact) else rough


def _is_plausible(fit: np.ndarray) -> bool:
    small, large = sorted(np.linalg.svd(fit[:, :2], compute_uv=False))
    return SIZES[0] < small and large < SIZES[1] and large / small < 1 + SKEW and np.linalg.det(fit[:, :2]) > 0


def _round(points: float) -> int:
    """Size in pixels of a mask that reaches this far in total; always odd."""
    return int(points * SCALE) // 2 * 2 + 1


def _darker(pixels: np.ndarray) -> np.ndarray:
    """How much darker narrow things are than what lies around them, on paper of any colour, in red, green and blue."""
    around = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_round(STROKE), _round(STROKE)))
    return cv2.morphologyEx(pixels, cv2.MORPH_BLACKHAT, around)


def _strokes(own: pymupdf.Page, sheet: pymupdf.Page, page: int, fit: np.ndarray) -> Scan | None:
    """What was drawn on the paper: narrow, dark and not on the page of the PDF. None when the scan does not show that page."""
    print_ = _pixels(own, SCALE)
    height, width = print_.shape[:2]
    size = float(np.sqrt(abs(np.linalg.det(fit[:, :2]))))
    picture = _pixels(sheet, SCALE * size)
    lay = fit.copy()
    lay[:, :2] /= size
    lay[:, 2] *= SCALE
    scan = cv2.warpAffine(picture, lay, (width, height), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))
    inner = np.zeros(picture.shape[:2], np.uint8)
    edge = round(PAPER_EDGE * SCALE)
    inner[edge:-edge, edge:-edge] = 1
    inner = cv2.warpAffine(inner, lay, (width, height), flags=cv2.INTER_NEAREST)
    reach = _round(2 * BESIDE_PRINT)
    own_ink = _darker(print_)
    printed = cv2.dilate(own_ink, np.ones((reach, reach), np.uint8)).astype(float)
    printed[printed <= PRINTED] = 0
    colors = _darker(cv2.GaussianBlur(scan, (3, 3), 0))
    darkness, own_ink = colors.max(axis=2), own_ink.max(axis=2)
    clear = own_ink > CLEAR_PRINT
    if clear.any() and (cv2.dilate(darkness, np.ones((reach, reach), np.uint8)) > DRAWN)[clear].mean() < SHOWN:
        return None
    drawn = (colors > DRAWN + PRINT_GROWS * printed).any(axis=2).astype(np.uint8)      # a pen on a line printed in colour is dark where that colour is light
    _, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(drawn, np.ones((3, 3), np.uint8)))
    is_stroke = stats[:, 2:4].max(axis=1) >= SHORTEST * SCALE
    is_stroke &= np.bincount(labels[(inner > 0) & (labels > 0)], minlength=len(stats)) > 0
    drawn[~is_stroke[labels]] = 0
    result = Scan(page)
    if not drawn.any():
        return result
    areas = [a for a in _enclosed(drawn) if cv2.distanceTransform(a, cv2.DIST_L2, 5).max() >= WIDE * SCALE
             or _length((own_ink > PRINTED) & (a > 0)) >= FILLS * _length(a) and _drawn_around(a, drawn) >= DRAWN_AROUND]
    near = np.zeros(drawn.shape, np.uint8)
    beside = _round(2 * (GAPS[0] + STROKE))
    for area in areas:
        border = cv2.dilate(area, np.ones((beside, beside), np.uint8)) - cv2.erode(area, np.ones((beside, beside), np.uint8))
        near |= border | area                                 # a line inside is print that is paler in the PDF, or belongs to what was marked
        contour = max(cv2.findContours(area, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea)
        outline = cv2.approxPolyDP(contour, SCALE / 2, True).reshape(-1, 2) / SCALE
        result.loops.append(Loop([(float(x), float(y)) for x, y in outline], _box(outline), _color(scan, np.where((border > 0) & (drawn > 0), darkness, 0))))
    loose = cv2.dilate(drawn * (1 - near) * inner, np.ones((3, 3), np.uint8))
    result.has_loose_strokes = bool((cv2.connectedComponentsWithStats(loose)[2][1:, 2:4].max(axis=1, initial=0) >= LONG_STROKE * SCALE).any())
    return result


def _drawn_around(area: np.ndarray, drawn: np.ndarray) -> float:
    """The share of the edge of an area where there is a stroke, and not only a gap that was closed."""
    edge = area - cv2.erode(area, np.ones((3, 3), np.uint8))
    reach = _round(2 * NEAR_EDGE)
    return float(cv2.dilate(drawn, np.ones((reach, reach), np.uint8))[edge > 0].mean())


def _length(mask: np.ndarray) -> int:
    """The longer side of the box around what is set."""
    return max(cv2.boundingRect(mask.astype(np.uint8))[2:])


def _box(points: np.ndarray) -> Box:
    return (*(float(v) for v in points.min(axis=0)), *(float(v) for v in points.max(axis=0)))


def _color(scan: np.ndarray, darkness: np.ndarray) -> tuple[float, float, float]:
    """From the middle of the strokes. A pencil and thin black ink look a little blue or red in a scan; only clear colours count."""
    if not darkness.any():
        return 0.0, 0.0, 0.0
    color = np.median(scan[darkness >= np.quantile(darkness[darkness > 0], 0.75)], axis=0)
    if color.max() - color.min() < COLORFUL:
        color = np.zeros(3) if color.mean() < DARK else np.full(3, 128.0)
    else:                                                     # crayons and thin strokes are pale; the colour they are called by is the full one
        color = (color - color.min()) / (color.max() - color.min()) * 255
    return tuple(float(v) / 255 for v in color)


def _enclosed(drawn: np.ndarray) -> list[np.ndarray]:
    """Areas with strokes all around, also where a loop shares its line with the next one or was not closed completely."""
    height, width = drawn.shape
    step = round(SCALE / AREA_SCALE)
    small = cv2.dilate(drawn, np.ones((step, step), np.uint8))[::step, ::step].copy()
    margin = round((GAPS[-1] + 1) * AREA_SCALE)
    strokes = np.pad(_linked(small), margin)
    distance = cv2.distanceTransform(1 - strokes, cv2.DIST_L2, 5)
    taken, found = np.zeros(strokes.shape, bool), []
    for gap in GAPS:
        count, labels = cv2.connectedComponents((distance > gap * AREA_SCALE).astype(np.uint8), connectivity=4)
        for k in range(1, count):
            core = labels == k
            if k == labels[0, 0] or distance[core].max() < max(SMALLEST, gap) * AREA_SCALE or (core & taken).sum() > 0.5 * core.sum():
                continue
            reach = int(2 * gap * AREA_SCALE) // 2 * 2 + 1
            area = cv2.dilate(core.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach)))
            area[taken] = 0
            taken |= area > 0
            found.append(cv2.resize(area[margin:-margin, margin:-margin], (width, height), interpolation=cv2.INTER_NEAREST))
    return found


def _linked(strokes: np.ndarray) -> np.ndarray:
    """Strokes that go on after a piece that cannot be seen, because they cross print there, are joined."""
    ends = _ends(_thin(strokes))
    links = []
    for i, (a, u) in enumerate(ends):
        for j, (b, v) in enumerate(ends[:i]):
            way = b - a
            length = float(np.linalg.norm(way))
            if not length:
                continue
            other, straighter = sorted((float(u @ way) / length, -float(v @ way) / length))
            if any(length <= longest * AREA_SCALE and straighter >= least and other >= least_other for longest, least, least_other in LINKS):
                links.append((length, i, j))
    result, used = strokes.copy(), set()
    for _, i, j in sorted(links):
        if i not in used and j not in used:
            used |= {i, j}
            cv2.line(result, tuple(int(v) for v in ends[i][0]), tuple(int(v) for v in ends[j][0]), 1, 1)
    _close_at_edges(result, [end for k, end in enumerate(ends) if k not in used])
    return result


def _close_at_edges(strokes: np.ndarray, ends: list[tuple[np.ndarray, np.ndarray]]) -> None:
    """A loop that runs off the page is closed along the edge of the page. Changes `strokes`."""
    height, width = strokes.shape
    pieces = cv2.connectedComponents(cv2.dilate(strokes, np.ones((3, 3), np.uint8)))[1]
    for axis, side in ((0, 0), (0, width - 1), (1, 0), (1, height - 1)):
        exits: dict[int, list[tuple[int, int]]] = {}          # by the stroke they belong to
        for place, way in ends:
            left, outward = abs(side - place[axis]), way[axis] if side else -way[axis]
            if left > OFF_PAGE * AREA_SCALE or outward < OUTWARD:
                continue
            out = place + way * left / outward
            out[axis] = side
            x, y = int(np.clip(round(out[0]), 0, width - 1)), int(np.clip(round(out[1]), 0, height - 1))
            cv2.line(strokes, tuple(int(v) for v in place), (x, y), 1, 1)
            exits.setdefault(int(pieces[int(place[1]), int(place[0])]), []).append((x, y))
        for there in exits.values():
            if len(there) > 1:
                there.sort(key=lambda p: p[1 - axis])
                cv2.line(strokes, there[0], there[-1], 1, 1)


def _ring(line: np.ndarray) -> tuple[list[np.ndarray], np.ndarray, np.ndarray]:
    """The eight neighbours of every pixel clockwise from the top, how many are set, and into how many separate groups they fall. The border has to be empty."""
    n, e, s, w = np.roll(line, 1, 0), np.roll(line, -1, 1), np.roll(line, -1, 0), np.roll(line, 1, 1)
    ring = [n, np.roll(n, -1, 1), e, np.roll(s, -1, 1), s, np.roll(s, 1, 1), w, np.roll(n, 1, 1)]
    return ring, sum(p.astype(np.uint8) for p in ring), sum((~a & b).astype(np.uint8) for a, b in zip(ring, [*ring[1:], ring[0]]))


def _ends(line: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    """Ends of thin lines and the direction each of them points to."""
    found = []
    padded = np.pad(line > 0, 1)
    _, count, groups = _ring(padded)
    for y, x in np.argwhere((padded & (count <= 2) & (groups == 1))[1:-1, 1:-1]).tolist():      # an end on a corner step touches two pixels
        seen, edge = {(x, y)}, [(x, y)]
        for _ in range(LOOK_BACK):                            # along all branches: the longest one is the stroke, the others are its rough border
            edge = [p for p in dict.fromkeys((px + dx, py + dy) for px, py in edge for dx in (-1, 0, 1) for dy in (-1, 0, 1)) if p not in seen and padded[p[1] + 1, p[0] + 1]]
            if not edge:
                break
            seen |= set(edge)
            here = edge[0]
        if len(seen) == 1:
            continue
        way = np.array([x - here[0], y - here[1]], float)
        if (length := np.linalg.norm(way)) >= LOOK_BACK / 2:
            found.append((np.array([x, y], float), way / length))
    return found


def _thin(strokes: np.ndarray) -> np.ndarray:
    """Lines one pixel wide in the middle of the strokes (Zhang and Suen)."""
    line = np.pad(strokes > 0, 1)
    while True:
        before = line.sum()
        for turn in (0, 1):
            ring, count, groups = _ring(line)
            n, _, e, _, s, _, w, _ = ring
            free = ~(n & e & s) & ~(e & s & w) if turn == 0 else ~(n & e & w) & ~(n & s & w)
            line = line & ~((count >= 2) & (count <= 6) & (groups == 1) & free)
        if line.sum() == before:
            return line[1:-1, 1:-1].astype(np.uint8)

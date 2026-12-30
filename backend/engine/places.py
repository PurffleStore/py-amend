"""Places on a page where somebody could write: the free part of a drawn or typed line, and empty boxes.

Nothing here decides whether a place gets a form field; that is learned from the examples (engine/fields.py)."""
import re
from dataclasses import dataclass, field

import cv2
import numpy as np
import pymupdf

from engine.properties import rgb
from engine.scene import Box, Scene, overlap_1d
from engine.segment import INK_LEVEL, _background

ZOOM = 2                     # pixels per point; thin cell borders have to stay closed
MIN_LENGTH = 14.0            # points
MIN_CELL = 9.0
MAX_CELL_SHARE = 0.5         # of the page; larger enclosed areas are the page layout itself
WRITING_BAND = 14.0          # points above a line in which printed letters or pictures make it "not free"
SPACE_LIMIT = 90.0           # further than this, free space above a line makes no difference
MIN_PITCH = 4.0               # lines closer together than this are one double line
MIN_NEIGHBOUR = 0.3           # a much shorter line nearby is not the next writing line
WHITE = 255
TYPED_LINE = re.compile(r"^[_.…]{4,}$")


@dataclass
class Place:
    page: int
    kind: str                    # line | box
    box: Box                     # the free part of the line (no height) or the inside of the box
    look: dict = field(default_factory=dict)       # observable features used to decide and to pick the most similar example


def _render(path: str, page: int) -> tuple[np.ndarray, np.ndarray]:
    """The picture of the page, and the colour of the page itself."""
    with pymupdf.open(path) as doc:
        doc[page].set_rotation(0)
        pix = doc[page].get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), annots=False)
    pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3].reshape(pix.height, pix.width, 3).astype(int)
    return pixels, _background(pixels)


def _ink(pixels: np.ndarray, background: np.ndarray) -> np.ndarray:
    return np.abs(pixels - background).max(axis=2) > INK_LEVEL


def _ink_around(pixels: np.ndarray, x0: float, x1: float, y: float) -> np.ndarray:
    """What is printed in the column above a line, seen against the colour just above it (a line may lie on a coloured panel)."""
    column = pixels[:max(1, int((y - 2) * ZOOM)), max(0, int(x0 * ZOOM)):max(int(x0 * ZOOM) + 1, int(x1 * ZOOM))]
    band = column[-int(WRITING_BAND * ZOOM):].reshape(-1, 3)
    colors, counts = np.unique(band, axis=0, return_counts=True)
    return _ink(column, colors[counts.argmax()])


def _drawn_lines(scene: Scene, page: int) -> list[tuple[float, float, float, dict]]:
    """Horizontal lines as (x0, x1, y, properties), pieces of one line joined."""
    found = []
    for e in scene.on_page(page, "shape"):
        color = e.props.get("stroke") or e.props.get("fill") or "#000000"
        look = {"color": color, "thickness": e.props.get("stroke_width") or 0.0, "dashed": bool(e.props.get("dashes"))}
        if e.height <= 2.5 and e.width >= MIN_LENGTH:
            found.append((e.bbox[0], e.bbox[2], (e.bbox[1] + e.bbox[3]) / 2, look))
            continue
        for drawing in e.raw.get("drawings", ()):
            for item in drawing["items"] if len(drawing["items"]) == 1 else ():      # more items: the edge of a shape
                if item[0] == "l" and abs(item[1].y - item[2].y) < 0.6 and abs(item[1].x - item[2].x) >= MIN_LENGTH:
                    found.append((min(item[1].x, item[2].x), max(item[1].x, item[2].x), (item[1].y + item[2].y) / 2, look))
    for e in scene.on_page(page, "text"):
        for line in e.lines:
            for word in line.words:
                if TYPED_LINE.match(word.text):
                    found.append((word.x, word.x1, word.baseline, {"color": word.style["color"], "thickness": 0.0, "dashed": "_" not in word.text}))
    joined: list[tuple] = []
    for x0, x1, y, look in sorted(found, key=lambda f: (round(f[2]), f[0])):
        last = joined[-1] if joined else None
        if last and abs(last[2] - y) < 1 and x0 <= last[1] + 2 and last[3]["color"] == look["color"]:
            joined[-1] = (last[0], max(last[1], x1), last[2], last[3])
        else:
            joined.append((x0, x1, y, look))
    return joined


def _boxes(ink: np.ndarray) -> list[tuple[Box, float]]:
    """Rectangular areas closed on all sides, with the share of them that is printed on."""
    count, _, stats, _ = cv2.connectedComponentsWithStats((~ink).astype(np.uint8), connectivity=4)
    height, width = ink.shape
    result = []
    for x, y, w, h, filled in stats[1:count].tolist():
        if min(w, h) < MIN_CELL * ZOOM or w * h > MAX_CELL_SHARE * width * height or x == 0 or y == 0 or x + w == width or y + h == height:
            continue
        inner = ink[y + 2:y + h - 2, x + 2:x + w - 2]
        edges = [ink[max(0, y - 2):y + 1, x:x + w].any(axis=0), ink[y + h - 1:y + h + 2, x:x + w].any(axis=0),
                 ink[y:y + h, max(0, x - 2):x + 1].any(axis=1), ink[y:y + h, x + w - 1:x + w + 2].any(axis=1)]
        if min(e.mean() for e in edges) > 0.8 and filled > 0.4 * w * h:
            result.append(((x / ZOOM, y / ZOOM, (x + w) / ZOOM, (y + h) / ZOOM), float(inner.mean())))
    return result


def _free_part(ink: np.ndarray, x0: float, x1: float) -> tuple[float, float]:
    """The longest stretch of the line with nothing printed directly above it. `ink` ends just above the line."""
    columns = np.concatenate([[True], ink[-int((WRITING_BAND - 2) * ZOOM):].any(axis=0), [True]])
    stops = np.flatnonzero(columns)
    gaps = np.diff(stops)
    k = int(gaps.argmax()) if len(gaps) else 0
    return x0 + float(stops[k]) / ZOOM, x0 + float(stops[k + 1] - 1) / ZOOM


def _space_above(ink: np.ndarray, start: float, end: float, y: float) -> float:
    rows = ink[:, int(start * ZOOM):max(int(start * ZOOM) + 1, int(end * ZOOM))].any(axis=1)
    hits = np.flatnonzero(rows)
    return float(min(SPACE_LIMIT, y - 2 - (hits[-1] / ZOOM if len(hits) else 0.0)))


def find_places(scene: Scene, page: int) -> list[Place]:
    pixels, background = _render(scene.path, page)
    width = scene.page_sizes[page][0]
    boxes = _boxes(_ink(pixels, background))
    if background.min() < WHITE - INK_LEVEL:                  # a coloured page: also look for white boxes
        boxes += _boxes(_ink(pixels, np.full(3, WHITE)))
    places = []
    for box, printed in boxes:
        x0, y0, x1, y1 = box
        beside = sum(1 for other, _ in boxes if other != box and abs(other[1] - y0) < 3 and abs(other[3] - y1) < 3 and (abs(other[0] - x1) < 4 or abs(other[2] - x0) < 4))
        places.append(Place(page, "box", box, {"length": (x1 - x0) / width, "height": y1 - y0, "shape": (x1 - x0) / (y1 - y0), "printed": printed, "neighbours": beside}))
    for x0, x1, y, look in _drawn_lines(scene, page):
        if any(overlap_1d(x0, x1, b[0], b[2]) > 0.8 * min(x1 - x0, b[2] - b[0]) and min(abs(y - b[1]), abs(y - b[3])) < 3 for b, _ in boxes):
            continue                                          # the border of a box
        ink = _ink_around(pixels, x0, x1, y)
        free0, free1 = _free_part(ink, x0, x1)
        red, green, blue = rgb(look["color"])
        places.append(Place(page, "line", (free0, y, free1, y), {
            "length": (x1 - x0) / width, "free": (free1 - free0) / (x1 - x0), "free_length": (free1 - free0) / width, "space": _space_above(ink, free0 - x0, free1 - x0, y),
            "whole_left": x0, "whole_right": x1, "thickness": look["thickness"], "dashed": look["dashed"], "light": (red + green + blue) / 765,
            "colorful": (max(red, green, blue) - min(red, green, blue)) / 255}))
    lines = [p for p in places if p.kind == "line"]
    for p in lines:                                           # distance to the next line for writing above or below
        p.look["pitch"] = min((abs(o.box[1] - p.box[1]) for o in lines if abs(o.box[1] - p.box[1]) > MIN_PITCH and overlap_1d(o.box[0], o.box[2], p.box[0], p.box[2]) > 0
                               and o.look["whole_right"] - o.look["whole_left"] > MIN_NEIGHBOUR * (p.look["whole_right"] - p.look["whole_left"])), default=SPACE_LIMIT)
    return sorted(places, key=lambda p: (round(p.box[3] / 6), p.box[0]))

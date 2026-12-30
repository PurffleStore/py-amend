"""Enlarged parts as large as possible in the middle of their page, when the instructions ask for it.

What counts is what can be seen: the frame around a text is higher than its letters, so centring frames looks uneven."""
import cv2
import numpy as np
import pymupdf

from engine.scene import Box, touches, union

PIXELS = 2000                # along the longer side of the part: a small one is enlarged more, so it has to be measured more finely
FINEST = 10.0                # pixels per point
VISIBLE = 24                 # of 255: difference from the white page
SPECK = 0.7                  # points; anything smaller is dirt in a picture
LEAST_MARGIN = 8.0           # points free on every side, and around buttons
SMALLER = 0.99               # step by which a part shrinks until no button lies on it


def balanced(single: pymupdf.Document, clip: Box, fields: list[Box], size: tuple[float, float], frame: tuple[float, float], padding: float, buttons: list[Box]) -> tuple[float, tuple[float, float], Box]:
    """Scale, the middle of the page and the visible box that goes there. `clip` is what is shown of the one page of `single`."""
    ink, left, top, fine = _ink(single, clip)
    rows, columns = np.flatnonzero(ink.any(axis=1)), np.flatnonzero(ink.any(axis=0))
    seen = [(left + columns[0] / fine, top + rows[0] / fine, left + (columns[-1] + 1) / fine, top + (rows[-1] + 1) / fine)] if len(rows) else []
    x0, y0, x1, y1 = visible = union([*seen, *fields]) if seen or fields else clip
    margin = max(LEAST_MARGIN, min((whole - part) / 2 for whole, part in zip(size, frame)))          # the same on all sides
    scale = min((whole - 2 * margin) / max(1.0, extent + 2 * padding) for whole, extent in zip(size, (x1 - x0, y1 - y0)))
    center = size[0] / 2, size[1] / 2

    def is_covered(s: float) -> bool:
        for button in buttons:
            around = tuple(v + d * LEAST_MARGIN for v, d in zip(button, (-1, -1, 1, 1)))
            bx0, by0, bx1, by1 = place = tuple((v - center[i % 2]) / s + ((x0 + x1) / 2, (y0 + y1) / 2)[i % 2] for i, v in enumerate(around))
            rows_, columns_ = (slice(max(0, int((a - start) * fine)), max(0, int(np.ceil((b - start) * fine)))) for a, b, start in ((by0, by1, top), (bx0, bx1, left)))
            if ink[rows_, columns_].any() or any(touches(f, place) for f in fields):
                return True
        return False
    smallest = scale / 2                                      # a button in the middle of the page cannot be avoided by shrinking
    fitting = scale
    while is_covered(fitting) and fitting > smallest:
        fitting *= SMALLER
    return (fitting if fitting > smallest else scale), center, visible


def _ink(single: pymupdf.Document, clip: Box) -> tuple[np.ndarray, float, float, float]:
    """Where something can be seen on the white page the part is put on, and the place of the first pixel and the pixels per point."""
    fine = min(FINEST, PIXELS / max(clip[2] - clip[0], clip[3] - clip[1]))
    pix = single[0].get_pixmap(matrix=pymupdf.Matrix(fine, fine), clip=pymupdf.Rect(clip) & single[0].rect, annots=False, alpha=False, colorspace=pymupdf.csRGB)
    pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3].reshape(pix.height, pix.width, 3)
    ink = ((255 - pixels.astype(int)).max(axis=2) > VISIBLE).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(ink)
    is_seen = stats[:, 2:4].max(axis=1) >= SPECK * fine
    is_seen[0] = False                                        # the paper
    return is_seen[labels], pix.x / fine, pix.y / fine, fine

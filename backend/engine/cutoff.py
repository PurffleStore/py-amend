"""Pictures that an enlarged area shows only a piece of. They are left out of the enlarged page, never shown broken."""
import numpy as np
import pymupdf

from engine.scene import Box, Element, Scene, area, contains, touches, union
from engine.segment import _background, _center_in, _render, _trim, iou

EDGE_TOLERANCE = 2.0         # points of what can be seen of a picture that may be missing: areas are drawn by hand
BORDER = 6.0                 # points a picture may reach beyond the area and still be shown to its end
VISIBLE = 12                 # colour difference (of 255) that a picture has to make to be seen
PANEL = 0.5                  # share of the area a picture has to lie behind, with text on it, to be its background
ALL_BEHIND = 0.9             # ... or without text
SAME_PLACE = 0.85            # a line around a picture has its place


def cut_pictures(doc: pymupdf.Document, scene: Scene, page: int, box: Box, hidden=()) -> list[int]:
    """Pictures that `box` cuts through, with the frames drawn around them. `scene` describes `doc`; `hidden` is not shown anyway."""
    content = [e for e in scene.on_page(page, "text", "image", "shape") if e.id not in hidden and touches(e.bbox, box)]
    # Only the part on the page counts: a picture that runs off the page is not cut by an area that reaches the page edge.
    on_page = lambda b: _on_page(scene, page, b)
    crossing = [e for e in content if e.kind == "image" and not contains(box, on_page(e.bbox), BORDER)]
    # The cut frame of a picture that is left out already would stay behind, empty.
    gone = [on_page(e.bbox) for e in scene.on_page(page, "image") if e.id in hidden and touches(e.bbox, box)]
    empty = [s.id for s in content if s.kind == "shape" and not contains(box, on_page(s.bbox), EDGE_TOLERANCE) and any(iou(on_page(s.bbox), b) > SAME_PLACE for b in gone)]
    if not crossing:
        return empty
    with pymupdf.open() as alone:
        alone.insert_pdf(doc, from_page=page, to_page=page, annots=False, widgets=False, links=False)
        alone[0].set_rotation(0)
        before = _render(alone, 0)
        # A frame that is shown whole makes its picture whole: what sticks out is a shadow.
        frames = {e.id: [s for s in content if s.kind == "shape" and iou(on_page(s.bbox), on_page(e.bbox)) > SAME_PLACE] for e in crossing}
        cut = [e for e in crossing if not any(contains(box, on_page(s.bbox), EDGE_TOLERANCE) for s in frames[e.id])
               and not _is_background(e, box, content)]
        beyond = {e.id: _visible_box(alone, before, e, on_page) for e in cut}
        beyond = {i: b for i, b in beyond.items() if b and not contains(box, b, EDGE_TOLERANCE)}
        # Nor may a bit of it show where the area is widened for the border of another picture.
        seen = with_borders(scene, page, box, [*hidden, *beyond])
        cut = [e for e in cut if e.id in beyond and touches(beyond[e.id], seen)]
    return list(dict.fromkeys([*(e.id for e in cut), *(s.id for e in cut for s in frames[e.id]), *empty]))


def with_borders(scene: Scene, page: int, box: Box, hidden) -> Box:
    """The area and the borders of its pictures just beyond it, so that a frame does not lose one of its lines."""
    boxes = [_on_page(scene, page, e.bbox) for e in scene.on_page(page, "image") if e.id not in hidden and touches(e.bbox, box)]
    return union([box, *(b for b in boxes if contains(box, b, BORDER))])


def _on_page(scene: Scene, page: int, b: Box) -> Box:
    width, height = scene.page_sizes[page]
    return max(0.0, b[0]), max(0.0, b[1]), min(width, b[2]), min(height, b[3])


def cut_note(count: int, page: int) -> str:
    return f"{count} picture{'s were' if count > 1 else ' was'} left out of enlarged page {page + 1}, because the area cuts through {'them' if count > 1 else 'it'}. Make the area larger to show {'them' if count > 1 else 'it'} whole."


def _visible_box(alone: pymupdf.Document, before: np.ndarray, picture: Element, on_page) -> Box | None:
    """Where something of the picture can be seen. Empty borders and hidden parts do not count."""
    with pymupdf.open(stream=alone.tobytes()) as copy:
        place = tuple(round(v) for v in picture.raw["full"])      # the copy of the page has other object numbers
        xref = next((i["xref"] for i in copy[0].get_image_info(xrefs=True) if i["xref"] and tuple(round(v) for v in i["bbox"]) == place), 0)
        if xref:
            copy[0].delete_image(xref)
            seen = np.abs(_render(copy, 0) - before).max(axis=2) > VISIBLE
        else:                                                 # written into the page itself, so it cannot be looked at apart
            seen = np.abs(before - _background(before)).max(axis=2) > VISIBLE
    x0, y0, x1, y1 = on_page(picture.bbox)
    return _trim(seen, (int(x0), int(y0), int(np.ceil(x1)), int(np.ceil(y1))))


def _is_background(picture: Element, box: Box, content: list[Element]) -> bool:
    inside = max(0.0, min(picture.bbox[2], box[2]) - max(picture.bbox[0], box[0])) * max(0.0, min(picture.bbox[3], box[3]) - max(picture.bbox[1], box[1]))
    share = inside / max(1.0, area(box))
    return share >= ALL_BEHIND or (share >= PANEL and any(e.kind == "text" and _center_in(e.bbox, picture.bbox) and _center_in(e.bbox, box) for e in content))

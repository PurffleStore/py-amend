"""Creates the pages a learned derivation asks for: a larger canvas, enlarged parts, and the links between them."""
from dataclasses import dataclass, field, replace
from pathlib import Path

import pymupdf

from engine.balance import balanced
from engine.clear import apart, cleared_for, spot_on
from engine.cutoff import cut_pictures, with_borders
from engine.derive import ShownPart, jumps_in
from engine.even import even_boxes
from engine.fields import FieldSpot
from engine.files import replace_file
from engine.forms import FormWriter
from engine.marks import Marks, marked_parts, read_marks
from engine.scene import Box, Element, Scene, touches
from engine.segment import PageView, Part, _center_in, fit_scale
from engine.zoomlinks import CROP_MARK, LINK_MARGIN, Zoom, button_boxes, write_zoom

EDGE = 2.0                   # points shown around a part, so that soft edges are not cut off
MARGIN = 8.0                 # points kept free around an enlarged part next to a button
TEXT_MARKS = ("Highlight", "Underline", "StrikeOut", "Squiggly")      # shown on enlarged copies; pen marks only tell what to enlarge


@dataclass
class DerivationPlan:
    canvas: dict | None = None
    derive: dict | None = None
    buttons: list[dict] | None = None
    made: list[ShownPart] = field(default_factory=list)      # enlarged pages the document had already
    looks: dict[str, dict] = field(default_factory=dict)     # how buttons that lead to a part, or back, look under the mouse


def marks_for(scene: Scene, rule: dict) -> Marks:
    """The areas marked in a document that has not been edited yet, when the model goes by marks."""
    marks = rule["policy"].get("marks")
    return read_marks(scene.path, marks["types"]) if marks else {}


def divide(scene: Scene, rule: dict, marks: Marks) -> list[Part]:
    """The parts that get a page of their own: what was marked, or else what the learned way of dividing gives."""
    learned = rule["policy"].get("marks")
    if marks or (learned and learned["required"]):
        return marked_parts(scene, marks, rule["policy"]["band"])
    return [part for page in range(len(scene.page_sizes)) for part in PageView(scene, page, rule["policy"]["band"]).divide(rule["policy"])]


def scales(parts: list[Part], frame, padding: float = 0.0) -> list[float]:
    """Pieces of one running text are shown at the same size. `padding` is empty space wanted around each part."""
    around = (-padding, -padding, padding, padding)
    result = [fit_scale(tuple(v + a for v, a in zip(p.box, around)), frame) for p in parts]
    k = 0
    while k < len(parts):
        end = k + 1
        while end < len(parts) and parts[k].running_text and parts[end].running_text and parts[end].page == parts[k].page:
            end += 1
        result[k:end] = [min(result[k:end])] * (end - k)
        k = end
    return result


def expand(path: Path, scene: Scene, plan: DerivationPlan, parts: list[Part], spots: list[FieldSpot], assets: Path) -> None:
    """`scene` describes the file at `path` before this step; the file is replaced."""
    partial = path.with_suffix(".partial.pdf")
    content = path.read_bytes()
    with pymupdf.open(stream=content) as doc, pymupdf.open(stream=content) as source:
        existing = jumps_in(doc) if any(plan.looks.values()) and plan.made else {}
        count = len(doc)
        shift = {n: (0.0, 0.0) for n in range(count)}
        if plan.canvas:
            for n in range(count):
                shift[n] = _enlarge_canvas(doc, n, plan.canvas)
        forms = FormWriter(doc, assets) if spots or existing or any(r.get("button") for r in (plan.derive or {}, *(plan.buttons or []))) else None
        whole, shown = {n: n for n in range(count)}, plan.made
        if plan.derive:
            whole, new = _add_parts(doc, source, scene, plan, parts, spots, shift, forms, assets)
            shown = [*plan.made, *new]
        for spot in spots:
            _add_field(doc, forms, spot, whole, shift, shown)
        for xref, look in _existing_buttons(existing, plan):
            forms.set_looks(xref, look)
        doc.save(partial, garbage=4, deflate=True)
    replace_file(partial, path)


def _add_field(doc, forms: FormWriter, spot: FieldSpot, whole: dict[int, int], shift, shown: list[ShownPart]) -> None:
    """The field on its page and, with the same name, on every enlarged page that shows this place."""
    dx, dy = shift[spot.page]
    x0, y0, x1, y1 = spot.box
    copies = [(whole[spot.page], (x0 + dx, y0 + dy, x1 + dx, y1 + dy), 1.0)]
    for part in shown if spot.on_parts else ():
        if part.exact and part.source == spot.page and _center_in(spot.box, tuple(v + LINK_MARGIN * s for v, s in zip(part.box, (-1, -1, 1, 1)))):
            (mx, my), s = part.move, part.scale
            copies.append((part.page, (x0 * s + mx, y0 * s + my, x1 * s + mx, y1 * s + my), s))
    for page, box, scale in copies:
        if spot.style["field_type"] == "CheckBox":
            forms.check_box(page, box, spot.name, spot.style)
        else:
            forms.text_field(page, box, spot.name, spot.style | {"size": round(spot.style["size"] * scale, 1)})


def _existing_buttons(links, plan: DerivationPlan):
    """Buttons the document already had, with the look that buttons of this purpose have in the examples."""
    source_of = {m.page: m.source for m in plan.made}
    for page, jumps_there in links.items():
        for _, target, xref in jumps_there:
            purpose = "part" if source_of.get(target) == page else "source" if source_of.get(page) == target else "next" if page in source_of and target in source_of else None
            if plan.looks.get(purpose):
                yield xref, plan.looks[purpose]


def _enlarge_canvas(doc, number: int, rule: dict) -> tuple[float, float]:
    page = doc[number]
    page.set_rotation(0)
    box = page.cropbox
    media_top = page.mediabox.y1
    (width, height), (w, h) = rule["size"], (box.width, box.height)
    dx, dy = ((new - old) / 2 if place == "center" else place for place, new, old in zip(rule["place"], (width, height), (w, h)))
    left, top = box.x0, media_top - box.y0                    # the visible corner in PDF coordinates
    page.wrap_contents()                                      # what lay beyond the old page edge stays hidden
    pymupdf.TOOLS._insert_contents(page, f"q {left:.3f} {top - h:.3f} {w:.3f} {h:.3f} re W n".encode(), 0)
    pymupdf.TOOLS._insert_contents(page, b"Q", 1)
    doc.xref_set_key(page.xref, "MediaBox", f"[{left - dx:.3f} {top + dy - height:.3f} {left - dx + width:.3f} {top + dy:.3f}]")
    for key in ("CropBox", "TrimBox", "BleedBox", "ArtBox"):
        doc.xref_set_key(page.xref, key, "null")
    return dx, dy


def _add_parts(doc, source, scene: Scene, plan: DerivationPlan, parts: list[Part], spots: list[FieldSpot], shift, forms: FormWriter | None, assets: Path) -> tuple[dict, list[ShownPart]]:
    rule, count, shown = plan.derive, len(doc), []
    width, height = rule["size"]
    if rule["at"] == "end":
        whole = {n: n for n in range(count)}
        place = [count + k for k in range(len(parts))]
    else:
        whole, place, position = {}, [0] * len(parts), 0
        for n in range(count):
            whole[n], position = position, position + 1
            for k, part in enumerate(parts):
                if part.page == n:
                    place[k], position = position, position + 1
    for k, part, scale, number in sorted(zip(range(len(parts)), parts, scales(parts, rule["policy"]["frame"], rule.get("padding", 0.0)), place), key=lambda x: x[3]):
        page = doc.new_page(number, width=width, height=height)
        part = replace(part, hidden=[*part.hidden, *cut_pictures(source, scene, part.page, part.box, part.hidden)])
        whole_part = with_borders(scene, part.page, part.box, part.hidden)
        with _only(source, scene, part) as single:
            if rule.get("balanced") and _is_wanted(rule.get("balanced_pages"), part.page):
                fields = [s.box for s in spots if s.on_parts and s.page == part.page and _center_in(s.box, part.box)]
                fields += [e.bbox for e in scene.on_page(part.page, "field") if e.props["field_type"] != "Button" and _center_in(e.bbox, part.box)]
                clip = tuple(v + d * EDGE for v, d in zip(whole_part, (-1, -1, 1, 1)))
                scale, (cx, cy), seen = balanced(single, clip, fields, (width, height), rule["policy"]["frame"], rule.get("padding", 0.0), [b["box"] for b in _buttons_of(parts, k, plan.buttons or [])])
                cx, cy = (c + ((part.box[i] + part.box[i + 2]) - (seen[i] + seen[i + 2])) / 2 * scale for i, c in enumerate((cx, cy)))
            else:
                scale, cx, cy = _clear_of_buttons(scene, part, scale, rule, plan.buttons or [])
            shown.append(ShownPart(number, part.page, part.box, scale, show_part(page, single, part.box, scale, (cx, cy), whole_part)))
        mark_crop(doc, page)
    openers: dict[int, tuple[int, Box]] = {}                  # enlarged page -> its button and the place of that button
    if rule["clickable"]:
        clickable = _clickable_boxes(doc, rule, parts, whole, shift)
        # The smallest area goes last: where areas overlap, viewers follow the one on top.
        for k in sorted(range(len(parts)), key=lambda k: -(parts[k].box[2] - parts[k].box[0]) * (parts[k].box[3] - parts[k].box[1])):
            number = whole[parts[k].page]
            openers[place[k]] = _jump(doc, number, clickable[k], place[k], forms, rule), clickable[k]
    pictures: dict[str, int] = {}
    for k, part in enumerate(parts):
        follows = k + 1 < len(parts) and parts[k + 1].page == part.page
        came = k > 0 and parts[k - 1].page == part.page
        leads = {"source": whole[part.page], "next": place[k + 1] if follows else None, "previous": place[k - 1] if came else None}
        for button in _buttons_of(parts, k, plan.buttons or []):
            if button["asset"]:
                known = pictures.get(button["asset"])
                box = pymupdf.Rect(button["box"])
                pictures[button["asset"]] = (doc[place[k]].insert_image(box, xref=known) if known
                                             else doc[place[k]].insert_image(box, filename=str(assets / button["asset"])))
            if button["leads"]:
                _jump(doc, place[k], button["box"], leads[button["leads"]], forms, button)
    _record(doc, rule, whole, shift, shown, openers)
    return whole, shown


def _buttons_of(parts: list[Part], k: int, buttons: list[dict]) -> list[dict]:
    """The buttons the enlarged page of part `k` gets."""
    part = parts[k]
    follows, came = k + 1 < len(parts) and parts[k + 1].page == part.page, k > 0 and parts[k - 1].page == part.page
    now = {"always": True, "next": follows, "previous": came, "next_running": follows and part.running_text and parts[k + 1].running_text,
           "previous_running": came and part.running_text and parts[k - 1].running_text}
    leads = {"next": follows, "previous": came}
    return [b for b in buttons if now[b["when"]] and leads.get(b["leads"], True)]


def _is_wanted(pages: list[int] | None, page: int) -> bool:
    return pages is None or page in pages


def _clickable_boxes(doc, rule: dict, parts: list[Part], whole: dict[int, int], shift) -> list[Box]:
    """Where the button of each part goes on the finished page."""
    boxes = []
    for part in parts:
        (dx, dy), b = shift[part.page], part.box
        boxes.append((b[0] + dx - LINK_MARGIN, b[1] + dy - LINK_MARGIN, b[2] + dx + LINK_MARGIN, b[3] + dy + LINK_MARGIN))
    if rule.get("even_buttons"):
        for page in {p.page for p in parts if _is_wanted(rule.get("even_pages"), p.page)}:
            there = [k for k, part in enumerate(parts) if part.page == page]
            for k, box in zip(there, even_boxes([boxes[k] for k in there], doc[whole[page]].rect.width)):
                boxes[k] = box
    return boxes


def show_part(page: pymupdf.Page, single: pymupdf.Document, box: Box, scale: float, center: tuple[float, float], whole: Box | None = None) -> tuple[float, float]:
    """Draws `box` of a one-page document around `center`. Returns the move: place there = place here * scale + move.

    `whole`: the box with what has to stay visible just beyond it."""
    seen = whole or box
    (cx, cy), w, h = center, (box[2] - box[0]) * scale, (box[3] - box[1]) * scale
    clip = pymupdf.Rect(seen[0] - EDGE, seen[1] - EDGE, seen[2] + EDGE, seen[3] + EDGE) & pymupdf.Rect(0, 0, *single[0].rect.br)
    target = pymupdf.Rect(cx - w / 2 - (box[0] - clip.x0) * scale, cy - h / 2 - (box[1] - clip.y0) * scale,
                          cx + w / 2 + (clip.x1 - box[2]) * scale, cy + h / 2 + (clip.y1 - box[3]) * scale)
    page.show_pdf_page(target, single, 0, clip=clip)
    return cx - w / 2 - box[0] * scale, cy - h / 2 - box[1] * scale


def page_drawings(doc: pymupdf.Document, page: pymupdf.Page) -> list[tuple[int, str]]:
    """Object number and name of the drawings (not pictures) used directly by a page."""
    return [(xref, name) for xref, name, inside, _ in page.get_xobjects() if not inside]


def mark_crop(doc: pymupdf.Document, page: pymupdf.Page) -> int:
    """Marks the last drawing put on the page as the enlarged copy, so that it can be replaced later without touching the rest."""
    xref = max(x for x, _ in page_drawings(doc, page))
    doc.xref_set_key(xref, CROP_MARK, "true")
    return xref


def _record(doc, rule: dict, whole: dict[int, int], shift, shown: list[ShownPart], openers: dict[int, tuple[int, Box]]) -> None:
    """Writes down what each new page shows. Content may have moved on a larger canvas since the parts were measured."""
    width, height = rule["size"]
    for part in shown:
        dx, dy = shift[part.source]
        b, s = part.box, part.scale
        center = (b[0] + b[2]) / 2 * s + part.move[0], (b[1] + b[3]) / 2 * s + part.move[1]
        there = b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy
        opener, button = openers.get(part.page, (None, None))
        inset = tuple(a - o for a, o in zip(there, button)) if button else (LINK_MARGIN, LINK_MARGIN, -LINK_MARGIN, -LINK_MARGIN)
        write_zoom(doc, Zoom(part.page, whole[part.source], there, s, (part.move[0] - dx * s, part.move[1] - dy * s),
                             tuple(rule["policy"]["frame"]), (rule["center"][0] * width, rule["center"][1] * height) if rule.get("center") else center, True, opener,
                             inset, rule.get("padding", 0.0)))


def place_for(doc: pymupdf.Document, scene: Scene, part: Part, scale: float, zoom: Zoom) -> tuple[float, float, float]:
    """Scale and centre for a part on an existing enlarged page, clear of the buttons there."""
    width, height = scene.page_sizes[zoom.page]
    rule = {"size": (width, height), "center": (zoom.center[0] / width, zoom.center[1] / height)}
    return _clear_of_buttons(scene, part, scale, rule, [{"box": box, "when": "always"} for box in button_boxes(doc, zoom.page)])


def _clear_of_buttons(scene: Scene, part: Part, scale: float, rule: dict, buttons: list[dict]) -> tuple[float, float, float]:
    """Scale and centre of the enlarged part; moved or made smaller when a button would cover something."""
    (width, height), wide, high = rule["size"], part.box[2] - part.box[0], part.box[3] - part.box[1]
    always = [b["box"] for b in buttons if b["when"] == "always"]
    content = [e.bbox for e in scene.on_page(part.page, "text", "image", "shape") if e.id not in part.hidden and touches(e.bbox, part.box)]

    def covered(s: float, cx: float, cy: float) -> bool:
        x, y = cx - wide * s / 2 - part.box[0] * s, cy - high * s / 2 - part.box[1] * s
        return any(touches((b[0] * s + x, b[1] * s + y, b[2] * s + x, b[3] * s + y), a) for b in content for a in always)

    center = _inside(rule["center"][0] * width, wide * scale, width), _inside(rule["center"][1] * height, high * scale, height)
    if not covered(scale, *center):
        return scale, *center
    options = []
    for a in always:                                          # the free areas beside, below and above the button
        for x0, y0, x1, y1 in ((0, 0, a[0], height), (a[2], 0, width, height), (0, a[3], width, height), (0, 0, width, a[1])):
            s = min(scale, (x1 - x0 - 2 * MARGIN) / wide, (y1 - y0 - 2 * MARGIN) / high)
            place = min(max(center[0], x0 + MARGIN + wide * s / 2), x1 - MARGIN - wide * s / 2), min(max(center[1], y0 + MARGIN + high * s / 2), y1 - MARGIN - high * s / 2)
            if s > 0 and not covered(s, *place):
                options.append((s, *place))
    return max(options, default=(scale, *center))


def _inside(center: float, extent: float, limit: float) -> float:
    return min(max(center, extent / 2), limit - extent / 2) if extent < limit else limit / 2


def _jump(doc, number: int, box: Box, target: int, forms: FormWriter | None, rule: dict) -> int:
    """A button like in the example when it used buttons, otherwise a plain link. Returns its object number."""
    if rule.get("button"):
        return forms.button(number, box, rule["button"], target, rule["looks"])
    doc[number].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(box), "page": target, "to": pymupdf.Point(0, 0), "zoom": 0})
    return doc[number].annot_xrefs()[-1][0]


def _only(source, scene: Scene, part: Part, with_marks: bool = False) -> pymupdf.Document:
    """The page with nothing but this part, so that no hidden text of other parts travels along. `with_marks`: highlights become print."""
    single = pymupdf.open()
    single.insert_pdf(source, from_page=part.page, to_page=part.page, links=False, annots=with_marks, widgets=False)
    page = single[0]
    page.set_rotation(0)
    if with_marks and list(page.annots()):
        for annot in [a for a in page.annots() if a.type[1] not in TEXT_MARKS]:
            page.delete_annot(annot)
        single.bake(annots=True, widgets=False)
        page = single[0]
    hidden = set(part.hidden)
    belongs = lambda e: e.id not in hidden and (_center_in(e.bbox, part.box) if e.kind == "text" else touches(e.bbox, part.box))
    content = scene.on_page(part.page, "text", "image", "shape")
    kept_images = {e.raw["xref"] for e in content if e.kind == "image" and belongs(e)}
    foreign = [e for e in content if not belongs(e)]
    lines = [cleared_for(e) for e in foreign if e.kind == "shape" and e.id in hidden and touches(e.bbox, part.box, 5)]
    # Lines and text are erased separately: a line may run through letters that stay.
    for group in apart(lines):
        _erase(page, group, pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED, pymupdf.PDF_REDACT_TEXT_NONE)
    _erase(page, [r for e in foreign if e.kind == "text" for r in _strips(e, part)], pymupdf.PDF_REDACT_LINE_ART_NONE, pymupdf.PDF_REDACT_TEXT_REMOVE)
    _drop_images(single, source, page, [e for e in foreign if e.kind == "image" and e.raw["xref"] not in kept_images])
    left = [e for e in foreign if e.kind == "image" and e.id in hidden and touches(e.bbox, part.box) and (not e.raw["xref"] or e.raw["xref"] in kept_images)]
    _clear_images(page, left, [e.bbox for e in content if e.kind == "image" and belongs(e)])
    return single


def _erase(page, boxes: list[Box], graphics: int, text: int) -> None:
    if boxes:
        for box in boxes:
            page.add_redact_annot(pymupdf.Rect(box), fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=graphics, text=text)


def _clear_images(page, images: list[Element], kept: list[Box]) -> None:
    """Pictures without an object of their own, or sharing it with one that stays: each is taken off at a spot where no other lies."""
    spots = [spot for e in images if (spot := spot_on(e, kept))]
    if spots:
        for spot in spots:
            page.add_redact_annot(pymupdf.Rect(spot), fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_NONE)


def _strips(e: Element, part: Part) -> list[Box]:
    """Thin strips through the middle of the words: they touch every letter and none of the lines next to it."""
    if e.props["rotation"]:
        return [e.bbox] if not touches(e.bbox, part.box) else []      # slanted text next to the part stays; the clip hides most of it
    return [(w.x + min(0.4, 0.1 * (w.x1 - w.x)), w.baseline - 0.45 * w.style["size"], w.x1 - min(0.4, 0.1 * (w.x1 - w.x)), w.baseline - 0.05 * w.style["size"])
            for line in e.lines for w in line.words]


def _drop_images(single, source, page, images: list[Element]) -> None:
    by_box = {tuple(round(v) for v in i["bbox"]): i["xref"] for i in page.get_image_info(xrefs=True) if i["xref"]}
    for e in images:
        xref = by_box.get(tuple(round(v) for v in e.raw["full"]))
        if xref:
            page.delete_image(xref)

"""Manual tools. They build the same kind of plan as a learned model and use the same executor."""
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from app import store
from engine.cutoff import cut_note, cut_pictures
from engine.derive import jumps_in
from engine.execute import execute
from engine.expand import DerivationPlan, expand
from engine.extract import ALIGNMENTS, extract
from engine.files import replace_file
from engine.forms import BASE_FONTS, FLAT_LOOK, FormWriter
from engine.pages import arrange_pages
from engine.plan import Insertion, Plan
from engine.properties import REGISTRY, rgb, show
from engine.scene import touches
from engine.segment import Part
from engine.zoomlinks import links_of, with_records
from engine.zoomsync import add_fields, also_on_source, synchronise

EDITABLE = {
    "text": ("text", "font", "size", "bold", "italic", "color", "opacity", "align", "line_spacing", "left", "top"),
    "image": ("left", "top", "width", "height", "rotation", "opacity"),
    "shape": ("fill", "stroke", "stroke_width", "opacity", "left", "top", "width", "height"),
    "link": ("target", "left", "top", "width", "height"),
    "field": ("fill", "stroke", "color", "size", "stroke_width", "hover", "pressed", "left", "top", "width", "height"),
    "annotation": ("stroke", "fill", "opacity"),
    "page": ("page_width", "page_height", "rotation", "background"),
    "document": ("title", "author", "subject", "keywords"),
}
GREY = [[0.299, 0.587, 0.114, 0.0]] * 3
CROPPED = ("crop_left", "crop_top", "crop_right", "crop_bottom")
PICTURE_EDITS = ("greyscale", *CROPPED)
ON_EVERY_PAGE = ("numbers", "watermark")          # tools that write on the enlarged pages as well
CHOICES = {"align": ["left", "center", "right", "justified"], "font": ["Helvetica", "Times", "Courier", "Arial", "Calibri", "Cambria", "Georgia", "Verdana", "Segoe UI"]}


def current(document_id: str) -> Path:
    base = store.folder("documents", document_id)
    return base / f"v{store.read(base / 'info.json')['version']}.pdf"


def elements(document_id: str) -> dict:
    path = current(document_id)
    scene = extract(path)
    result = []
    for e in scene.elements:
        fields = []
        for name in EDITABLE.get(e.kind, ()):
            if name in ("hover", "pressed") and name not in e.props:
                continue                                      # only buttons have these
            value = e.props.get(name)
            fields.append({"name": name, "label": REGISTRY[name].label, "type": REGISTRY[name].type, "value": value, "shown": show(name, value),
                           "choices": sorted({value, *CHOICES[name]}) if name in CHOICES and value else CHOICES.get(name)})
        result.append({"id": e.id, "kind": e.kind, "page": e.page, "box": e.bbox, "label": e.label(), "fields": fields})
    return {"info": store.read(store.folder("documents", document_id) / "info.json"), "sizes": scene.page_sizes, "elements": result, "notes": scene.notes} | _relations(path, scene)


def _relations(path: Path, scene) -> dict:
    """Enlarged pages with the area they show and the button that decides on it; and buttons whose relation is not certain."""
    links = links_of(path, scene)
    by_object = {e.raw["xref"]: e.id for e in scene.elements if e.kind in ("link", "field")}
    enlarged = {z.page for z in links.zooms}
    openers: dict[int, list[int]] = {number: [] for number in enlarged}       # everything on ordinary pages that opens an enlarged one
    if enlarged:
        with pymupdf.open(path) as doc:
            for page, there in jumps_in(doc).items():
                for _, target, xref in there:
                    if target in enlarged and page not in enlarged and xref in by_object:
                        openers[target].append(by_object[xref])
    return {"zooms": [{"page": z.page, "source": z.source, "area": z.area, "button": by_object.get(z.opener), "is_arranged": z.is_arranged, "openers": openers[z.page]}
                      for z in links.zooms if z.source is not None],
            "unclear": [{"button": by_object[xref], "target": target} for _, _, target, xref in links.unclear if xref in by_object]}


def _typed(name: str, value):
    kind = REGISTRY[name].type
    if name in ("hover", "pressed"):
        if not FLAT_LOOK.match(str(value or "")):
            raise ValueError("Write the look as a colour and an opacity, for example #ffff00 at 20 %.")
        return str(value)
    if value is None or value == "":
        if kind == "color":
            return None
        if kind == "text":
            return ""
        raise ValueError(f"{REGISTRY[name].label} needs a value.")
    if kind == "number":
        number = float(value)
        if not -5000 <= number <= 15000 or (name in ("size", "width", "height", "page_width", "page_height") and number < 1):
            raise ValueError(f"{REGISTRY[name].label} is out of range.")
        return number
    if kind == "bool":
        return bool(value)
    if kind == "color":
        text = str(value)
        if len(text) != 7 or text[0] != "#" or any(c not in "0123456789abcdefABCDEF" for c in text[1:]):
            raise ValueError("A colour must look like #1a2b3c.")
        return text.lower()
    return str(value)[:5000]


@dataclass
class Step:
    """`write(source, target)` makes the changed file and returns notes.

    `is_everywhere`: it changes enlarged pages by itself, like a watermark on every page. `expected`: enlarged pages that
    are removed on purpose with what opened them, so nobody has to be told; `write` may still fill it."""
    write: Callable[[Path, Path], list[str] | None]
    is_everywhere: bool = False
    expected: set[int] = field(default_factory=set)


def save_steps(document_id: str, steps: list[Step]) -> list[str]:
    """The steps and what follows from them on enlarged pages make one new version, so one undo takes all of it back.
    When a step fails, the PDF stays as it was."""
    base = store.folder("documents", document_id)
    info = store.read(base / "info.json")
    notes, updated = [], []
    with tempfile.TemporaryDirectory(dir=base, prefix="step-", ignore_cleanup_errors=True) as folder:
        source = base / f"v{info['version']}.pdf"
        for number, step in enumerate(steps):
            target = Path(folder) / f"{number}.pdf"
            zooms = links_of(source).zooms
            if zooms:
                linked = Path(folder) / f"{number}.linked.pdf"    # the relations have to be known before the edit changes what they are recognised by
                with_records(source, linked, zooms)
                notes += step.write(linked, target) or []
                outcome = synchronise(linked, target, step.is_everywhere, step.expected)
                notes, updated = [*notes, *outcome.notes], sorted({*updated, *outcome.updated})
            else:
                notes += step.write(source, target) or []
            source = target
        replace_file(source, base / f"v{info['version'] + 1}.pdf")
    store.write(base / "info.json", info | {"version": info["version"] + 1, "updated": updated})
    return list(dict.fromkeys(notes))


def _save(document_id: str, write, is_everywhere: bool = False) -> list[str]:
    return save_steps(document_id, [Step(write, is_everywhere)])


def planned(document_id: str, scene, plan: Plan, changes: dict[int, dict]) -> list[str]:
    """Puts changes in the plan. Wording and look of an enlarged copy are changed on the original page, from which the copy is made again."""
    links = links_of(current(document_id))
    notes = []
    for element_id, wanted in changes.items():
        e = scene.by_id[element_id]
        pixels = {name: value for name, value in wanted.items() if e.kind == "image" and name in PICTURE_EDITS}
        wanted = {name: value for name, value in wanted.items() if name not in pixels}
        for name in wanted:
            if name not in EDITABLE.get(e.kind, ()):
                raise ValueError(f"{name} cannot be edited here.")
        wanted = {name: _typed(name, value) for name, value in wanted.items()}
        shared = also_on_source(scene, links.zooms, e, wanted)
        if shared:
            original, there, is_enough = shared
            for name, value in there.items():
                plan.set(original, name, value)
            notes.append(f"Page {original.page + 1} was changed too, because page {e.page + 1} shows this part of it enlarged.")
            if is_enough and not pixels:
                continue
        for name, value in wanted.items():
            plan.set(e, name, value)
        if pixels:
            _edit_picture(plan, e, pixels)
    return notes


def _edit_picture(plan: Plan, e, wanted: dict) -> None:
    """Greyscale, and cropping by a share of each side in per cent."""
    if e.kind != "image" or "pixels" not in e.props:
        raise ValueError("This only works on pictures.")
    crop = [min(0.45, max(0.0, float(wanted.get(k) or 0) / 100)) for k in CROPPED]
    change = {"matrix": GREY} if wanted.get("greyscale") else {}
    if any(crop):
        keep = [crop[0], crop[1], 1 - crop[2], 1 - crop[3]]
        now = plan.targets.get(e.id, {})
        size = now.get("width", e.width), now.get("height", e.height)
        plan.set(e, "pixels", {"edit": {"op": "crop", "box": keep} | change, "of": e.props["pixels"]})
        plan.set(e, "width", size[0] * (keep[2] - keep[0]))
        plan.set(e, "height", size[1] * (keep[3] - keep[1]))
    elif change:
        plan.set(e, "pixels", {"edit": {"op": "recolor"} | change, "of": e.props["pixels"]})


def unclear_notes(document_id: str, elements) -> list[str]:
    """Said instead of guessing: which pages may need the same change by hand."""
    found = {(page, target) for page, box, target, xref in links_of(current(document_id)).unclear
             for e in elements if e.page == page and (e.raw.get("xref") == xref if e.kind in ("link", "field") else touches(e.bbox, box, -2))}
    return [f"Page {target + 1} was not updated: it is opened by a button on page {page + 1}, but it is not certain that it shows what the button covers. Please check page {target + 1}."
            for page, target in sorted(found)]


def edit(document_id: str, element_id: int, changes: dict, action: str) -> list[str]:
    def write(source: Path, target: Path):
        scene = extract(source)
        e = scene.by_id.get(element_id)
        if e is None:
            raise store.NotFound("This element does not exist.")
        plan, notes = Plan(fixed={x.id for x in scene.elements}), unclear_notes(document_id, [e])
        if action == "remove":
            plan.set(e, "present", False)
        elif action in ("greyscale", "crop"):
            _edit_picture(plan, e, changes if action == "crop" else {"greyscale": True})
        else:
            notes += planned(document_id, scene, plan, {e.id: changes})
        return execute(scene, plan, target) + notes
    return _save(document_id, write)


def edit_several(document_id: str, changes: dict[int, dict | None]) -> list[str]:
    """Changes several elements in one step, which one undo takes back. None removes the element."""
    def write(source: Path, target: Path):
        scene = extract(source)
        plan = Plan(fixed={x.id for x in scene.elements})
        if any(element_id not in scene.by_id for element_id in changes):
            raise store.NotFound("This element does not exist.")
        for element_id in (i for i, wanted in changes.items() if wanted is None):
            plan.set(scene.by_id[element_id], "present", False)
        notes = planned(document_id, scene, plan, {i: wanted for i, wanted in changes.items() if wanted is not None})
        return execute(scene, plan, target) + notes + unclear_notes(document_id, [scene.by_id[i] for i in changes])
    return _save(document_id, write)


def change_file(document_id: str, change) -> list[str]:
    """One step made directly on the open document by `change(doc)`."""
    def write(source: Path, target: Path) -> None:
        with pymupdf.open(source) as doc:
            change(doc)
            doc.save(target, garbage=3, deflate=True)
    return _save(document_id, write)


def _check_page(doc, page: int) -> None:
    if not 0 <= page < len(doc):
        raise ValueError("This page does not exist.")


def _page_option(options: dict, doc) -> int:
    page = int(float(options.get("page") or 0)) - 1
    _check_page(doc, page)
    return page


def _look(options: dict) -> dict[str, str]:
    opacity = float(options.get("hover_opacity") or 20)
    if not 1 <= opacity <= 100:
        raise ValueError("The opacity must be between 1 and 100 %.")
    look = f"{_typed('fill', options.get('hover_color') or '#ffff00')} at {round(opacity)} %"
    return {"hover": look, "pressed": look}


def standard_look() -> dict[str, str]:
    """How a clickable area looks under the mouse when nothing else was chosen."""
    return _look({})


def _text_field(doc, page: int, box, options: dict) -> None:
    font = next((k for k, v in BASE_FONTS.items() if v == options.get("field_font")), "Helv")
    align, limit = options.get("align") or "left", int(float(options.get("limit") or 0))
    if align not in ALIGNMENTS or not 0 <= limit <= 10000:
        raise ValueError("The alignment or the number of letters is not possible.")
    forms = FormWriter(doc, None)
    style = {"font": font, "size": float(options.get("size") or 0), "color": _typed("color", options.get("color") or "#000000"), "fill": _typed("fill", options.get("fill")),
             "stroke": _typed("stroke", options.get("stroke")), "stroke_width": 1, "align": ALIGNMENTS.index(align), "flags": 0, "limit": limit}
    if not 0 <= style["size"] <= 500:
        raise ValueError("The font size is out of range.")
    forms.text_field(page, box, forms.free_name("text1"), style)


def _page_button(doc, page: int, box, options: dict) -> None:
    forms = FormWriter(doc, None)
    forms.button(page, box, forms.free_name("Button"), _page_option(options, doc), _look(options))


def _page_numbers(doc, page: int, box, options: dict) -> None:
    size, color = _typed("size", options.get("size") or 10), tuple(v / 255 for v in rgb(_typed("color", options.get("color") or "#000000")))
    for number, sheet in enumerate(doc, 1):
        if number > page:                                     # from the shown page to the end
            text = str(number)
            sheet.insert_text(((sheet.rect.width - pymupdf.get_text_length(text, fontsize=size)) / 2, sheet.rect.height - 20), text, fontsize=size, color=color)


def _watermark(doc, page: int, box, options: dict) -> None:
    text = _typed("text", options.get("text")).strip()
    if not text:
        raise ValueError("Type the text of the watermark.")
    color = tuple(v / 255 for v in rgb(_typed("color", options.get("color") or "#808080")))
    for sheet in doc:
        size = min(120.0, 0.8 * sheet.rect.width / max(0.1, pymupdf.get_text_length(text, fontsize=1)))
        center = pymupdf.Point(sheet.rect.width / 2, sheet.rect.height / 2)
        start = (center.x - pymupdf.get_text_length(text, fontsize=size) / 2, center.y + size / 3)
        sheet.insert_text(start, text, fontsize=size, color=color, fill_opacity=0.2, stroke_opacity=0.2, morph=(center, pymupdf.Matrix(35)))


def _blank_page(doc, page: int, box, options: dict) -> None:
    doc.new_page(page + 1, width=doc[page].rect.width, height=doc[page].rect.height)


def _bookmarks(doc, page: int, box, options: dict) -> None:
    entries = []
    for line in _typed("text", options.get("text")).splitlines():
        number, _, title = line.strip().partition(" ")
        if not line.strip():
            continue
        if not number.isdigit() or not title.strip():
            raise ValueError("Write one bookmark per line: page number, space, title.")
        _check_page(doc, int(number) - 1)
        entries.append([1, title.strip(), int(number)])
    doc.set_toc(entries)


DOCUMENT_TOOLS = {"field": _text_field, "button": _page_button, "numbers": _page_numbers, "watermark": _watermark, "blank": _blank_page, "bookmarks": _bookmarks}
DRAWN = ("text", "box", "line", "image", "link", "highlight")


def enlarge(source: Path, target: Path, page: int, box, options: dict) -> tuple[int, int]:
    """A new page at the end that shows an area as large as possible, opened by a click on the area, with a close button.
    Returns how many cut pictures were left out, and the number of the new page."""
    scene = extract(source, {page})
    _check_page(scene.page_sizes, page)
    width, height = scene.page_sizes[page]
    target.write_bytes(source.read_bytes())
    rule = {"size": [width, height], "at": "end", "center": [0.5, 0.5], "clickable": True, "button": "Clickable area", "looks": _look(options),
            "policy": {"frame": [width - 60, height - 100]}}
    corner = [width - 34, 8, width - 8, 34]
    close = {"when": "always", "leads": "source", "asset": None, "box": corner, "button": "Close", "looks": _look(options)}
    with pymupdf.open(source) as doc:
        cut = cut_pictures(doc, scene, page, box)
    expand(target, scene, DerivationPlan(derive=rule, buttons=[close]), [Part(page, box, cut)], [], target.parent)
    with pymupdf.open(stream=target.read_bytes()) as doc:
        doc[-1].draw_circle((width - 21, 21), 12, color=(0.6, 0.6, 0.6), fill=(0.9, 0.9, 0.9))
        for a, b in (((-4, -4), (4, 4)), ((-4, 4), (4, -4))):
            doc[-1].draw_line((width - 21 + a[0], 21 + a[1]), (width - 21 + b[0], 21 + b[1]), width=1.5)
        doc.save(target, garbage=3, deflate=True)
        made = len(doc) - 1
    add_fields(target, made)
    return sum(scene.by_id[i].kind == "image" for i in cut), made


def place_of(options: dict) -> tuple[float, float, float, float]:
    x, y = float(options.get("left", 72)), float(options.get("top", 72))
    return x, y, x + max(1.0, float(options.get("width", 200))), y + max(0.5, float(options.get("height", 60)))


def open_page(doc: pymupdf.Document, xref: int, page: int) -> None:
    """Lets an existing button or link open another page."""
    doc.xref_set_key(xref, "Dest", "null")
    doc.xref_set_key(xref, "A", f"<</S/GoTo/D[{doc.page_xref(page)} 0 R/Fit]>>")


def insert(document_id: str, page: int, kind: str, options: dict, picture: bytes | None) -> list[str]:
    if kind in DOCUMENT_TOOLS:
        def change(source: Path, target: Path) -> None:
            with pymupdf.open(source) as doc:
                _check_page(doc, page)
                DOCUMENT_TOOLS[kind](doc, page, place_of(options), options)
                doc.save(target, garbage=3, deflate=True)
        return _save(document_id, change, kind in ON_EVERY_PAGE)
    if kind == "enlarge":
        def zoom(source: Path, target: Path) -> list[str]:
            pictures, made = enlarge(source, target, page, place_of(options), options)
            return [cut_note(pictures, made)] if pictures else []
        return _save(document_id, zoom)
    base = store.folder("documents", document_id)
    insertion = drawn(kind, page, options, picture, base, "picture.bin")

    def write(source: Path, target: Path):
        scene = extract(source)
        _check_page(scene.page_sizes, page)
        return execute(scene, Plan(fixed={e.id for e in scene.elements}, insertions=[insertion]), target, base)
    return _save(document_id, write)


def drawn(kind: str, page: int, options: dict, picture: bytes | None, base: Path, picture_name: str) -> Insertion:
    """Something that becomes part of the page content. A picture is kept in the folder `base` under the name given."""
    if kind not in DRAWN:
        raise ValueError("Unknown tool.")
    x, y, x1, y1 = place_of(options)
    w, h = x1 - x, y1 - y
    color, fill = _typed("color", options.get("color") or "#000000"), _typed("fill", options.get("fill"))
    part = {"kind": kind, "box": [0, 0, w, h], "slot": False, "props": {"opacity": 1.0, "fill": fill, "stroke": color, "stroke_width": 1.0}, "origin": [0, 0]}
    if kind == "text":
        size = _typed("size", options.get("size", 12))
        part.update(text=_typed("text", options.get("text")), leading=1.35, box=[0, 0, w, 1.02 * size])
        if not part["text"].strip():
            raise ValueError("Type the text to add.")
        part["props"] = {"font": options.get("font") or "Helvetica", "size": size, "bold": bool(options.get("bold")), "italic": bool(options.get("italic")),
                         "color": color, "opacity": 1.0, "align": "left", "rotation": 0.0}
    elif kind == "box":
        part.update(kind="shape", items=[{"items": [["re", [[0, 0], [w, h]]]], "close": False, "even_odd": False}])
    elif kind == "line":
        part.update(kind="shape", box=[0, 0, w, 0], items=[{"items": [["l", [[0, 0], [w, 0]]]], "close": False, "even_odd": False}])
    elif kind == "image":
        if not picture:
            raise ValueError("Choose a picture to add.")
        try:
            size = pymupdf.Pixmap(picture)
        except Exception as error:
            raise ValueError("This file is not a picture that can be read.") from error
        part["box"] = [0, 0, w, w * size.height / size.width]
        (base / picture_name).write_bytes(picture)
        part["asset"] = picture_name
    elif kind == "link":
        target = str(options.get("target") or "")
        if not target.startswith(("https://", "http://", "mailto:")):
            raise ValueError("A link must start with https://, http:// or mailto:.")
        part["props"] = {"target": target}
    elif kind == "highlight":
        part.update(kind="annotation", props={"subtype": "Highlight", "stroke": fill or "#ffff00", "opacity": 1.0})
    size = part["box"][2:]
    rule = {"parts": [part], "size": size, "place": {"left": {"from": "page_left", "offset": x}, "right": {"from": "width", "offset": size[0]},
                                                     "top": {"from": "page_top", "offset": y}}}
    return Insertion(rule, page, None, {})


def page_numbers(order: str) -> list[int]:
    """"3, 1" as numbers counted from 0."""
    try:
        return [int(v) - 1 for v in order.replace(" ", "").split(",") if v]
    except ValueError as error:
        raise ValueError("Write page numbers with commas between them, for example 1, 3, 2.") from error


def pages(document_id: str, order: list[int], append: bytes | None) -> list[str]:
    """Reorder, duplicate or leave out pages; or append another PDF."""
    def write(source: Path, target: Path):
        with pymupdf.open(source) as doc:
            if append is not None:
                with pymupdf.open(stream=append, filetype="pdf") as other:
                    doc.insert_pdf(other)
            else:
                if not order or any(not 0 <= p < len(doc) for p in order):
                    raise ValueError("Give at least one existing page number.")
                arrange_pages(doc, order)
            doc.save(target, garbage=3, deflate=True)
    return _save(document_id, write)


def undo(document_id: str) -> None:
    base = store.folder("documents", document_id)
    info = store.read(base / "info.json")
    if info["version"] == 0:
        raise ValueError("There is nothing to undo.")
    store.write(base / "info.json", info | {"version": info["version"] - 1, "updated": []})

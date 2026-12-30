"""Carries out a plan on a copy of the PDF. This module edits PDFs and knows nothing about learning."""
import re
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
import pymupdf

from engine.clear import apart, cleared_for, spot_on
from engine.derive import shown_parts
from engine.expand import divide, expand
from engine.extract import ALIGNMENTS, ImageRef, extract
from engine.fields import locate
from engine.fonts import FontBook, add_resource
from engine.forms import FormWriter
from engine.functions import recolor
from engine.layout import Flow, Glyphs, Placed, set_text
from engine.marking import write_markings
from engine.plan import Insertion, Plan
from engine.recognise import item_lines
from engine.properties import rgb
from engine.scene import Box, Element, Line, Scene, Word, area, contains, same_row, touches, union

MIN_BOTTOM_MARGIN = 28.0
VISIBLE = ("font", "size", "bold", "italic", "color", "opacity", "text", "emphasis", "line_spacing", "align", "rotation", "fill", "stroke",
           "stroke_width", "dashes", "pixels", "shape")
ANNOTATION_MAKERS = {"Highlight": "add_highlight_annot", "Underline": "add_underline_annot", "StrikeOut": "add_strikeout_annot",
                     "Squiggly": "add_squiggly_annot", "Square": "add_rect_annot", "Circle": "add_circle_annot"}


class Canvas:
    """Draws on one page with raw content operators, in the page's own (top-left) coordinates."""

    def __init__(self, doc: pymupdf.Document, page: pymupdf.Page, fonts: FontBook):
        self.doc, self.page, self.fonts = doc, page, fonts
        self.to_pdf = ~page.transformation_matrix
        self.ops: list[str] = []
        self._fonts: dict[int, str] = {}

    def _pt(self, x: float, y: float) -> str:
        p = pymupdf.Point(x, y) * self.to_pdf
        return f"{p.x:.3f} {p.y:.3f}"

    def _alpha(self, opacity: float | None) -> str:
        if opacity is None or opacity >= 0.995:
            return ""
        name = f"LG{round(opacity * 100)}"
        name = add_resource(self.doc, self.page, "ExtGState", name, f"<</Type/ExtGState/ca {opacity:.2f}/CA {opacity:.2f}>>")
        return f"/{name} gs "

    def text(self, glyphs: list[Glyphs], left: float, baseline: float, angle: float = 0.0) -> None:
        c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
        for g in glyphs:
            code = g.font.encode(g.text)
            if not code:
                continue
            if id(g.font) not in self._fonts:
                self._fonts[id(g.font)] = g.font.register(self.page)
            r, gr, b = (v / 255 for v in rgb(g.style["color"]))
            self.ops.append(f"q {self._alpha(g.style.get('opacity'))}BT /{self._fonts[id(g.font)]} {g.style['size']:.3f} Tf {r:.4f} {gr:.4f} {b:.4f} rg "
                            f"{g.tracking:.4f} Tc {c:.5f} {s:.5f} {-s:.5f} {c:.5f} {self._pt(left + g.dx, baseline + g.dy)} Tm <{code}> Tj ET Q")

    def path(self, items: list, old: Box, new: Box, props: dict, close: bool, even_odd: bool) -> None:
        sx = (new[2] - new[0]) / (old[2] - old[0]) if old[2] - old[0] > 0.01 else 1.0
        sy = (new[3] - new[1]) / (old[3] - old[1]) if old[3] - old[1] > 0.01 else 1.0

        def at(p) -> str:
            return self._pt(new[0] + (p[0] - old[0]) * sx, new[1] + (p[1] - old[1]) * sy)

        out, last = [], None
        for op, pts in items:
            if op == "re":
                (x0, y0), (x1, y1) = pts
                out.append(f"{at((x0, y0))} m {at((x1, y0))} l {at((x1, y1))} l {at((x0, y1))} l h")
                last = None
            elif op == "qu":
                ul, ur, ll, lr = pts
                out.append(f"{at(ul)} m {at(ur)} l {at(lr)} l {at(ll)} l h")
                last = None
            else:
                if last is None or abs(last[0] - pts[0][0]) + abs(last[1] - pts[0][1]) > 0.01:
                    out.append(f"{at(pts[0])} m")
                out.append(f"{at(pts[1])} l" if op == "l" else f"{at(pts[1])} {at(pts[2])} {at(pts[3])} c")
                last = pts[-1]
        style = [self._alpha(props.get("opacity"))]
        fill, stroke = props.get("fill"), props.get("stroke")
        if fill:
            style.append("{:.4f} {:.4f} {:.4f} rg".format(*(v / 255 for v in rgb(fill))))
        if stroke:
            style.append("{:.4f} {:.4f} {:.4f} RG".format(*(v / 255 for v in rgb(stroke))) + f" {props.get('stroke_width') or 1.0:.3f} w")
            if props.get("dashes"):
                style.append(f"{props['dashes']} d")
        paint = ("B*" if even_odd else "B") if fill and stroke else ("f*" if even_odd else "f") if fill else ("s" if close else "S") if stroke else "n"
        self.ops.append(f"q {' '.join(style)} {' '.join(out)} {paint} Q")

    def rectangle(self, box: Box, color: str) -> None:
        self.path([("re", [box[:2], box[2:]])], box, box, {"fill": color}, False, False)

    def image(self, xref: int, transform: pymupdf.Matrix, clip: Box | None, opacity: float | None) -> None:
        name = f"LI{xref}"
        name = add_resource(self.doc, self.page, "XObject", name, f"{xref} 0 R")
        m = pymupdf.Matrix(1, 0, 0, -1, 0, 1) * transform * self.to_pdf
        cut = ""
        if clip:
            corners = [(clip[0], clip[1]), (clip[2], clip[1]), (clip[2], clip[3]), (clip[0], clip[3])]
            cut = " ".join(f"{self._pt(*p)} {'l' if i else 'm'}" for i, p in enumerate(corners)) + " h W n "
        self.ops.append(f"q {self._alpha(opacity)}{cut}{m.a:.5f} {m.b:.5f} {m.c:.5f} {m.d:.5f} {m.e:.3f} {m.f:.3f} cm /{name} Do Q")

    def flush(self) -> None:
        if self.ops:
            pymupdf.TOOLS._insert_contents(self.page, "\n".join(self.ops).encode("latin-1"), 1)
            self.ops = []


LARGER_THAN_ITS_TEXT = 1.5   # a button this much larger than what it lies on was not drawn around the words
CLEAR_OF_TEXT = 6.0           # points between a text and the field that follows it


class InsertedGroup:
    """An added object: its parts keep their design while width and text adapt to the new place."""

    def __init__(self, item: Insertion, scene: Scene, page_size, fonts: FontBook, page_number: int, page_count: int):
        self.rule, self.page_size, self.fonts = item.rule, page_size, fonts
        self.texts = {}
        for i, p in enumerate(self.rule["parts"]):
            if p["kind"] == "text":
                self.texts[i] = item.texts.get(i) or p["text"].replace("{page}", str(page_number)).replace("{pages}", str(page_count))
        self.anchor = scene.by_id.get(item.anchor)
        self.lines = item_lines(self.anchor, item.span) if item.span and self.anchor else []
        self.gap_after = self.rule["place"].get("gap_after")
        self.box: Box = (0, 0, 0, 0)
        self.drawn: list = []
        self.sheet = 0

    def place_on_page(self) -> None:
        top = self.rule["place"]["top"]
        y = top["offset"] + (self.page_size[1] if top["from"] == "page_bottom" else 0.0)
        self._layout((0, 0, self.page_size[0], 0), y, None)

    def place_below(self, anchor: Box) -> None:
        place = self.rule["place"]
        if "line" in place:                                            # level with one line of the text, whatever its size
            line = self.lines[-1 if place["line"] == "last" else 0]
            old, size = self.anchor.bbox, line.words[0].style["size"]
            down = anchor[3] - old[3] if line is self.anchor.lines[-1] else anchor[1] - old[1]
            middle = line.baseline + down - 0.32 * size + place["middle"]
            row = (line.bbox[0] + anchor[0] - old[0], line.bbox[1] + down, line.bbox[2] + anchor[2] - old[2], line.bbox[3] + down)
            self._layout(row, middle - place["height"] / 2, middle + place["height"] / 2)
            if place["left"]["from"] == "anchor_left" and place["left"]["offset"] > 0 and self.box[0] < row[2] + CLEAR_OF_TEXT:
                self._after_text(row[2] + CLEAR_OF_TEXT)
        elif "bottom" in place:
            self._layout(anchor, anchor[1] + place["top"]["offset"], anchor[3] + place["bottom"]["offset"])
        else:
            self._layout(anchor, anchor[3] + place["top"]["offset"], None)

    def _after_text(self, left: float) -> None:
        """A longer text than in the examples reaches into the object: it starts after the text and ends where it would have."""
        x0, _, x1, _ = self.box
        right = max(x1, min(left + 0.3 * (x1 - x0), self.page_size[0] - 10))
        scale = (right - left) / (x1 - x0)
        self.drawn = [(part, (left + (b[0] - x0) * scale, b[1], left + (b[2] - x0) * scale, b[3]), glyphs, base) for part, b, glyphs, base in self.drawn]
        self.box = union([d[1] for d in self.drawn])

    def move(self, dy: float) -> None:
        self.box = (self.box[0], self.box[1] + dy, self.box[2], self.box[3] + dy)
        self.drawn = [(part, (b[0], b[1] + dy, b[2], b[3] + dy), glyphs, base + dy) for part, b, glyphs, base in self.drawn]

    def _edge(self, spec: dict, anchor: Box, left: float) -> float:
        base = {"anchor_left": anchor[0], "anchor_right": anchor[2], "page_left": 0.0, "page_right": self.page_size[0], "width": left}[spec["from"]]
        return base + spec["offset"]

    def _layout(self, anchor: Box, top: float, bottom: float | None) -> None:
        width, height = self.rule["size"]
        left = self._edge(self.rule["place"]["left"], anchor, 0.0)
        right = self._edge(self.rule["place"]["right"], anchor, left)
        if right - left < 0.3 * width:
            right = left + width
        stretch = right - left - width
        fx = lambda x: x if x < width / 2 else x + stretch
        self.drawn, grown = [], []                                     # grown: (old bottom, extra height so far)
        extra = 0.0
        texts = sorted((i for i in self.texts), key=lambda i: self.rule["parts"][i]["box"][1])
        for i in texts:
            part = self.rule["parts"][i]
            x0, y0, x1, y1 = part["box"]
            p = part["props"]
            if p.get("rotation"):
                glyphs, _, _, _ = _fresh_text(self.texts[i], p, part["leading"], self.fonts, 1e6)
                self.drawn.append((part, (left + x0, top + y0, left + x1, top + y1), glyphs, 0.0))
                continue
            alone = width - (x1 - x0) < 4
            limit = max(x1 - x0, (self.page_size[0] - 30 - left) if alone and len(self.texts) == 1 else width + stretch - 2 * x0)
            glyphs, w, h, ascent = _fresh_text(self.texts[i], p, part["leading"], self.fonts, limit)
            x = left + (width + stretch - w) / 2 if p.get("align") == "center" and not alone else left + x0
            if alone and self.rule["place"]["right"]["from"] == "page_right" and self.rule["place"]["left"]["from"] != "page_left":
                x = right - w
            y = top + y0 + extra
            self.drawn.append((part, (x, y, x + w, y + h), glyphs, y + ascent))
            extra += h - (y1 - y0)
            grown.append((y1, extra))
        for part in self.rule["parts"]:
            if part["kind"] == "text":
                continue
            x0, y0, x1, y1 = part["box"]
            fy = lambda y: top + y + next((g for old, g in reversed(grown) if old <= y + 1), 0.0)
            box = (left + fx(x0), fy(y0), left + fx(x1), fy(y1))
            if part["kind"] == "image":
                box = (box[0], box[1], box[0] + x1 - x0, box[1] + y1 - y0)
            if bottom is not None and height > 0:
                box = (box[0], top + y0 / height * (bottom - top), box[2], top + y1 / height * (bottom - top))
            self.drawn.append((part, box, None, 0.0))
        order = {id(p): n for n, p in enumerate(self.rule["parts"])}
        self.drawn.sort(key=lambda d: order[id(d[0])])
        self.box = union([d[1] for d in self.drawn])

    def draw(self, canvas: Canvas, images: "Images") -> None:
        page = canvas.page
        for part, box, glyphs, baseline in self.drawn:
            if part["kind"] == "text":
                if part["props"].get("rotation"):
                    x, y = box[0] + part["origin"][0] - part["box"][0], box[1] + part["origin"][1] - part["box"][1]
                    canvas.text(glyphs, x, y, part["props"]["rotation"])
                else:
                    canvas.text(glyphs, box[0], baseline)
            elif part["kind"] == "shape":
                for d in part["items"]:
                    canvas.path(d["items"], tuple(part["box"][i] for i in range(4)), box, part["props"], d["close"], d["even_odd"])
            elif part["kind"] == "image":
                canvas.image(images.asset(part["asset"]), pymupdf.Matrix(box[2] - box[0], 0, 0, box[3] - box[1], box[0], box[1]), None, part["props"].get("opacity"))
            elif part["kind"] == "link":
                page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(box), "uri": part["props"]["target"]})
            elif part["kind"] == "annotation":
                annot = getattr(page, ANNOTATION_MAKERS[part["props"]["subtype"]])(pymupdf.Rect(box))
                p = part["props"]
                annot.set_colors(stroke=_unit(p.get("stroke")), fill=_unit(p.get("fill")) if p["subtype"] in ("Square", "Circle") else None)
                annot.update(opacity=p.get("opacity", 1.0))
            elif part["kind"] == "field":
                _add_field(page, part["props"], box)


def _unit(color: str | None):
    return tuple(v / 255 for v in rgb(color)) if color else None


def _add_field(page: pymupdf.Page, p: dict, box: Box) -> None:
    widget = pymupdf.Widget()
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX if p["field_type"] == "CheckBox" else pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.field_name = f"field_{page.number + 1}_{round(box[0])}_{round(box[1])}"
    widget.rect = pymupdf.Rect(box)
    widget.fill_color, widget.border_color, widget.text_color = _unit(p.get("fill")), _unit(p.get("stroke")), _unit(p.get("color")) or (0, 0, 0)
    widget.text_fontsize, widget.border_width = p.get("size") or 0, p.get("stroke_width") or 0
    if p["field_type"] != "CheckBox":
        widget.text_maxlen = p.get("limit") or 0
    page.add_widget(widget)


def _fresh_text(text: str, props: dict, leading: float, fonts: FontBook, limit: float):
    """Lay out wording that has no original in the document."""
    style = {k: props.get(k) for k in ("font", "size", "bold", "italic", "color", "opacity")}
    everything: list[Glyphs] = []
    width, dy, ascent = 0.0, 0.0, 0.8 * style["size"]
    for paragraph in text.splitlines() or [""]:
        words = [Word(t, 0.0, 0.0, 0.0, style, True) for t in (paragraph.split() if not props.get("rotation") else [paragraph])]
        if not words:
            continue
        box = (0.0, -ascent, 0.0, 0.22 * style["size"])
        clean = {**props, "text": paragraph if props.get("rotation") else " ".join(paragraph.split()), "emphasis": [], "line_spacing": leading}
        e = Element(0, "text", 0, box, 0, {**clean, "line_spacing": None}, [Line(words, box, 0.0)])
        glyphs, w, h, _ = set_text(e, {**clean, "align": "left"}, fonts, limit)
        for g in glyphs:
            g.dy += dy
        everything += glyphs
        width = max(width, w)
        dy += h - 1.02 * style["size"] + leading * style["size"]
    return everything, width, dy - leading * style["size"] + 1.02 * style["size"], ascent


class Images:
    """Pictures the plan needs, embedded once before editing starts (embedding invalidates open page objects)."""

    def __init__(self, doc: pymupdf.Document, scene: Scene, plan: Plan, assets: Path | None):
        self._xrefs: dict[str, int] = {}
        wanted: dict[str, bytes] = {}
        for item in plan.insertions:
            for part in item.rule["parts"]:
                if part["kind"] == "image":
                    wanted[part["asset"]] = (assets / part["asset"]).read_bytes()
        for props in plan.targets.values():
            edit = props.get("pixels")
            if isinstance(edit, dict) and "asset" in edit["edit"]:
                wanted[edit["edit"]["asset"]] = (assets / edit["edit"]["asset"]).read_bytes()
            elif isinstance(edit, dict) and "matrix" in edit["edit"]:
                pixels = recolor(_full_pixels(edit["of"]), edit["edit"]["matrix"]).astype(np.uint8)
                _, data = cv2.imencode(".png", cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR))
                wanted[self.recolored_key(edit)] = data.tobytes()
        if wanted:
            page = doc.new_page(-1, width=10, height=10)
            for key, data in wanted.items():
                self._xrefs[key] = page.insert_image(page.rect, stream=data)
            doc.delete_page(-1)

    @staticmethod
    def recolored_key(edit: dict) -> str:
        return f"{edit['of'].path}:{edit['of'].xref}:{edit['edit']['matrix']}"

    def asset(self, name: str) -> int:
        return self._xrefs[name]


# ---------------------------------------------------------------------------

def execute(scene: Scene, plan: Plan, output: str | Path, assets: Path | None = None) -> list[str]:
    """Write the changed copy and return notes about anything that could not be done exactly."""
    notes = list(dict.fromkeys(plan.notes))
    with pymupdf.open(scene.path) as doc:
        if doc.is_encrypted or not doc.permissions & pymupdf.PDF_PERM_MODIFY:
            notes.append("The PDF restricts editing.")
        fonts = FontBook(doc)
        images = Images(doc, scene, plan, assets)
        removed_pages = [e.page for e in scene.of_kind("page") if plan.targets.get(e.id, {}).get("present") is False]
        if len(removed_pages) >= len(scene.page_sizes):
            notes.append("The learned page removal would delete every page, so no page was removed.")
            removed_pages = []
        for number in reversed(range(len(scene.page_sizes))):
            if number not in removed_pages:
                _PageEditor(doc, scene, plan, number, fonts, images, notes, assets).run()
        for number in sorted(removed_pages, reverse=True):
            doc.delete_page(number)
        added_first = 0
        for rule in plan.pages:
            with pymupdf.open(assets / rule["asset"]) as extra:
                added_first += len(extra) if rule["at"] == "start" else 0
                doc.insert_pdf(extra, start_at=0 if rule["at"] == "start" else -1)
        document = next(iter(scene.of_kind("document")))
        if document.id in plan.targets:
            doc.set_metadata({**(doc.metadata or {}), **plan.targets[document.id]})
        for name in sorted(fonts.substitutions):
            notes.append(f"The font {name} is not available for new letters, so a similar standard font was used for that text.")
        doc.save(str(output), garbage=3, deflate=True)
    notes += write_markings(Path(output), scene, plan.markings, bool(plan.targets or plan.insertions or plan.pages))
    if plan.derivation.canvas or plan.derivation.derive or plan.field_rules or plan.derivation.looks:
        parts, spots = plan.parts, plan.fields
        if plan.targets or plan.insertions or plan.pages:      # parts and fields have to fit the edited pages
            scene = extract(output)
            parts = divide(scene, plan.derivation.derive, _marks_after(plan, removed_pages, added_first)) if plan.derivation.derive else []
            plan.derivation.made = shown_parts(scene) if plan.derivation.made else []
            spots = locate(scene, plan.field_rules, plan.derivation.made, plan.accepted)
        expand(Path(output), scene, plan.derivation, parts, spots, assets)
    return list(dict.fromkeys(notes))


def edit_page(doc: pymupdf.Document, scene: Scene, plan: Plan, number: int, notes: list[str], between: int | None = None, above: set[int] = frozenset()) -> None:
    """Changes one page of an open document. The drawing `between` goes on top of what stays, and the elements `above` again on top of that."""
    editor = _PageEditor(doc, scene, plan, number, FontBook(doc), Images(doc, scene, plan, None), notes, None)
    editor.between, editor.above = between, set(above)
    editor.run()


def _marks_after(plan: Plan, removed_pages: list[int], added_first: int) -> dict:
    """Marked areas by the page numbers of the edited file, in which the marks themselves are gone."""
    return {page - sum(r < page for r in removed_pages) + added_first: outlines for page, outlines in plan.marks.items() if page not in removed_pages}


class _PageEditor:
    def __init__(self, doc, scene: Scene, plan: Plan, number: int, fonts: FontBook, images: Images, notes: list[str], assets: Path | None):
        self.assets = assets
        self.doc, self.scene, self.plan, self.number = doc, scene, plan, number
        self.fonts, self.images, self.notes = fonts, images, notes
        self.page = doc[number]
        self.elements = scene.on_page(number)
        self.page_element = next(e for e in self.elements if e.kind == "page")
        self.page_target = {**self.page_element.props, **plan.targets.get(self.page_element.id, {})}
        self.size = (self.page_target["page_width"], self.page_target["page_height"])
        self.content = [e for e in self.elements if e.kind in ("text", "image", "shape")]
        self.target = {e.id: {**e.props, **plan.targets.get(e.id, {})} for e in self.elements}
        self.removed = {e.id for e in self.content if self.target[e.id].get("present") is False}
        self.sized: dict[int, Placed] = {}
        self.groups: list[InsertedGroup] = []
        self.between, self.above = None, set()

    def run(self) -> None:
        page_changed = self.page_element.id in self.plan.targets
        insertions = [i for i in self.plan.insertions if i.page == self.number]
        if not self.between and not page_changed and not insertions and not any(e.id in self.plan.targets for e in self.elements):
            return
        self.page.set_rotation(0)
        self._size_elements()
        self._position(insertions)
        self._turn_pages()
        rewrite = self._rewrite_set()
        self._erase(rewrite)
        self._draw(rewrite)
        self._interactive()
        self._page_properties()

    # -- measuring ---------------------------------------------------------

    def _limit(self, e: Element) -> float:
        """How wide the text may become before it has to wrap."""
        holder = self.scene.by_id.get(e.container)
        shift = self.page_target.get("margin_right") or 0.0
        page_right = self.size[0] - max(shift, 10.0)
        pages = self.scene.of_kind("page")                  # the widest line of the document shows where its text area ends
        margins = [p.props["margin_right"] for p in pages if p.props.get("margin_right") and abs(p.props["page_width"] - self.page_element.props["page_width"]) < 1]
        if margins and "margin_right" not in self.plan.targets.get(self.page_element.id, {}):
            page_right = self.size[0] - max(min(margins), 10.0)
        if holder:
            right = holder.bbox[2] - min(12.0, max(2.0, e.bbox[0] - holder.bbox[0]))
        else:
            texts = [t for t in self.content if t.kind == "text" and abs(t.bbox[0] - e.bbox[0]) < 3 and t.container is None]
            right = max((t.bbox[2] for t in texts), default=e.bbox[2])
            if len(e.lines) == 1 or page_right - right < 60 or "page_width" in self.plan.targets.get(self.page_element.id, {}):
                right = max(right, page_right)
            if self.page_element.id in self.plan.targets and "margin_right" in self.plan.targets[self.page_element.id]:
                right = page_right
        beside = [t.bbox[0] for t in self.content if t is not e and t.kind != "shape" and t.bbox[0] > e.bbox[2] - 1 and same_row(t.bbox, e.bbox, 0.15)]
        if beside:
            right = min(right, max(e.bbox[2], min(beside) - 6))
        if e.props["align"] in ("center", "justified"):
            return max(e.width, 0.0) if e.props["align"] == "justified" else max(e.width, self.size[0] - 2 * 36.0 if not holder else holder.width - 12)
        return max(right - self.target[e.id]["left"], e.width if self.target[e.id]["left"] <= e.bbox[0] + 0.1 else 40.0)

    def _size_elements(self) -> None:
        for e in self.content:
            if e.id in self.removed:
                continue
            t = self.target[e.id]
            if e.kind == "text" and not e.props["rotation"]:
                glyphs, w, h, ascent = set_text(e, t, self.fonts, self._limit(e), "page_width" in self.plan.targets.get(self.page_element.id, {}))
                top = e.lines[0].baseline - ascent
                item = Placed(e, (0, top, w, top + h), t, glyphs)
                item.baseline = ascent
            elif e.kind == "text":
                word = e.lines[0].words[0]
                style = {**word.style, **{k: t[k] for k in ("font", "size", "bold", "italic", "color", "opacity")}}
                font = self.fonts.resolve(getattr(word, "basefont", None), style, t["text"], all(style[k] == word.style[k] for k in ("font", "bold", "italic")))
                item = Placed(e, e.bbox, t, [Glyphs(t["text"], 0, 0, style, font)])
                self.sized[e.id] = item
                continue
            else:
                w, h = t["width"], t["height"]
                item = Placed(e, (0, e.bbox[1], w, e.bbox[1] + h), t)
            left = self._left(e, t, w)
            item.box = (left, item.box[1], left + w, item.box[3])
            self.sized[e.id] = item

    def _left(self, e: Element, t: dict, width: float) -> float:
        explicit = "left" in self.plan.targets.get(e.id, {})
        holder = self.scene.by_id.get(e.container)
        if explicit:
            return t["left"]
        if t["align"] != e.props["align"]:
            if t["align"] == "center":
                centre = (holder.bbox[0] + holder.bbox[2]) / 2 if holder else self.size[0] / 2
                return centre - width / 2
            if t["align"] == "right" and "right_inset" in self.plan.targets[e.id]:
                return self.size[0] - t["right_inset"] - width
            if t["align"] == "right":
                return (holder.bbox[2] - 8 if holder else self.size[0] - (self.page_element.props.get("margin_right") or 36.0)) - width
            return self.page_element.props.get("margin_left") or e.bbox[0]
        if t["align"] == "center":
            old_centre = (e.bbox[0] + e.bbox[2]) / 2
            resized = self.size[0] / self.scene.page_sizes[self.number][0]
            return (old_centre if holder else old_centre * resized) - width / 2
        if t["align"] == "right":
            return self.size[0] - t["right_inset"] - width if "right_inset" in self.plan.targets.get(e.id, {}) else e.bbox[2] - width
        return e.bbox[0]

    # -- positions ---------------------------------------------------------

    def _position(self, insertions: list[Insertion]) -> None:
        targets = {e.id: self.plan.targets.get(e.id, {}) for e in self.content}
        tops = {i: t.get("top", t.get("page_start")) for i, t in targets.items() if "top" in t or "page_start" in t}
        gaps = {i: t["space_before"] for i, t in targets.items() if "space_before" in t}
        by_anchor = defaultdict(list)
        for item in insertions:
            group = InsertedGroup(item, self.scene, self.size, self.fonts, self.number + 1, len(self.scene.page_sizes))
            self.groups.append(group)
            if item.anchor is None:
                group.place_on_page()
            elif item.anchor in self.removed:
                self.groups.remove(group)
            else:
                by_anchor[item.anchor].append(group)
        flow = Flow(self.scene, self.number, self.plan.moves, {i for i in self.plan.fixed})
        flow.run(self.sized, self.removed, tops, gaps, by_anchor)
        frames = [e for e in self.content if e.kind == "shape" and e.id not in self.removed and e.id not in flow.placed]
        before = {f.id: self.sized[f.id].box for f in frames}
        flow.carry_frames(frames, self.sized, tops)
        for f in frames:                                    # a shape's own learned size or place wins over following content
            own = targets[f.id]
            x0, y0, x1, y1 = self.sized[f.id].box
            if "left" in own or "width" in own or "align" in own:
                x0, x1 = before[f.id][0], before[f.id][2]
            if "height" in own:
                y1 = y0 + own["height"]
            if "top" in own:
                y0, y1 = own["top"], own["top"] + (y1 - y0)
            self.sized[f.id].box = (x0, y0, x1, y1)

    def _turn_pages(self) -> None:
        """Content pushed over the bottom edge continues on an added page."""
        width, height = self.size
        old_h = self.scene.page_sizes[self.number][1]
        footers = [e for e in self.content if e.id in self.plan.fixed and e.bbox[1] > 0.85 * old_h]
        limit = min([e.bbox[1] - 4 for e in footers] + [height - MIN_BOTTOM_MARGIN])
        top_margin = min((e.bbox[1] for e in self.content if e.kind == "text" and e.id not in self.plan.fixed), default=40.0)
        items = [p for p in self.sized.values() if p.element.id not in self.plan.fixed]
        blocks: list[list] = []
        for item in items + [g for g in self.groups if g.gap_after is not None]:
            linked = [b for b in blocks if any(touches(item.box, o.box, 0.5) for o in b)]
            for b in linked:
                blocks.remove(b)
            blocks.append([o for b in linked for o in b] + [item])
        sheet = 0
        while sheet < 20:
            here = [b for b in blocks if b[0].sheet == sheet]
            over = [b for b in here if union(o.box for o in b)[3] > limit + 0.5 and self._moved_down(b)]
            if not over:
                break
            first = min(union(o.box for o in b)[1] for b in over)
            moving = [b for b in here if union(o.box for o in b)[1] >= first - 0.5]
            if first <= top_margin + 1 and sheet:
                break
            for o in (o for b in moving for o in b):
                o.sheet = sheet + 1
                if isinstance(o, InsertedGroup):
                    o.move(top_margin - first)
                else:
                    o.box = (o.box[0], o.box[1] + top_margin - first, o.box[2], o.box[3] + top_margin - first)
            sheet += 1
            limit = height - MIN_BOTTOM_MARGIN
        if sheet:
            self.notes.append(f"Page {self.number + 1} became longer than one page; the rest continues on {sheet} added page(s).")

    def _moved_down(self, block: list) -> bool:
        return any(isinstance(o, InsertedGroup) or o.sheet or o.box[3] > o.element.bbox[3] + 0.5 for o in block)

    # -- writing -----------------------------------------------------------

    def _changed(self, e: Element) -> bool:
        if e.id in self.removed:
            return True
        item = self.sized[e.id]
        if item.sheet or any(k in self.plan.targets.get(e.id, {}) for k in VISIBLE):
            return True
        if e.kind == "text" and abs((item.box[2] - item.box[0]) - e.width) > 0.5:
            return True                                       # the same words, wrapped differently
        return any(abs(a - b) > 0.2 for a, b in zip(item.box, e.bbox)) if e.kind != "text" else (
            abs(item.box[0] - e.bbox[0]) > 0.2 or abs(item.box[1] + item.baseline - e.lines[0].baseline) > 0.2 if not e.props["rotation"] else False)

    def _rewrite_set(self) -> set[int]:
        fixed_in_place = {e.id for e in self.content if e.kind == "image" and not e.raw.get("xref")}
        chosen = {e.id for e in self.content if self._changed(e)} | self.above
        for i in chosen & fixed_in_place:
            self.notes.append(f"A picture on page {self.number + 1} is written directly into the page and cannot be changed.")
        chosen -= fixed_in_place
        if self.page_element.raw.get("background_drawn") and "background" in self.plan.targets.get(self.page_element.id, {}):
            chosen |= {e.id for e in self.content} - fixed_in_place
        while True:
            more = set()
            for x in [e for e in self.content if e.id in chosen]:
                new = self.sized[x.id].box if x.id not in self.removed and not self.sized[x.id].sheet else None
                spot = self._spot(x) if x.kind == "image" else None
                for y in self.content:
                    if y.id in chosen or y.id in fixed_in_place or y.id in more:
                        continue
                    covers = new and y.z > x.z and touches(new, y.bbox, -0.5)
                    erased = (x.kind == y.kind == "shape" and contains(cleared_for(x), y.bbox)) or (
                        x.kind == y.kind == "image" and touches(y.bbox, spot))
                    if covers or erased:
                        more.add(y.id)
            if not more:
                return chosen
            chosen |= more

    def _spot(self, picture: Element) -> Box:
        """Where a picture is taken off; pictures that lie there too are drawn again."""
        return spot_on(picture, [e.bbox for e in self.content if e.kind == "image" and e is not picture]) or _middle(picture.bbox)

    def _erase(self, rewrite: set[int]) -> None:
        page, doc = self.page, self.doc
        kind, annots = doc.xref_get_key(page.xref, "Annots")
        if kind == "xref":
            annots = doc.xref_object(int(annots.split()[0]))
        flags = {"text": (0, 0, 0), "image": (1, 0, 1), "shape": (0, 1, 1)}      # images, graphics, text arguments
        for name, (images, graphics, text) in flags.items():
            rects = []
            for e in (e for e in self.content if e.id in rewrite and e.kind == name):
                if e.kind == "text":
                    for line in e.lines:
                        if e.props["rotation"]:
                            rects.append(line.bbox)
                            continue
                        for w in line.words:
                            size, pad = w.style["size"], min(0.4, 0.1 * (w.x1 - w.x))
                            rects.append((w.x + pad, w.baseline - 0.45 * size, w.x1 - pad, w.baseline - 0.05 * size))
                elif e.kind == "image":
                    rects.append(self._spot(e))
                else:
                    rects.append(cleared_for(e))
            if not rects:
                continue
            for group in apart(rects) if name == "shape" else [rects]:
                for r in group:
                    page.add_redact_annot(pymupdf.Rect(r), fill=False, cross_out=False)
                page.apply_redactions(images=images, graphics=graphics, text=text)
        if kind in ("array", "xref"):                       # erasing also dropped links and fields lying on the content
            doc.xref_set_key(page.xref, "Annots", annots)
            self.page = doc.reload_page(page)

    def _draw(self, rewrite: set[int]) -> None:
        last = max([p.sheet for p in self.sized.values()] + [g.sheet for g in self.groups] + [0])
        background = self.page_target.get("background")
        new_background = "background" in self.plan.targets.get(self.page_element.id, {})
        for n in range(1, last + 1):
            self.doc.new_page(self.number + n, width=self.size[0], height=self.size[1])
        sheets = {n: self.doc[self.number + n] for n in range(last + 1)}      # adding a page makes earlier page objects invalid
        self.page = sheets[0]
        self.page.wrap_contents()
        canvases = {n: Canvas(self.doc, p, self.fonts) for n, p in sheets.items()}
        full = (0.0, 0.0, max(self.size[0], self.page.rect.width), max(self.size[1], self.page.rect.height))
        for n, canvas in canvases.items():
            if n and background:
                canvas.rectangle(full, background)
            elif not n and new_background and self.page_element.raw.get("background_drawn"):
                canvas.rectangle(full, background or "#ffffff")
            elif not n and new_background and background:
                canvas.rectangle(full, background)
                pymupdf.TOOLS._insert_contents(self.page, "\n".join(canvas.ops).encode(), 0)
                canvas.ops = []
        if self.between:
            name = add_resource(self.doc, self.page, "XObject", "Between", f"{self.between} 0 R")      # only now: erasing drops names that are not used yet
            canvases[0].ops.append(f"q /{name} Do Q")
        for e in sorted((e for e in self.content if e.id in rewrite and e.id not in self.removed), key=lambda e: e.z):
            item = self.sized[e.id]
            canvas = canvases[item.sheet]
            if e.kind == "text":
                angle = item.props["rotation"]
                if angle or e.props["rotation"]:
                    canvas.text(item.glyphs, e.lines[0].words[0].x, e.lines[0].baseline, angle)
                else:
                    canvas.text(item.glyphs, item.box[0], item.box[1] + item.baseline)
            elif e.kind == "shape":
                for d in e.raw["drawings"]:
                    items = [(i[0], _points(i)) for i in d["items"]]
                    props = item.props if len(e.raw["drawings"]) == 1 else _own_look(d, item.props, e.props)
                    canvas.path(items, e.bbox, item.box, props, bool(d.get("closePath")), bool(d.get("even_odd")))
            else:
                self._draw_image(canvas, e, item)
        for group in self.groups:
            group.draw(canvases[group.sheet], self.images)
        for canvas in canvases.values():
            canvas.flush()

    def _draw_image(self, canvas: Canvas, e: Element, item: Placed) -> None:
        xref, box = e.raw["xref"], item.box
        edit = item.props.get("pixels")
        old, full = e.bbox, e.raw["full"]
        sx, sy = (box[2] - box[0]) / e.width, (box[3] - box[1]) / e.height
        shown = (box[0] + (full[0] - old[0]) * sx, box[1] + (full[1] - old[1]) * sy, box[0] + (full[2] - old[0]) * sx, box[1] + (full[3] - old[1]) * sy)
        clip = box if any(abs(a - b) > 0.5 for a, b in zip(full, old)) else None
        if isinstance(edit, dict):
            fn = edit["edit"]
            if fn["op"] == "crop":
                l, t, r, b = fn["box"]
                w, h = shown[2] - shown[0], shown[3] - shown[1]        # crop first, then fit what is left into the box
                l, t, r, b = ((box[0] - shown[0] + v * (box[2] - box[0])) / w if i % 2 == 0 else (box[1] - shown[1] + v * (box[3] - box[1])) / h
                              for i, v in enumerate((l, t, r, b)))
                w, h = (box[2] - box[0]) / (r - l), (box[3] - box[1]) / (b - t)
                shown, clip = (box[0] - l * w, box[1] - t * h, box[0] + (1 - l) * w, box[1] + (1 - t) * h), box
                xref = self.images.asset(Images.recolored_key(edit)) if "matrix" in fn else xref
            elif fn["op"] == "recolor":
                xref = self.images.asset(Images.recolored_key(edit))
            elif "asset" in fn:
                xref, shown, clip = self.images.asset(fn["asset"]), box, None
        m = pymupdf.Matrix(*e.raw["transform"])
        turn = (item.props["rotation"] or 0.0) - (e.props["rotation"] or 0.0)
        m = m * pymupdf.Matrix(1, 0, 0, 1, -full[0], -full[1]) * pymupdf.Matrix((shown[2] - shown[0]) / (full[2] - full[0]), (shown[3] - shown[1]) / (full[3] - full[1]))
        if turn:
            cx, cy = (shown[2] - shown[0]) / 2, (shown[3] - shown[1]) / 2
            c, s = np.cos(np.radians(turn)), np.sin(np.radians(turn))
            m = m * pymupdf.Matrix(1, 0, 0, 1, -cx, -cy) * pymupdf.Matrix(c, s, -s, c, 0, 0) * pymupdf.Matrix(1, 0, 0, 1, cx, cy)
        canvas.image(xref, m * pymupdf.Matrix(1, 0, 0, 1, shown[0], shown[1]), clip, item.props.get("opacity"))

    # -- links, fields, page ----------------------------------------------

    def _interactive(self) -> None:
        to_pdf = ~self.page.transformation_matrix
        gone: set[int] = set()
        is_by_hand = all(x.id in self.plan.fixed for x in self.content)       # else content flows, and buttons go with it
        for e in self.elements:
            if e.kind not in ("link", "field", "annotation"):
                continue
            own = self.plan.targets.get(e.id, {})
            carrier = min((p for p in self.sized.values() if p.element.kind != "shape" and touches(p.element.bbox, e.bbox)),
                          key=lambda p: abs(p.element.bbox[1] - e.bbox[1]), default=None)
            covered = [p.element for p in self.sized.values() if p.element.kind != "shape" and contains(e.bbox, _middle(p.element.bbox), 0)]
            if is_by_hand and len(covered) > 1:
                carrier = None                                # a button over several things does not follow one of them
            on_removed = any(x.id in self.removed and contains(x.bbox, e.bbox, 4) for x in self.content)
            if own.get("present") is False or on_removed or (carrier and carrier.sheet):
                gone.add(e.raw["xref"])
                if carrier and carrier.sheet:
                    self.notes.append(f"A {e.kind} on page {self.number + 1} was dropped because its text moved to an added page.")
                continue
            dx = carrier.box[0] - carrier.element.bbox[0] if carrier else 0.0
            dy = carrier.box[1] - carrier.element.bbox[1] if carrier else 0.0
            grow = (carrier.box[2] - carrier.box[0]) / carrier.element.width if carrier and carrier.element.width else 1.0
            if is_by_hand and carrier and area(e.bbox) > LARGER_THAN_ITS_TEXT * area(carrier.element.bbox):
                grow = 1.0
            x0 = own.get("left", (carrier.box[0] + (e.bbox[0] - carrier.element.bbox[0]) * grow) if carrier else e.bbox[0] + dx)
            y0 = own.get("top", e.bbox[1] + dy)
            box = (x0, y0, x0 + own.get("width", e.width * (grow if e.kind == "link" else 1.0)), y0 + own.get("height", e.height))
            xref = e.raw["xref"]
            if any(abs(a - b) > 0.2 for a, b in zip(box, e.bbox)):
                r = pymupdf.Rect(box) * to_pdf
                self.doc.xref_set_key(xref, "Rect", f"[{r.x0:.2f} {r.y0:.2f} {r.x1:.2f} {r.y1:.2f}]")
                quads = self.doc.xref_get_key(xref, "QuadPoints")
                if quads[0] == "array":
                    self.doc.xref_set_key(xref, "QuadPoints", f"[{r.x0:.2f} {r.y1:.2f} {r.x1:.2f} {r.y1:.2f} {r.x0:.2f} {r.y0:.2f} {r.x1:.2f} {r.y0:.2f}]")
            if own:
                self._restyle_interactive(e, own)
        if gone:
            kind, value = self.doc.xref_get_key(self.page.xref, "Annots")
            if kind == "xref":
                value = self.doc.xref_object(int(value.split()[0]))
            kept = [x for x in re.findall(r"(\d+) 0 R", value) if int(x) not in gone]
            self.doc.xref_set_key(self.page.xref, "Annots", "[" + " ".join(f"{x} 0 R" for x in kept) + "]")

    def _restyle_interactive(self, e: Element, own: dict) -> None:
        if e.kind == "link" and "target" in own and not str(own["target"]).startswith("page "):
            self.doc.xref_set_key(e.raw["xref"], "A", f"<</S/URI/URI{pymupdf.get_pdf_str(own['target'])}>>")
        page = self.page = self.doc.reload_page(self.page)
        looks = {k: own[k] for k in ("hover", "pressed") if own.get(k)}
        if looks:
            FormWriter(self.doc, None).set_looks(e.raw["xref"], looks)
        if e.kind == "field" and own.keys() & {"fill", "stroke", "color", "size", "stroke_width"}:
            for widget in page.widgets():
                if widget.xref == e.raw["xref"]:
                    for prop, attribute in (("fill", "fill_color"), ("stroke", "border_color"), ("color", "text_color")):
                        if prop in own:
                            setattr(widget, attribute, _unit(own[prop]))
                    widget.text_fontsize = own.get("size", widget.text_fontsize)
                    widget.border_width = own.get("stroke_width", widget.border_width)
                    widget.update()
        text = own.keys() & {"font", "size", "color", "align", "limit", "fill", "stroke", "stroke_width"}
        if e.kind == "field" and e.props["field_type"] == "Text" and text:     # after the update above, which resets these
            wanted = {k: own.get(k, e.props[k]) for k in ("font", "size", "color", "align", "limit")}
            wanted |= {"color": wanted["color"] or "#000000", "align": ALIGNMENTS.index(wanted["align"])}
            if "limit" not in own:
                del wanted["limit"]
            if not FormWriter(self.doc, self.assets).restyle(e.raw["xref"], wanted):
                self.notes.append(f"The font {wanted['font']} is not available for text boxes, so Helvetica was used.")
        if e.kind == "annotation":
            for annot in page.annots():
                if annot.xref == e.raw["xref"]:
                    if "stroke" in own or "fill" in own:
                        annot.set_colors(stroke=_unit(own.get("stroke", e.props["stroke"])), fill=_unit(own.get("fill", e.props["fill"])))
                    annot.update(opacity=own.get("opacity", e.props["opacity"]))

    def _page_properties(self) -> None:
        page = self.doc[self.number]
        width, height = self.scene.page_sizes[self.number]
        if abs(self.size[0] - width) > 0.2 or abs(self.size[1] - height) > 0.2:
            box = page.mediabox if page.cropbox == page.mediabox else page.cropbox
            page.set_mediabox(pymupdf.Rect(box.x0, box.y1 - self.size[1], box.x0 + self.size[0], box.y1))
        page.set_rotation(int(round(self.page_target["rotation"] / 90) * 90) % 360)


def _middle(b: Box) -> Box:
    cx, cy, w, h = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, (b[2] - b[0]) / 20, (b[3] - b[1]) / 20
    return cx - w, cy - h, cx + w, cy + h


def _points(item) -> list:
    points = []
    for v in item[1:]:
        if isinstance(v, pymupdf.Point):
            points.append((v.x, v.y))
        elif isinstance(v, pymupdf.Rect):
            points += [(v.x0, v.y0), (v.x1, v.y1)]
        elif isinstance(v, pymupdf.Quad):
            points += [(p.x, p.y) for p in (v.ul, v.ur, v.ll, v.lr)]
    return points


def _own_look(drawing: dict, target: dict, old: dict) -> dict:
    """Paths of one illustration keep their own colours unless the learned change replaces exactly that colour."""
    from engine.extract import _shape_props
    look = _shape_props("path", drawing)
    for key in ("fill", "stroke"):
        if look[key] == old[key]:
            look[key] = target[key]
    return look


def _full_pixels(ref: ImageRef) -> np.ndarray:
    with pymupdf.open(ref.path) as doc:
        pix = pymupdf.Pixmap(doc, ref.xref)
        if pix.colorspace is None or pix.colorspace.n != 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3].reshape(pix.height, pix.width, 3).astype(float)


__all__ = ["execute", "area"]

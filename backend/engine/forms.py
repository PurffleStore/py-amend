"""Form fields and buttons at PDF level: reading how they look, and writing new ones. Knows nothing about learning."""
import re
from pathlib import Path

import numpy as np
import pymupdf

from engine.properties import hex_color, rgb
from engine.scene import Box

STATES = {"hover": "R", "pressed": "D"}
SAMPLE = 24                  # pixels; enough to see whether an appearance is one flat colour
FLAT = 14                    # colour difference up to which an appearance counts as one colour
FLAT_LOOK = re.compile(r"^(#[0-9a-f]{6}) at (\d+) %$")
PUSH_BUTTON = 65536
FIELD_KEYS = ("FT", "T", "TU", "TM", "Ff", "V", "DV", "MaxLen", "Opt")      # belong to the field, not to one of its places
BASE_FONTS = {"Helv": "Helvetica", "HeBo": "Helvetica-Bold", "TiRo": "Times-Roman", "Cour": "Courier", "ZaDb": "ZapfDingbats"}


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def read_looks(doc: pymupdf.Document, xref: int) -> dict[str, str]:
    """What a button shows under the mouse and while pressed: '#ffff00 at 20 %', or 'picture' for anything else."""
    looks = {}
    for name, state in STATES.items():
        kind, value = doc.xref_get_key(xref, f"AP/{state}")
        if kind == "xref":
            look = _flat_look(doc, int(value.split()[0]))
            if look:
                looks[name] = look
    return looks


def _flat_look(doc: pymupdf.Document, form: int) -> str | None:
    """Drawn once on white and once on black: the difference shows how transparent it is."""
    kind, value = doc.xref_get_key(form, "BBox")
    numbers = [float(v) for v in re.findall(r"-?[\d.]+", value)]
    if kind != "array" or len(numbers) != 4 or numbers[2] <= numbers[0] or numbers[3] <= numbers[1]:
        return None
    x0, y0, x1, y1 = numbers
    shots = []
    with pymupdf.open() as sheet:
        copied = graft(doc, form, sheet)
        for grey in (1, 0):
            page = sheet.new_page(width=SAMPLE, height=SAMPLE)
            sheet.xref_set_key(page.xref, "Resources", f"<</XObject<</Look {copied} 0 R>>>>")
            content = sheet.get_new_xref()
            sheet.update_object(content, "<<>>")
            sheet.update_stream(content, f"{grey} g 0 0 {SAMPLE} {SAMPLE} re f q {SAMPLE / (x1 - x0):.5f} 0 0 {SAMPLE / (y1 - y0):.5f} {-x0 * SAMPLE / (x1 - x0):.4f} {-y0 * SAMPLE / (y1 - y0):.4f} cm /Look Do Q".encode())
            sheet.xref_set_key(page.xref, "Contents", f"{content} 0 R")
            pix = sheet.reload_page(page).get_pixmap(dpi=72)
            shots.append(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3].reshape(pix.height, pix.width, 3)[4:-4, 4:-4].astype(float))
    white, black = shots
    if max(np.ptp(white, axis=(0, 1)).max(), np.ptp(black, axis=(0, 1)).max()) > FLAT:
        return "picture"
    opacity = 1 - float((white - black).mean()) / 255
    if opacity < 0.02:
        return None
    color = np.clip(black.mean(axis=(0, 1)) / opacity / 255, 0, 1)
    snapped = tuple(round(v) if abs(v - round(v)) < 0.03 else v for v in color.tolist())       # dividing a faint colour magnifies rounding
    return f"{hex_color(snapped)} at {round(opacity * 100)} %"


def graft(source: pymupdf.Document, xref: int, target: pymupdf.Document, done: dict[int, int] | None = None) -> int:
    """Copies one PDF object with everything it refers to (except pages) into another document."""
    done = {} if done is None else done
    if xref in done:
        return done[xref]
    new = done[xref] = target.get_new_xref()
    text = source.xref_object(xref, compressed=True)
    if re.search(r"/Type\s*/Pages?\b", text):
        target.update_object(new, "null")
        return new
    text = re.sub(r"\b(\d+) 0 R\b", lambda m: f"{graft(source, int(m[1]), target, done)} 0 R", text)
    target.update_object(new, text)
    if source.xref_is_stream(xref):
        target.update_stream(new, source.xref_stream_raw(xref), new=True, compress=False)
        for key in ("Filter", "DecodeParms"):                 # the bytes are copied as they are stored
            kind, value = source.xref_get_key(xref, key)
            if kind != "null":
                target.xref_set_key(new, key, re.sub(r"\b(\d+) 0 R\b", lambda m: f"{graft(source, int(m[1]), target, done)} 0 R", value))
    return new


def inherited(doc: pymupdf.Document, xref: int, key: str) -> tuple[str, str]:
    for _ in range(8):
        kind, value = doc.xref_get_key(xref, key)
        if kind != "null":
            return kind, value
        kind, value = doc.xref_get_key(xref, "Parent")
        if kind != "xref":
            break
        xref = int(value.split()[0])
    return "null", "null"


def text_style(doc: pymupdf.Document, xref: int) -> dict:
    """Everything that decides how typed text looks and behaves in a text field."""
    appearance = inherited(doc, xref, "DA")[1]
    font = re.search(r"/([^\s/]+)\s+([\d.]+)\s+Tf", appearance)
    number = lambda key: int(value) if (value := inherited(doc, xref, key)[1]).isdigit() else 0
    return {"font": font[1] if font else "Helv", "size": float(font[2]) if font else 0.0, "align": number("Q"), "flags": number("Ff"), "limit": number("MaxLen")}


def _form_xref(doc: pymupdf.Document) -> int | None:
    kind, value = doc.xref_get_key(doc.pdf_catalog(), "AcroForm")
    return int(value.split()[0]) if kind == "xref" else None


def font_xref(doc: pymupdf.Document, name: str) -> int | None:
    form = _form_xref(doc)
    path = f"DR/Font/{name}"
    kind, value = doc.xref_get_key(form, path) if form else doc.xref_get_key(doc.pdf_catalog(), f"AcroForm/{path}")
    return int(value.split()[0]) if kind == "xref" else None


def font_asset(name: str) -> str:
    return f"font_{re.sub(r'[^A-Za-z0-9]', '_', name)}.pdf"


def save_font(doc: pymupdf.Document, name: str, assets: Path) -> str | None:
    """Keeps the font of a field, so that new documents can use it too."""
    xref = font_xref(doc, name)
    if xref is None or name in BASE_FONTS:
        return None
    asset = font_asset(name)
    if not (assets / asset).exists():
        with pymupdf.open() as out:
            page = out.new_page()
            out.xref_set_key(page.xref, "Resources", f"<</Font<</{name} {graft(doc, xref, out)} 0 R>>>>")
            out.save(assets / asset, garbage=0, deflate=True)
    return asset


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

class FormWriter:
    """Adds fields to one document. Fields with the same name share their value, as in PDF editors."""

    def __init__(self, doc: pymupdf.Document, assets: Path | None):
        self.doc, self.assets = doc, assets
        self.form = _form_xref(doc)
        if self.form is None:
            kind, value = doc.xref_get_key(doc.pdf_catalog(), "AcroForm")
            self.form = doc.get_new_xref()
            doc.update_object(self.form, value if kind == "dict" else "<</Fields[]/DA(/Helv 0 Tf 0 g)>>")
            doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"{self.form} 0 R")
        self._own_dictionary("DR")
        self._own_dictionary("DR/Font")
        self._flatten_fields()
        self.used = {self._name(x): x for x in self._numbers(self.form, "Fields")}
        self.parents: dict[str, int] = {}
        self._fonts: dict[str, bool] = {}
        self._looks: dict[tuple, int] = {}
        for name in ("Helv", "ZaDb"):
            self._font(name, None)

    def _numbers(self, xref: int, key: str) -> list[int]:
        return [int(n) for n in re.findall(r"(\d+) 0 R", self.doc.xref_get_key(xref, key)[1])]

    def _own_dictionary(self, key: str) -> None:
        """Entries can only be added to dictionaries written in place, not to ones stored elsewhere."""
        kind, value = self.doc.xref_get_key(self.form, key)
        if kind == "xref":
            self.doc.xref_set_key(self.form, key, self.doc.xref_object(int(value.split()[0]), compressed=True))
        elif kind != "dict":
            self.doc.xref_set_key(self.form, key, "<<>>")

    def _flatten_fields(self) -> None:
        kind, value = self.doc.xref_get_key(self.form, "Fields")
        if kind == "xref":
            self.doc.xref_set_key(self.form, "Fields", self.doc.xref_object(int(value.split()[0]), compressed=True))
        elif kind != "array":
            self.doc.xref_set_key(self.form, "Fields", "[]")

    def _name(self, xref: int) -> str:
        return self.doc.xref_get_key(xref, "T")[1]

    def _append(self, xref: int, key: str, new: int) -> None:
        kind, value = self.doc.xref_get_key(xref, key)
        if kind == "xref":
            holder = int(value.split()[0])
            inside = self.doc.xref_object(holder, compressed=True).strip()
            self.doc.update_object(holder, f"{inside[:-1]} {new} 0 R]")
        else:
            self.doc.xref_set_key(xref, key, f"{value[:-1]} {new} 0 R]" if kind == "array" else f"[{new} 0 R]")

    def _font(self, name: str, asset: str | None) -> str:
        """The font's name inside the form; adds the font when the document does not have it."""
        if name in self._fonts or self.doc.xref_get_key(self.form, f"DR/Font/{name}")[0] != "null":
            self._fonts[name] = True
            return name
        if asset and self.assets and (self.assets / asset).exists():
            with pymupdf.open(self.assets / asset) as kept:
                source = int(kept.xref_get_key(kept[0].xref, f"Resources/Font/{name}")[1].split()[0])
                xref = graft(kept, source, self.doc)
        elif name in BASE_FONTS:
            xref = self.doc.get_new_xref()
            encoding = "" if name == "ZaDb" else "/Encoding/WinAnsiEncoding"
            self.doc.update_object(xref, f"<</Type/Font/Subtype/Type1/BaseFont/{BASE_FONTS[name]}{encoding}>>")
        else:
            return "Helv"
        self.doc.xref_set_key(self.form, f"DR/Font/{name}", f"{xref} 0 R")
        self._fonts[name] = True
        return name

    def free_name(self, wanted: str) -> str:
        name, n = wanted, 2
        while name in self.used:
            name, n = f"{wanted}_{n}", n + 1
        return name

    def _parent(self, name: str, own: str) -> int:
        """The field that all places with this name belong to."""
        if name not in self.parents:
            known = self.used.get(name)
            if known and self.doc.xref_get_key(known, "Kids")[0] == "array" and self.doc.xref_get_key(known, "FT")[1] == re.search(r"/FT(/\w+)", own)[1]:
                self.parents[name] = known
            else:
                xref = self.doc.get_new_xref()
                self.doc.update_object(xref, f"<<{own}/T{pymupdf.get_pdf_str(self.free_name(name))}/Kids[]>>")
                self._append(self.form, "Fields", xref)
                self.parents[name] = xref
        return self.parents[name]

    def share(self, place: int, copy: int, page: int) -> None:
        """Makes a copied place on a page one more place of the same field, so both show what is typed."""
        if self.doc.xref_get_key(place, "T")[0] != "null":    # field and place are one object: give the field its own
            self._split(place)
        parent = int(self.doc.xref_get_key(place, "Parent")[1].split()[0])
        self._drop_field_keys(copy)
        self.doc.xref_set_key(copy, "Parent", f"{parent} 0 R")
        self.doc.xref_set_key(copy, "P", f"{page} 0 R")
        self._append(parent, "Kids", copy)

    def _drop_field_keys(self, xref: int) -> None:
        for key in FIELD_KEYS:
            if self.doc.xref_get_key(xref, key)[0] != "null":
                self.doc.xref_set_key(xref, key, "null")
        # "/FT null" should mean the same as no /FT, but some readers then show no field at all
        self.doc.update_object(xref, re.sub(rf"/(?:{'|'.join(FIELD_KEYS)}) null(?=[/>])", "", self.doc.xref_object(xref, compressed=True)))

    def _split(self, place: int) -> None:
        field = self.doc.get_new_xref()
        self.doc.update_object(field, f"<</Kids[{place} 0 R]>>")
        kind, value = self.doc.xref_get_key(place, "Parent")
        owner, key = (int(value.split()[0]), "Kids") if kind == "xref" else (self.form, "Fields")
        if kind == "xref":
            self.doc.xref_set_key(field, "Parent", value)
        for name in FIELD_KEYS:
            kind, value = self.doc.xref_get_key(place, name)
            if kind != "null":
                self.doc.xref_set_key(field, name, pymupdf.get_pdf_str(value) if kind == "string" else value)
        self._drop_field_keys(place)
        self.doc.xref_set_key(place, "Parent", f"{field} 0 R")
        kind, value = self.doc.xref_get_key(owner, key)
        listed = self.doc.xref_object(int(value.split()[0]), compressed=True) if kind == "xref" else value
        members = [field if int(n) == place else int(n) for n in re.findall(r"(\d+) 0 R", listed)]
        if field not in members:                              # a place its form did not list
            members.append(field)
        self.doc.xref_set_key(owner, key, f"[{' '.join(f'{n} 0 R' for n in members)}]")

    def copy_place(self, place: int, page: int, box: Box, scale: float) -> int:
        """One more place of an existing field on another page, `scale` times as large; both show what is typed."""
        new = self.doc.get_new_xref()
        self.doc.update_object(new, self.doc.xref_object(place, compressed=True))
        for key in ("AA", "A", "StructParent"):
            if self.doc.xref_get_key(new, key)[0] != "null":
                self.doc.xref_set_key(new, key, "null")
        appearance = inherited(self.doc, place, "DA")[1]
        larger = re.sub(r"([\d.]+)(\s+Tf)", lambda m: f"{float(m[1]) * scale:.4g}{m[2]}", appearance)
        if appearance != "null":
            self.doc.xref_set_key(new, "DA", pymupdf.get_pdf_str(larger))
        r = pymupdf.Rect(box) * ~self.doc[page].transformation_matrix
        self.doc.xref_set_key(new, "Rect", f"[{r.x0:.2f} {r.y0:.2f} {r.x1:.2f} {r.y1:.2f}]")
        self.share(place, new, self.doc[page].xref)
        self._append(self.doc[page].xref, "Annots", new)
        return new

    def drop_place(self, place: int) -> None:
        """Takes one place off its field, after it left the page."""
        kind, value = self.doc.xref_get_key(place, "Parent")
        if kind == "xref":
            parent = int(value.split()[0])
            rest = [n for n in self._numbers(parent, "Kids") if n != place]
            self.doc.xref_set_key(parent, "Kids", "[" + " ".join(f"{n} 0 R" for n in rest) + "]")

    def _add(self, page_number: int, box: Box, parent: int, own: str) -> int:
        page = self.doc[page_number]
        r = pymupdf.Rect(box) * ~page.transformation_matrix
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, f"<</Type/Annot/Subtype/Widget/F 4/P {page.xref} 0 R/Parent {parent} 0 R/Rect[{r.x0:.2f} {r.y0:.2f} {r.x1:.2f} {r.y1:.2f}]{own}>>")
        self._append(parent, "Kids", xref)
        self._append(page.xref, "Annots", xref)
        return xref

    def text_field(self, page: int, box: Box, name: str, style: dict) -> None:
        font = self._font(style["font"], style.get("asset"))
        r, g, b = (v / 255 for v in rgb(style["color"]))
        appearance = f"/DA(/{font} {style['size']:.4g} Tf {f'{r:.4g} g' if r == g == b else f'{r:.4g} {g:.4g} {b:.4g} rg'})"
        limit = f"/MaxLen {style['limit']}" if style["limit"] else ""
        parent = self._parent(name, f"/FT/Tx/Ff {style['flags']}{appearance}{limit}")
        colors = "".join(f"/{key}[{' '.join(f'{v / 255:.4g}' for v in rgb(style[prop]))}]" for prop, key in (("fill", "BG"), ("stroke", "BC")) if style[prop])
        own = f"{appearance}/Q {style['align']}/MK<<{colors}>>"
        if style["stroke"]:
            own += f"/BS<</W {style['stroke_width'] or 1:.3g}/S/S>>"
        if colors:                                            # shown before anything is typed
            own += f"/AP<</N {self._background(box, style)} 0 R>>"
        self._add(page, box, parent, own)

    def restyle(self, xref: int, wanted: dict) -> bool:
        """Gives an existing text field another font, size, colour, alignment or letter limit. False: the font is not available."""
        style = text_style(self.doc, xref) | wanted
        font = self._font(style["font"], font_asset(style["font"]))
        r, g, b = (v / 255 for v in rgb(style["color"]))
        self.doc.xref_set_key(xref, "DA", f"(/{font} {style['size']:.4g} Tf {r:.4g} {g:.4g} {b:.4g} rg)")
        self.doc.xref_set_key(xref, "Q", str(style["align"]))
        if "limit" in wanted:
            owner = xref                                      # the limit belongs to the field, not to one of its places
            while self.doc.xref_get_key(owner, "FT")[0] == "null" and self.doc.xref_get_key(owner, "Parent")[0] == "xref":
                owner = int(self.doc.xref_get_key(owner, "Parent")[1].split()[0])
            self.doc.xref_set_key(owner, "MaxLen", str(style["limit"]) if style["limit"] else "null")
        if inherited(self.doc, xref, "V")[0] != "null":      # already typed text has to be drawn again by the viewer
            self.doc.xref_set_key(self.form, "NeedAppearances", "true")
        return font == style["font"]

    def check_box(self, page: int, box: Box, name: str, style: dict) -> None:
        widget = pymupdf.Widget()
        widget.field_type, widget.field_name, widget.rect = pymupdf.PDF_WIDGET_TYPE_CHECKBOX, name, pymupdf.Rect(box)
        for prop, attribute in (("fill", "fill_color"), ("stroke", "border_color"), ("color", "text_color")):
            setattr(widget, attribute, tuple(v / 255 for v in rgb(style[prop])) if style[prop] else None)
        widget.border_width = style["stroke_width"] or 0
        self.doc[page].add_widget(widget)

    def _background(self, box: Box, style: dict) -> int:
        w, h = box[2] - box[0], box[3] - box[1]
        ops = []
        if style["fill"]:
            ops.append("{:.4g} {:.4g} {:.4g} rg".format(*(v / 255 for v in rgb(style["fill"]))) + f" 0 0 {w:.2f} {h:.2f} re f")
        if style["stroke"]:
            line = style["stroke_width"] or 1
            ops.append("{:.4g} {:.4g} {:.4g} RG".format(*(v / 255 for v in rgb(style["stroke"]))) + f" {line:.3g} w {line / 2:.2f} {line / 2:.2f} {w - line:.2f} {h - line:.2f} re S")
        return self._drawing(w, h, " ".join(ops + ["/Tx BMC EMC"]))

    def _drawing(self, w: float, h: float, ops: str, resources: str = "") -> int:
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, f"<</Type/XObject/Subtype/Form/BBox[0 0 {w:.2f} {h:.2f}]/Resources<<{resources}>>>>")
        self.doc.update_stream(xref, ops.encode())
        return xref

    def _look(self, box: Box, look: str | None) -> int:
        w, h = round(box[2] - box[0], 1), round(box[3] - box[1], 1)
        if (w, h, look) not in self._looks:
            flat = FLAT_LOOK.match(look or "")
            if flat:
                r, g, b = (v / 255 for v in rgb(flat[1]))
                opacity = int(flat[2]) / 100
                ops, resources = f"/A gs {r:.4g} {g:.4g} {b:.4g} rg 0 0 {w} {h} re f", f"/ExtGState<</A<</ca {opacity:.2f}/CA {opacity:.2f}>>>>"
            else:
                ops, resources = "", ""
            self._looks[w, h, look] = self._drawing(w, h, ops, resources)
        return self._looks[w, h, look]

    def button(self, page: int, box: Box, name: str, target: int, looks: dict[str, str]) -> int:
        """An invisible button that opens a page and shows its look under the mouse. Returns its object number."""
        parent = self._parent(name, f"/FT/Btn/Ff {PUSH_BUTTON}/DA(/Helv 12 Tf 0 g)")
        states = f"/N {self._look(box, None)} 0 R" + "".join(f"/{STATES[s]} {self._look(box, looks[s])} 0 R" for s in STATES if FLAT_LOOK.match(looks.get(s) or ""))
        return self._add(page, box, parent, f"/A<</S/GoTo/D[{self.doc[target].xref} 0 R/Fit]>>/H/P/MK<<>>/AP<<{states}>>")

    def set_looks(self, xref: int, looks: dict[str, str]) -> None:
        """Gives an existing button another look under the mouse or while pressed."""
        x0, y0, x1, y1 = (float(v) for v in re.findall(r"-?[\d.]+", self.doc.xref_get_key(xref, "Rect")[1]))
        for state, look in looks.items():
            if FLAT_LOOK.match(look or ""):
                if self.doc.xref_get_key(xref, "AP")[0] != "dict":
                    self.doc.xref_set_key(xref, "AP", f"<</N {self._look((x0, y0, x1, y1), None)} 0 R>>")
                self.doc.xref_set_key(xref, f"AP/{STATES[state]}", f"{self._look((x0, y0, x1, y1), look)} 0 R")
        if any(FLAT_LOOK.match(v or "") for v in looks.values()):
            self.doc.xref_set_key(xref, "H", "/P")            # other highlight modes ignore these looks

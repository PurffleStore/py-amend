"""Makes test PDFs from content + style. A 'human edit' is the same content built with another style, so the expected
result never comes from the application's own executor."""
import hashlib
import io
import os
import re
from functools import lru_cache
from dataclasses import dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np
import pymupdf

WIN = Path("C:/Windows/Fonts")
FILES = {"georgia": "georgia.ttf", "georgiab": "georgiab.ttf", "arial": "arial.ttf", "arialb": "arialbd.ttf"}


@lru_cache(maxsize=None)
def load_font(name=None, fontfile=None) -> pymupdf.Font:
    return pymupdf.Font(name) if name else pymupdf.Font(fontfile=fontfile)


@dataclass(frozen=True)
class T:
    size: float
    font: str = "helv"
    color: tuple = (0, 0, 0)
    before: float = 10
    align: str = "left"
    upper: bool = False
    leading: float = 1.4


@dataclass(frozen=True)
class Style:
    title: T = T(22, "hebo", before=0)
    head: T = T(14, "hebo", before=22)
    body: T = T(10.5, before=6)
    note: T = T(9, "heit", (0.4, 0.4, 0.4), before=6)
    left: float = 60
    page: tuple = (595, 842)
    rotate: int = 0
    background: tuple | None = None
    image_width: float = 240
    image_align: str = "left"
    image_edit: object = None
    images: bool = True
    notes: bool = True
    box_fill: tuple = (0.9, 0.9, 0.9)
    box_border: tuple | None = None
    box_line: float = 1
    underline_heads: tuple | None = None
    bar_heads: tuple | None = None
    page_numbers: bool = False
    logo: bool = False
    watermark: str = ""
    swap: tuple = ("", "")
    bold_terms: bool = False
    blank_pages: bool = True
    link_box: bool = False
    fields: bool = False
    in_place: bool = False       # keep the original positions (typical for edits in Acrobat)
    base: object = None
    cover: str = ""
    highlight: bool = False


CONTENT = {
    "A": [("title", "Healthy Food at School"), ("note", "Draft version for teachers"), ("head", "Why food matters"),
          ("body", "Energy: food gives the body what it needs to learn and play during a long school day. Pupils who eat breakfast find it easier to concentrate in the morning lessons."),
          ("image", 1), ("head", "What to choose"),
          ("body", "Fruit: an apple or a banana is a good snack in 2025. Vegetables and whole bread keep you full for longer than sweets and soft drinks do."),
          ("box", "Remember to drink water every day"), ("head", "Planning a lunch"),
          ("body", "Balance: a lunch should contain vegetables, bread or pasta, and something with protein. Ask an adult to help you with the planning in 2025."), ("page",),
          ("head", "Shopping list"), ("body", "Budget: write a list before you go to the shop so that you only buy what you need for the week."),
          ("image", 2), ("body", "Storage: keep cold food in the refrigerator and dry food in a cupboard."), ("blank",)],
    "B": [("title", "Travelling by Train"), ("note", "Draft version for parents"), ("head", "Before the journey"),
          ("body", "Tickets: buy the tickets early because the price rises close to the day of departure. Check the timetable for 2025 once more on the evening before you leave home."),
          ("image", 3), ("head", "On the platform"),
          ("body", "Safety: stand behind the yellow line until the train has stopped completely. Let other passengers get off before you step on board."),
          ("box", "Always keep your ticket at hand"), ("page",), ("head", "During the ride"),
          ("body", "Quiet: use headphones and speak softly in the quiet carriage. Keep bags on the shelf so that everybody finds a seat in 2025."),
          ("image", 4), ("head", "Arriving"), ("body", "Exit: gather your things ten minutes before the arrival and wait near the doors."), ("blank",),
          ("page",), ("head", "Going home"), ("body", "Return: the return journey follows the same rules as the outward journey.")],
    "C": [("title", "Birds in the Garden"), ("note", "Draft version for the club"), ("head", "Feeding"),
          ("body", "Seeds: sunflower seeds attract many small birds in winter. Place the feeder where cats cannot reach it, and clean it every second week during 2025."),
          ("box", "Fresh water is as important as food"), ("image", 5), ("head", "Nest boxes"),
          ("body", "Height: hang the box two or three metres above the ground, facing north or east, before the end of February."), ("blank",)],
}


def picture(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = cv2.resize(rng.integers(30, 226, (5, 8, 3), dtype=np.uint8), (480, 300), interpolation=cv2.INTER_CUBIC)
    for _ in range(9):
        cv2.circle(img, tuple(int(v) for v in rng.integers(20, 280, 2)), int(rng.integers(10, 45)), tuple(int(v) for v in rng.integers(0, 256, 3)), -1)
    return img


def grey(img):
    return cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)


def crop(img):
    h, w = img.shape[:2]
    return img[int(0.1 * h):int(0.8 * h), int(0.2 * w):int(0.9 * w)]


def png(img) -> bytes:
    return cv2.imencode(".png", cv2.cvtColor(img, cv2.COLOR_RGB2BGR))[1].tobytes()


class Builder:
    def __init__(self, style: Style, positions=None):
        self.s, self.doc, self.positions, self.taken = style, pymupdf.open(), positions, []
        self.new_page()

    def new_page(self):
        s = self.s
        self.p = self.doc.new_page(width=s.page[0], height=s.page[1])
        if s.background:
            self.p.draw_rect(self.p.rect, fill=s.background, color=None, width=0)
        if s.logo:
            self.p.insert_image(pymupdf.Rect(500, 20, 550, 50), stream=png(picture(99)))
        self.y = 60.0

    def font(self, name):
        if name in FILES:
            self.p.insert_font(fontname=name, fontfile=str(WIN / FILES[name]))
            return load_font(fontfile=str(WIN / FILES[name]))
        return load_font(name)

    def text(self, t: T, text: str, left=None, width=None, bold_until=0):
        s = self.s
        left = s.left if left is None else left
        width = width or s.page[0] - left - 60
        text = text.replace(*s.swap) if s.swap[0] else text
        text = text.upper() if t.upper else text
        font = self.font(t.font)
        lines, line = [], ""
        for w in text.split():
            extra = load_font("hebo").text_length(text[:bold_until], t.size) - font.text_length(text[:bold_until], t.size) if bold_until and not lines else 0
            if line and font.text_length(line + " " + w, t.size) + extra > width:
                lines.append(line)
                line = w
            else:
                line = (line + " " + w).strip()
        lines.append(line)
        top = self.place(t.before, 0.8 * t.size + 0.22 * t.size + (len(lines) - 1) * t.leading * t.size, t.size)
        base = top + 0.8 * t.size
        self.box = [left, top, left, 0]
        for i, l in enumerate(lines):
            w = font.text_length(l, t.size)
            x = left + (width - w) / 2 if t.align == "center" else left + width - w if t.align == "right" else left
            y = base + i * t.leading * t.size
            if i == 0 and bold_until:
                first, rest = l[:bold_until], l[bold_until:]
                self.p.insert_text((x, y), first, fontname="hebo", fontsize=t.size, color=t.color)
                self.p.insert_text((x + load_font("hebo").text_length(first, t.size), y), rest, fontname=t.font, fontsize=t.size, color=t.color)
            else:
                self.p.insert_text((x, y), l, fontname=t.font, fontsize=t.size, color=t.color)
            self.box = [min(self.box[0], x) if i else x, top, max(self.box[2], x + w), y + 0.22 * t.size]
        self.y = self.box[3]

    def place(self, before, height, size=0):
        """Top of the next object; in-place edits keep the first baseline (text) or top (others) of the original."""
        if self.positions:
            base = self.positions.pop(0)
            top = base - 0.8 * size
        else:
            top = self.y + before
        self.taken.append(top + 0.8 * size)
        return top


def build(path, content: str, s: Style):
    positions = None
    if s.in_place:
        positions = list(build(io.BytesIO(), content, s.base or Style()))
    b = Builder(s, positions)
    for item in CONTENT[content]:
        kind = item[0]
        if kind == "title":
            b.text(s.title, item[1])
        elif kind == "note":
            if s.notes:
                b.text(s.note, item[1])
            elif s.in_place:
                b.place(0, 0)
        elif kind == "head":
            b.text(s.head, item[1])
            x0, y0, x1, y1 = b.box
            if s.underline_heads:
                b.p.draw_line((x0, y1 + 3), (s.page[0] - 60, y1 + 3), color=s.underline_heads, width=1.2)
            if s.bar_heads:
                b.p.draw_rect(pymupdf.Rect(x0 - 12, y0, x0 - 7, y1), fill=s.bar_heads, color=None, width=0)
            if s.highlight:
                b.p.add_highlight_annot(pymupdf.Rect(x0, y0, x1, y1))
        elif kind == "body":
            b.text(s.body, item[1], bold_until=item[1].index(":") + 1 if s.bold_terms else 0)
        elif kind == "image":
            img = picture(item[1])
            h0 = s.image_width * 300 / 480
            if not s.images:
                if s.in_place:
                    b.place(0, 0)
                continue
            if s.image_edit:
                img = s.image_edit(img)
            h = s.image_width * img.shape[0] / img.shape[1]
            top = b.place(12, h0)
            x = (s.page[0] - s.image_width) / 2 if s.image_align == "center" else s.left
            b.p.insert_image(pymupdf.Rect(x, top, x + s.image_width, top + h), stream=png(img))
            b.y = top + h
        elif kind == "box":
            top = b.place(14, 34)
            r = pymupdf.Rect(s.left, top, s.page[0] - 60, top + 34)
            b.p.draw_rect(r, fill=s.box_fill, color=s.box_border, width=s.box_line if s.box_border else 0)
            b.p.insert_text((s.left + 12, top + 21), item[1], fontname=s.body.font, fontsize=11, color=(0, 0, 0))
            if s.link_box:
                b.p.insert_link({"kind": pymupdf.LINK_URI, "from": r, "uri": "https://example.org/help"})
            if s.fields:
                w = pymupdf.Widget()
                w.field_type, w.field_name = pymupdf.PDF_WIDGET_TYPE_TEXT, f"f{len(b.taken)}"
                w.rect, w.text_fontsize = pymupdf.Rect(r.x1 - 160, r.y0 + 7, r.x1 - 10, r.y1 - 7), 10
                w.border_color, w.border_width, w.fill_color = (0, 0, 1), 1, (1, 1, 1)
                b.p.add_widget(w)
            b.y = top + 34
        elif kind == "page":
            b.new_page()
        elif kind == "blank" and s.blank_pages:
            b.doc.new_page(width=s.page[0], height=s.page[1])
    d = b.doc
    if s.cover:
        page = d.new_page(-1, width=s.page[0], height=s.page[1])
        page.insert_text((60, 100), s.cover, fontname="hebo", fontsize=18)
    for i, page in enumerate(d):
        if s.page_numbers:
            page.insert_text((s.page[0] / 2 - 15, s.page[1] - 24), f"Page {i + 1}", fontname="helv", fontsize=9, color=(0.2, 0.2, 0.2))
        if s.watermark:
            c = pymupdf.Point(200, 520)
            page.insert_text(c, s.watermark, fontname="hebo", fontsize=60, color=(0.85, 0.85, 0.85), morph=(c, pymupdf.Matrix(45)))
        if s.rotate:
            page.set_rotation(s.rotate)
    d.save(path if not isinstance(path, Path) else str(path))
    d.close()
    return b.taken


def cached(folder: Path, content: str, style: Style) -> Path:
    """Build once; the name depends on the content, the style and this file, so an edit here never reuses old PDFs."""
    key = hashlib.sha256((re.sub(r' at 0x[0-9A-Fa-f]+', '', repr((content, CONTENT[content], style))) + Path(__file__).read_text("utf8")).encode()).hexdigest()[:20]
    target = folder / f"{content}_{key}.pdf"
    if not target.exists():
        folder.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(f".{os.getpid()}.tmp")
        build(partial, content, style)
        os.replace(partial, target)
    return target


BASE = Style()
BLUE, TEAL, RED = (0, 0.2, 0.6), (0.03, 0.5, 0.55), (0.8, 0.1, 0.1)
S = lambda **kw: replace(BASE, **kw)
SCENARIOS: dict[str, Style] = {
    "heading_color_size_in_place": S(head=replace(BASE.head, size=17, color=BLUE), in_place=True),
    "heading_color_size_reflow": S(head=replace(BASE.head, size=18, color=TEAL)),
    "title_centered_upper": S(title=replace(BASE.title, align="center", upper=True, color=RED)),
    "body_font_times": S(body=replace(BASE.body, font="tiro")),
    "body_font_georgia_bigger": S(body=replace(BASE.body, font="georgia", size=12)),
    "line_spacing": S(body=replace(BASE.body, leading=1.8)),
    "italic_notes_red": S(note=replace(BASE.note, font="hebi", color=RED)),
    "note_right_aligned": S(note=replace(BASE.note, align="right")),
    "spacing_above_headings": S(head=replace(BASE.head, before=36)),
    "left_margin": S(left=90, in_place=False),
    "image_smaller_centered": S(image_width=160, image_align="center"),
    "image_larger_in_place": S(image_width=250, in_place=True),
    "image_cropped": S(image_edit=crop, image_width=168),
    "image_greyscale": S(image_edit=grey),
    "images_removed": S(images=False),
    "notes_removed": S(notes=False),
    "box_recolored_bordered": S(box_fill=(1, 0.95, 0.75), box_border=(0.8, 0.5, 0), box_line=2),
    "page_background": S(background=(0.97, 0.95, 0.88)),
    "page_size_letter": S(page=(612, 792), in_place=True),
    "page_rotated": S(rotate=90),
    "blank_pages_removed": S(blank_pages=False),
    "headings_underlined": S(underline_heads=TEAL),
    "bar_beside_headings": S(bar_heads=RED),
    "headings_highlighted": S(highlight=True),
    "page_numbers_added": S(page_numbers=True),
    "logo_added": S(logo=True),
    "watermark_added": S(watermark="SAMPLE"),
    "word_replaced": S(swap=("2025", "2026")),
    "terms_bold": S(bold_terms=True),
    "link_added": S(link_box=True),
    "form_field_added": S(fields=True),
    "end_page_added": S(cover="Thank you!"),
    "everything_at_once": S(title=replace(BASE.title, align="center", color=BLUE, size=26), head=replace(BASE.head, size=16, color=TEAL, before=28),
                            body=replace(BASE.body, size=11.5, font="tiro"), image_width=200, image_align="center", box_fill=(0.88, 0.94, 0.85),
                            underline_heads=TEAL, page_numbers=True, swap=("2025", "2026"), notes=False),
}

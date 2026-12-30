"""PDF -> Scene. The only module that reads PDFs for the learner."""
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import pymupdf

from engine.forms import read_looks, text_style
from engine.properties import hex_color
from engine.scene import Box, Element, Line, Scene, Word, area, contains, overlap_1d, touches, union

TEXT_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_MEDIABOX_CLIP
ALIGNMENTS = ("left", "center", "right")          # as numbered in form fields
CELL_GAP_EM = 1.8            # a wider gap inside one line separates two columns or cells
PAGE_COVER_SHARE = 0.95      # a filled shape covering this much of the page is its background
MAX_SHAPES_PER_PAGE = 300    # beyond this, touching vector paths are treated as one drawing
LIST_ITEM = re.compile(r"^\s*(?:[•●▪◦‣\-–*]\s|\(?\d{1,3}[.)]\s|\(?[a-zA-Z][.)]\s)")
STYLE_KEYS = ("font", "size", "bold", "italic", "color", "opacity")


class ImageRef:
    """A picture inside a PDF, decoded only when somebody looks at it."""

    def __init__(self, path: str, xref: int, digest: str, size: tuple[int, int], visible: Box | None = None):
        self.path, self.xref, self.digest, self.size, self.visible = path, xref, digest, size, visible
        if visible:             # only a part of the stored picture is shown (it was cropped in a PDF editor)
            l, t, r, b = visible
            self.digest = f"{digest}-{l:.2f}-{t:.2f}-{r:.2f}-{b:.2f}"
            self.size = max(1, round(size[0] * (r - l))), max(1, round(size[1] * (b - t)))
        self._array = None

    def array(self) -> np.ndarray:
        """RGB pixels, longest side at most 1000 px."""
        if self._array is None:
            with pymupdf.open(self.path) as doc:
                pix = pymupdf.Pixmap(doc, self.xref)
                if pix.colorspace is None or pix.colorspace.n != 3:
                    pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                if pix.alpha:
                    pix = pymupdf.Pixmap(pix, 0)
                arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3]
                arr = arr.reshape(pix.height, pix.width, 3).copy()
            if self.visible:
                h, w = arr.shape[:2]
                l, t, r, b = self.visible
                arr = arr[int(t * h):max(int(t * h) + 1, round(b * h)), int(l * w):max(int(l * w) + 1, round(r * w))]
            scale = 1000 / max(arr.shape[:2])
            if scale < 1:
                arr = cv2.resize(arr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            self._array = arr
        return self._array

    def looks_like(self, other: "ImageRef") -> bool:
        if self.digest == other.digest:
            return True
        ratio_a, ratio_b = self.size[0] / self.size[1], other.size[0] / other.size[1]
        if abs(ratio_a - ratio_b) > 0.04 * ratio_a:
            return False
        a, b = (cv2.resize(i.array(), (48, 48), interpolation=cv2.INTER_AREA).astype(float) for i in (self, other))
        return float(np.abs(a - b).mean()) < 5.0

    def describe(self) -> str:
        return f"picture {self.size[0]} × {self.size[1]} px"


@lru_cache(maxsize=4096)
def font_family(name: str) -> str:
    """'ABCDEF+Arial-BoldMT' -> 'Arial': weight and slant are separate properties."""
    name = name.split("+", 1)[-1]
    name = re.sub(r"[-,_ ]?(bold|italic|oblique|regular|roman|semibold|demi|black|heavy|medium|light|book)+", "", name, flags=re.I)
    return re.sub(r"(PS)?MT$|PS$", "", name).strip("-, ") or "Unknown"


def _style(span: dict) -> dict:
    name = span["font"].lower()
    return {"font": font_family(span["font"]), "size": round(span["size"], 2),
            "bold": bool(span["flags"] & 16) or any(k in name for k in ("bold", "black", "heavy")),
            "italic": bool(span["flags"] & 2) or "italic" in name or "oblique" in name,
            "color": hex_color(span["color"]), "opacity": round(span.get("alpha", 255) / 255, 2)}


def _words(spans: list[dict]) -> list[Word]:
    words: list[Word] = []
    chars = [(c, style, s) for s in spans for style in (_style(s),) for c in s["chars"]]
    current = None
    for c, style, span in chars:
        if c["c"].isspace() or c["c"] == "\xa0":
            if words:
                words[-1].space_after = True
            current = None
            continue
        x0, _, x1, _ = c["bbox"]
        gap = x0 - words[-1].x1 if words else 0.0
        if current is None or style != current.style or gap > 0.25 * style["size"]:
            if words and current is not None and gap > 0.18 * style["size"]:
                words[-1].space_after = True
            current = Word(c["c"], c["origin"][0], x1, c["origin"][1], style, False)
            current.basefont = span["font"]
            words.append(current)
        else:
            current.text += c["c"]
            current.x1 = max(current.x1, x1)
    return words


def _line_box(words: list[Word]) -> Box:
    # The em box from baseline and size: fonts report wildly different ascents for the same look.
    return (min(w.x for w in words), min(w.baseline - 0.8 * w.style["size"] for w in words),
            max(w.x1 for w in words), max(w.baseline + 0.22 * w.style["size"] for w in words))


def _dominant(words: list[Word]) -> dict:
    result = {}
    for key in STYLE_KEYS:
        votes = Counter()
        for w in words:
            votes[w.style[key]] += len(w.text)
        result[key] = votes.most_common(1)[0][0]
    return result


def _raw_lines(page: pymupdf.Page) -> list[dict]:
    result = []
    for block in page.get_text("rawdict", flags=TEXT_FLAGS)["blocks"]:
        for line in block.get("lines", []):
            angle = round(-float(np.degrees(np.arctan2(line["dir"][1], line["dir"][0]))), 1) % 360
            if angle:
                text = "".join(c["c"] for s in line["spans"] for c in s["chars"]).strip()
                if text:
                    span = line["spans"][0]
                    word = Word(text, *span["chars"][0]["origin"][:1], line["bbox"][2], span["chars"][0]["origin"][1], _style(span), False)
                    word.basefont = span["font"]
                    result.append({"angle": angle, "line": Line([word], tuple(line["bbox"]), word.baseline)})
                continue
            cell: list[Word] = []
            for word in _words(line["spans"]):
                if cell and word.x - cell[-1].x1 > CELL_GAP_EM * word.style["size"]:
                    result.append({"angle": 0, "line": Line(cell, _line_box(cell), cell[0].baseline)})
                    cell = []
                cell.append(word)
            if cell:
                result.append({"angle": 0, "line": Line(cell, _line_box(cell), cell[0].baseline)})
    return _join_same_baseline(result)


def _join_same_baseline(items: list[dict]) -> list[dict]:
    """Pieces of one printed line written separately (common when a word was restyled) belong together."""
    items.sort(key=lambda i: (i["angle"], round(i["line"].baseline), i["line"].bbox[0]))
    joined: list[dict] = []
    for item in items:
        line = item["line"]
        prev = joined[-1]["line"] if joined else None
        if (prev and item["angle"] == joined[-1]["angle"] == 0 and abs(prev.baseline - line.baseline) < 0.6
                and -0.5 <= line.bbox[0] - prev.bbox[2] <= 0.6 * line.words[0].style["size"]):
            if line.bbox[0] - prev.bbox[2] > 0.15 * line.words[0].style["size"]:
                prev.words[-1].space_after = True
            prev.words.extend(line.words)
            prev.bbox = _line_box(prev.words)
        else:
            joined.append(item)
    return joined


def _continues(paragraph: list[Line], line: Line, column_right: float) -> bool:
    """Whether `line` is the wrapped continuation of `paragraph` rather than a new paragraph."""
    prev = paragraph[-1]
    a, b = _dominant([w for l in paragraph for w in l.words]), _dominant(line.words)
    if abs(a["size"] - b["size"]) > 0.3 or any(a[k] != b[k] for k in ("font", "bold", "italic", "color")):
        return False
    leading = line.baseline - prev.baseline
    if not 0.8 * a["size"] <= leading <= 2.1 * a["size"]:
        return False
    if len(paragraph) > 1 and abs(leading - (prev.baseline - paragraph[-2].baseline)) > 0.12 * leading:
        return False
    if LIST_ITEM.match(line.text):
        return False
    if abs(line.bbox[0] - paragraph[0].bbox[0]) > 2.5 * a["size"]:
        centred = abs((line.bbox[0] + line.bbox[2]) - (prev.bbox[0] + prev.bbox[2])) < 3
        return centred and overlap_1d(line.bbox[0], line.bbox[2], prev.bbox[0], prev.bbox[2]) > 0
    first_word = line.words[0].x1 - line.words[0].x
    room_left = max(column_right, line.bbox[2]) - prev.bbox[2]
    return room_left < first_word + 0.5 * a["size"]        # otherwise the word would have fitted: a deliberate break


def _paragraphs(items: list[dict]) -> list[list[Line]]:
    lines = sorted((i["line"] for i in items if not i["angle"]), key=lambda l: (l.baseline, l.bbox[0]))
    open_paragraphs: list[list[Line]] = []
    done: list[list[Line]] = []
    for line in lines:
        rights = [l.bbox[2] for l in lines if abs(l.bbox[0] - line.bbox[0]) < 3 and abs(l.baseline - line.baseline) < 250]
        candidates = [p for p in open_paragraphs if overlap_1d(p[-1].bbox[0], p[-1].bbox[2], line.bbox[0], line.bbox[2]) > 0]
        match = next((p for p in reversed(candidates) if _continues(p, line, max(rights))), None)
        for p in candidates:
            open_paragraphs.remove(p)
            if p is not match:
                done.append(p)
        if match is None:
            match = [line]
        else:
            match.append(line)
        open_paragraphs.append(match)
    return done + open_paragraphs


def paragraph_props(lines: list[Line]) -> dict:
    words = [w for l in lines for w in l.words]
    props = _dominant(words)
    props["text"] = " ".join(l.text for l in lines)
    emphasis = []
    for w in words:
        style = {k: w.style[k] for k in ("font", "bold", "italic", "color") if w.style[k] != props[k]}
        if abs(w.style["size"] - props["size"]) > 0.3:
            style["size"] = w.style["size"]
        if not style:
            continue
        index = words.index(w)
        if emphasis and emphasis[-1]["_end"] == index and emphasis[-1]["style"] == style:
            emphasis[-1]["text"] += (" " if words[index - 1].space_after else "") + w.text
            emphasis[-1]["_end"] = index + 1
        else:
            emphasis.append({"text": w.text, "style": style, "_end": index + 1})
    props["emphasis"] = [{"text": e["text"], "style": e["style"]} for e in emphasis]
    leadings = [b.baseline - a.baseline for a, b in zip(lines, lines[1:])]
    props["line_spacing"] = round(float(np.median(leadings)) / props["size"], 3) if leadings else None
    props["rotation"] = 0.0
    return props


def text_element(eid: int, page: int, lines: list[Line], z: int = 0) -> Element:
    return Element(eid, "text", page, union(l.bbox for l in lines), z, paragraph_props(lines), lines)


def _shape_type(drawing: dict) -> str:
    ops = [i[0] for i in drawing["items"]]
    r = drawing["rect"]
    if min(r.width, r.height) <= 2.5 and max(r.width, r.height) > 4:
        return "line"
    if ops == ["re"]:
        return "rectangle"
    if ops and all(o == "l" for o in ops) and len(ops) in (3, 4) and _axis_aligned(drawing["items"]):
        return "rectangle"
    if "c" in ops:
        straight = sum(o == "l" for o in ops)
        return "rounded rectangle" if straight >= 3 and ops.count("c") == 4 else "ellipse" if not straight and ops.count("c") == 4 else "drawing"
    return "drawing" if len(ops) != 1 else {"l": "line"}.get(ops[0], "drawing")


def _axis_aligned(items) -> bool:
    return all(abs(i[1].x - i[2].x) < 0.1 or abs(i[1].y - i[2].y) < 0.1 for i in items)


def _shape_props(kind: str, d: dict) -> dict:
    fill = hex_color(d.get("fill"))
    stroke = hex_color(d.get("color"))
    opacity = d.get("fill_opacity") if fill else d.get("stroke_opacity")
    dashes = d.get("dashes") or ""
    return {"shape": kind, "fill": fill, "stroke": stroke, "stroke_width": round(d.get("width") or 0.0, 2) if stroke else 0.0,
            "dashes": None if dashes.startswith("[]") or not dashes else dashes, "opacity": round(1.0 if opacity is None else opacity, 2)}


def _group_paths(drawings: list[dict]) -> list[list[dict]]:
    """Connected components of touching paths, for illustrations made of very many paths."""
    parent = list(range(len(drawings)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    order = sorted(range(len(drawings)), key=lambda i: drawings[i]["rect"].y0)
    active: list[int] = []
    for i in order:
        r = tuple(drawings[i]["rect"])
        active = [j for j in active if drawings[j]["rect"].y1 >= r[1] - 1]
        for j in active:
            if touches(r, tuple(drawings[j]["rect"]), 1.0):
                parent[find(i)] = find(j)
        active.append(i)
    groups = defaultdict(list)
    for i, d in enumerate(drawings):
        groups[find(i)].append(d)
    return list(groups.values())


def extract(path: str | Path, only: set[int] | None = None) -> Scene:
    """`only`: the pages to read, when the others are not needed."""
    path = str(path)
    doc = pymupdf.open(path)
    bare = pymupdf.open(path)        # without annotations and fields, whose drawn appearance is not page content
    if doc.needs_pass:
        doc.close()
        raise ValueError("This PDF is password protected. Remove the password and upload it again.")
    elements: list[Element] = []
    notes: list[str] = []

    def add(kind: str, page: int, bbox, z=0, props=None, **kw) -> Element:
        element = Element(len(elements), kind, page, tuple(float(v) for v in bbox), z, props or {}, **kw)
        elements.append(element)
        return element

    meta = doc.metadata or {}
    add("document", 0, (0, 0, 0, 0), props={k: meta.get(k) or "" for k in ("title", "author", "subject", "keywords")})
    sizes = []
    for index, page in enumerate(doc):
        rotation = page.rotation
        page.set_rotation(0)      # measure everything in the unrotated page; rotation is a page property
        w, h = page.rect.width, page.rect.height
        sizes.append((w, h))
        if only is not None and index not in only:
            continue
        page_element = add("page", index, (0, 0, w, h), props={"page_width": round(w, 1), "page_height": round(h, 1),
                                                                "rotation": float(rotation), "background": None})
        if doc.xref_get_key(page.xref, "Annots")[0] != "null":
            bare.xref_set_key(page.xref, "Annots", "null")
        content = bare[index]
        content.set_rotation(0)
        _extract_page(bare, content, page, index, path, page_element, add, notes)
    scene = Scene(path, sizes, elements, notes)
    bare.close()
    doc.close()
    link_flow(scene)
    return scene


CONTENT_TOKEN = re.compile(rb"\((?:\\.|[^\\()]|\([^()]*\))*\)|<<|>>|<[0-9A-Fa-f\s]*>|/[^\s/\[\]()<>{}%]*|[\[\]]|[^\s/\[\]()<>{}%]+")
MAX_CONTENT_BYTES = 8_000_000


def _image_clips(page: pymupdf.Page) -> list[tuple[Box, Box]]:
    """(full box, visible box) of pictures that are cropped by a clipping path in the page content."""
    content = page.read_contents()
    if b" Do" not in content and b"\nDo" not in content or len(content) > MAX_CONTENT_BYTES:
        return []
    content = re.sub(rb"\bBI\b.*?\bEI\b", b" ", content, flags=re.S)
    to_page = page.transformation_matrix
    ctm, clip, stack, args, points, pending = pymupdf.Matrix(1, 1), None, [], [], [], False
    found = []

    def numbers(n: int) -> list[float]:
        return [float(v) for v in args[-n:]]

    for token in CONTENT_TOKEN.findall(content):
        if token[:1] in b"0123456789+-.":
            args.append(token)
            continue
        try:
            if token == b"q":
                stack.append((ctm, clip))
            elif token == b"Q" and stack:
                ctm, clip = stack.pop()
            elif token == b"cm":
                ctm = pymupdf.Matrix(*numbers(6)) * ctm
            elif token == b"re":
                x, y, w, h = numbers(4)
                points += [pymupdf.Point(*p) * ctm for p in ((x, y), (x + w, y), (x, y + h), (x + w, y + h))]
            elif token in (b"m", b"l"):
                points.append(pymupdf.Point(*numbers(2)) * ctm)
            elif token in (b"c", b"v", b"y"):
                values = numbers(6 if token == b"c" else 4)
                points += [pymupdf.Point(*values[i:i + 2]) * ctm for i in range(0, len(values), 2)]
            elif token in (b"W", b"W*"):
                pending = True
            elif token in (b"n", b"f", b"F", b"f*", b"S", b"s", b"B", b"B*", b"b", b"b*"):
                if pending and points:
                    corners = [p * to_page for p in points]
                    box = min(p.x for p in corners), min(p.y for p in corners), max(p.x for p in corners), max(p.y for p in corners)
                    clip = box if clip is None else (max(clip[0], box[0]), max(clip[1], box[1]), min(clip[2], box[2]), min(clip[3], box[3]))
                points, pending = [], False
            elif token == b"Do" and clip:
                r = pymupdf.Rect(0, 0, 1, 1) * ctm * to_page
                found.append((tuple(r), clip))
        except (ValueError, TypeError):
            pass                     # malformed operand: that operator is skipped, as PDF viewers do
        args = [token] if token[:1] == b"/" else []
    return found


def _extract_page(doc, page, live_page, index, path, page_element, add, notes) -> None:
    w, h = page_element.bbox[2:]
    page_box = (0, 0, w, h)
    seq = {(round(c[2][0], 1), round(c[2][1], 1)): t["seqno"] for t in page.get_texttrace() for c in t["chars"]}

    drawings = [d for d in page.get_drawings() if d["items"] and d["type"] in ("f", "s", "fs")
                and touches(tuple(d["rect"]), page_box) and (d.get("fill") is not None or d.get("color") is not None)]
    kept = []
    for d in drawings:
        clipped = (max(0, d["rect"].x0), max(0, d["rect"].y0), min(w, d["rect"].x1), min(h, d["rect"].y1))
        if d.get("fill") is not None and _shape_type(d) == "rectangle" and area(clipped) >= PAGE_COVER_SHARE * w * h:
            page_element.props["background"] = hex_color(d["fill"])
            page_element.raw["background_drawn"] = True
        else:
            kept.append(d)
    if page_element.props["background"] == "#ffffff":
        page_element.props["background"] = None
    if len(kept) > MAX_SHAPES_PER_PAGE:
        for group in _group_paths(kept):
            box = union(tuple(d["rect"]) for d in group)
            if len(group) == 1:
                add("shape", index, box, group[0]["seqno"], _shape_props(_shape_type(group[0]), group[0]), raw={"drawings": group})
            else:
                biggest = max(group, key=lambda d: abs(d["rect"].width * d["rect"].height))
                add("shape", index, box, min(d["seqno"] for d in group), _shape_props("illustration", biggest), raw={"drawings": group})
    else:
        for d in kept:
            add("shape", index, tuple(d["rect"]), d["seqno"], _shape_props(_shape_type(d), d), raw={"drawings": [d]})

    image_seq = [(i, tuple(b)) for i, (t, b) in enumerate(page.get_bboxlog()) if t == "fill-image"]
    clips = _image_clips(page)
    for info in page.get_image_info(hashes=True, xrefs=True):
        box = tuple(info["bbox"])
        if not touches(box, page_box) or area(box) < 1:
            continue
        full, visible = box, None
        clip = next((c for whole, c in clips if all(abs(p - q) < 1.0 for p, q in zip(whole, box))), None)
        a, b, _, _ = info["transform"][:4]
        z = next((i for i, bb in image_seq if all(abs(p - q) < 1.5 for p, q in zip(bb, box))), 0)
        props = {"rotation": round(float(np.degrees(np.arctan2(b, a))), 1) % 360}
        if clip and props["rotation"] == 0 and a > 0:
            shown = max(box[0], clip[0]), max(box[1], clip[1]), min(box[2], clip[2]), min(box[3], clip[3])
            if shown[2] - shown[0] < 1 or shown[3] - shown[1] < 1:
                continue             # completely hidden
            if area(shown) < 0.985 * area(box):
                w0, h0 = box[2] - box[0], box[3] - box[1]
                visible = ((shown[0] - box[0]) / w0, (shown[1] - box[1]) / h0, (shown[2] - box[0]) / w0, (shown[3] - box[1]) / h0)
                box = shown
        if info["xref"]:
            props["pixels"] = ImageRef(path, info["xref"], info["digest"].hex(), (info["width"], info["height"]), visible)
        add("image", index, box, z, props, raw={"xref": info["xref"], "transform": tuple(info["transform"]), "full": full})

    items = _raw_lines(page)
    for lines in _paragraphs(items):
        first = lines[0].words[0]
        z = seq.get((round(first.x, 1), round(first.baseline, 1)), 10 ** 6)
        e = text_element(0, index, lines, z)
        add("text", index, e.bbox, z, e.props, lines=lines)
    for item in items:
        if item["angle"]:
            e = text_element(0, index, [item["line"]])
            e.props["rotation"] = item["angle"]
            add("text", index, item["line"].bbox, 10 ** 6, e.props, lines=[item["line"]])

    for link in live_page.get_links():
        target = link.get("uri") or (f"page {link['page'] + 1}" if link.get("page", -1) >= 0 else link.get("file") or link.get("nameddest") or "?")
        add("link", index, tuple(link["from"]), 10 ** 7, {"target": str(target)}, raw={"xref": link["xref"], "page": link.get("page")})
    for widget in live_page.widgets():
        kind = widget.field_type_string
        style = text_style(live_page.parent, widget.xref) if kind == "Text" else {}
        extra = {"font": style["font"], "align": ALIGNMENTS[min(style["align"], 2)], "limit": style["limit"]} if style else {}
        if kind == "Button":
            extra = {"hover": None, "pressed": None} | read_looks(live_page.parent, widget.xref)
        add("field", index, tuple(widget.rect), 10 ** 7, {
            "field_type": kind, "fill": hex_color(widget.fill_color), "stroke": hex_color(widget.border_color),
            "color": hex_color(widget.text_color), "size": round(widget.text_fontsize or 0, 1), "stroke_width": round(widget.border_width or 0, 1), **extra,
        }, raw={"xref": widget.xref, "name": widget.field_name})
    for annot in live_page.annots():
        if annot.type[1] in ("Widget", "Link", "Popup"):
            continue
        colors = annot.colors or {}
        add("annotation", index, tuple(annot.rect), 10 ** 7, {
            "subtype": annot.type[1], "stroke": hex_color(colors.get("stroke")), "fill": hex_color(colors.get("fill")),
            "comment": (annot.info or {}).get("content", ""), "opacity": round(annot.opacity if annot.opacity >= 0 else 1.0, 2)},
            raw={"xref": annot.xref, "quads": _marked_lines(annot)})
    if not items and any(True for _ in image_seq):
        notes.append(f"Page {index + 1} has pictures but no readable text (probably a scan). Its text cannot be learned from or restyled.")
    if any(t == "fill-shade" for t, _ in page.get_bboxlog()):
        notes.append(f"Page {index + 1} contains colour gradients. They are kept as they are but cannot be compared or changed individually.")


def _marked_lines(annot: pymupdf.Annot) -> list[Box]:
    """One rectangle per marked line; a highlight over two lines covers less than the rectangle around it."""
    points = annot.vertices if annot.type[1] in ("Highlight", "Underline", "StrikeOut", "Squiggly") else None
    return [tuple(pymupdf.Quad(points[i:i + 4]).rect) for i in range(0, len(points) - 3, 4)] if points else []


def link_flow(scene: Scene) -> None:
    """Position properties, enclosing shapes, alignment and the element directly above each element."""
    columns = _text_columns(scene)
    for page, (w, h) in enumerate(scene.page_sizes):
        content = scene.on_page(page, "text", "image", "shape")
        texts = [e for e in content if e.kind == "text" and not e.props["rotation"]]
        column = columns[page]
        page_element = next((e for e in scene.elements if e.kind == "page" and e.page == page), None)
        if page_element is None:
            continue                                    # a page made from another one, handled separately
        page_element.props["margin_left"] = round(column[0], 1) if texts else None
        page_element.props["margin_right"] = round(w - column[1], 1) if texts else None
        shapes = [e for e in content if e.kind == "shape"]
        for e in content:
            holders = [s for s in shapes if s is not e and contains(s.bbox, e.bbox) and area(s.bbox) > area(e.bbox) * 1.05
                       and s.props["shape"] != "line"]
            e.container = min(holders, key=lambda s: area(s.bbox)).id if holders else None
        for e in scene.on_page(page):
            if e.kind in ("page", "document"):
                continue
            e.props["left"] = round(e.bbox[0], 1)
            e.props["right_inset"] = round(w - e.bbox[2], 1)
            e.props["top"] = round(e.bbox[1], 1)
            if e.kind != "text":
                e.props["width"], e.props["height"] = round(e.width, 1), round(e.height, 1)
        for e in content:
            holder = scene.by_id.get(e.container)
            frame = (holder.bbox[0], holder.bbox[2]) if holder else (0.0, w)
            e.props["align"] = _alignment(e, frame, column if not holder else None)
        # The flow leaves out shapes that enclose the element, and decorations lying on top of other content.
        ordered = sorted(content, key=lambda e: (e.bbox[1], e.bbox[0]))
        for e in ordered:
            above = [o for o in ordered if o is not e and o.id != e.container and o.bbox[3] <= e.bbox[1] + 2.0 and o.bbox[1] < e.bbox[1]
                     and overlap_1d(o.bbox[0], o.bbox[2], e.bbox[0], e.bbox[2]) > -1
                     and (o.container is None or o.container == e.container)]
            pred = max(above, key=lambda o: (round(o.bbox[3], 1), o.kind == "text"), default=None)
            e.pred = pred.id if pred else None
            e.props["space_before"] = round(e.bbox[1] - pred.bbox[3], 1) if pred else None
            e.props["page_start"] = None if pred or e.container is not None else e.props["top"]


def _text_columns(scene: Scene) -> list[tuple[float, float]]:
    """Left and right edge of the text area of every page.

    Ragged text does not show its right edge, but every wrapped line narrows it down: the edge lies beyond the line's
    end and before the point where the next word would have fitted. Pages that agree are measured together.
    """
    result, intervals = [], []
    for page, (w, _) in enumerate(scene.page_sizes):
        texts = [e for e in scene.on_page(page, "text") if not e.props["rotation"]]
        # Weighted by lines, so that body text outvotes captions; the leftmost wins a tie.
        lefts = Counter()
        for e in texts:
            lefts[round(e.bbox[0])] += len(e.lines)
        left = min(lefts, key=lambda x: (-lefts[x], x)) if lefts else 0.1 * w
        column = [e for e in texts if abs(e.bbox[0] - left) < 3 and len(e.lines) > 1]
        low = max((l.bbox[2] for e in column for l in e.lines), default=0.0)
        high = min((a.bbox[2] + b.words[0].x1 - b.words[0].x + 0.2 * e.props["size"] for e in column for a, b in zip(e.lines, e.lines[1:])), default=w)
        edges = [e.bbox[2] for e in scene.on_page(page, "shape", "image")]
        intervals.append((low, max(low, high), edges, left, max((e.bbox[2] for e in texts), default=w - left)))
    for page, (w, _) in enumerate(scene.page_sizes):
        low, high, edges, left, widest = intervals[page]
        for other, (l, h, more, other_left, _) in enumerate(intervals):
            if scene.page_sizes[other][0] == w and abs(other_left - left) < 3 and l <= high and h >= low:
                low, high, edges = max(low, l), min(high, h), edges + more
        if not low:
            result.append((left, max(widest, w - left) if widest < w - left + 1 else widest))
            continue
        fitting = [x for x in [w - left, *edges] if low - 0.5 <= x <= high + 0.5]
        result.append((left, fitting[0] if fitting else low))
    return result


def _alignment(e: Element, frame: tuple[float, float], column) -> str:
    left, right = e.bbox[0], e.bbox[2]
    if e.kind == "text" and len(e.lines) > 1:
        ls, rs = [l.bbox[0] for l in e.lines], [l.bbox[2] for l in e.lines]
        if max(ls) - min(ls) < 1.5:
            justified = len(rs) > 2 and max(rs[:-1]) - min(rs[:-1]) < 1.0
            return "justified" if justified else "left"
        if max(rs) - min(rs) < 1.5:
            return "right"
        centres = [(a + b) / 2 for a, b in zip(ls, rs)]
        return "center" if max(centres) - min(centres) < 2 else "left"
    if column and abs(left - column[0]) < 2:
        return "left"
    if abs((left + right) / 2 - sum(frame) / 2) < 2 and right - left < 0.95 * (frame[1] - frame[0]):
        return "center"
    if column and abs(right - column[1]) < 1.5 and left > column[0] + 0.3 * (column[1] - column[0]):
        return "right"
    return "left"

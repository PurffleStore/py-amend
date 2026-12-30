"""What can be observed about a PDF element, and how two observed values are compared.

This is a vocabulary, not a list of edits to look for. Every property of every matched element goes through the same
comparison; the only per-property knowledge is its unit, its measuring tolerance and which explanation to prefer when
the evidence is equally good for several. A property missing from this table is still compared, by its value type.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class PropertySpec:
    label: str
    type: str                    # number | color | category | bool | text | image | runs
    tolerance: float = 0.0
    prefer: str = "absolute"     # with equal evidence: "absolute" -> new value, "scale" -> ratio, "offset" -> difference
    unit: str = ""


REGISTRY: dict[str, PropertySpec] = {
    "present": PropertySpec("Presence", "bool"),
    # text
    "text": PropertySpec("Wording", "text"),
    "font": PropertySpec("Font family", "category"),
    "size": PropertySpec("Font size", "number", 0.2, unit="pt"),
    "bold": PropertySpec("Bold", "bool"),
    "italic": PropertySpec("Italic", "bool"),
    "color": PropertySpec("Text colour", "color"),
    "emphasis": PropertySpec("Styling of individual words", "runs"),
    "line_spacing": PropertySpec("Line spacing", "number", 0.06, unit="x"),
    # any element
    "align": PropertySpec("Alignment", "category"),
    "opacity": PropertySpec("Opacity", "number", 0.02),
    "rotation": PropertySpec("Rotation", "number", 0.6, "offset", "°"),
    "left": PropertySpec("Left position", "number", 1.0, "offset", "pt"),
    "right_inset": PropertySpec("Distance from the right page edge", "number", 1.0, "absolute", "pt"),
    "top": PropertySpec("Vertical position", "number", 1.0, "offset", "pt"),
    "page_start": PropertySpec("Distance from the top of the page", "number", 1.0, "offset", "pt"),
    "space_before": PropertySpec("Space above", "number", 1.0, "absolute", "pt"),
    "width": PropertySpec("Width", "number", 1.0, "scale", "pt"),
    "height": PropertySpec("Height", "number", 1.0, "scale", "pt"),
    # images
    "pixels": PropertySpec("Picture content", "image"),
    # shapes
    "shape": PropertySpec("Shape type", "category"),
    "fill": PropertySpec("Fill colour", "color"),
    "stroke": PropertySpec("Border colour", "color"),
    "stroke_width": PropertySpec("Border thickness", "number", 0.1, unit="pt"),
    "dashes": PropertySpec("Border dash pattern", "category"),
    # pages
    "page_width": PropertySpec("Page width", "number", 0.6, unit="pt"),
    "page_height": PropertySpec("Page height", "number", 0.6, unit="pt"),
    # Text rarely reaches the right margin exactly, so the measurement is only good to about a word.
    "margin_left": PropertySpec("Left margin", "number", 1.0, "offset", "pt"),
    "margin_right": PropertySpec("Right margin", "number", 14.0, "offset", "pt"),
    "background": PropertySpec("Page background colour", "color"),
    # interactive objects and document
    "target": PropertySpec("Link target", "category"),
    "field_type": PropertySpec("Field type", "category"),
    "limit": PropertySpec("Most letters allowed", "number", 0.1),
    "hover": PropertySpec("Look when the mouse is over it", "category"),
    "pressed": PropertySpec("Look while it is pressed", "category"),
    "subtype": PropertySpec("Annotation type", "category"),
    "title": PropertySpec("Document title", "text"),
    "author": PropertySpec("Document author", "text"),
    "subject": PropertySpec("Document subject", "text"),
    "keywords": PropertySpec("Document keywords", "text"),
}


def spec_of(name: str, value=None) -> PropertySpec:
    if name in REGISTRY:
        return REGISTRY[name]
    label = name.replace("_", " ").capitalize()
    if isinstance(value, bool):
        return PropertySpec(label, "bool")
    if isinstance(value, (int, float)):
        return PropertySpec(label, "number", 0.5)
    return PropertySpec(label, "category")


def same(name: str, a, b) -> bool:
    if a is None or b is None:
        return a is b
    spec = spec_of(name, a)
    if spec.type == "number":
        return abs(a - b) <= spec.tolerance
    if spec.type == "color":
        return color_distance(a, b) <= 6
    if spec.type == "image":
        return a.looks_like(b)
    if spec.type == "text":
        return " ".join(a.split()) == " ".join(b.split())
    return a == b


def rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def color_distance(a: str | None, b: str | None) -> float:
    if a is None or b is None:
        return 0.0 if a == b else 442.0
    return sum((x - y) ** 2 for x, y in zip(rgb(a), rgb(b))) ** 0.5


def hex_color(value) -> str | None:
    """'#rrggbb' from the forms PyMuPDF uses (sRGB integer, grey/RGB/CMYK tuple)."""
    if value is None:
        return None
    if isinstance(value, int):
        return f"#{value & 0xFFFFFF:06x}"
    parts = tuple(value)
    if not parts:
        return None
    if len(parts) == 1:
        parts *= 3
    elif len(parts) == 4:
        c, m, y, k = parts
        parts = tuple((1 - v) * (1 - k) for v in (c, m, y))
    return "#" + "".join(f"{round(max(0.0, min(1.0, v)) * 255):02x}" for v in parts[:3])


def show(name: str, value) -> str:
    """A value as a person would read it."""
    if value is None:
        return "none"
    spec = spec_of(name, value)
    if spec.type == "bool":
        return "yes" if value else "no"
    if spec.type == "number":
        return f"{value:.2f}".rstrip("0").rstrip(".") + (f" {spec.unit}" if spec.unit and spec.unit not in "x°" else spec.unit)
    if spec.type == "runs":
        return "; ".join(f"“{r['text']}” " + ", ".join(f"{spec_of(k).label.lower()} {show(k, v)}" for k, v in r["style"].items())
                         for r in value) or "none"
    if spec.type == "image":
        return value.describe()
    return str(value) if str(value) else "(empty)"

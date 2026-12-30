"""The document as the learner sees it: elements with plain property values. No PDF library is needed here."""
from dataclasses import dataclass, field

Box = tuple[float, float, float, float]


@dataclass
class Word:
    text: str
    x: float
    x1: float
    baseline: float
    style: dict                  # font, size, bold, italic, color, opacity
    space_after: bool = True


@dataclass
class Line:
    words: list[Word]
    bbox: Box
    baseline: float

    @property
    def text(self) -> str:
        return "".join(w.text + (" " if w.space_after else "") for w in self.words).strip()


@dataclass
class Element:
    id: int
    kind: str                    # text | image | shape | link | field | annotation | page | document
    page: int
    bbox: Box
    z: int = 0
    props: dict = field(default_factory=dict)
    lines: list[Line] = field(default_factory=list)
    raw: dict = field(default_factory=dict)      # what the executor needs to redraw it
    pred: int | None = None                       # element directly above in the flow
    container: int | None = None                  # shape that visually encloses it

    @property
    def text(self) -> str:
        return self.props.get("text", "")

    @property
    def width(self) -> float:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]

    def label(self) -> str:
        if self.kind == "text":
            return f"“{self.text[:70]}{'…' if len(self.text) > 70 else ''}”"
        if self.kind == "image":
            return f"Picture ({self.width:.0f} × {self.height:.0f} pt)"
        if self.kind == "shape":
            return f"{str(self.props.get('shape', 'shape')).capitalize()} ({self.width:.0f} × {self.height:.0f} pt)"
        if self.kind == "page":
            return f"Page {self.page + 1}"
        if self.kind == "document":
            return "Document"
        if self.kind == "field" and self.props.get("field_type") == "Text":
            p = self.props
            size = f"{p['size']:g} pt" if p.get("size") else "automatic size"
            looks = [f"{p.get('font', '')} {size}".strip(), f"text {p.get('color') or '#000000'}"]
            looks += [f"{label} {p[key]}" for key, label in (("fill", "background"), ("stroke", "border")) if p.get(key)]
            looks += [f"at most {p['limit']} letter{'s' if p['limit'] > 1 else ''}"] if p.get("limit") else []
            return f"Text box ({self.width:.0f} × {self.height:.0f} pt, {', '.join(looks)})"
        return f"{self.kind.capitalize()} ({self.props.get('target') or self.props.get('field_type') or self.props.get('subtype') or ''})"


@dataclass
class Scene:
    path: str
    page_sizes: list[tuple[float, float]]
    elements: list[Element]
    notes: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.by_id = {e.id: e for e in self.elements}

    def on_page(self, page: int, *kinds: str) -> list[Element]:
        return [e for e in self.elements if e.page == page and (not kinds or e.kind in kinds)]

    def of_kind(self, *kinds: str) -> list[Element]:
        return [e for e in self.elements if e.kind in kinds]


def area(b: Box) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def union(boxes) -> Box:
    boxes = list(boxes)
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def touches(a: Box, b: Box, margin: float = 0.0) -> bool:
    return a[0] - margin <= b[2] and b[0] - margin <= a[2] and a[1] - margin <= b[3] and b[1] - margin <= a[3]


def contains(outer: Box, inner: Box, margin: float = 1.5) -> bool:
    return (outer[0] - margin <= inner[0] and outer[1] - margin <= inner[1]
            and outer[2] + margin >= inner[2] and outer[3] + margin >= inner[3])


def overlap_1d(a0: float, a1: float, b0: float, b1: float) -> float:
    return min(a1, b1) - max(a0, b0)


def same_row(a: Box, b: Box, share: float = 0.6) -> bool:
    inter = overlap_1d(a[1], a[3], b[1], b[3])
    return inter > share * max(a[3] - a[1], b[3] - b[1], 0.1)

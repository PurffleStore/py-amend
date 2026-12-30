"""Where everything goes after a change: line breaking inside paragraphs and vertical flow on the page."""
import re
from dataclasses import dataclass, field

from engine.fonts import FontBook, FontHandle
from engine.scene import Box, Element, Scene, Word, contains, overlap_1d, same_row, touches, union

FIT_SLACK = 1.0
BLOCK_JOIN = 1.0


@dataclass
class Glyphs:
    """One word ready to be drawn, relative to the left edge and first baseline of its element."""
    text: str
    dx: float
    dy: float
    style: dict
    font: FontHandle
    tracking: float = 0.0


@dataclass
class Placed:
    element: Element
    box: Box
    props: dict
    glyphs: list[Glyphs] = field(default_factory=list)
    baseline: float = 0.0
    sheet: int = 0               # 0 = the original page, 1.. = continuation pages


def set_text(e: Element, target: dict, fonts: FontBook, limit: float, rewrap: bool = False) -> tuple[list[Glyphs], float, float, float]:
    """(glyphs, width, height, ascent) of a text element with its new properties, wrapped at `limit` points."""
    old = e.props
    words = _restyled_words(e, target)
    reflow = any(target.get(k) != old.get(k) for k in ("size", "font", "bold", "italic", "text", "line_spacing", "emphasis"))
    reflow = reflow or (len(e.lines) > 1 and (rewrap or e.width > limit + FIT_SLACK))
    size = target["size"]
    if not reflow:
        x0, first = e.bbox[0], e.lines[0].baseline
        glyphs = []
        for w, style in words:
            font = fonts.resolve(getattr(w, "basefont", None), style, w.text, True)
            glyphs.append(Glyphs(w.text, w.x - x0, w.baseline - first, style, font, _tracking(w, font)))
        return glyphs, e.width, e.height, first - e.bbox[1]
    items = []
    for w, style in words:
        same_face = all(style[k] == w.style[k] for k in ("font", "bold", "italic"))
        font = fonts.resolve(getattr(w, "basefont", None), style, w.text, same_face)
        tracking = _tracking(w, font) * style["size"] / w.style["size"] if same_face and w.x1 > w.x else 0.0
        width = font.measure(w.text) * style["size"] + tracking * len(w.text)
        space = max(0.2, min(0.35, font.measure(" ") if font.encode(" ") else 0.27)) * style["size"] if w.space_after else 0.0
        items.append((w.text, style, font, tracking, width, space))
    lines: list[list] = [[]]
    x = 0.0
    for item in items:
        if lines[-1] and x + item[4] > limit + FIT_SLACK and lines[-1][-1][5] > 0:
            lines.append([])
            x = 0.0
        lines[-1].append(item)
        x += item[4] + item[5]
    pitch = size * (target.get("line_spacing") or old.get("line_spacing") or 1.3)
    widths = [sum(i[4] + i[5] for i in line) - line[-1][5] for line in lines]
    total = limit if target.get("align") == "justified" and len(lines) > 1 else max(widths)
    glyphs = []
    for n, (line, width) in enumerate(zip(lines, widths)):
        x = {"center": (total - width) / 2, "right": total - width}.get(target.get("align"), 0.0)
        gaps = sum(i[5] > 0 for i in line[:-1])
        extra = (total - width) / gaps if target.get("align") == "justified" and n < len(lines) - 1 and gaps else 0.0
        for text, style, font, tracking, w, space in line:
            glyphs.append(Glyphs(text, x, n * pitch, style, font, tracking))
            x += w + space + (extra if space else 0.0)
    tallest = max(i[1]["size"] for i in lines[0])
    height = 0.8 * tallest + (len(lines) - 1) * pitch + 0.22 * max(i[1]["size"] for i in lines[-1])
    return glyphs, total, height, 0.8 * tallest


def _tracking(w: Word, font: FontHandle) -> float:
    """Letter spacing used by the original, so that rewritten words keep their width."""
    if len(w.text) < 2 or w.x1 <= w.x:
        return 0.0
    extra = (w.x1 - w.x - font.measure(w.text) * w.style["size"]) / len(w.text)
    return extra if abs(extra) < 0.15 * w.style["size"] else 0.0


def _restyled_words(e: Element, target: dict) -> list[tuple[Word, dict]]:
    old = e.props
    words = [w for l in e.lines for w in l.words]
    for line in e.lines[:-1]:
        last = line.words[-1]
        last.space_after = not re.search(r"\w[-\u00ad]$", last.text)
    result = []
    new_text = target["text"]
    if new_text != old["text"]:
        fresh = new_text.split()
        whole = "".join(w.text + (" " if w.space_after else "") for w in words).split()
        if [len(x) for x in fresh] == [len(x) for x in whole] and new_text.casefold() == old["text"].casefold():
            letters = iter("".join(fresh))
            changed = []
            for w in words:                       # only the case changed: every word keeps its own styling
                copy = Word("".join(next(letters) for _ in w.text), w.x, w.x, w.baseline, w.style, w.space_after)
                copy.basefont = getattr(w, "basefont", None)
                changed.append(copy)
            words = changed
        else:
            by_text = {w.text: w for w in words}
            base = {k: old[k] for k in ("font", "size", "bold", "italic", "color", "opacity")}
            dominant = next((w for w in words if all(w.style[k] == base[k] for k in base)), words[0])
            changed = []
            for t in fresh:
                source = by_text.get(t, dominant)
                copy = Word(t, 0.0, 0.0, 0.0, source.style, True)
                copy.basefont = getattr(source, "basefont", None)
                changed.append(copy)
            words = changed
    runs_before = {r["text"] for r in old.get("emphasis") or []}
    keep_emphasis = bool(target.get("emphasis")) or not old.get("emphasis")
    for w in words:
        style = {}
        for k in ("font", "size", "bold", "italic", "color", "opacity"):
            own = w.style[k]
            if k == "size":
                style[k] = target[k] if abs(own - old[k]) <= 0.3 or not keep_emphasis else round(own * target[k] / old[k], 2)
            else:
                style[k] = target[k] if own == old[k] or not keep_emphasis else own
        result.append((w, style))
    for run in target.get("emphasis") or []:
        if run["text"] in runs_before:
            continue
        wanted = run["text"].split()
        for i in range(len(result) - len(wanted) + 1):
            piece = [result[i + k][0].text.strip("“”\"'()[]") for k in range(len(wanted))]
            if [p.rstrip(".,;:!?") for p in piece] == [x.rstrip(".,;:!?") for x in wanted]:
                for k in range(len(wanted)):
                    result[i + k] = (result[i + k][0], result[i + k][1] | run["style"])
                break
    return result


# ---------------------------------------------------------------------------
# Vertical flow
# ---------------------------------------------------------------------------

@dataclass
class Flow:
    """Vertical positions on one page. `push` lets inserted objects make room for themselves."""
    scene: Scene
    page: int
    moves: bool                  # content below follows when something grows
    fixed: set[int]              # elements that keep their place regardless
    placed: dict[int, Placed] = field(default_factory=dict)

    def run(self, sized: dict[int, Placed], removed: set[int], tops: dict[int, float], gaps: dict[int, float], inserted: dict[int, list]) -> None:
        scene = self.scene
        content = [e for e in scene.on_page(self.page, "text", "image") if e.id in sized or e.id in removed]
        content += [e for e in scene.on_page(self.page, "shape") if (e.id in sized or e.id in removed) and not self._is_frame(e)]
        content.sort(key=lambda e: (e.bbox[1], e.bbox[0]))
        rows: list[list[Element]] = []
        for e in content:
            row = next((r for r in rows[-3:] if any(same_row(e.bbox, o.bbox) for o in r)), None)
            row.append(e) if row else rows.append([e])
        floor: list[tuple[float, float, float, float]] = []      # (x0, x1, new bottom, gap to keep below)
        self._bottom: dict[int, float] = {}
        for row in rows:
            shifts = {}
            for e in row:
                if e.id in removed:
                    continue
                shifts[e.id] = self._shift(e, sized[e.id], removed, tops, gaps, floor)
            joint = [s for i, s in shifts.items() if i not in tops]
            for e in row:
                if e.id in removed:
                    pred = scene.by_id.get(e.pred)
                    base = self._bottom.get(pred.id, pred.bbox[3]) if pred else e.bbox[1]
                    # What follows a removed element takes over its place when content moves, else nothing changes.
                    self._bottom[e.id] = base if self.moves and pred else e.bbox[3]
                    continue
                shift = shifts[e.id] if e.id in tops or e.id in self.fixed else max(joint)
                box = sized[e.id].box
                height = box[3] - box[1]
                top = box[1] + shift
                sized[e.id].box = (box[0], top, box[2], top + height)
                self.placed[e.id] = sized[e.id]
                self._bottom[e.id] = top + height
                for group in inserted.get(e.id, []):
                    group.place_below(sized[e.id].box)
                    if group.gap_after is not None:
                        floor.append((group.box[0], group.box[2], group.box[3], group.gap_after))

    def _is_frame(self, e: Element) -> bool:
        """Shapes that surround or decorate other content follow that content instead of flowing themselves."""
        near = [o for o in self.scene.on_page(self.page, "text", "image", "shape") if o is not e and touches(e.bbox, o.bbox, 3.0)]
        return bool(near)

    def _shift(self, e: Element, item: Placed, removed, tops, gaps, floor) -> float:
        pred = self.scene.by_id.get(e.pred)
        if pred is not None and pred.id not in self._bottom:
            self._bottom_of_frame(pred)
        if e.id in tops:
            shift = tops[e.id] - (e.bbox[1] if not self.moves else item.box[1])
        elif e.id in self.fixed or (not self.moves and e.id not in gaps):
            shift = 0.0
            new_bottom = self._bottom.get(pred.id) if pred and pred.id not in removed else None
            if new_bottom is not None and item.box[1] < new_bottom - 0.5 and e.bbox[1] >= pred.bbox[3] - 0.5 and e.id not in self.fixed:
                shift = new_bottom + min(2.0, max(0.0, e.bbox[1] - pred.bbox[3])) - item.box[1]     # never overlap
        elif pred is None or pred.id not in self._bottom:
            shift = e.bbox[1] - item.box[1]      # the first element keeps its upper edge
        else:
            gap = gaps.get(e.id, e.bbox[1] - pred.bbox[3])
            holder = self.scene.by_id.get(e.container)
            if holder is not None and holder.id in gaps:             # the box around it was given another distance
                gap += gaps[holder.id] - (holder.props["space_before"] or 0.0)
            if pred.id in removed:
                gap = max(gap, pred.props.get("space_before") or 0.0)
            shift = self._bottom[pred.id] + gap - item.box[1]
        if e.id in self.fixed or e.id in tops:
            return shift
        for x0, x1, bottom, gap in floor:
            if overlap_1d(x0, x1, e.bbox[0], e.bbox[2]) > 0 and item.box[1] + shift < bottom + gap:
                shift = bottom + gap - item.box[1]
        return shift

    def _bottom_of_frame(self, frame: Element) -> None:
        """Boxes and rules are placed after their content; until then their lower edge follows from that content."""
        inside = [p for p in self.placed.values() if contains(frame.bbox, p.element.bbox, 3.0)]
        if not inside:
            inside = [p for p in self.placed.values() if touches(frame.bbox, p.element.bbox, 12.0)]
        if inside:
            last = max(inside, key=lambda p: p.element.bbox[3])
            self._bottom[frame.id] = frame.bbox[3] + last.box[3] - last.element.bbox[3]

    def carry_frames(self, frames: list[Element], sized: dict[int, Placed], tops: dict[int, float]) -> None:
        """Boxes, underlines and table rules: each edge moves with the content nearest to it."""
        anchors = [p for p in self.placed.values() if p.element.kind != "shape" or p.element.id not in {f.id for f in frames}]
        for group in _connected(frames):
            box = union(f.bbox for f in group)
            inside = [p for p in anchors if contains(box, p.element.bbox, 3.0)]
            if not inside:
                near = [p for p in anchors if touches(box, p.element.bbox, 12.0) and p.element.id not in self.fixed]
                near.sort(key=lambda p: min(abs(p.element.bbox[3] - box[1]), abs(p.element.bbox[1] - box[3]),
                                            abs((p.element.bbox[1] + p.element.bbox[3] - box[1] - box[3]) / 2)))
                if not near:
                    continue
                e, new = near[0].element, near[0].box
                delta = (new[3] - e.bbox[3]) if box[1] >= e.bbox[3] - 3 else (new[1] - e.bbox[1])
                grown = (new[2] - new[0]) / e.width if e.kind == "text" and e.width and abs(box[2] - box[0] - e.width) < 3 and box[3] - box[1] < 3 else 1.0
                for f in group:
                    x0, y0, x1, y1 = f.bbox
                    sized[f.id].box = (x0 + new[0] - e.bbox[0], y0 + delta, x0 + new[0] - e.bbox[0] + (x1 - x0) * grown, y1 + delta)
                continue
            for f in group:
                if f.id in tops:
                    continue
                sized[f.id].box = (f.bbox[0], _edge(f.bbox[1], inside, box), f.bbox[2], _edge(f.bbox[3], inside, box))
        for f in frames:
            self.placed[f.id] = sized[f.id]


def _edge(y: float, inside: list[Placed], box: Box) -> float:
    """New position of a horizontal edge, moving with the closest top or bottom of the enclosed content."""
    options = []
    for p in inside:
        old, new = p.element.bbox, p.box
        if y <= old[1] + 1:
            options.append((old[1] - y, y + new[1] - old[1]))
        elif y >= old[3] - 1:
            options.append((y - old[3], y + new[3] - old[3]))
        else:
            options.append((0.0, y + new[1] - old[1]))
    nearest = min(o[0] for o in options)
    values = [v for d, v in options if d <= nearest + 1.5]
    return max(values) if y > (box[1] + box[3]) / 2 else min(values)


def _connected(items: list[Element]) -> list[list[Element]]:
    groups: list[list[Element]] = []
    for e in items:
        linked = [g for g in groups if any(touches(e.bbox, o.bbox, BLOCK_JOIN) for o in g)]
        for g in linked:
            groups.remove(g)
        groups.append([o for g in linked for o in g] + [e])
    return groups

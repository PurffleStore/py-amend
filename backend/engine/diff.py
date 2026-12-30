"""Every difference between two matched scenes, found by one generic comparison of property values."""
from dataclasses import dataclass, field

import cv2
import numpy as np
import pymupdf

from engine.match import Matching
from engine.properties import same, show, spec_of
from engine.scene import Box, Element, Scene, touches, union

PLACEMENT = ("left", "right_inset", "top", "page_start", "space_before", "width", "height")
RESIDUAL_DPI = 72
RESIDUAL_LEVEL = 60          # grey-level difference that counts as visible
RESIDUAL_MIN_PIXELS = 50


@dataclass
class Change:
    id: int
    action: str                  # modified | added | removed | visual | derived
    prop: str
    before: object
    after: object
    original: int | None         # element ids
    processed: int | None
    page: int | None             # original page (None: only in the processed PDF)
    processed_page: int | None
    before_box: Box | None
    after_box: Box | None
    label: str
    kind: str
    consequence: str = ""        # why this follows from other changes, when it does
    status: str = "found"        # learned | consequence | not_learned
    reason: str = ""
    group: int | None = None     # changes that belong together (parts of one added object)

    def as_dict(self) -> dict:
        if self.action == "derived":
            title = "Page placed on a larger page" if self.prop == "canvas" else "New page made from a part of this page"
            return {"id": self.id, "action": "modified", "property": self.prop, "title": title, "what": self.label, "kind": "page" if self.prop == "canvas" else "part",
                    "before": self.before, "after": self.after, "is_color": False, "page": self.page, "processed_page": self.processed_page,
                    "before_box": self.before_box, "after_box": self.after_box, "status": self.status, "reason": self.reason, "group": None}
        if self.action == "modified":
            title = spec_of(self.prop, self.before).label + " changed"
        else:
            title = {"added": f"{self.kind.capitalize()} added", "removed": f"{self.kind.capitalize()} removed",
                     "visual": "Visual difference with no identified cause"}[self.action]
        color = spec_of(self.prop, self.before).type == "color"
        return {"id": self.id, "action": self.action, "property": self.prop, "title": title, "what": self.label, "kind": self.kind,
                "before": show(self.prop, self.before) if self.action == "modified" else ("" if self.action == "added" else self.label),
                "after": show(self.prop, self.after) if self.action == "modified" else ("" if self.action == "removed" else self.label),
                "is_color": color, "page": self.page, "processed_page": self.processed_page,
                "before_box": self.before_box, "after_box": self.after_box, "status": self.status, "reason": self.reason or self.consequence,
                "group": self.group}


@dataclass
class Diff:
    original: Scene
    processed: Scene
    matching: Matching
    changes: list[Change] = field(default_factory=list)
    added_groups: list[list[int]] = field(default_factory=list)     # processed element ids forming one object
    still: set[int] = field(default_factory=set)      # original elements that kept their place while content above moved
    gap_unknown: set[int] = field(default_factory=set)   # their neighbours differ, so spacing cannot be compared
    derived: object = None                            # engine.derive.Derivation, when pages were made from other pages
    flowed: set[int] = field(default_factory=set)     # original elements that moved along with the content above


def compare(original: Scene, processed: Scene, matching: Matching, residual: bool = True) -> Diff:
    diff = Diff(original, processed, matching)

    def record(action, prop, before, after, o: Element | None, p: Element | None, consequence="", group=None) -> Change:
        e = o or p
        change = Change(len(diff.changes), action, prop, before, after, o.id if o else None, p.id if p else None,
                        o.page if o else None, p.page if p else None, o.bbox if o else None, p.bbox if p else None,
                        e.label(), e.kind, consequence, group=group)
        if consequence:
            change.status = "consequence"
        diff.changes.append(change)
        return change

    matched_p = set(matching.pairs.values())
    for oid, pid in matching.pairs.items():
        o, p = original.by_id[oid], processed.by_id[pid]
        for prop in dict.fromkeys([*o.props, *p.props]):
            if prop in PLACEMENT:
                continue
            before, after = o.props.get(prop), p.props.get(prop)
            if spec_of(prop, before if before is not None else after).type == "number" and (before is None or after is None):
                continue                                  # not measurable on one side
            if prop == "pixels" and (before is None or after is None):
                continue
            if not same(prop, before, after):
                note = "Follows from the positions of the text." if prop == "margin_left" else ""
                record("modified", prop, before, after, o, p, note)
        if o.kind not in ("page", "document"):
            _placement(diff, o, p, matched_p, record)

    gone_pages = {i for i in range(len(original.page_sizes)) if i not in matching.pages}
    new_pages = {i for i in range(len(processed.page_sizes)) if i not in matching.pages.values()}
    for e in original.elements:
        if e.id not in matching.pairs:
            record("removed", "present", True, False, e, None, "Its page was removed." if e.kind != "page" and e.page in gone_pages else "")
    added = [e for e in processed.elements if e.id not in matched_p]
    for e in added:
        if e.kind == "page":
            record("added", "present", False, True, None, e)
    groups = _group_added([e for e in added if e.kind != "page"])
    for index, group in enumerate(groups):
        diff.added_groups.append([e.id for e in group])
        for e in group:
            record("added", "present", False, True, None, e, "Its page was added." if e.page in new_pages else "", index)
    if residual:
        _residual(diff, record)
    return diff


def _placement(diff: Diff, o: Element, p: Element, matched: set[int], record) -> None:
    original, processed, pairs = diff.original, diff.processed, diff.matching.pairs
    holder_o, holder_p = original.by_id.get(o.container), processed.by_id.get(p.container)
    moves_with_holder = holder_o is not None and holder_p is not None and pairs.get(holder_o.id) == holder_p.id

    if not same("left", o.props["left"], p.props["left"]):
        note = ""
        if o.props.get("align") != p.props.get("align") or p.props.get("align") in ("center", "right"):
            note = "Follows from the alignment."
        elif moves_with_holder and abs((o.bbox[0] - holder_o.bbox[0]) - (p.bbox[0] - holder_p.bbox[0])) <= 1.5:
            note = "Moves with the shape around it."
        elif o.kind in ("link", "field", "annotation") and _follows_text(diff, o, p):
            note = "Moves with the text it belongs to."
        record("modified", "left", o.props["left"], p.props["left"], o, p, note)
    if p.props.get("align") == "right" and not same("right_inset", o.props["right_inset"], p.props["right_inset"]):
        record("modified", "right_inset", o.props["right_inset"], p.props["right_inset"], o, p)
    for prop in ("width", "height"):
        if o.kind == "text" or same(prop, o.props[prop], p.props[prop]):
            continue
        note = ""
        if o.kind == "shape" and prop == "height" and _wraps_same_content(diff, o, p):
            note = "The shape grew or shrank with its content."
        elif o.kind in ("link", "annotation") and _follows_text(diff, o, p):
            note = "Follows the text it belongs to."
        record("modified", prop, o.props[prop], p.props[prop], o, p, note)

    if diff.matching.pages.get(o.page) != p.page:
        record("modified", "page", o.page + 1, p.page + 1, o, p, "The content moved to another page.")
        return
    pred_o, pred_p = original.by_id.get(o.pred), processed.by_id.get(p.pred)
    kept_top = same("top", o.props["top"], p.props["top"])
    if o.kind == "text":                                 # larger letters on the same baseline did not move
        kept_top = kept_top or abs(o.lines[0].baseline - p.lines[0].baseline) <= 1.0
    comparable = pred_o is not None and pred_p is not None and pairs.get(pred_o.id) == pred_p.id
    new_gap = p.props.get("space_before")
    if pred_o is not None and not comparable:
        # The element above may have moved sideways; the distance to it still counts when nothing new came between.
        above = processed.by_id.get(pairs.get(pred_o.id))
        if above is not None and above.page == p.page and above.bbox[3] <= p.bbox[1] + 2 and not any(
                x.id not in matched and x.bbox[1] >= above.bbox[3] - 2 and x.bbox[3] <= p.bbox[1] + 2
                for x in processed.on_page(p.page, "text", "image", "shape")):
            comparable, pred_p, new_gap = True, above, round(p.bbox[1] - above.bbox[3], 1)
    if kept_top:
        if comparable and (abs(pred_o.bbox[3] - pred_p.bbox[3]) > 2.0 or abs(pred_o.height - pred_p.height) > 0.5):
            diff.still.add(o.id)
        return
    if not comparable:
        diff.gap_unknown.add(o.id)
    before, after = o.props["top"], p.props["top"]
    if moves_with_holder and abs((o.bbox[1] - holder_o.bbox[1]) - (p.bbox[1] - holder_p.bbox[1])) <= 1.5:
        record("modified", "top", before, after, o, p, "Moves with the shape around it.")
    elif o.kind in ("link", "field", "annotation"):
        record("modified", "top", before, after, o, p, "Moves with the text it belongs to." if _follows_text(diff, o, p) else "")
    elif comparable:
        diff.flowed.add(o.id)
        if same("space_before", o.props["space_before"], new_gap):
            record("modified", "top", before, after, o, p, "Moved because the content above it changed.")
        else:
            record("modified", "space_before", o.props["space_before"], new_gap, o, p)
    elif pred_o is None and pred_p is None and o.props["page_start"] is not None and p.props["page_start"] is not None:
        record("modified", "page_start", o.props["page_start"], p.props["page_start"], o, p)
    elif (pred_p is not None and pred_p.id not in matched) or (pred_o is not None and pred_o.id not in pairs):
        diff.flowed.add(o.id)
        record("modified", "top", before, after, o, p, "Moved because content above it was added or removed.")
    else:
        record("modified", "top", before, after, o, p)


def _follows_text(diff: Diff, o: Element, p: Element) -> bool:
    texts = [t for t in diff.original.on_page(o.page, "text") if touches(t.bbox, o.bbox)]
    return any(diff.matching.pairs.get(t.id) in {x.id for x in diff.processed.on_page(p.page, "text") if touches(x.bbox, p.bbox)} for t in texts)


def _wraps_same_content(diff: Diff, o: Element, p: Element) -> bool:
    inside = [e for e in diff.original.on_page(o.page, "text", "image") if e.container == o.id]
    after = [diff.processed.by_id[diff.matching.pairs[e.id]] for e in inside if e.id in diff.matching.pairs]
    if not after:
        return False
    a, b = union(e.bbox for e in inside), union(e.bbox for e in after)
    return abs((a[1] - o.bbox[1]) - (b[1] - p.bbox[1])) <= 4 and abs((o.bbox[3] - a[3]) - (p.bbox[3] - b[3])) <= 4


def _group_added(added: list[Element]) -> list[list[Element]]:
    """Added elements that touch or enclose each other were added as one object (a box with its text)."""
    groups: list[list[Element]] = []
    for e in added:
        linked = [g for g in groups if g[0].page == e.page and any(
            touches(e.bbox, x.bbox, 1.0) and ("shape" in (e.kind, x.kind) or e.kind in ("link", "field")) for x in g)]
        for g in linked:
            groups.remove(g)
        groups.append([x for g in linked for x in g] + [e])
    return [sorted(g, key=lambda e: e.z) for g in groups]


def _residual(diff: Diff, record) -> None:
    """Pixels that differ although no recorded change explains them are reported, never silently dropped."""
    explained_o, explained_p = {c.original for c in diff.changes}, {c.processed for c in diff.changes}
    with pymupdf.open(diff.original.path) as od, pymupdf.open(diff.processed.path) as pd:
        for o_page, p_page in sorted(diff.matching.pages.items()):
            page_ids = {e.id for e in diff.original.of_kind("page") if e.page == o_page}
            if page_ids & {c.original for c in diff.changes if c.prop in ("page_width", "page_height", "rotation", "background")}:
                continue
            images = []
            for doc, index in ((od, o_page), (pd, p_page)):
                doc[index].set_rotation(0)
                pix = doc[index].get_pixmap(dpi=RESIDUAL_DPI, colorspace=pymupdf.csGRAY)
                images.append(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width])
            a, b = images
            if a.shape != b.shape:
                continue
            mask = (cv2.absdiff(cv2.GaussianBlur(a, (3, 3), 0), cv2.GaussianBlur(b, (3, 3), 0)) > RESIDUAL_LEVEL).astype(np.uint8)
            boxes = [e.bbox for e in diff.original.on_page(o_page) if e.id in explained_o and e.kind != "page"]
            boxes += [e.bbox for e in diff.processed.on_page(p_page) if e.id in explained_p and e.kind != "page"]
            for x0, y0, x1, y1 in boxes:
                mask[max(0, int(y0) - 3):int(y1) + 4, max(0, int(x0) - 3):int(x1) + 4] = 0
            count, _, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(mask, np.ones((9, 9), np.uint8)))
            for x, y, w, h, _ in stats[1:count][:20]:
                if mask[y:y + h, x:x + w].sum() < RESIDUAL_MIN_PIXELS:
                    continue
                box = (float(x), float(y), float(x + w), float(y + h))
                region = Element(-1, "area", o_page, box)
                change = record("visual", "appearance", None, None, region, region)
                change.original = change.processed = None
                change.processed_page, change.label = p_page, "Area of the page"

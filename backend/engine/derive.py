"""Pages that were made from other pages: larger canvases around the original page, and new pages that show one part of
an original page. Recognised by repeated content and by links between the pages; learned as rules about how parts are
chosen, how large they are shown, and which buttons connect the pages."""
import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

import numpy as np
import pymupdf

from engine.extract import link_flow
from engine.forms import FLAT_LOOK, read_looks
from engine.marks import AREA_TYPES, mark_types, marked_parts, read_marks
from engine.match import tokens
from engine.scene import Box, Element, Scene, area, touches, union
from engine.segment import SAME_PART, PageView, _pixels, _trim, agreement, fit, iou

MARKED = 0.8                 # share of parts a person must have marked, and of marks that must be a part
REPEATED_CONTENT = 0.6       # share of a page's words that must come from one original page
SAME_SPOT = 6.0              # points; buttons this close together on different pages are the same button
RELATIONS = {"source": "back to the original page", "next": "to the next part", "previous": "to the previous part"}
CIRCUMSTANCES = {"always": "on every such page", "next_running": "when the running text continues on the next one",
                 "previous_running": "when the running text began on an earlier one", "next": "when another part of the page follows",
                 "previous": "when another part of the page came before"}


@dataclass
class DerivedPage:
    page: int                    # in the processed PDF
    source: int                  # original page it shows a part of
    box: Box                     # that part, in original coordinates
    content: Box | None          # where it is shown on the new page
    linked: bool                 # the original page has a clickable area leading here


@dataclass
class Derivation:
    pages: list[DerivedPage]
    bases: dict[int, int]                    # original page -> processed page that shows it whole
    shifts: dict[int, tuple[float, float]]   # original page -> how far its content moved on a larger canvas
    canvas: tuple[float, float] | None       # new page size, when all pages got the same
    size: tuple[float, float] | None         # size of the new pages
    text_size: float
    real_sizes: list[tuple[float, float]]    # of all processed pages
    buttons: list[dict] = field(default_factory=list)
    areas: list[int] = field(default_factory=list)                # objects of the clickable areas on the original pages
    canvas_changes: list[int] = field(default_factory=list)       # change ids, filled in by the analysis
    page_changes: dict[int, int] = field(default_factory=dict)    # processed page -> change id


def jumps(path: str) -> dict[int, list[tuple[Box, int, int]]]:
    with pymupdf.open(path) as doc:
        return jumps_in(doc)


def jumps_in(doc: pymupdf.Document) -> dict[int, list[tuple[Box, int, int]]]:
    """Clickable areas that lead to a page of the same document: page -> [(area, target page, object number)]."""
    result: dict[int, list] = defaultdict(list)
    numbers = {doc.page_xref(i): i for i in range(len(doc))}
    for index, page in enumerate(doc):
        for link in page.get_links():
            if link["kind"] == pymupdf.LINK_GOTO and 0 <= link.get("page", -1) < len(doc):
                result[index].append((tuple(link["from"]), link["page"], link["xref"]))
        for widget in page.widgets():
            kind, value = doc.xref_get_key(widget.xref, "A")
            if kind == "xref":
                value = doc.xref_object(int(value.split()[0]), compressed=True)
            found = re.search(r"/D\s*\[\s*(\d+) 0 R", value) if "/GoTo" in value else None
            if found and int(found[1]) in numbers:
                result[index].append((tuple(widget.rect), numbers[int(found[1])], widget.xref))
    return result


def _words(scene: Scene, page: int) -> Counter:
    return Counter(t for e in scene.on_page(page, "text") for t in tokens(e.text))


def split(original: Scene, processed: Scene) -> tuple[Scene, Derivation | None]:
    """The processed PDF without what was derived from whole pages, as if it had only been edited in place."""
    n_o, n_p = len(original.page_sizes), len(processed.page_sizes)
    if n_p == n_o and processed.page_sizes == original.page_sizes:
        return processed, None
    links = jumps(processed.path)
    words_o, words_p = [_words(original, i) for i in range(n_o)], [_words(processed, i) for i in range(n_p)]
    shared = np.array([[sum((o & p).values()) for p in words_p] for o in words_o], dtype=float).reshape(n_o, n_p)
    bases: dict[int, int] = {}
    ranked = sorted(((2 * shared[o, p] / max(1, sum(words_o[o].values()) + sum(words_p[p].values())), -p, o) for o in range(n_o) for p in range(n_p)), reverse=True)
    for score, minus_p, o in ranked:
        if score > 0.5 and o not in bases and -minus_p not in bases.values():
            bases[o] = -minus_p
    shifts = {o: s for o, p in bases.items() if (s := _shift(original, processed, o, p))}
    made = _find_made_pages(original, processed, bases, shifts, shared, words_p, links)
    if not made and not shifts:
        return processed, None
    sizes = {tuple(round(v, 1) for v in processed.page_sizes[bases[o]]) for o in shifts}
    canvas = next(iter(sizes)) if len(sizes) == 1 and len(shifts) == len(bases) else None
    if not canvas:
        shifts = {}
    if not made and not canvas:
        return processed, None
    text_sizes = sorted(e.props["size"] for d in made for e in processed.on_page(d.page, "text") for _ in e.lines)
    derivation = Derivation(made, bases, shifts, canvas, Counter(processed.page_sizes[d.page] for d in made).most_common(1)[0][0] if made else None,
                            text_sizes[len(text_sizes) // 2] if text_sizes else 20.0, list(processed.page_sizes))
    if made:
        derivation.buttons = _find_buttons(processed, derivation, links)
        new = {m.page for m in made}
        derivation.areas = [x for p in bases.values() for _, target, x in links.get(p, ()) if target in new]
    return _in_place(original, processed, derivation, links), derivation


@dataclass
class ShownPart:
    """A page of one document that repeats a part of another page: new = old * scale + move."""
    page: int
    source: int
    box: Box                     # the part, on the source page
    scale: float
    move: tuple[float, float]
    exact: bool = True           # False: the part was rearranged there, so places cannot be carried over


def shown_parts(scene: Scene) -> list[ShownPart]:
    """Enlarged pages a document already has: opened by a click on another page, whose content they repeat."""
    links, found = jumps(scene.path), {}
    for page in sorted(links):
        for box, target, _ in links[page]:
            if target == page or target in found or page in found:
                continue
            part = _repeats(scene, page, box, target)
            if part:
                found[target] = part
    return list(found.values())


def _repeats(scene: Scene, page: int, box: Box, target: int) -> ShownPart | None:
    there, here = _words(scene, page), _words(scene, target)
    pictures = {e.props["pixels"].digest: e for e in scene.on_page(page, "image") if e.props.get("pixels")}
    pairs = []                                                # (old x, old y, new x, new y, scale)
    for e in scene.on_page(target, "image"):
        twin = pictures.get(e.props["pixels"].digest) if e.props.get("pixels") else None
        if twin and twin.width > 1 and touches(twin.bbox, box):
            pairs.append((twin.bbox[0], twin.bbox[1], e.bbox[0], e.bbox[1], e.width / twin.width))
    if here and sum((there & here).values()) < REPEATED_CONTENT * sum(here.values()) or not here and not pairs:
        return None
    places = {}
    for number in (page, target):
        places[number] = defaultdict(list)
        for e in scene.on_page(number, "text"):
            for line in e.lines:
                for word in line.words:
                    if number == target or touches((word.x, word.baseline, word.x1, word.baseline), box, SAME_SPOT):
                        places[number][word.text].append(word)
    for text, words in places[target].items():
        old = places[page].get(text, ())
        if len(words) == len(old) == 1:
            pairs.append((old[0].x, old[0].baseline, words[0].x, words[0].baseline, words[0].style["size"] / old[0].style["size"]))
    if not pairs:
        return None
    scale = median(p[4] for p in pairs)
    move = median(p[2] - p[0] * scale for p in pairs), median(p[3] - p[1] * scale for p in pairs)
    fitting = sum(abs(p[0] * scale + move[0] - p[2]) < SAME_SPOT and abs(p[1] * scale + move[1] - p[3]) < SAME_SPOT for p in pairs)
    return ShownPart(target, page, box, scale, move, fitting >= REPEATED_CONTENT * len(pairs))


def _shift(original: Scene, processed: Scene, o: int, p: int) -> tuple[float, float] | None:
    """How far the content moved, when the page became larger and everything on it moved together."""
    if original.page_sizes[o] == processed.page_sizes[p]:
        return None
    by_text = defaultdict(list)
    for e in processed.on_page(p, "text"):
        by_text[e.text].append(e)
    moves = [(by_text[e.text][0].bbox[0] - e.bbox[0], by_text[e.text][0].bbox[1] - e.bbox[1], abs(by_text[e.text][0].props["size"] - e.props["size"]))
             for e in original.on_page(o, "text") if len(by_text.get(e.text, ())) == 1]
    if len(moves) < 2:
        return None
    dx, dy = median(m[0] for m in moves), median(m[1] for m in moves)
    together = sum(abs(m[0] - dx) < 1 and abs(m[1] - dy) < 1 and m[2] < 0.1 for m in moves)
    return (round(dx, 2), round(dy, 2)) if together >= 0.8 * len(moves) and max(abs(dx), abs(dy)) > 1 else None


def _find_made_pages(original, processed, bases, shifts, shared, words_p, links) -> list[DerivedPage]:
    whole = set(bases.values())
    found = []
    for p in range(len(processed.page_sizes)):
        if p in whole:
            continue
        clickable = [(o, box) for o, b in bases.items() for box, target, _ in links.get(b, ()) if target == p]
        total = sum(words_p[p].values())
        if clickable:
            source, area_there = clickable[0]
            if total and shared[source, p] / total < REPEATED_CONTENT / 2:
                continue
            dx, dy = shifts.get(source, (0.0, 0.0))
            box = (area_there[0] - dx, area_there[1] - dy, area_there[2] - dx, area_there[3] - dy)
        else:
            source = int(shared[:, p].argmax())
            if source not in bases or total < 2 or shared[source, p] / total < REPEATED_CONTENT:
                continue
            repeated = [e.bbox for e in original.on_page(source, "text") if tokens(e.text) and
                        sum((Counter(tokens(e.text)) & words_p[p]).values()) >= 0.8 * len(tokens(e.text))]
            digests = {e.props["pixels"].digest for e in processed.on_page(p, "image") if e.props.get("pixels")}
            repeated += [e.bbox for e in original.on_page(source, "image") if e.props.get("pixels") and e.props["pixels"].digest in digests]
            if not repeated:
                continue
            box = union(repeated)
        found.append(DerivedPage(p, source, box, None, bool(clickable)))
    return found


def _find_buttons(processed: Scene, d: Derivation, links) -> list[dict]:
    """Things standing at the same place on several of the new pages, with where a click on them leads."""
    spots: list[dict] = []
    for made in d.pages:
        for box, target, xref in links.get(made.page, ()):
            _add_to_spot(spots, box, made.page, target).setdefault("objects", []).append(xref)
    pictures = [e for made in d.pages for e in processed.on_page(made.page, "image") if e.props.get("pixels")]
    repeated = Counter((e.props["pixels"].digest, tuple(round(v / SAME_SPOT) for v in e.bbox)) for e in pictures)
    for e in pictures:
        if repeated[e.props["pixels"].digest, tuple(round(v / SAME_SPOT) for v in e.bbox)] > 1 and area(e.bbox) < 0.1 * d.size[0] * d.size[1]:
            spot = next((s for s in spots if iou(s["box"], e.bbox) > 0.4), None) or _add_to_spot(spots, e.bbox, e.page, None)
            spot["picture"], spot["picture_box"] = e, e.bbox
            spot["pages"].setdefault(e.page, None)
    for made in d.pages:                                      # what is left is the enlarged part itself
        w, h = processed.page_sizes[made.page]
        boxes = [e.bbox for e in processed.on_page(made.page, "text", "image", "shape")
                 if not any(made.page in s["pages"] and iou(s.get("picture_box", s["box"]), e.bbox) > 0.4 for s in spots)]
        boxes = [(max(0, b[0]), max(0, b[1]), min(w, b[2]), min(h, b[3])) for b in boxes if touches(b, (0, 0, w, h))]
        made.content = union(boxes) if boxes else None
    return [s for s in spots if len(s["pages"]) > 1]


def _add_to_spot(spots: list[dict], box: Box, page: int, target: int | None) -> dict:
    spot = next((s for s in spots if all(abs(a - b) < SAME_SPOT for a, b in zip(s["box"], box))), None)
    if spot is None:
        spot = {"box": box, "pages": {}}
        spots.append(spot)
    spot["pages"][page] = target
    return spot


def _in_place(original: Scene, processed: Scene, d: Derivation, links) -> Scene:
    """Only the pages that show an original page whole, moved back to where their content was."""
    made = {m.page for m in d.pages}
    jump_objects = {x for o, p in d.bases.items() for _, target, x in links.get(p, ()) if target in made}
    kept = [e for e in processed.elements if (e.kind == "document" or e.page not in made)
            and not (e.kind in ("field", "link") and e.raw.get("xref") in jump_objects)]
    back = {p: o for o, p in d.bases.items()}
    sizes = list(processed.page_sizes)
    for e in kept:
        o = back.get(e.page)
        if o in d.shifts and e.kind != "document":
            if e.kind == "page":
                e.bbox = (0.0, 0.0, *original.page_sizes[o])
                e.props["page_width"], e.props["page_height"] = (round(v, 1) for v in original.page_sizes[o])
                sizes[e.page] = original.page_sizes[o]
            else:
                _move(e, -d.shifts[o][0], -d.shifts[o][1])
    covers = [e for e in kept if e.kind == "shape" and back.get(e.page) in d.shifts and e.props["shape"] == "rectangle"
              and iou(e.bbox, (0, 0, *original.page_sizes[back[e.page]])) > 0.95]
    for cover in covers:                                      # a page background is an ordinary rectangle on a larger page
        page = next(e for e in kept if e.kind == "page" and e.page == cover.page)
        page.props["background"] = cover.props["fill"] if cover.props["fill"] != "#ffffff" else None
        kept.remove(cover)
    scene = Scene(processed.path, sizes, kept, processed.notes)
    link_flow(scene)
    return scene


def _move(e: Element, dx: float, dy: float) -> None:
    shifted = lambda b: (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)
    e.bbox = shifted(e.bbox)
    for line in e.lines:
        line.bbox, line.baseline = shifted(line.bbox), line.baseline + dy
        for word in line.words:
            word.x, word.x1, word.baseline = word.x + dx, word.x1 + dx, word.baseline + dy


# ---------------------------------------------------------------------------
# Learning
# ---------------------------------------------------------------------------

def _common_look(looks: list[dict[str, str]]) -> tuple[dict[str, str], int]:
    """The look most buttons have, ignoring buttons without one; and how many look different."""
    counted = Counter(tuple(sorted(k.items())) for k in looks if any(FLAT_LOOK.match(v) for v in k.values()))
    if not counted:
        return {}, 0
    look, times = counted.most_common(1)[0]
    return dict(look), sum(bool(k) for k in looks) - times


def _describe_look(looks: dict[str, str]) -> str:
    if not looks:
        return ""
    if looks.get("hover") == looks.get("pressed"):
        return f"; it turns {looks['hover']} opacity under the mouse and when pressed"
    return "; " + " and ".join(f"it turns {v} opacity {'under the mouse' if k == 'hover' else 'when pressed'}" for k, v in looks.items() if FLAT_LOOK.match(v))


def _buttons_of(d, objects: list[int]) -> tuple[str | None, list[dict[str, str]]]:
    """Name and looks, when the example used form buttons instead of plain links."""
    names, looks = Counter(), []
    with pymupdf.open(d.processed.path) as doc:
        for xref in objects:
            if doc.xref_get_key(xref, "Subtype")[1] != "/Widget":
                continue
            holder = int(doc.xref_get_key(xref, "Parent")[1].split()[0]) if doc.xref_get_key(xref, "T")[0] == "null" and doc.xref_get_key(xref, "Parent")[0] == "xref" else xref
            names[doc.xref_get_key(holder, "T")[1]] += 1
            looks.append(read_looks(doc, xref))
    return (names.most_common(1)[0][0] if names else None), looks


def _learn_marks(with_pages: list, wanted: dict[int, list[Box]], band: list[float], zoom_from: str | None) -> tuple[dict | None, int]:
    """Whether the enlarged parts are the areas somebody marked in the original, and how many of them are found again.

    `wanted` holds the enlarged parts per example. A user's instruction (`zoom_from`) decides when it is given."""
    if zoom_from == "pages":
        return None, 0
    types = Counter(t for _, d in with_pages for t in mark_types(d.original.path))
    found, unmarked = 0, 0
    chosen = None
    for kind, _ in types.most_common():
        same = made = parts = unmarked = 0
        for i, d in with_pages:
            marks = read_marks(d.original.path, [kind])
            if not marks:
                unmarked += 1
                continue
            areas = marked_parts(d.original, marks, band)
            same += agreement(areas, wanted[i], [m.source for m in d.derived.pages])[0]
            made, parts = made + len(areas), parts + len(wanted[i])
        if parts and same >= MARKED * parts and same >= MARKED * made:
            chosen, found = kind, same
            break
    if chosen:
        return {"types": [chosen], "required": zoom_from == "marks" or not unmarked}, found
    return ({"types": list(AREA_TYPES), "required": True}, 0) if zoom_from == "marks" else (None, 0)


def learn_derivation(diffs: list, assets: Path, zoom_from: str | None = None) -> list[dict]:
    rules = []
    base = {"role": None, "kind": "page", "property": "present", "alternatives": [], "slots": [], "warning": "", "enabled": True}
    confidence = lambda n: round(min(0.98, 1 - 0.35 / n ** 0.7), 2)
    enlarged = [(i, d) for i, d in enumerate(diffs) if d.derived and d.derived.canvas]
    if enlarged:
        i, d = enlarged[0]
        width, height = d.derived.canvas
        o, (dx, dy) = next(iter(d.derived.shifts.items()))
        w, h = d.original.page_sizes[o]
        place = ["center" if abs(v - (new - old) / 2) < 3 else round(v, 2) for v, new, old in ((dx, width, w), (dy, height, h))]
        centered = place == ["center", "center"]
        evidence = [(i, c) for i, d in enlarged for c in d.derived.canvas_changes]
        rules.append(base | {"type": "canvas", "where": "Every original page", "size": [width, height], "place": place, "confidence": confidence(len(evidence)),
                             "what": f"place it on a page of {width:.0f} × {height:.0f} pt, {'centred' if centered else 'moved as in the example'}, without changing its content",
                             "seen": len(evidence), "documents": len(enlarged), "evidence": evidence})
    with_pages = [(i, d) for i, d in enumerate(diffs) if d.derived and d.derived.pages]
    if not with_pages:
        return rules
    everything = [(d, m) for _, d in with_pages for m in d.derived.pages]
    band = [min(m.box[1] / d.original.page_sizes[m.source][1] for d, m in everything), max(m.box[3] / d.original.page_sizes[m.source][1] for d, m in everything)]
    band = [round(max(0.0, band[0]), 4), round(min(1.0, band[1]), 4)]
    views, running = [], {}
    for i, d in with_pages:
        by_source = defaultdict(list)
        for m in d.derived.pages:
            by_source[m.source].append(m)
        for source, members in sorted(by_source.items()):
            view = PageView(d.original, source, band)
            for m in members:
                m.box = _exact_part(view, m.box)
                running[i, m.page] = view.only_running_text(m.box) and not any(iou(p.bbox, m.box) > 0.4 for p, _ in view.lifted)
            views.append((view, [m.box for m in members]))
    shown = [m.content for _, m in everything if m.content]
    size = with_pages[0][1].derived.size
    frame = [float(np.percentile([c[2] - c[0] for c in shown], 90)), float(np.percentile([c[3] - c[1] for c in shown], 90))] if shown else [0.9 * size[0], 0.9 * size[1]]
    marks, same = _learn_marks(with_pages, {i: [m.box for m in d.derived.pages] for i, d in with_pages}, band, zoom_from)
    if marks and marks["required"]:
        policy, unseen = {"frame": frame}, same / len(everything)
    else:
        policy = fit(views, frame, median(d.derived.text_size for _, d in with_pages))
        same = same or sum(agreement(view.divide(policy), wanted)[0] for view, wanted in views)
        unseen = _held_out(views, frame, policy, with_pages)
    policy |= {"band": band, "marks": marks}
    how = "show each area marked in the PDF" if marks else "divide it into parts and show each part"
    evidence = [(i, c) for i, d in with_pages for c in d.derived.page_changes.values()]
    at_end = all(m.page > max(d.derived.bases.values()) for d, m in everything)
    areas = [_buttons_of(d, d.derived.areas) for _, d in with_pages]
    looks, other = _common_look([look for _, group in areas for look in group])
    center = [round(median((c[k] + c[k + 2]) / 2 for c in shown) / size[k], 4) for k in (0, 1)] if shown else [0.5, 0.5]
    rules.append(base | {
        "type": "derive", "where": "Every marked area" if marks and marks["required"] else "Every original page", "policy": policy, "size": list(size), "center": center, "at": "end" if at_end else "after",
        "button": next((name for name, _ in areas if name), None), "looks": looks,
        "note": f"{other} of the clickable areas in the example look different; new ones look like most." if other else "",
        "clickable": sum(m.linked for _, m in everything) * 2 >= len(everything), "confidence": round(max(0.5, unseen if unseen is not None else 0.5), 2),
        "what": f"{how} enlarged on a new page of {size[0]:.0f} × {size[1]:.0f} pt, {'after all original pages' if at_end else 'after its original page'}"
                + ("; a click on the part opens it" if any(m.linked for _, m in everything) else "") + _describe_look(looks),
        "seen": len(everything), "documents": len(with_pages), "evidence": evidence, "matches": [same, len(everything)]})
    rules += _learn_buttons(with_pages, running, base, confidence, assets)
    return rules


def _exact_part(view: PageView, box: Box) -> Box:
    """The part without the empty border a person drew around it."""
    picture = next((p for p, _ in view.lifted if iou(p.bbox, box) > 0.4), None)
    found = _trim(view.bare if picture else view.rest, _pixels(picture.bbox if picture else box, view.rest.shape))
    return tuple(float(v) for v in found) if found else box


def _held_out(views, frame, policy, with_pages) -> float | None:
    """Share of parts found on pages that were left out of the learning."""
    if len(views) < 3:
        return None
    size = median(d.derived.text_size for _, d in with_pages)
    found = sum(agreement(view.divide(fit(views[:k] + views[k + 1:], frame, size)), wanted)[0] for k, (view, wanted) in enumerate(views))
    return found / sum(len(wanted) for _, wanted in views)


def _circumstances(order: list[DerivedPage], k: int, running: list[bool]) -> dict[str, bool]:
    follows = k + 1 < len(order) and order[k + 1].source == order[k].source
    came = k > 0 and order[k - 1].source == order[k].source
    return {"always": True, "next_running": follows and running[k] and running[k + 1], "previous_running": came and running[k] and running[k - 1], "next": follows, "previous": came}


def _learn_buttons(with_pages, running, base, confidence, assets) -> list[dict]:
    rules = []
    for i, d in with_pages:
        order = d.derived.pages
        flags = [running[i, m.page] for m in order]
        for spot in d.derived.buttons:
            leads = Counter()
            for k, m in enumerate(order):
                target = spot["pages"].get(m.page)
                if target is not None:
                    leads["source"] += target == d.derived.bases[m.source]
                    leads["next"] += k + 1 < len(order) and target == order[k + 1].page
                    leads["previous"] += k > 0 and target == order[k - 1].page
            relation = leads.most_common(1)[0][0] if leads and max(leads.values()) else None
            fits = {name: sum(_circumstances(order, k, flags)[name] == (m.page in spot["pages"]) for k, m in enumerate(order)) for name in CIRCUMSTANCES}
            when = max(fits, key=lambda n: fits[n])
            name, group = _buttons_of(d, spot.get("objects", []))
            looks, _ = _common_look(group)
            known = next((r for r in rules if r["leads"] == relation and r["when"] == when and iou(r["box"], spot["box"]) > 0.4), None)
            if known:                                         # the same button in another example
                known["seen"], known["documents"] = known["seen"] + len(spot["pages"]), known["documents"] + 1
                known["button"] = known["button"] or name
                if looks and not known["looks"]:
                    known["looks"], known["what"] = looks, known["what"] + _describe_look(looks)
                continue
            picture = spot.get("picture")
            box = spot.get("picture_box") or spot["box"]
            wrong = sum(leads.values()) and len([t for t in spot["pages"].values() if t is not None]) - leads[relation]
            rules.append(base | {
                "type": "button", "where": "Pages made from a part", "leads": relation, "when": when, "box": [round(v, 2) for v in box],
                "button": name, "looks": looks, "asset": _save_picture(picture, assets) if picture else None, "confidence": confidence(len(spot["pages"])),
                "what": f"add a {'button' if relation else 'picture'} {'(' + RELATIONS[relation] + ') ' if relation else ''}{CIRCUMSTANCES[when]}{_describe_look(looks)}",
                "note": f"{wrong} of these buttons lead to another page in the example; new ones always lead {RELATIONS[relation]}." if relation and wrong else "",
                "seen": len(spot["pages"]), "documents": 1, "evidence": []})
    return rules


def _save_picture(e: Element, assets: Path) -> str:
    """With its transparency, which the plain image data does not include."""
    ref = e.props["pixels"]
    name = f"{hashlib.sha256(ref.digest.encode()).hexdigest()[:16]}_a.png"
    if not (assets / name).exists():
        with pymupdf.open(ref.path) as doc:
            pix = pymupdf.Pixmap(doc, ref.xref)
            if pix.colorspace is None or pix.colorspace.n > 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            mask = doc.extract_image(ref.xref).get("smask") or 0
            if mask and not pix.alpha:
                soft = pymupdf.Pixmap(doc, mask)
                if (soft.width, soft.height) == (pix.width, pix.height):
                    pix = pymupdf.Pixmap(pix, soft)
            pix.save(assets / name)
    return name


def changes_of(d: Derivation, original: Scene, first_id: int) -> list:
    """The derivation as entries for the list of changes, next to the changes of single elements."""
    from engine.diff import Change
    result = []

    def record(prop, before, after, page, processed_page, before_box, after_box, label):
        result.append(Change(first_id + len(result), "derived", prop, before, after, None, None, page, processed_page, before_box, after_box, label, "page"))
        return result[-1].id

    if d.canvas:
        for o in d.shifts:
            w, h = original.page_sizes[o]
            d.canvas_changes.append(record("canvas", f"{w:.0f} × {h:.0f} pt", f"{d.canvas[0]:.0f} × {d.canvas[1]:.0f} pt", o, d.bases[o], None, None, f"Page {o + 1}"))
    for m in d.pages:
        d.page_changes[m.page] = record("part", f"part of page {m.source + 1}", f"new page {m.page + 1}", m.source, m.page, m.box, m.content, f"Part of page {m.source + 1}")
    return result


def same_page(found: "Derivation | None", wanted: DerivedPage) -> bool:
    return found is not None and any(m.source == wanted.source and iou(m.box, wanted.box) >= SAME_PART for m in found.pages)


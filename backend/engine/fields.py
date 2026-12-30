"""Learns which places for writing get a form field and what those fields look like, and finds them in a new document.

What separates chosen from empty places is measured on the examples; a new field is made like the one at the most
similar place of the examples (size around the line, font, colour, alignment, letter limit)."""
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import pymupdf

from engine.extract import ALIGNMENTS
from engine.forms import save_font, text_style
from engine.places import SPACE_LIMIT, Place, find_places
from engine.properties import show
from engine.recognise import Doubt, decide, learn_target, reasons, trust
from engine.recognise import places as place_units
from engine.scene import Box, Scene, overlap_1d

FILLABLE = ("Text", "CheckBox")
SAME_PLACE = 0.6             # share of the larger width (and height, for boxes) that field and place have in common
# In order of preference when several separate the chosen places equally well.
FEATURES = {"line": ("free", "light", "colorful", "dashed", "thickness", "length", "free_length", "space"),
            "box": ("printed", "height", "length", "shape", "neighbours")}
CLEAR_GAP = 0.02             # smaller differences are measuring noise, not a reason
# Without counter-examples nothing is known about other places, so they must at least resemble the chosen ones.
RESEMBLE = {"free": (0.8, None), "printed": (None, 1.0), "height": (0.5, 2.0), "thickness": (None, 2.0), "free_length": (0.4, None), "length": (0.4, 2.5)}
READABLE = {"free": "free of print", "printed": "printed on", "length": "long", "free_length": "free", "space": "with free space above", "light": "light",
            "colorful": "coloured", "dashed": "dashed", "thickness": "thick", "height": "high", "shape": "wide for its height", "neighbours": "in a row with others"}
MAX_EXAMPLES = 12
SMALLEST_FIELD = 7.0          # points; nobody can type into less


@dataclass
class FieldSpot:
    rule: str
    page: int                    # of the document before new pages are added
    box: Box
    name: str
    style: dict
    on_parts: bool


def _belongs(box: Box, place: Place) -> float:
    """How well a field covers a place; 0 when it belongs to something else."""
    x0, y0, x1, y1 = place.box
    wide = overlap_1d(box[0], box[2], x0, x1) / max(x1 - x0, box[2] - box[0], 0.1)
    if wide < SAME_PLACE:
        return 0.0
    if place.kind == "line":
        return wide if box[1] - 3 <= y0 <= box[3] + 3 else 0.0
    high = overlap_1d(box[1], box[3], y0, y1) / max(y1 - y0, box[3] - box[1], 0.1)
    return wide * high if high >= SAME_PLACE else 0.0


def _same_frame(a: Box, b: Box) -> bool:
    return all(abs(x - y) <= 4 for x, y in zip(a, b))


def learn_fields(diffs: list, made_in_original: list[list], assets: Path) -> tuple[list[dict], dict[int, set[int]]]:
    """Rules for added fields, and per example the ids of the fields they explain."""
    chosen: dict[str, list] = {"line": [], "box": []}         # (example, place, field element)
    empty: dict[str, list[Place]] = {"line": [], "box": []}
    seen: dict[str, list] = {"line": [], "box": []}           # (unit, chosen, example)
    explained: dict[int, set[int]] = {}
    names, on_parts = [], []
    for index, d in enumerate(diffs):
        ids = {c.processed for c in d.changes if c.action == "added" and c.kind == "field"}
        added = [e for e in d.processed.elements if e.id in ids and e.props["field_type"] in FILLABLE]
        repeats = {m.page for m in made_in_original[index] if m.exact}
        if not added:
            continue
        for o, p in d.matching.pages.items():
            own = [e for e in added if e.page == p]
            if o in repeats:
                on_parts.append(bool(own))
                explained.setdefault(index, set()).update(e.id for e in own)      # they follow the fields of the page they repeat
                continue
            moved = d.derived is not None and o in d.derived.shifts
            places = find_places(d.original, o) if moved else find_places(d.processed, p)
            taken: set[int] = set()
            units = place_units(d.original if moved else d.processed, places)
            drawn = [] if moved else [d.processed.by_id[c.processed].bbox for c in d.changes if c.action == "added" and c.kind == "shape" and c.processed_page == p]
            for e in own:
                if any(_same_frame(e.bbox, box) for box in drawn):
                    continue                              # the frame was added with the field: no new document has it, so it is no place to look for
                score, k = max(((_belongs(e.bbox, place), k) for k, place in enumerate(places) if k not in taken), default=(0.0, -1))
                if score:
                    taken.add(k)
                    chosen[places[k].kind].append((index, places[k], e))
                    explained.setdefault(index, set()).add(e.id)
                    names.append((index, e.raw["name"]))
            for k, place in enumerate(places):
                if k not in taken:
                    empty[place.kind].append(place)
                seen[place.kind].append((units[k], k in taken, index))
        if d.derived and d.derived.pages:
            with pymupdf.open(d.processed.path) as doc:
                on_parts.append(any(w.field_type_string in FILLABLE for m in d.derived.pages for w in doc[m.page].widgets()))
    rules = []
    naming = _naming(names, diffs)
    for kind, members in chosen.items():
        if members:
            rules.append(_rule(kind, members, empty[kind], diffs, naming, any(on_parts) or not on_parts, assets, seen[kind]))
    return rules, explained


def _conditions(kind: str, chosen: list[Place], empty: list[Place]) -> tuple[list[dict], int]:
    """Limits that keep every chosen place and leave out as many empty ones as possible; and how many slip through."""
    found, left = [], list(empty)
    values = {f: [float(p.look[f]) for p in chosen] for f in FEATURES[kind]}
    while left:
        best = None
        for rank, f in enumerate(FEATURES[kind]):
            low, high = min(values[f]), max(values[f])
            for side, outside in (("above", [v for p in left if (v := float(p.look[f])) < low]), ("below", [v for p in left if (v := float(p.look[f])) > high])):
                edge = low if side == "above" else high
                clear = [v for v in outside if abs(v - edge) > CLEAR_GAP * max(abs(edge), 0.1)]
                if clear and (best is None or (len(clear), -rank) > best[0]):
                    nearest = max(clear) if side == "above" else min(clear)
                    best = ((len(clear), -rank), {"feature": f, side: round((edge + nearest) / 2, 4)})
        if best is None:
            break
        found.append(best[1])
        left = [p for p in left if _allowed(p, [best[1]])]
    limited = {(c["feature"], "above" in c) for c in found}
    for f, (least, most) in RESEMBLE.items():
        if f in values:
            if least is not None and (f, True) not in limited:
                found.append({"feature": f, "above": round(least * min(values[f]) - 1e-4, 4), "guard": True})
            if most is not None and (f, False) not in limited:
                found.append({"feature": f, "below": round(most * max(values[f]) + 0.01, 4), "guard": True})
    return found, len(left)


def _allowed(place: Place, conditions: list[dict]) -> bool:
    return all(float(place.look[c["feature"]]) > c["above"] if "above" in c else float(place.look[c["feature"]]) < c["below"] for c in conditions)


def _style(e, doc: pymupdf.Document, assets: Path) -> dict:
    keep = {k: e.props.get(k) for k in ("fill", "stroke", "stroke_width", "field_type")}
    style = text_style(doc, e.raw["xref"]) | keep | {"color": e.props.get("color") or "#000000"}
    if e.props["field_type"] == "Text":
        style["asset"] = save_font(doc, style["font"], assets)
    return style


def _rule(kind: str, members: list, empty: list[Place], diffs, naming: dict, on_parts: bool, assets: Path, seen: list) -> dict:
    conditions, slipped = _conditions(kind, [p for _, p, _ in members], empty)
    target = learn_target([u for u, _, _ in seen], [c for _, c, _ in seen], [i for _, _, i in seen]) if empty else None
    groups: dict[str, dict] = {}
    docs = {i: pymupdf.open(diffs[i].processed.path) for i in {i for i, _, _ in members}}
    for index, place, e in members:
        style = _style(e, docs[index], assets)
        offset = [e.bbox[k] - place.box[k] for k in range(4)]
        key = repr((sorted(style.items(), key=str), round(offset[1] / 4), round(offset[3] / 4)))
        group = groups.setdefault(key, {"style": style, "offsets": [], "like": []})
        group["offsets"].append(offset)
        group["like"].append({f: round(float(place.look[f]), 4) for f in FEATURES[kind]})
    for doc in docs.values():
        doc.close()
    templates = [{"style": g["style"], "offset": [round(median(o[k] for o in g["offsets"]), 2) for k in range(4)], "like": _varied(g["like"]), "count": len(g["like"])}
                 for g in groups.values()]
    count, documents = len(members), len({i for i, _, _ in members})
    confidence = min(0.98, (1 - 0.35 / count ** 0.7) * count / (count + slipped) + 0.05 * (documents - 1))
    changes = [{c.processed: c.id for c in d.changes if c.action == "added"} for d in diffs]
    styles = Counter()
    for t in templates:
        styles[describe_style(t["style"])] += t["count"]
    if target:                                                # the recogniser decides; limits only keep out what no example resembles
        conditions, slipped = [c for c in _conditions(kind, [p for _, p, _ in members], [])[0]], 0
        confidence = trust(target, min(0.98, 1 - 0.35 / count ** 0.7 + 0.05 * (documents - 1)))
    limits = [c for c in conditions if "guard" not in c][:3]
    where = "Free parts of writing lines" if kind == "line" else "Empty boxes"
    what = "put a form field there: " + "; ".join(s for s, _ in styles.most_common(4)) + ("; …" if len(styles) > 4 else "")
    if limits:
        what += ". Chosen when " + ", ".join(_readable(c) for c in limits)
    check = target.get("check") if target else None
    note = "The same fields are put on enlarged copies of the page and share what is typed." if on_parts else ""
    if target:
        labels = list(dict.fromkeys(u.text for u, c, _ in seen if c and u.text))[:3]
        what += f". Recognised by {reasons(target)}" + (", for example at " + ", ".join(f"“{t[:40]}”" for t in labels) if labels else "")
        note = " ".join(filter(None, (note, f"Tested on parts of the samples it had not seen: {check['found']} of {check['of']} found, {check['wrong']} wrong." if check else "")))
    return {"type": "fields", "role": None, "kind": "field", "property": "present", "where": where, "what": what, "place": kind, "conditions": conditions,
            "templates": templates, "naming": naming, "on_parts": on_parts, "confidence": round(confidence, 2), "enabled": confidence >= 0.5,
            "warning": "" if confidence >= 0.5 else "Many similar places were left without a field in the example, and nothing visible tells them apart.",
            "note": note, "target": target, "alternatives": [], "slots": [],
            "seen": count, "documents": documents, "evidence": [(i, changes[i][e.id]) for i, _, e in members]}


def _varied(looks: list[dict]) -> list[dict]:
    """A few examples that cover the range, instead of all of them."""
    unique = sorted({repr(sorted(v.items())): v for v in looks}.values(), key=lambda v: v["length"])
    if len(unique) <= MAX_EXAMPLES:
        return unique
    return [unique[round(i * (len(unique) - 1) / (MAX_EXAMPLES - 1))] for i in range(MAX_EXAMPLES)]


def _readable(c: dict) -> str:
    share = c["feature"] in ("free", "printed", "length", "free_length", "light", "colorful")
    limit = c.get("above", c.get("below"))
    value = f"{limit:.0%}" if share else f"{limit:.3g}" + (" pt" if c["feature"] in ("space", "thickness", "height") else "")
    of = " of the page width" if c["feature"] in ("length", "free_length") else ""
    return f"{'more' if 'above' in c else 'less'} than {value}{of} {READABLE[c['feature']]}"


def describe_style(style: dict) -> str:
    if style["field_type"] == "CheckBox":
        return "check box"
    parts = [f"{style['font'].split('-')[-1] if '-' in style['font'] else style['font']} {show('size', style['size']) if style['size'] else 'automatic size'}", f"text {style['color']}"]
    if style["align"]:
        parts.append(f"{ALIGNMENTS[style['align']]}-aligned")
    if style["limit"]:
        parts.append(f"at most {style['limit']} letter{'s' if style['limit'] > 1 else ''}")
    parts += [f"{label} {style[prop]}" for prop, label in (("fill", "background"), ("stroke", "border")) if style[prop]]
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# Names: 'ch-1-text7' in a document that calls itself 'Kapitel 1' becomes 'ch-2-text7' in 'Kapitel 2'
# ---------------------------------------------------------------------------

def _naming(names: list[tuple[int, str]], diffs) -> dict:
    split = [(i, m[1], int(m[2])) for i, n in names if (m := re.match(r"^(.*?)(\d+)$", n))]
    if not split or len(split) * 2 < len(names):
        return {"prefix": "text", "first": 1, "word": None}
    (index, prefix), _ = Counter((i, p) for i, p, _ in split).most_common(1)[0]
    word = None
    number = re.search(r"\d+", prefix)
    if number:
        for e in diffs[index].original.of_kind("text"):
            found = re.search(rf"\b([^\W\d]{{3,}})\s+{number[0]}\b", e.text)
            if found and len(e.text.split()) <= 3:
                word = found[1]
                break
    return {"prefix": prefix, "first": min(n for i, p, n in split if (i, p) == (index, prefix)), "word": word}


def _prefix(naming: dict, scene: Scene) -> str:
    if naming["word"]:
        for e in scene.of_kind("text"):
            found = re.search(rf"\b{re.escape(naming['word'])}\s+(\d+)\b", e.text)
            if found and len(e.text.split()) <= 3:
                return re.sub(r"\d+", found[1], naming["prefix"], count=1)
    return naming["prefix"]


# ---------------------------------------------------------------------------
# Using the rules
# ---------------------------------------------------------------------------

def locate(scene: Scene, rules: list[dict], made: list, accepted: set[str] = frozenset(), doubts: list[Doubt] | None = None) -> list[FieldSpot]:
    """Where a new document gets fields. Pages that repeat a part of another page get them together with that page."""
    if not rules:
        return []
    repeats, spots = {m.page for m in made if m.exact}, []
    doubts = [] if doubts is None else doubts
    for page in range(len(scene.page_sizes)):
        if page in repeats:
            continue
        existing = [e.bbox for e in scene.on_page(page, "field") if e.props["field_type"] != "Button"]
        found = []
        places = find_places(scene, page)
        units = place_units(scene, places)
        chosen: dict[str, set[int]] = {}
        for rule in rules:
            if rule.get("target"):
                fitting = [u for u in units if u.place.kind == rule["place"] and _allowed(u.place, rule["conditions"])]
                chosen[rule["id"]] = {id(u.place) for u, _ in decide(rule, fitting, accepted, doubts, "add a form field")}
        for place in places:
            for rule in rules:
                if rule["place"] == place.kind and (id(place) in chosen[rule["id"]] if rule["id"] in chosen else _allowed(place, rule["conditions"])):
                    template = min(rule["templates"], key=lambda t: min(_unlike(place, like) for like in t["like"]))
                    box, scale = _field_box(place, template["offset"], scene.page_sizes[page])
                    if box[3] - box[1] >= SMALLEST_FIELD and not any(_overlap(box, other) > 0.3 for other in existing + [f.box for f in found]):
                        found.append(FieldSpot(rule["id"], page, box, "", template["style"] | {"size": round(template["style"]["size"] * scale, 1)}, rule["on_parts"]))
        spots += _reading_order(found)
    prefix, first = _prefix(rules[0]["naming"], scene), rules[0]["naming"]["first"]
    taken = {e.raw.get("name") for e in scene.of_kind("field")}
    number = first
    for spot in spots:
        while f"{prefix}{number}" in taken:
            number += 1
        spot.name, number = f"{prefix}{number}", number + 1
    return spots


def _unlike(place: Place, example: dict) -> float:
    """Difference in what decides how a field is drawn there: extent and room, not colour."""
    look = place.look
    apart = abs(math.log(max(look["length"], 1e-3) / max(example["length"], 1e-3)))
    if place.kind == "box":
        return apart + 2 * abs(math.log(look["height"] / example["height"]))
    return apart + abs(look["space"] - example["space"]) / SPACE_LIMIT + abs(look["free"] - example["free"])


def _field_box(place: Place, offset: list[float], page_size) -> tuple[Box, float]:
    """The field like in the example; smaller, with smaller letters, where there is less room between the lines."""
    left, above, right, below = offset
    scale = 1.0
    if place.kind == "line":
        scale = min(1.0, place.look["pitch"] / max(below - above, 1.0), (place.look["space"] + 2) / max(-above, 1.0))
    x0, y0, x1, y1 = place.box[0] + left, place.box[1] + above * scale, place.box[2] + right, place.box[3] + below * scale
    return (max(0.0, x0), max(0.0, y0), min(page_size[0], x1), min(page_size[1], y1)), scale


def _overlap(a: Box, b: Box) -> float:
    shared = max(0.0, overlap_1d(a[0], a[2], b[0], b[2])) * max(0.0, overlap_1d(a[1], a[3], b[1], b[3]))
    return shared / max(0.1, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


def _reading_order(spots: list[FieldSpot]) -> list[FieldSpot]:
    rows: list[list[FieldSpot]] = []
    for spot in sorted(spots, key=lambda s: s.box[1] + s.box[3]):
        if rows and (spot.box[1] + spot.box[3]) / 2 < rows[-1][0].box[3]:
            rows[-1].append(spot)
        else:
            rows.append([spot])
    return [s for row in rows for s in sorted(row, key=lambda s: s.box[0])]

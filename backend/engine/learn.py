"""Learning: from the differences of one or more example pairs to a reusable model.

For every role and every property the learner searches the function that explains the most observations. Where elements
of one role were treated differently, it searches the circumstances that separate them. What neither explains is
reported as not learned, with the reason. The model holds no coordinates or contents of the examples unless a constant
value is itself what the examples teach (a colour, a size, a repeated caption).
"""
import hashlib
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median

import pymupdf

from engine.derive import changes_of, learn_derivation, shown_parts, split
from engine.diff import Diff, compare
from engine.extract import ImageRef, extract
from engine.fields import learn_fields
from engine.forms import save_font
from engine.functions import KEEP, agrees, candidates, describe
from engine.marking import learn_markings
from engine.match import match, tokens
from engine.properties import spec_of
from engine.recognise import item_lines, items, learn_by_style, learn_target, reasons, trust
from engine.roles import describe_voters, distance, facts, nearest, role_name, separators, style_groups
from engine.scene import Element, area, contains, overlap_1d, touches, union

MODEL_VERSION = 6            # models of an older version are learned again from their stored examples
ONE_OFF = 10                 # so many untouched twins make a single change an exception
ENABLE_FROM = 0.5            # rules below this confidence are shown but start switched off
SAME_ROLE = {"text": 1.7}    # how far apart the same role may look in two example documents (others: 0.45)
CONTENT_WORD_SHARE = 0.34    # text sharing more of its words than this with the document was written for that document
MERELY_OBSERVED = ("margin_left", "page", "comment")
SUPPORTED_ANNOTATIONS = ("Highlight", "Underline", "StrikeOut", "Squiggly", "Square", "Circle")


@dataclass
class Observation:
    pair: int
    element: Element
    before: object
    after: object
    change: int | None           # id of the change it comes from


@dataclass
class Example:
    diff: Diff
    roles: dict[int, str]
    facts: dict[int, dict]
    words: set[str]


def analyse(original: str | Path, processed: str | Path, residual: bool = True) -> Diff:
    a, b = extract(original), extract(processed)
    b, derived = split(a, b)
    diff = compare(a, b, match(a, b), residual)
    if derived:
        diff.derived = derived
        diff.changes += changes_of(derived, a, len(diff.changes))
    return diff


def _save_field_fonts(diffs: list[Diff], assets: Path) -> None:
    """Existing text boxes can get another font too, so every font used by the processed text boxes is kept."""
    for d in diffs:
        names = {e.props["font"] for e in d.processed.of_kind("field") if e.props.get("font")}
        if names:
            with pymupdf.open(d.processed.path) as doc:
                for name in names:
                    save_font(doc, name, assets)


def learn(diffs: list[Diff], assets: Path, zoom_from: str | None = None) -> dict:
    """The model as JSON-compatible data. `zoom_from` ("marks" or "pages") is what the user said decides on enlarged parts. Also marks every change in `diffs` as learned, consequence or not learned."""
    assets.mkdir(parents=True, exist_ok=True)
    roles = _learn_roles(diffs)
    examples = []
    for d in diffs:
        assigned = _assign_exact(len(examples), d.original, roles)
        words = {t for e in d.original.of_kind("text") for t in tokens(e.text)}
        examples.append(Example(d, assigned, facts(d.original, assigned), words))
    names = {r["id"]: r["name"] for r in roles}
    rules: list[dict] = []
    for (kind, prop), observations in _observations(examples).items():
        rules += _learn_property(kind, prop, observations, examples, names)
    with_fields = [any(c.action == "added" and c.kind == "field" for c in d.changes) for d in diffs]
    field_rules, explained = learn_fields(diffs, [shown_parts(d.original) if f else [] for d, f in zip(diffs, with_fields)], assets)
    rules += field_rules
    mark_rules, marked = learn_markings(diffs, _confidence)
    rules += mark_rules
    for index, ids in marked.items():
        explained.setdefault(index, set()).update(ids)
    rules += _learn_insertions(examples, names, assets, explained)
    rules += _learn_pages(examples, assets)
    rules += learn_derivation(diffs, assets, zoom_from)
    _save_field_fonts(diffs, assets)
    for i, rule in enumerate(rules):
        rule["id"] = f"r{i + 1}"
        for pair, change_id in rule["evidence"]:
            change = examples[pair].diff.changes[change_id]
            change.status, change.reason = "learned", f"{rule['where']}: {rule['what']}"
        for fn in [b["fn"] for b in rule.get("branches", [])]:
            if isinstance(fn.get("value"), ImageRef):
                fn["asset"] = _save_image(fn.pop("value"), assets)
    for d in diffs:
        for c in d.changes:
            if c.status == "found":
                c.status = "not_learned"
                c.reason = c.reason or ("The picture of the page differs here, but no text, picture or shape property explains it."
                                        if c.action == "visual" else "No pattern in the examples explains this change.")
    for r in roles:
        r.pop("_keys")
    return {"version": MODEL_VERSION, "roles": roles, "rules": rules, "layout": _learn_layout(examples), "pairs": len(diffs)}


# ---------------------------------------------------------------------------
# Roles and observations
# ---------------------------------------------------------------------------

def _learn_roles(diffs: list[Diff]) -> list[dict]:
    """Styles of the example documents, joined across documents by best mutual resemblance (closest pairs first)."""
    roles: list[dict] = []
    for index, d in enumerate(diffs):
        groups = style_groups(d.original)
        close = sorted((distance(g["features"], r["features"]), i, n) for n, g in enumerate(groups.values()) for i, r in enumerate(roles))
        partner: dict[int, int] = {}
        for apart, i, n in close:
            if apart <= SAME_ROLE.get(roles[i]["kind"], 0.45) and n not in partner and i not in partner.values():
                partner[n] = i
        for n, (key, group) in enumerate(groups.items()):
            if n in partner:
                role = roles[partner[n]]
                role["_keys"].append((index, key))
                role["count"] += len(group["members"])
            else:
                roles.append({"id": f"role{len(roles) + 1}", "kind": group["features"]["kind"], "features": group["features"],
                              "name": role_name(group["features"]), "example": group["example"], "count": len(group["members"]), "_keys": [(index, key)]})
    return roles


def _assign_exact(index: int, scene, roles) -> dict[int, str]:
    groups = style_groups(scene)
    result = {}
    for key, group in groups.items():
        role = next((r for r in roles if (index, key) in r["_keys"]), None) or nearest(group["features"], roles)[0]
        if role:
            result.update({eid: role["id"] for eid in group["members"]})
    return result


def _observations(examples: list[Example]) -> dict[tuple[str, str], list[Observation]]:
    """What happened to every property of every element, including that nothing happened."""
    result: dict[tuple[str, str], list[Observation]] = defaultdict(list)
    for index, ex in enumerate(examples):
        d = ex.diff
        changed = {(c.original, c.prop): c for c in d.changes if c.original is not None and c.action != "added"}
        for e in d.original.elements:
            gone = changed.get((e.id, "present"))
            if e.kind != "document" and not (gone and gone.consequence):
                result[e.kind, "present"].append(Observation(index, e, True, not gone, gone.id if gone else None))
            if e.id not in d.matching.pairs:
                continue
            p = d.processed.by_id[d.matching.pairs[e.id]]
            for prop in dict.fromkeys([*e.props, *p.props]):
                change = changed.get((e.id, prop))
                if prop in MERELY_OBSERVED or (change and change.consequence):
                    continue
                if prop == "space_before" and e.id in d.gap_unknown:
                    continue
                before, after = e.props.get(prop), change.after if change else e.props.get(prop)
                if spec_of(prop, before if before is not None else after).type in ("number", "image") and (before is None or after is None):
                    continue
                result[e.kind, prop].append(Observation(index, e, before, after, change.id if change else None))
    return {k: v for k, v in result.items() if any(o.change is not None for o in v)}


# ---------------------------------------------------------------------------
# One property
# ---------------------------------------------------------------------------

def _fits(fn: dict, prop: str, o: Observation) -> bool:
    if o.change is None and fn["op"] in ("crop", "recolor"):
        return False
    return agrees(fn, prop, o.before, o.after, o.element.text)


def _proposals(prop: str, observations: list[Observation]) -> list[dict]:
    """Candidate functions in order of preference, without repeats."""
    ranked: list[tuple[int, dict]] = []
    for o in observations:
        if o.change is not None:
            ranked += list(enumerate(candidates(prop, o.before, o.after)))
    if spec_of(prop, observations[0].before).type == "number":     # the typical ratio or difference, not one noisy sample
        for op in ("scale", "add"):
            values = [f["value"] for _, f in ranked if f["op"] == op]
            if len(values) > 1:
                rank = min(r for r, f in ranked if f["op"] == op)
                ranked.append((rank, {"op": op, "value": round(median(values), 4)}))
    unique: dict[str, tuple[int, dict]] = {}
    for rank, fn in ranked:
        unique.setdefault(repr({k: v if not isinstance(v, ImageRef) else v.digest for k, v in fn.items()}), (rank, fn))
    return [fn for _, fn in sorted(unique.values(), key=lambda x: x[0])][:60]


def _explain(prop: str, observations: list[Observation]) -> list[tuple[dict, list[Observation]]]:
    """Greedy cover: the function explaining most observations first, then the next for what is left."""
    remaining, result = list(observations), []
    proposals = _proposals(prop, observations)
    while any(o.change is not None for o in remaining):
        best: tuple[float, dict | None, list] = (0, None, [])
        for fn in proposals:
            covered = [o for o in remaining if _fits(fn, prop, o)]
            score = sum(1.0 if o.change is not None else 0.4 for o in covered)
            if any(o.change is not None for o in covered) and score > best[0] + 1e-9:
                best = (score, fn, covered)
        if best[1] is None:
            break
        fn, covered = best[1], best[2]
        if len(covered) < len(remaining):                       # leave untouched elements to "keep" unless all fit
            covered = [o for o in covered if o.change is not None]
        result.append((fn, covered))
        ids = {id(o) for o in covered}
        remaining = [o for o in remaining if id(o) not in ids]
    untouched = [o for o in remaining if o.change is None]
    if untouched:
        result.append((KEEP, untouched))
    return result


def _confidence(count: int, documents: int, conditional: bool) -> float:
    value = 1 - 0.35 / (count ** 0.7)
    value = min(0.98, value + 0.05 * (documents - 1))
    return round(value * (0.82 if conditional else 1.0), 2)


def _learn_property(kind: str, prop: str, observations: list[Observation], examples, names) -> list[dict]:
    pooled = _shared_by_all_roles(kind, prop, observations, examples)
    if pooled:
        return [pooled]
    by_role = defaultdict(list)
    for o in observations:
        by_role[examples[o.pair].roles.get(o.element.id)].append(o)
    rules = []
    for role, group in by_role.items():
        if role is None or not any(o.change is not None for o in group):
            continue
        rule = _learn_for_role(role, kind, prop, group, examples, names)
        if rule:
            rules.append(rule)
    return rules


def _shared_by_all_roles(kind, prop, observations, examples) -> dict | None:
    """One function explaining every element of a kind also holds for styles the examples do not contain."""
    roles = {examples[o.pair].roles.get(o.element.id) for o in observations}
    if len(roles) < 2:
        return None
    parts = _explain(prop, observations)
    if len(parts) != 1 or parts[0][0]["op"] == "keep":
        return None
    fn, covered = parts[0]
    changed = [o for o in covered if o.change is not None]
    if fn["op"] != "substitute" and len({examples[o.pair].roles.get(o.element.id) for o in changed}) < 2:
        return None
    if prop == "present":
        return None
    label = {"text": "All text", "shape": "All shapes", "image": "All pictures"}.get(kind, f"Every {kind}")
    return _rule(None, kind, prop, label, [(fn, covered, [])], examples)


def _learn_for_role(role, kind, prop, group, examples, names) -> dict | None:
    parts = _explain(prop, group)
    if not parts or all(fn["op"] == "keep" for fn, _ in parts):
        for o in group:
            if o.change is not None:
                examples[o.pair].diff.changes[o.change].reason = "The change was seen, but no reusable rule describes it (for example which words were chosen)."
        return None
    # The rule for "everything else" is the most common treatment; ties go to leaving elements alone.
    default = max(parts, key=lambda p: (len(p[1]), p[0]["op"] == "keep"))
    branches = []
    for fn, covered in parts:
        if fn is default[0]:
            continue
        inside = {id(o) for o in covered}
        voters = separators([examples[o.pair].facts[o.element.id] for o in covered],
                            [examples[o.pair].facts[o.element.id] for o in group if id(o) not in inside])
        if not voters:
            for o in covered:
                if o.change is not None:
                    examples[o.pair].diff.changes[o.change].reason = ("Similar elements were treated differently and nothing visible "
                                                                      "in the document tells them apart, so it is unclear when to repeat this.")
            continue
        branches.append((fn, covered, voters))
    if default[0]["op"] != "keep" or branches:
        return _rule(role, kind, prop, names[role], branches + [(default[0], default[1], [])], examples, names)
    return None


def _rule(role, kind, prop, where, branches, examples, names=None) -> dict | None:
    active = [(fn, obs, v) for fn, obs, v in branches if fn["op"] != "keep"]
    evidence = [(o.pair, o.change) for _, obs, _ in active for o in obs if o.change is not None]
    if not evidence:
        return None
    documents = len({p for p, _ in evidence})
    confidence = min(_confidence(len({(o.pair, o.element.id) for o in obs if o.change is not None}) or 1, documents, bool(v)) for _, obs, v in active)
    what = []
    for fn, _, voters in active:
        condition = f", when {describe_voters(voters, names or {})}" if voters else ""
        what.append(describe(fn, prop) + condition)
    warning = ""
    for fn, obs, _ in active:
        warning = warning or _warning(fn, prop, obs, examples)
    changed = [o for _, obs, _ in active for o in obs if o.change is not None]
    alike = sum(o.change is None for _, obs, _ in branches for o in obs)
    if len(changed) == 1 and alike >= ONE_OFF:
        warning = warning or f"Done once, while {alike} similar elements were left alone, so it is probably not a rule."
    alternatives = []
    if len(active) == 1 and not active[0][2]:
        alternatives = [f for f in _proposals(prop, changed) if f != active[0][0] and all(_fits(f, prop, o) for o in changed)
                        and f["op"] in ("set", "scale", "add")]
    return {"type": "property", "role": role, "kind": kind, "property": prop, "where": where, "what": "; ".join(what),
            "branches": [{"fn": fn, "voters": v, "count": len(obs)} for fn, obs, v in branches], "confidence": confidence,
            "enabled": confidence >= ENABLE_FROM and not warning, "warning": warning, "seen": len(changed), "documents": documents,
            "alternatives": [{"fn": f, "what": describe(f, prop)} for f in alternatives if not isinstance(f.get("value"), ImageRef)],
            "evidence": evidence}


def _warning(fn: dict, prop: str, observations: list[Observation], examples) -> str:
    """Why repeating a learned value in another document would be wrong, or ''."""
    if fn["op"] == "set" and spec_of(prop, fn["value"]).type == "text":
        originals = {o.before for o in observations if o.change is not None}
        documents = {o.pair for o in observations if o.change is not None}
        if fn["value"] and (len(originals) < 2 or any(_about_document(fn["value"], examples[o.pair].words) for o in observations)) and len(documents) < 2:
            return "The new wording was written for this document. Switch it on only if every document should get exactly this text."
    if fn["op"] == "set" and isinstance(fn.get("value"), ImageRef) and len({o.before.digest for o in observations}) < 2:
        return "One picture was replaced by another. Switch it on only if similar pictures should all become this one."
    if fn.get("choose") == "words" and len({o.pair for o in observations}) < 2:
        return "Only the exact words of the example are known, not why they were chosen."
    if prop == "target":
        return "The new link target belongs to this document."
    return ""


def _about_document(text: str, words: set[str]) -> bool:
    content = [t for t in tokens(text) if len(t) >= 4 and not t.isdigit()]
    return bool(content) and sum(t in words for t in content) / len(content) > CONTENT_WORD_SHARE


def _save_image(ref: ImageRef, assets: Path) -> str:
    name = f"{hashlib.sha256(ref.digest.encode()).hexdigest()[:16]}.png"
    if not (assets / name).exists():
        with pymupdf.open(ref.path) as doc:
            pix = pymupdf.Pixmap(doc, ref.xref)
            if pix.colorspace is None or pix.colorspace.n > 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            if ref.visible:
                l, t, r, b = ref.visible
                area_shown = pymupdf.IRect(round(l * pix.width), round(t * pix.height), round(r * pix.width), round(b * pix.height))
                part = pymupdf.Pixmap(pix.colorspace, area_shown, pix.alpha)
                part.copy(pix, area_shown)
                pix = part
            pix.save(assets / name)
    return name


# ---------------------------------------------------------------------------
# Added objects
# ---------------------------------------------------------------------------

@dataclass
class Added:
    pair: int
    elements: list[Element]
    box: tuple
    changes: list[int]
    anchor: Element | None = None         # original element it was placed by
    anchor_after: Element | None = None   # the same element in the processed PDF
    mode: str = "page"                    # page | below | beside
    page: int = 0                         # original page


def _learn_insertions(examples: list[Example], names, assets: Path, explained: dict[int, set[int]]) -> list[dict]:
    clusters: dict[tuple, list[Added]] = defaultdict(list)
    for index, ex in enumerate(examples):
        d = ex.diff
        pages = {p: o for o, p in d.matching.pages.items()}
        by_element = {c.processed: c.id for c in d.changes if c.action == "added"}
        for group in d.added_groups:
            elements = [d.processed.by_id[i] for i in group if i not in explained.get(index, ())]
            if not elements or elements[0].page not in pages:
                continue
            added = Added(index, elements, union(e.bbox for e in elements), [by_element[e.id] for e in elements], page=pages[elements[0].page])
            problem = _cannot_insert(elements)
            if problem:
                for c in added.changes:
                    d.changes[c].reason = problem
                continue
            _find_anchor(added, d)
            clusters[_look(elements)].append(added)
    rules = []
    for members in clusters.values():
        rules += _learn_cluster(members, examples, names, assets)
    return rules


def _cannot_insert(elements: list[Element]) -> str:
    for e in elements:
        if e.kind == "annotation" and e.props["subtype"] not in SUPPORTED_ANNOTATIONS:
            return f"Annotations of type {e.props['subtype']} can be recognised but not created."
        if e.kind == "field" and e.props["field_type"] not in ("Text", "CheckBox"):
            return f"Form fields of type {e.props['field_type']} can be recognised but not created."
        if e.kind == "link" and e.props["target"].startswith("page "):
            return "Links to a page of the example document have no counterpart in another document."
        if e.kind == "image" and not e.raw.get("xref"):
            return "This picture is written directly into the page and cannot be copied."
    return ""


def _look(elements: list[Element]) -> tuple:
    parts = set()
    for e in elements:
        p = e.props
        if e.kind == "text":
            parts.add(("text", p["font"], round(p["size"]), p["bold"], p["color"]))
        elif e.kind == "image":
            parts.add(("image", p["pixels"].digest if p.get("pixels") else ""))
        else:
            parts.add((e.kind, p.get("shape") or p.get("subtype") or p.get("field_type") or p.get("target"), p.get("fill"), p.get("stroke")))
    return tuple(sorted(parts, key=repr))


def _find_anchor(added: Added, d: Diff) -> None:
    page = added.elements[0].page
    w, h = d.processed.page_sizes[page]
    back = d.matching.reverse
    own = {e.id for e in added.elements}
    known = [e for e in d.processed.on_page(page, "text", "image") if e.id in back and e.id not in own]
    x0, y0, x1, y1 = added.box
    if area(added.box) > 0.3 * w * h or y0 > 0.93 * h or y1 < 0.05 * h:
        return
    beside = [e for e in known if overlap_1d(y0, y1, e.bbox[1], e.bbox[3]) > 0.5 * min(max(y1 - y0, 0.1), e.height)
              and touches(added.box, e.bbox, 30)]
    level = [] if beside else _on_its_row(added, known)
    if len(beside) == 1 or level:
        added.mode, after = "beside", (beside or level)[0]
    else:
        above = [e for e in known if e.bbox[3] <= y0 + 3 and overlap_1d(x0, x1, e.bbox[0], e.bbox[2]) > 0]
        if len(beside) > 1 or not above:
            return
        after = max(above, key=lambda e: e.bbox[3])
        if y0 - after.bbox[3] > 90:
            return
        added.mode = "below"
    added.anchor_after, added.anchor = after, d.original.by_id[back[after.id]]


def _on_its_row(added: Added, known: list[Element]) -> list[Element]:
    """The text a small object stands level with, however far away in the row; text before it goes first."""
    if any(e.kind not in ("field", "shape") for e in added.elements) or not any(e.kind == "field" for e in added.elements):
        return []
    x0, y0, x1, y1 = added.box
    row = []
    for e in known:
        if e.kind == "text" and not e.props.get("rotation") and (e.bbox[2] <= x0 or e.bbox[0] >= x1):
            size = e.lines[0].words[0].style["size"]
            if y1 - y0 <= 3 * size and min(abs((y0 + y1) / 2 - _line_middle(line)) for line in e.lines) <= 0.6 * size:
                row.append((e.bbox[0] >= x1, max(x0 - e.bbox[2], e.bbox[0] - x1), e))
    return [min(row, key=lambda r: r[:2])[2]] if row else []


def _learn_cluster(members: list[Added], examples, names, assets) -> list[dict]:
    anchored = [m for m in members if m.anchor is not None]
    # Equal place on several pages means "placed on the page", whatever happens to stand next to it.
    spots = Counter((round(m.box[0] / 3), round(m.box[1] / 3)) for m in members)
    if len(anchored) * 2 < len(members) or (len(members) > 1 and spots.most_common(1)[0][1] == len(members) and len({(m.pair, m.page) for m in members}) == len(members)):
        for m in members:
            m.mode, m.anchor, m.anchor_after = "page", None, None
    else:
        mode = Counter(m.mode for m in anchored).most_common(1)[0][0]
        members = [m for m in anchored if m.mode == mode]
    rules = []
    if len(members) > 1 and all(m.anchor is not None and m.anchor.kind == "text" and any(e.kind == "field" for e in m.elements)
                                and all(e.kind in ("field", "shape") for e in m.elements) for m in members):
        recognised = _recognised_rule(members, examples, names, assets)
        if recognised:
            return [recognised]
    by_role = defaultdict(list)
    for m in members:
        by_role[examples[m.pair].roles.get(m.anchor.id) if m.anchor else None].append(m)
    for role, group in by_role.items():
        yes, no = [], []
        chosen = {(m.pair, m.anchor.id if m.anchor else _page_id(examples[m.pair], m.page)) for m in group}
        for index, ex in enumerate(examples):
            pool = [e.id for e in ex.diff.original.elements if (e.kind == "page" if role is None else ex.roles.get(e.id) == role)]
            for eid in pool:
                (yes if (index, eid) in chosen else no).append(ex.facts[eid])
        voters = separators(yes, no)
        warning = ""
        if no and not voters:
            warning = "Where it was added follows no visible pattern in the examples."
        rules.append(_insertion_rule(group, role, voters, warning, examples, names, assets))
    return rules


def _recognised_rule(members: list[Added], examples: list[Example], names, assets) -> dict | None:
    """Fields beside or below text: which texts get one is learned from what they mean, how they look and where they stand."""
    units, picked, source, found = [], [], [], {}
    for index in sorted({m.pair for m in members}):
        own = items(examples[index].diff.original)
        for m in (m for m in members if m.pair == index):
            choices = [u for u in own if u.element == m.anchor.id]
            if m.mode == "below" or len(m.anchor.lines) != len(m.anchor_after.lines):
                found[id(m)] = choices[-1]
                continue
            level = min(range(len(m.anchor.lines)), key=lambda n: abs((m.box[1] + m.box[3]) / 2 - _line_middle(m.anchor_after.lines[n])))
            found[id(m)] = next(u for u in choices if any(line is m.anchor.lines[level] for line in item_lines(m.anchor, u.span)))
        picked += [any(u is f for f in found.values()) for u in own]
        units += own
        source += [index] * len(own)
    target = learn_by_style(units, picked, source) or learn_target(units, picked, source)
    if target is None:
        return None
    roles = Counter(examples[m.pair].roles.get(m.anchor.id) for m in members)
    rule = _insertion_rule(members, roles.most_common(1)[0][0], [], "", examples, names, assets)
    samples = list(dict.fromkeys(found[id(m)].text for m in members))
    side = "Below" if members[0].mode == "below" else "Beside"
    confidence = trust(target, _confidence(len(members), len({m.pair for m in members}), False))
    check = target.get("check")
    rule |= {"where": f"{side} texts like " + ", ".join(f"“{s[:40]}{'…' if len(s) > 40 else ''}”" for s in samples[:3]), "what": rule["what"] + f", recognised by {reasons(target)}", "target": target,
             "confidence": confidence, "enabled": confidence >= ENABLE_FROM, "warning": "" if confidence >= ENABLE_FROM else "The chosen texts have too little in common to recognise others like them.",
             "note": (f"Tested on parts of the samples it had not seen: {check['found']} of {check['of']} found, {check['wrong']} wrong." if check else "")
             + ("" if target["language"] or target.get("by") == "style" else " The language model is not installed, so only the form of the text was used, not its meaning.")}
    if members[0].mode == "beside":
        rule["place"] = _place_beside(members, examples, [_lines_after(m, found[id(m)].span) for m in members])
    return rule


def _line_middle(line) -> float:
    return line.baseline - 0.32 * line.words[0].style["size"]


def _lines_after(m: Added, span: tuple[int, int]) -> list:
    """The lines of the chosen text in the processed PDF."""
    same = [len(line.words) for line in m.anchor.lines] == [len(line.words) for line in m.anchor_after.lines]
    return item_lines(m.anchor_after, span) if same else m.anchor_after.lines


def _place_beside(members: list[Added], examples: list[Example], lines: list[list]) -> dict:
    """Relative to the line of text it stands at, so other letter sizes and longer texts change nothing."""
    middle = lambda box: (box[1] + box[3]) / 2
    ends = {}
    for which, n in (("last", -1), ("first", 0)):
        ends[which] = median(abs(middle(m.box) - _line_middle(own[n])) for m, own in zip(members, lines))
    left_of_text = median(m.box[2] - own[0].bbox[0] for m, own in zip(members, lines)) < 5
    which = min(ends, key=lambda k: (round(ends[k]), k == ("last" if left_of_text else "first")))
    n = -1 if which == "last" else 0
    at_line = [replace(m, anchor_after=replace(m.anchor_after, bbox=own[n].bbox)) for m, own in zip(members, lines)]
    place = _fit_place(at_line, examples)
    return {"left": place["left"], "right": place["right"], "line": which, "middle": round(median(middle(m.box) - _line_middle(own[n]) for m, own in zip(members, lines)), 2),
            "height": round(median(m.box[3] - m.box[1] for m in members), 2)}


def _page_id(ex: Example, page: int) -> int:
    return next(e.id for e in ex.diff.original.of_kind("page") if e.page == page)


def _insertion_rule(group: list[Added], role, voters, warning, examples, names, assets) -> dict:
    model = max(group, key=lambda m: len(m.elements))
    d = examples[model.pair].diff
    x0, y0, x1, y1 = model.box
    parts, slots = [], []
    for e in model.elements:
        props = {k: v for k, v in e.props.items() if k not in ("pixels", "left", "right_inset", "top", "page_start", "space_before")}
        part = {"kind": e.kind, "box": [round(e.bbox[0] - x0, 2), round(e.bbox[1] - y0, 2), round(e.bbox[2] - x0, 2), round(e.bbox[3] - y0, 2)], "props": props,
                "origin": [round(e.lines[0].words[0].x - x0, 2), round(e.lines[0].baseline - y0, 2)] if e.kind == "text" else None}
        if e.kind == "text":
            part["text"], part["slot"] = _wording(e, group, examples)
            part["leading"] = props["line_spacing"] or 1.45
            if part["slot"]:
                slots.append({"part": len(parts), "example": e.text})
        if e.kind == "shape":
            part["items"] = _portable_items(e, x0, y0)
        if e.kind == "image":
            part["asset"] = _save_image(e.props["pixels"], assets)
        parts.append(part)
    place = _fit_place(group, examples)
    documents = len({m.pair for m in group})
    confidence = _confidence(len(group), documents, bool(voters))
    caption = next((p["text"] for p in parts if p["kind"] == "text" and not p["slot"]), "")
    kinds = Counter(p["kind"] for p in parts)
    what = f"add {'“' + caption[:40] + '” ' if caption else ''}({', '.join(f'{n} {k}' + ('s' if n > 1 else '') for k, n in kinds.items())})"
    where = "On the page" if role is None else f"{'Below' if group[0].mode == 'below' else 'At'} “{names.get(role, '?').lower()}”"
    if voters:
        what += f", when {describe_voters(voters, names)}"
    if slots:
        what += "; its text is specific to each document, so you are asked for it"
    return {"type": "insert", "role": role, "kind": "object", "property": "present", "where": where, "what": what, "voters": voters, "mode": group[0].mode,
            "place": place, "parts": parts, "slots": slots, "size": [round(x1 - x0, 2), round(y1 - y0, 2)], "confidence": confidence,
            "page_size": list(d.processed.page_sizes[model.elements[0].page]),
            "enabled": confidence >= ENABLE_FROM and not warning, "warning": warning, "seen": len(group), "documents": documents, "alternatives": [],
            "evidence": [(m.pair, c) for m in group for c in m.changes]}


def _wording(e: Element, group: list[Added], examples) -> tuple[str, bool]:
    """The reusable text of an added element, and whether it has to be written anew for every document."""
    page, pages = e.page + 1, len(examples[group[0].pair].diff.processed.page_sizes)
    versions = []
    for m in group:
        texts = [x for x in m.elements if x.kind == "text"]
        twin = min(texts, key=lambda x: abs((x.bbox[1] - m.box[1]) - (e.bbox[1] - union(y.bbox for y in group[0].elements)[1])), default=None)
        if twin:
            versions.append((twin.text, twin.page + 1, len(examples[m.pair].diff.processed.page_sizes)))
    if len({v[0] for v in versions}) > 1:
        import re
        for pattern in (lambda t, n, c: re.sub(rf"\b{n}\b", "{page}", t, count=1).replace(str(c), "{pages}") if c != n else re.sub(rf"\b{n}\b", "{page}", t, count=1),
                        lambda t, n, c: re.sub(rf"\b{n}\b", "{page}", t, count=1)):
            forms = {pattern(*v) for v in versions}
            if len(forms) == 1 and "{page}" in next(iter(forms)):
                return next(iter(forms)), False
        return e.text, True
    repeated = len(versions) > 1
    return e.text, not repeated and _about_document(e.text, examples[group[0].pair].words)


def _portable_items(e: Element, x0: float, y0: float) -> list:
    result = []
    for d in e.raw["drawings"]:
        items = []
        for item in d["items"]:
            points = []
            for v in item[1:]:
                if isinstance(v, pymupdf.Point):
                    points.append([v.x - x0, v.y - y0])
                elif isinstance(v, pymupdf.Rect):
                    points += [[v.x0 - x0, v.y0 - y0], [v.x1 - x0, v.y1 - y0]]
                elif isinstance(v, pymupdf.Quad):
                    points += [[p.x - x0, p.y - y0] for p in (v.ul, v.ur, v.ll, v.lr)]
            items.append([item[0], points])
        result.append({"items": items, "close": bool(d.get("closePath")), "even_odd": bool(d.get("even_odd"))})
    return result


def _fit_place(group: list[Added], examples) -> dict:
    """Each edge is described relative to whatever it keeps the most constant distance to."""
    def spread(values):
        return max(values) - min(values)

    def edge(index: int) -> dict:
        options = []
        page_w = [examples[m.pair].diff.processed.page_sizes[m.elements[0].page][0] for m in group]
        if group[0].anchor_after is not None:
            for name, corner in (("anchor_left", 0), ("anchor_right", 2)):
                values = [m.box[index] - m.anchor_after.bbox[corner] for m in group]
                level = group[0].mode == "beside" and name == "anchor_left" and index == 0      # follows the text, not the page
                near = corner == index and (index == 0 or group[0].mode == "beside" or abs(median(values)) <= 3)
                options.append((round(spread(values), 1), 0 if near and abs(median(values)) <= 14 else 0.9 if level else 3, name, median(values)))
        values = [m.box[index] for m in group]
        options.append((round(spread(values), 1), 1 if index == 0 else 2, "page_left", median(values)))
        values = [m.box[index] - w for m, w in zip(group, page_w)]
        options.append((round(spread(values), 1), 2 if index == 0 else 1, "page_right", median(values)))
        if index == 2:
            values = [m.box[2] - m.box[0] for m in group]
            wide = median(values) > 0.45 * median(page_w)
            options.append((round(spread(values), 1), 2 if wide else 0.5, "width", median(values)))
        best = min(options, key=lambda o: (o[0] > 2.0, o[0] if o[0] > 2.0 else 0, o[1]))
        return {"from": best[2], "offset": round(best[3], 2)}

    place = {"left": edge(0), "right": edge(2)}
    if group[0].mode == "page":
        heights = [examples[m.pair].diff.processed.page_sizes[m.elements[0].page][1] for m in group]
        tops, bottoms = [m.box[1] for m in group], [m.box[1] - h for m, h in zip(group, heights)]
        from_top = median(tops) < 0.5 * median(heights) if abs(spread(tops) - spread(bottoms)) < 1 else spread(tops) < spread(bottoms)
        place["top"] = {"from": "page_top" if from_top else "page_bottom", "offset": round(median(tops if from_top else bottoms), 2)}
        return place
    if group[0].mode == "beside":
        place["top"] = {"from": "anchor_top", "offset": round(median(m.box[1] - m.anchor_after.bbox[1] for m in group), 2)}
        place["bottom"] = {"from": "anchor_bottom", "offset": round(median(m.box[3] - m.anchor_after.bbox[3] for m in group), 2)}
        return place
    place["top"] = {"from": "anchor_bottom", "offset": round(median(m.box[1] - m.anchor_after.bbox[3] for m in group), 2)}
    gaps = []
    for m in group:
        scene, own = examples[m.pair].diff.processed, {e.id for e in m.elements}
        below = [e for e in scene.on_page(m.elements[0].page, "text", "image") if e.id not in own and e.bbox[1] >= m.box[3] - 2
                 and overlap_1d(e.bbox[0], e.bbox[2], m.box[0], m.box[2]) > 0]
        if below:
            gaps.append(min(e.bbox[1] for e in below) - m.box[3])
    gaps = [g for g in gaps if g < 90]
    place["gap_after"] = round(median(gaps), 2) if gaps else round(max(4.0, place["top"]["offset"]), 2)
    return place


# ---------------------------------------------------------------------------
# Whole pages and layout behaviour
# ---------------------------------------------------------------------------

def _learn_pages(examples: list[Example], assets: Path) -> list[dict]:
    rules = []
    for index, ex in enumerate(examples):
        d = ex.diff
        total = len(d.processed.page_sizes)
        for c in [c for c in d.changes if c.action == "added" and c.kind == "page"]:
            at = "start" if c.processed_page < min(d.matching.pages.values(), default=0) else "end" if c.processed_page > max(d.matching.pages.values(), default=0) else ""
            text = " ".join(e.text for e in d.processed.on_page(c.processed_page, "text"))
            if not at:
                c.reason = f"A page was inserted in the middle (page {c.processed_page + 1} of {total}); where to repeat it is not clear from the examples."
                continue
            name = f"page_{index}_{c.processed_page}.pdf"
            with pymupdf.open(d.processed.path) as src, pymupdf.open() as out:
                out.insert_pdf(src, from_page=c.processed_page, to_page=c.processed_page)
                out.save(assets / name, garbage=4, deflate=True)
            warning = "The added page was written for this document." if _about_document(text, ex.words) else ""
            rules.append({"type": "page", "role": None, "kind": "page", "property": "present", "where": f"At the {at} of the document",
                          "what": "add the page from the example", "at": at, "asset": name, "confidence": _confidence(1, 1, False), "enabled": not warning,
                          "warning": warning, "seen": 1, "documents": 1, "alternatives": [], "evidence": [(index, c.id)]})
    return rules


def _learn_layout(examples: list[Example]) -> dict:
    """Whether content below moves when something grows, per role: measured on the examples, not assumed."""
    still, flowed = Counter(), Counter()
    for ex in examples:
        still.update(ex.roles.get(i) for i in ex.diff.still)
        flowed.update(ex.roles.get(i) for i in ex.diff.flowed)
    fixed_roles = [r for r in still if r and still[r] > flowed[r]]
    return {"moves": sum(flowed.values()) > sum(still.values()), "fixed_roles": fixed_roles, "moving_roles": [r for r in flowed if r and flowed[r] >= still[r]]}


__all__ = ["analyse", "learn", "contains"]

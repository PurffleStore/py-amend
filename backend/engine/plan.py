"""Model + new document -> what each element should become. Nothing is modified here."""
from dataclasses import dataclass, field

from engine.derive import shown_parts
from engine.expand import DerivationPlan, divide, marks_for
from engine.fields import FieldSpot, describe_style, locate
from engine.functions import apply
from engine.marking import Marking, describe_marking, find_markings
from engine.marks import Marks
from engine.properties import same, show, spec_of
from engine.recognise import Doubt, decide, items, usable
from engine.roles import assign, facts, holds, is_only_counted
from engine.scene import Element, Scene, same_row
from engine.segment import Part

VOTE = 0.5                   # share of the separating circumstances that must hold


@dataclass
class Insertion:
    rule: dict
    page: int
    anchor: int | None       # element id, None when placed on the page itself
    texts: dict[int, str] = field(default_factory=dict)      # part index -> wording
    span: tuple[int, int] | None = None                      # the words of the anchor it belongs to; None: all
    box: tuple | None = None                                 # where those words are


@dataclass
class Plan:
    targets: dict[int, dict] = field(default_factory=dict)   # element id -> {property: new value}
    reasons: dict[tuple[int, str], str] = field(default_factory=dict)
    insertions: list[Insertion] = field(default_factory=list)
    derivation: DerivationPlan = field(default_factory=DerivationPlan)
    parts: list[Part] = field(default_factory=list)          # parts of the pages that get a page of their own
    marks: Marks = field(default_factory=dict)               # areas marked in the document, before anything is edited
    pages: list[dict] = field(default_factory=list)          # whole-page rules
    field_rules: list[dict] = field(default_factory=list)
    fields: list[FieldSpot] = field(default_factory=list)
    markings: list[Marking] = field(default_factory=list)    # highlights and the like
    unsure: list[Doubt] = field(default_factory=list)        # left alone, for the user to decide
    accepted: set[str] = field(default_factory=set)          # uncertain ones the user wants
    moves: bool = False
    fixed: set[int] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)
    roles: dict[int, str] = field(default_factory=dict)

    def set(self, element: Element, prop: str, value, reason: str = "") -> None:
        self.targets.setdefault(element.id, {})[prop] = value
        self.reasons[element.id, prop] = reason


def make_plan(scene: Scene, model: dict, slot_texts: dict[str, str] | None = None, accepted: set[str] | None = None, marks: Marks | None = None) -> Plan:
    """`marks`: the areas the user wants enlarged in this document, instead of what the model would choose."""
    plan = Plan(moves=model["layout"]["moves"], accepted=set(accepted or ()))
    plan.roles = assign(scene, model["roles"])
    context = facts(scene, plan.roles)
    for e in scene.elements:
        if plan.roles.get(e.id) in model["layout"]["fixed_roles"]:
            plan.fixed.add(e.id)
        elif e.kind == "text" and _in_page_margin(e, scene) and plan.roles.get(e.id) not in model["layout"]["moving_roles"]:
            plan.fixed.add(e.id)                        # running headers and footers stay unless seen moving
    for rule in model["rules"]:
        if not rule["enabled"]:
            continue
        if rule.get("target") and not usable(rule["target"]):
            plan.notes.append(f"“{rule['where']}” was skipped: this pattern was learned with the language model, which is missing on this computer.")
            continue
        if rule["type"] == "mark":
            found = find_markings(rule, scene, plan.accepted, plan.unsure)
            plan.markings += found
            if not found:
                plan.notes.append(f"Nothing was marked for “{rule['where']}”: no text in this PDF is close enough to the samples.")
        if rule["type"] == "property":
            _plan_property(rule, scene, plan, context)
        elif rule["type"] == "insert":
            _plan_insertion(rule, scene, plan, context, slot_texts or {})
        elif rule["type"] == "page":
            plan.pages.append(rule)
        elif rule["type"] == "canvas":
            plan.derivation.canvas = rule
        elif rule["type"] == "derive":
            plan.derivation.derive = rule
        elif rule["type"] == "fields":
            plan.field_rules.append(rule)
        elif rule["type"] == "button":
            plan.derivation.buttons = (plan.derivation.buttons or []) + [rule]
    _plan_pages(scene, plan, marks)
    unknown = [e for e in scene.of_kind("text") if e.id not in plan.roles]
    if unknown:
        examples = ", ".join(e.label() for e in unknown[:3])
        plan.notes.append(f"{len(unknown)} text element(s) look like nothing in the training PDFs and were left as they are ({examples}).")
    return plan


def _plan_pages(scene: Scene, plan: Plan, wanted: Marks | None) -> None:
    """Enlarged pages and form fields. What the document already has is not made a second time."""
    d = plan.derivation
    if d.derive or plan.field_rules:
        d.made = shown_parts(scene)
    if d.derive and d.made and wanted:
        d.derive, d.canvas = d.derive | {"at": "end"}, None      # beside the enlarged pages it has
    elif d.derive and d.made:
        plan.notes.append(f"This PDF already has {len(d.made)} enlarged page(s) with links, so none were added; the other learned changes were applied to them.")
        d.looks = {"part": d.derive.get("looks")} | {b["leads"]: b.get("looks") for b in d.buttons or [] if b["leads"]}
        d.looks["next"] = d.looks.get("next") or d.looks.get("previous")
        d.derive = d.canvas = d.buttons = None
    if d.canvas and all(abs(a - b) < 1 for size in scene.page_sizes for a, b in zip(size, d.canvas["size"])):
        d.canvas = None                                       # the pages have the new size already
    if d.derive:
        plan.marks = wanted or marks_for(scene, d.derive)
        plan.parts = divide(scene, d.derive, plan.marks)
        if wanted:
            count = sum(map(len, wanted.values()))
            if len(plan.parts) < count:
                plan.notes.append(f"{count - len(plan.parts)} of the {count} places to enlarge have no content of their own, so they got no enlarged page.")
        else:
            _note_unmarked(scene, plan)
    plan.fields = locate(scene, plan.field_rules, d.made, plan.accepted, plan.unsure)
    if plan.field_rules and not plan.fields:
        plan.notes.append("No place for a form field was found: the document has no writing line or empty box like those in the examples.")


def _note_unmarked(scene: Scene, plan: Plan) -> None:
    learned = plan.derivation.derive["policy"].get("marks")
    if not learned or not learned["required"]:
        return
    bare = [str(n + 1) for n in range(len(scene.page_sizes)) if n not in plan.marks]
    if not plan.marks:
        plan.notes.append("Nothing was enlarged, because this PDF has no marked areas. This model enlarges only what is marked with the pen, as in its sample.")
    elif bare:
        plan.notes.append(f"Nothing is marked on page {', '.join(bare)}, so nothing was enlarged there.")


def _in_page_margin(e: Element, scene: Scene) -> bool:
    h = scene.page_sizes[e.page][1]
    return len(e.lines) <= 2 and (e.bbox[1] > 0.91 * h or e.bbox[3] < 0.06 * h)


def _frame_between(scene: Scene, above: Element, e: Element) -> bool:
    """Whether the upper edge of something surrounding `e` (box, drawn frame, picture) lies between the two."""
    return above.container != e.container and above.id != e.container or any(
        above.bbox[3] - 2 <= o.bbox[1] <= e.bbox[1] + 1 and o.bbox[3] >= e.bbox[3] and o.bbox[0] <= e.bbox[0] + 3 and o.bbox[2] >= e.bbox[2] - 3
        for o in scene.on_page(e.page, "shape", "image") if o.id not in (e.id, above.id))


def _plan_property(rule: dict, scene: Scene, plan: Plan, context: dict) -> None:
    prop = rule["property"]
    counted = [b for b in rule["branches"] if is_only_counted(b["voters"])]
    if counted:
        plan.notes.append(f"“{rule['what']}” was left out: the sample shows it only at one counted place, which is something else in this PDF.")
        rule = rule | {"branches": [b for b in rule["branches"] if b not in counted]}
    for e in scene.elements:
        if e.kind != rule["kind"] or (rule["role"] is not None and plan.roles.get(e.id) != rule["role"]):
            continue
        value = True if prop == "present" else e.props.get(prop)
        above = scene.by_id.get(e.pred)
        if prop == "space_before" and above is not None and _frame_between(scene, above, e):
            continue                                    # the distance across the border of a box is not paragraph spacing
        if value is None and spec_of(prop).type in ("number", "image", "text"):
            continue
        scored = [(holds(b["voters"], context[e.id]), i) for i, b in enumerate(rule["branches"]) if b["voters"]]
        best = max(scored, default=(0.0, -1), key=lambda s: (s[0], -s[1]))
        branch = rule["branches"][best[1]] if best[0] >= VOTE else next((b for b in rule["branches"] if not b["voters"]), None)
        if branch is None:
            continue
        new = apply(branch["fn"], value, e.text)
        if isinstance(new, dict) or not same(prop, value, new):
            plan.set(e, prop, new, rule["id"])


def _plan_insertion(rule: dict, scene: Scene, plan: Plan, context: dict, slot_texts: dict[str, str]) -> None:
    texts = {s["part"]: slot_texts.get(f"{rule['id']}:{s['part']}", "").strip() for s in rule["slots"]}
    if rule.get("target"):
        busy = [e for e in scene.of_kind("field") if e.props["field_type"] in ("Text", "CheckBox")]
        found = decide(rule, items(scene), plan.accepted, plan.unsure, rule["what"].split(",")[0])
        found = [u for u, _ in found if not any(b.page == u.page and same_row(b.bbox, u.box, 0.5) for b in busy)]          # it has one already
        plan.insertions += [Insertion(rule, u.page, u.element, texts, u.span, u.box) for u in found]
        if not found:
            plan.notes.append(f"No matching place was found for: {rule['what']}.")
        return
    elif rule["role"] is None:
        spots = [(e, None) for e in scene.of_kind("page")]
    else:
        spots = [(e, e.id) for e in scene.elements if plan.roles.get(e.id) == rule["role"]]
    chosen = [(e, a) for e, a in spots if not rule["voters"] or holds(rule["voters"], context[e.id]) >= VOTE]
    if not chosen:
        plan.notes.append(f"No matching place was found for: {rule['what']}.")
        return
    if any(not t for t in texts.values()):
        caption = next((p["text"] for p in rule["parts"] if p["kind"] == "text" and not p["slot"]), "the added object")
        plan.notes.append(f"“{caption}” was not added: it needs text written for this document.")
        return
    plan.insertions += [Insertion(rule, e.page, a, texts) for e, a in chosen]


def preview(scene: Scene, plan: Plan, model: dict) -> list[dict]:
    """The plan in readable form for the interface."""
    names = {r["id"]: r["name"] for r in model["roles"]}
    rows = []
    for eid, props in plan.targets.items():
        e = scene.by_id[eid]
        for prop, value in props.items():
            before = e.props.get(prop)
            edit = isinstance(value, dict)
            rows.append({"element": e.label(), "role": names.get(plan.roles.get(eid), ""), "page": e.page, "box": e.bbox, "property": spec_of(prop, before).label,
                         "is_color": spec_of(prop, before).type == "color", "before": show(prop, before) if prop != "present" else "present",
                         "after": "edited picture" if edit else "removed" if prop == "present" else show(prop, value), "rule": plan.reasons.get((eid, prop), "")})
    for i in plan.insertions:
        at = scene.by_id.get(i.anchor) if i.rule.get("target") else None
        words = " ".join(w.text for line in at.lines for w in line.words).split(" ")[slice(*i.span)] if at else []
        rows.append({"element": f"“{' '.join(words)[:70]}”" if at else i.rule["what"], "role": "", "page": i.page, "box": i.box, "property": "Added object", "is_color": False, "before": "", "after": i.rule["what"].split(",")[0] if at else "added", "rule": i.rule["id"]})
    rows += [describe_marking(m) for m in plan.markings]
    row = lambda element, page, box, prop, before, after, rule: rows.append({"element": element, "role": "", "page": page, "box": box, "property": prop,
                                                                            "is_color": False, "before": before, "after": after, "rule": rule["id"]})
    if plan.derivation.canvas:
        w, h = plan.derivation.canvas["size"]
        for n, (old_w, old_h) in enumerate(scene.page_sizes):
            row(f"Page {n + 1}", n, None, "Larger page", f"{old_w:.0f} × {old_h:.0f} pt", f"{w:.0f} × {h:.0f} pt", plan.derivation.canvas)
    for k, part in enumerate(plan.parts):
        inside = [e for e in scene.on_page(part.page, "text") if e.id not in part.hidden and part.box[1] <= (e.bbox[1] + e.bbox[3]) / 2 <= part.box[3]
                  and part.box[0] <= (e.bbox[0] + e.bbox[2]) / 2 <= part.box[2]]
        label = min(inside, key=lambda e: e.bbox[1]).label() if inside else "Picture"
        row(label, part.page, part.box, "Enlarged on a new page", f"part of page {part.page + 1}", f"enlarged page {k + 1}", plan.derivation.derive)
    for f in plan.fields:
        rows.append({"element": f"Text box “{f.name}”" if f.style["field_type"] == "Text" else f"Check box “{f.name}”", "role": "", "page": f.page, "box": f.box,
                     "property": "Added form field", "is_color": False, "before": "", "after": describe_style(f.style), "rule": f.rule})
    for purpose, look in plan.derivation.looks.items():
        count = {"part": len(plan.derivation.made), "source": len(plan.derivation.made)}.get(purpose)
        if look and count:
            rows.append({"element": "Clickable areas" if purpose == "part" else "Close buttons", "role": "", "page": 0, "box": None, "property": "Look when the mouse is over it",
                         "is_color": False, "before": "", "after": f"{look.get('hover')} ({count} buttons)", "rule": ""})
    for p in plan.pages:
        rows.append({"element": p["where"], "role": "", "page": 0, "box": None, "property": "Added page", "is_color": False, "before": "", "after": "added", "rule": p["id"]})
    return rows

"""What part an element plays in its document, expressed relative to that document.

A 14 pt bold line in an 10 pt document and an 18 pt bold line in a 13 pt document look alike here. That is what lets a
pattern learned on one PDF find its counterpart in another one, without names such as "heading" being programmed in.
"""
import math
import re
from collections import Counter, defaultdict

from engine.match import tokens
from engine.properties import color_distance
from engine.scene import Element, Scene

# How much a difference counts, and how far apart two styles may be and still play the same role.
TEXT_WEIGHTS = {"size_ratio": 3.0, "bold": 0.8, "italic": 0.5, "is_body": 0.7, "rank": 0.8, "length": 0.25, "body_color": 0.4,
                "body_font": 0.3, "margin": 1.2, "caps": 0.3, "boxed": 0.5}
LIMITS = {"text": 1.7, "shape": 1.3, "image": 2.2}


def style_key(e: Element, scene: Scene) -> tuple:
    p = e.props
    if e.kind == "text":
        return ("text", round(p["size"] * 2) / 2, p["bold"], p["italic"], p["font"], p["color"], _in_margin(e, scene), e.container is not None)
    if e.kind == "shape":
        return "shape", p["shape"], p["fill"], p["stroke"]
    if e.kind == "image":
        return "image", round(math.log2(max(e.width, 1) / scene.page_sizes[e.page][0]))
    if e.kind == "link":
        return "link", p["target"].startswith("page ")
    return e.kind, p.get("field_type") or p.get("subtype")


def _in_margin(e: Element, scene: Scene) -> bool:
    height = scene.page_sizes[e.page][1]
    return len(e.lines) <= 2 and (e.bbox[1] > 0.91 * height or e.bbox[3] < 0.06 * height)


def style_groups(scene: Scene) -> dict[tuple, dict]:
    """Every distinct style in the document with its document-relative description."""
    members = defaultdict(list)
    for e in scene.elements:
        members[style_key(e, scene)].append(e)
    texts = scene.of_kind("text")
    weight = Counter()
    for e in texts:
        weight[(round(e.props["size"] * 2) / 2, e.props["font"], e.props["color"])] += len(e.text)
    body_size, body_font, body_color = weight.most_common(1)[0][0] if weight else (10.0, "", "#000000")
    sizes = sorted({round(e.props["size"] * 2) / 2 for e in texts if e.props["size"] > body_size + 0.4}, reverse=True)
    result = {}
    for key, es in members.items():
        e = es[0]
        f: dict = {"kind": e.kind}
        if e.kind == "text":
            size = round(e.props["size"] * 2) / 2
            f.update(size_ratio=math.log(e.props["size"] / body_size), bold=float(e.props["bold"]), italic=float(e.props["italic"]),
                     is_body=float(abs(size - body_size) < 0.3 and not e.props["bold"]),
                     rank=1 / (1 + sizes.index(size)) if size in sizes else 0.0,
                     length=math.log2(1 + sum(len(x.text.split()) for x in es) / len(es)),
                     body_color=float(color_distance(e.props["color"], body_color) < 40), body_font=float(e.props["font"] == body_font),
                     margin=float(_in_margin(e, scene)), caps=float(all(x.text.isupper() for x in es)), boxed=float(e.container is not None))
        elif e.kind == "shape":
            w, h = scene.page_sizes[e.page]
            f.update(shape=e.props["shape"], fill=e.props["fill"], stroke=e.props["stroke"],
                     extent=math.log2(1 + sum(x.width / w + x.height / h for x in es) / len(es) * 4))
        elif e.kind == "image":
            f.update(extent=math.log2(sum(x.width for x in es) / len(es) / scene.page_sizes[e.page][0]))
        else:
            f.update(type=str(key[1]))
        result[key] = {"features": f, "members": [x.id for x in es], "example": e.label()}
    return result


def distance(a: dict, b: dict) -> float:
    if a["kind"] != b["kind"]:
        return math.inf
    if a["kind"] == "text":
        return sum(w * abs(a[k] - b[k]) for k, w in TEXT_WEIGHTS.items())
    if a["kind"] == "shape":
        return (0.9 * (a["shape"] != b["shape"]) + min(1.2, color_distance(a["fill"], b["fill"]) / 150)
                + min(1.2, color_distance(a["stroke"], b["stroke"]) / 150) + 0.2 * abs(a["extent"] - b["extent"]))
    if a["kind"] == "image":
        return abs(a["extent"] - b["extent"])
    return 0.0 if a["type"] == b["type"] else math.inf


def nearest(features: dict, roles: list[dict]) -> tuple[dict | None, float]:
    """The learned role closest to a style, or None when nothing in the training material resembles it."""
    scored = [(distance(features, r["features"]), i) for i, r in enumerate(roles)]
    best = min(scored, default=(math.inf, -1))
    if best[0] > LIMITS.get(features["kind"], 0.5):
        return None, best[0]
    return roles[best[1]], best[0]


def assign(scene: Scene, roles: list[dict]) -> dict[int, str]:
    result = {}
    for group in style_groups(scene).values():
        role, _ = nearest(group["features"], roles)
        if role:
            result.update({eid: role["id"] for eid in group["members"]})
    return result


def role_name(features: dict) -> str:
    """A readable description, generated from the features (for the interface only; nothing depends on it)."""
    kind = features["kind"]
    if kind == "text":
        if features["margin"]:
            return "Small text in the page margin" if features["size_ratio"] <= 0 else "Text in the page margin"
        where = " inside a box" if features["boxed"] else ""
        look = "bold " if features["bold"] else "italic " if features["italic"] else ""
        if features["is_body"]:
            return f"Main text{where}"
        ratio = math.exp(features["size_ratio"])
        if ratio > 1.04:
            rank = "Largest" if features["rank"] == 1 else "Larger"
            return f"{rank} {look}text{where} ({ratio:.2g} × main text)"
        return f"{look.capitalize() or 'Smaller '}text{where} ({ratio:.2g} × main text)" if ratio < 0.96 else f"{look.capitalize() or 'Differently coloured '}text{where}"
    if kind == "shape":
        colors = " with ".join(x for x in (f"fill {features['fill']}" if features["fill"] else "", f"border {features['stroke']}" if features["stroke"] else "") if x)
        return f"{features['shape'].capitalize()} ({colors})"
    if kind == "image":
        return f"Pictures about {2 ** features['extent']:.0%} of the page wide"
    return {"page": "Pages", "document": "Document properties"}.get(kind, f"{kind.capitalize()}s")


# ---------------------------------------------------------------------------
# Context: tells apart elements that play the same role
# ---------------------------------------------------------------------------

FACT_WEIGHTS = {"after_role": 2.0, "before_role": 2.0, "is_first": 1.5, "is_last": 1.5, "position": 1.0, "empty": 6.0}
NUMERIC_WEIGHT = 0.5


def facts(scene: Scene, roles: dict[int, str]) -> dict[int, dict]:
    """Observable circumstances of every element: neighbours, order, form of the text, size and position."""
    result: dict[int, dict] = {}
    flow = sorted((e for e in scene.elements if e.kind in ("text", "image", "shape")), key=lambda e: (e.page, e.bbox[1], e.bbox[0]))
    readable = [e for e in flow if e.kind != "shape"]
    neighbours = {e.id: (readable[i - 1] if i else None, readable[i + 1] if i + 1 < len(readable) else None) for i, e in enumerate(readable)}
    by_role = defaultdict(list)
    for e in flow + scene.of_kind("page", "link", "field", "annotation", "document"):
        by_role[roles.get(e.id)].append(e.id)
    order = {eid: (i, len(ids)) for ids in by_role.values() for i, eid in enumerate(ids)}
    pages = len(scene.page_sizes)
    for e in scene.elements:
        index, count = order.get(e.id, (0, 1))
        w, h = scene.page_sizes[e.page] if scene.page_sizes else (1, 1)
        f = {"is_first": index == 0, "is_last": index == count - 1, "position": index + 1,
             "on_first_page": e.page == 0, "on_last_page": e.page == pages - 1}
        if e.kind in ("text", "image", "shape"):
            before, after = neighbours.get(e.id, (None, None))
            f.update(after_role=roles.get(before.id, "?") if before else "start", before_role=roles.get(after.id, "?") if after else "end",
                     first_on_page=before is None or before.page != e.page, last_on_page=after is None or after.page != e.page,
                     inside_shape=e.container is not None, align=e.props.get("align"),
                     n_left=e.bbox[0] / w, n_top=e.bbox[1] / h, n_width=e.width / w, n_height=e.height / h)
        if e.kind == "text":
            t = e.text
            f.update(one_line=len(e.lines) == 1, numbered=bool(re.match(r"^\W*\d+[.)]", t)), question=t.endswith("?"), ends_with_colon=t.endswith(":"),
                     capitals=t.isupper(), has_number=bool(re.search(r"\d", t)), n_words=len(t.split()), words=sorted(set(tokens(t))),
                     first_word=(tokens(t) or [""])[0])
        if e.kind == "page":
            texts = sorted(scene.on_page(e.page, "text"), key=lambda x: x.bbox[1])
            f.update(empty=not scene.on_page(e.page, "text", "image", "shape"), landscape=w > h, has_picture=bool(scene.on_page(e.page, "image")),
                     n_words=sum(len(x.text.split()) for x in texts), words=sorted({t for x in texts[:2] for t in tokens(x.text)}))
        if e.kind == "link":
            f["target"] = e.props["target"]
        result[e.id] = f
    return result


def separators(yes: list[dict], no: list[dict]) -> list[dict]:
    """Every circumstance that holds for all of `yes` and none of `no`. They vote together on new elements, because
    a few examples cannot tell which of them was the reason."""
    if not yes or not no:
        return []
    found = []
    several = len(yes) >= 2
    for name in yes[0]:
        values = [f.get(name) for f in yes]
        others = [f.get(name) for f in no]
        if name == "words":
            if several:
                common = set(values[0]).intersection(*values[1:]) - {w for o in others for w in (o or [])}
                found += [{"fact": "words", "has": w, "weight": 1.5} for w in sorted(common)[:3]]
            continue
        if name == "first_word" and not several:
            continue
        if name.startswith("n_"):
            for sign, a, b in ((1, min(values), max(others)), (-1, -max(values), -min(others))):
                if a > b + 0.02 * max(abs(a), abs(b), 0.1):
                    found.append({"fact": name, "above" if sign == 1 else "below": round(sign * (a + b) / 2, 4), "weight": NUMERIC_WEIGHT})
        elif len({repr(v) for v in values}) == 1 and values[0] not in others:
            found.append({"fact": name, "is": values[0], "weight": FACT_WEIGHTS.get(name, 1.0)})
    return found


def holds(voters: list[dict], fact: dict) -> float:
    """Weighted share of the separating circumstances that also hold here (0-1)."""
    total = sum(v["weight"] for v in voters)
    met = 0.0
    for v in voters:
        value = fact.get(v["fact"])
        if value is None:
            continue
        if "has" in v:
            ok = v["has"] in value
        elif "above" in v:
            ok = value > v["above"]
        elif "below" in v:
            ok = value < v["below"]
        else:
            ok = value == v["is"]
        met += v["weight"] * ok
    return met / total if total else 0.0


COUNTABLE = 3                # "the third heading" can be a rule; "drawing number 35" is only where it stood in the sample


def is_only_counted(voters: list[dict]) -> bool:
    """Nothing but a high number tells the place apart. In another document that number is something else."""
    return bool(voters) and all(v["fact"] == "position" and v["is"] > COUNTABLE for v in voters)


def describe_voters(voters: list[dict], names: dict[str, str]) -> str:
    strongest = sorted(voters, key=lambda v: -v["weight"])[:3]
    parts = []
    for v in strongest:
        name = v["fact"].removeprefix("n_").replace("_", " ")
        if v["fact"] in ("after_role", "before_role"):
            what = names.get(v["is"], {"start": "the start", "end": "the end"}.get(v["is"], "unknown content")).lower()
            parts.append(f"directly {'after' if v['fact'] == 'after_role' else 'before'} “{what}”")
        elif "has" in v:
            parts.append(f"containing “{v['has']}”")
        elif "above" in v or "below" in v:
            parts.append(f"with {'larger' if 'above' in v else 'smaller'} {name}")
        elif v["fact"] == "position":
            parts.append(f"number {v['is']} of its kind")
        elif isinstance(v["is"], bool):
            parts.append(name if v["is"] else f"not {name}")
        else:
            parts.append(f"{name} {v['is']}")
    return " and ".join(parts)

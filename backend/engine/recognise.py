"""Machine learning: which things in a document are the ones the person edited.

A *unit* is something that can be chosen: a phrase inside a text, a sentence, a whole text element, or a place to write.
Every unit is described by numbers from four sources: what it means (language model), how it looks compared with the rest
of its document, what the neural layout model takes it for, and what stands around it. From the units a person chose
and the ones left alone, a logistic regression learns the weights. Nothing about schools, dates, headings or answer
lines is written here.

How much each source counts, and how far the result can be trusted, is measured by leaving parts of the examples out.
"""
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import lru_cache

import numpy as np
import pymupdf
from scipy.optimize import minimize

from engine import language
from engine.roles import style_groups
from engine.scene import Box, Element, Scene, Word

log = logging.getLogger("patterns")

LAYOUT_CLASSES = ("title", "section-header", "text", "list-item", "caption", "table", "page-header", "page-footer", "footnote", "formula", "picture")
SHAPES = ("start", "lower", "capital", "upper", "digit", "mixed", "mark", "end")
MOST_WORDS = 9                # longer phrases are sentences
MOST_LEFT_ALONE = 2500        # counter-examples used for training; more add time, not knowledge
AROUND = ("before ", "after ", "space", "pitch", "neighbours", "indent")      # what happens to stand near a unit ...
AROUND_COUNTS = 0.35          # ... is weaker evidence than the unit itself: in a few examples much of it is coincidence
RESTRAINT = 0.005              # weight decay: few examples must not lead to large weights
MIXES = ((1.0, 0.0), (1.0, 0.5), (1.0, 1.0), (0.4, 1.0), (0.0, 1.0))       # (look and surroundings, meaning), the simplest explanation first
CLEARLY = 0.05                # a later one has to be this much better: the topic of an example must not count where its look explains everything
STYLE = ("bold", "italic", "is_body", "rank", "body_color", "body_font", "margin", "caps", "boxed", "size")      # what makes a subtitle a subtitle
PARTS = 5                     # cross-validation
SEVERAL = 4                   # so many counter-examples, and a single odd one is not decisive
MOST_KEPT = 30                # examples stored to recognise what is unlike all of them
STRANGE = 1.5                 # this many times further from every example than they are from each other: unknown ground
SURE, POSSIBLE = 0.6, 0.25    # from here on a unit is chosen; from here on the user is asked


@dataclass
class Unit:
    page: int
    box: Box
    text: str
    numbers: dict[str, float]
    group: tuple                                   # units of one group are left out together in cross-validation
    element: int | None = None
    words: list[Word] = field(default_factory=list)
    quads: list[Box] = field(default_factory=list)
    span: tuple[int, int] = (0, 0)                 # from which to which word of its element
    opening: str = ""                              # its first words: "Exercise 1", "Warning:"
    place: object = None


# ---------------------------------------------------------------------------
# What a document consists of
# ---------------------------------------------------------------------------

@lru_cache(maxsize=16)
def _layout(path: str, stamp: float) -> list[list[tuple[Box, str]]]:
    """What the layout network takes every area of every page for."""
    try:
        import pymupdf.layout  # noqa: F401  (switches the network on)
        result = []
        with pymupdf.open(path) as doc:
            for page in doc:
                page.set_rotation(0)
                page.get_layout()
                result.append([(tuple(r[:4]), r[4]) for r in page.layout_information or []])
        return result
    except Exception as error:                      # the layout is one source among several
        log.warning("The layout network could not be used: %s", error)
        return []


def layout_of(scene: Scene) -> list[list[tuple[Box, str]]]:
    from pathlib import Path
    return _layout(scene.path, Path(scene.path).stat().st_mtime)


def _layout_class(box: Box, areas: list[tuple[Box, str]]) -> str:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    inside = [(((b[2] - b[0]) * (b[3] - b[1])), c) for b, c in areas if b[0] - 2 <= x <= b[2] + 2 and b[1] - 2 <= y <= b[3] + 2]
    return min(inside)[1] if inside else ""


def _surroundings(scene: Scene) -> dict[int, dict[str, float]]:
    """The look and position of every text element, relative to its own document."""
    result: dict[int, dict[str, float]] = {}
    layout = layout_of(scene)
    for group in style_groups(scene).values():
        f = group["features"]
        if f["kind"] == "text":
            look = {k: float(f[k]) for k in ("bold", "italic", "is_body", "rank", "body_color", "body_font", "margin", "caps", "boxed")} | {"size": 3 * f["size_ratio"]}
            result.update({eid: dict(look) for eid in group["members"]})
    texts = sorted(scene.of_kind("text"), key=lambda e: (e.page, e.bbox[1], e.bbox[0]))
    left = Counter(round(e.bbox[0] / 4) for e in texts).most_common(1)
    for i, e in enumerate(texts):
        own, t = result[e.id], e.text
        own |= {f"layout {_layout_class(e.bbox, layout[e.page]) if e.page < len(layout) else ''}": 1.0, "words": math.log2(1 + len(t.split())) / 3, "one line": float(len(e.lines) == 1),
                "numbered": float(bool(re.match(r"^\W*\d+[.)]", t))), "bullet": float(bool(re.match(r"^[•▪◦‣–*-]\s", t))), "indent": float(abs(round(e.bbox[0] / 4) - left[0][0]) > 1), "digits": float(any(c.isdigit() for c in t))}
        for name, near in (("before", texts[i - 1] if i else None), ("after", texts[i + 1] if i + 1 < len(texts) else None)):
            if near is None or near.page != e.page:
                own[f"{name} nothing"] = 1.0
            else:
                own[f"{name} larger"] = float(near.props["size"] > e.props["size"] + 0.4)
                own[f"{name} smaller"] = float(near.props["size"] < e.props["size"] - 0.4)
                own[f"{name} bold"] = float(near.props["bold"])
    return result


def _ending(text: str) -> dict[str, float]:
    last = text.rstrip("\"”’)")[-1:]
    return {f"ends with {last}": 1.0} if last in ".?!:" and last else {"ends open": 1.0}


def _quads(words: list[Word], lines: list) -> list[Box]:
    """One rectangle per line that the words stand on."""
    rows: dict[int, list[Word]] = defaultdict(list)
    for w in words:
        rows[next(i for i, line in enumerate(lines) if any(x is w for x in line.words))].append(w)
    result = []
    for i in sorted(rows):
        size = max(w.style["size"] for w in rows[i])
        result.append((min(w.x for w in rows[i]), lines[i].baseline - 0.85 * size, max(w.x1 for w in rows[i]), lines[i].baseline + 0.22 * size))
    return result


def _unit(e: Element, words: list[Word], numbers: dict, group: tuple, start: int = 0) -> Unit:
    quads = _quads(words, e.lines)
    box = (min(q[0] for q in quads), quads[0][1], max(q[2] for q in quads), quads[-1][3])
    text = " ".join(w.text for w in words)
    return Unit(e.page, box, text, numbers, group, e.id, words, quads, (start, start + len(words)), " ".join(text.split()[:2]))


def _sentences(words: list[Word]) -> list[list[Word]]:
    result: list[list[Word]] = [[]]
    for i, w in enumerate(words):
        result[-1].append(w)
        after = words[i + 1].text if i + 1 < len(words) else ""
        if re.search(r"[.!?…][\"”’)]*$", w.text) and after[:1].isupper() | after[:1].isdigit() and len(w.text.strip(".")) > 2 or re.search(r"[!?][\"”’)]*$", w.text) and after:
            result.append([])
    return [s for s in result if s]


def items(scene: Scene) -> list[Unit]:
    """Texts something can stand beside: paragraphs, and the single lines of closely set lists and tasks."""
    around, result = _surroundings(scene), []
    for e in scene.of_kind("text"):
        blocks, start = [[e.lines[0]]], 0
        for line in e.lines[1:]:
            closed = re.search(r"[.!?:][\"”’)]*$", blocks[-1][-1].text) and _shape(line.words[0].text) in ("capital", "digit", "upper", "mark")
            blocks.append([line]) if closed else blocks[-1].append(line)
        for i, block in enumerate(blocks):
            words = [w for line in block for w in line.words]
            text = " ".join(w.text for w in words)
            own = around[e.id] | _ending(text) | {"words": math.log2(1 + len(words)) / 3, "one line": float(len(block) == 1), "numbered": float(bool(re.match(r"^\W*\d+[.)]", text))),
                                                  "digits": float(any(c.isdigit() for c in text))}
            result.append(_unit(e, words, own, (e.id, i), start))
            start += len(words)
    return result


def item_lines(e: Element, span: tuple[int, int]) -> list:
    """The lines of an element that hold these words."""
    result, n = [], 0
    for line in e.lines:
        if n < span[1] and n + len(line.words) > span[0]:
            result.append(line)
        n += len(line.words)
    return result


def sentences(scene: Scene) -> list[Unit]:
    around, result = _surroundings(scene), []
    for e in scene.of_kind("text"):
        parts = _sentences([w for line in e.lines for w in line.words])
        for i, words in enumerate(parts):
            text = " ".join(w.text for w in words)
            own = around[e.id] | _ending(text) | {"words": math.log2(1 + len(words)) / 3, "first sentence": float(i == 0), "last sentence": float(i == len(parts) - 1), "only sentence": float(len(parts) == 1)}
            result.append(_unit(e, words, own, (e.id, i), sum(map(len, parts[:i]))))
    return result


def _shape(text: str) -> str:
    core = text.strip(".,;:!?\"“”‘’'()[]")
    if not core:
        return "mark"
    if core.isdigit() or re.fullmatch(r"[\d.,:/%-]+", core):
        return "digit"
    if core.isupper() and len(core) > 1:
        return "upper"
    if core[0].isupper():
        return "capital"
    return "lower" if core.islower() else "mixed"


OPENS, CLOSES = "(“\"‘[", ".,;:!?)”\"]"


def _trimmed(words: list[Word]) -> list[Word]:
    """Without the punctuation around the phrase, which people rarely mark."""
    result = list(words)
    for at, side in ((0, OPENS), (-1, CLOSES)):
        w = result[at]
        core = w.text.lstrip(side) if at == 0 else w.text.rstrip(side)
        if core and core != w.text:
            cut = (w.x1 - w.x) * (len(w.text) - len(core)) / len(w.text) * 0.6       # punctuation is narrower than letters
            result[at] = Word(core, w.x + (cut if at == 0 else 0), w.x1 - (0 if at == 0 else cut), w.baseline, w.style, w.space_after)
    return result


def phrases(scene: Scene, forms: set[tuple] | None, longest: int) -> list[Unit]:
    """Every run of words whose first, inner and last word have forms seen in the examples (capital, digit, small …).
    Without `forms` every run of words, to learn from ordinary phrases as well."""
    forms = forms or {(k, s) for k in ("first", "inner", "last", "alone") for s in SHAPES}
    around, result = _surroundings(scene), []
    first, inner, last, alone = ({f[1] for f in forms if f[0] == k} for k in ("first", "inner", "last", "alone"))
    for e in scene.of_kind("text"):
        words = [w for line in e.lines for w in line.words]
        lines = {id(w): i for i, line in enumerate(e.lines) for w in line.words}
        shapes = [_shape(w.text) for w in words]
        stops = [bool(re.search(r"[.,;:!?)]$", w.text)) for w in words]
        for i in range(len(words)):
            for j in range(i + 1, min(len(words), i + longest) + 1):
                if j - i == 1:
                    if shapes[i] not in alone:
                        continue
                else:
                    if shapes[i] not in first or any(s not in inner for s in shapes[i + 1:j - 1]):
                        break
                    if shapes[j - 1] not in last:
                        continue
                before, after = shapes[i - 1] if i else "start", shapes[j] if j < len(words) else "end"
                own = {f"look {k}": v for k, v in around[e.id].items() if k in ("bold", "is_body", "rank", "margin", "size")}
                own |= {f"before {before}": 1.0, f"after {after}": 1.0, "opens sentence": float(i == 0 or bool(re.search(r"[.!?:]$", words[i - 1].text))), "follows mark": float(i > 0 and stops[i - 1]),
                        "mark follows": float(stops[j - 1]), "mark inside": float(any(stops[i:j - 1])), "count": math.log2(j - i + 1) / 2, f"first {shapes[i]}": 1.0, f"last {shapes[j - 1]}": 1.0,
                        "goes on left": float(i > 0 and before == shapes[i] and not stops[i - 1]), "goes on right": float(after == shapes[j - 1] and not stops[j - 1]),
                        "first word": float(i == 0), "whole": float(i == 0 and j == len(words)), "emphasised": float(_stands_out(words, i, j))}
                chosen = _trimmed(words[i:j])
                quads = []
                for k in sorted({lines[id(w)] for w in words[i:j]}):
                    row = [c for c, w in zip(chosen, words[i:j]) if lines[id(w)] == k]
                    size = max(w.style["size"] for w in row)
                    quads.append((row[0].x, e.lines[k].baseline - 0.85 * size, row[-1].x1, e.lines[k].baseline + 0.22 * size))
                box = (min(q[0] for q in quads), quads[0][1], max(q[2] for q in quads), quads[-1][3])
                result.append(Unit(e.page, box, " ".join(w.text for w in chosen), own, (e.id, _sentence_of(words, i)), e.id, words[i:j], quads, (i, j)))
    return result


def _sentence_of(words: list[Word], i: int) -> int:
    return sum(bool(re.search(r"[.!?]$", w.text)) for w in words[:i])


def _stands_out(words: list[Word], i: int, j: int) -> bool:
    style = lambda w: (w.style["bold"], w.style["italic"], w.style["color"])
    common = Counter(map(style, words)).most_common(1)[0][0]
    return all(style(w) != common for w in words[i:j])


def forms_of(chosen: list[list[Word]]) -> set[tuple]:
    result = set()
    for words in chosen:
        shapes = [_shape(w.text) for w in words]
        if len(shapes) == 1:
            result.add(("alone", shapes[0]))
        else:
            result |= {("first", shapes[0]), ("last", shapes[-1]), *(("inner", s) for s in shapes[1:-1])}
    return result


def _said_at(label: Element, y: float, beside: bool) -> str:
    """The part of a text that belongs to a place: the line level with it and what that line continues, not the paragraph before."""
    lines = label.lines
    at = min(range(len(lines)), key=lambda n: abs(lines[n].baseline - y)) if beside else len(lines) - 1
    first = at
    while first and not re.search(r"[.!?:][\"”’)]*$", lines[first - 1].text):
        first -= 1
    return " ".join(line.text for line in lines[first:at + 1])


def places(scene: Scene, found: list) -> list[Unit]:
    """Lines and boxes to write on, with the text that says what belongs there."""
    result = []
    for n, p in enumerate(found):
        x0, y0, x1, y1 = p.box
        row = [e for e in scene.on_page(p.page, "text") if e.bbox[1] - 4 <= y1 and e.bbox[3] + 4 >= y0 and e.bbox[0] < x0 + 3]
        label = min(row, key=lambda e: max(0.0, x0 - e.bbox[2]), default=None)
        if label is None:
            above = [e for e in scene.on_page(p.page, "text") if e.bbox[3] <= y0 + 3 and e.bbox[0] < x1 and e.bbox[2] > x0]
            label = max(above, key=lambda e: e.bbox[3], default=None)
        said = _said_at(label, y1, bool(row)) if label else ""
        text = re.sub(r"[_.…]{3,}", " ", said).strip(" :")
        numbers = {k: float(v) if k not in ("space", "height", "thickness", "shape", "pitch") else math.log2(1 + float(v)) / 3 for k, v in p.look.items() if not k.startswith("whole")}
        result.append(Unit(p.page, p.box, text[:200], numbers | {"labelled": float(bool(text)), "beside label": float(bool(row))} | (_ending(said) if said else {}), (n,), label.id if label else None, place=p,
                           opening=" ".join(text.split()[:2])))
    return result


# ---------------------------------------------------------------------------
# Learning
# ---------------------------------------------------------------------------

def _meaning(units: list[Unit]) -> np.ndarray:
    """Direction of the whole text, and of its opening words, which often name the kind of a text."""
    encoder = language.encoder()
    whole = encoder.texts([" ".join(u.text.split()[:60]) or "." for u in units])
    if not any(u.opening for u in units):
        return whole
    return np.hstack([whole, 0.6 * encoder.texts([u.opening or "." for u in units])])


def _look(units: list[Unit], names: list[str]) -> np.ndarray:
    return np.array([[u.numbers.get(n, 0.0) for n in names] for u in units], float).reshape(len(units), len(names))


def _outside(name: str) -> bool:
    """Whether a number describes the surroundings. The form of the words next to a phrase is part of what it is ("on 4 May")."""
    return name.startswith(AROUND) and name.split(" ", 1)[-1] not in SHAPES


def _scaled(look: np.ndarray, middle: np.ndarray, spread: np.ndarray) -> np.ndarray:
    """In units of what is usual in the examples. Beyond three times that, more of it says nothing more."""
    return np.clip((look - middle) / spread, -3, 3) / math.sqrt(max(1, np.isfinite(spread).sum()))


def _fit(x: np.ndarray, y: np.ndarray, weight: np.ndarray) -> tuple[np.ndarray, float]:
    """Logistic regression with weight decay; both classes count the same, however rare the chosen ones are."""
    n = x.shape[1]

    def loss(w):
        z = x @ w[:n] + w[n]
        p = 1 / (1 + np.exp(-np.clip(z, -30, 30)))
        value = (weight * np.logaddexp(0, np.where(y, -z, z))).sum() + RESTRAINT * (w[:n] ** 2).sum()
        g = weight * (p - y)
        return value, np.append(x.T @ g + 2 * RESTRAINT * w[:n], g.sum())

    w = minimize(loss, np.zeros(n + 1), jac=True, method="L-BFGS-B", options={"maxiter": 300}).x
    return w[:n], float(w[n])


def _weights(y: np.ndarray) -> np.ndarray:
    return np.where(y, 0.5 / max(1, y.sum()), 0.5 / max(1, (~y).sum()))


def _tells_apart(x: np.ndarray, y: np.ndarray) -> float:
    """Share of the examples themselves that end up on the right side."""
    w, b = _fit(x, y, _weights(y))
    right = (x @ w + b > 0) == y
    return round((right[y].mean() + right[~y].mean()) / 2, 2)


def _parts(groups: list, y: np.ndarray) -> np.ndarray:
    """Which part each unit is left out with. Chosen units are spread evenly; what belongs together stays together."""
    part, chosen = {}, list(dict.fromkeys(g for g, c in zip(groups, y) if c))
    count = min(PARTS, len(chosen))
    for i, g in enumerate(chosen):
        part[g] = i % count
    for i, g in enumerate(dict.fromkeys(g for g in groups if g not in part)):
        part[g] = i % count
    return np.array([part[g] for g in groups])


def _usual(z: np.ndarray, y: np.ndarray) -> np.ndarray:
    """All units but the most misleading counter-example, when there are several. A document has one title: left out, it is
    taken for a heading by everyone, which says nothing about how well headings are recognised once it is known."""
    keep = np.ones(len(y), bool)
    if (~y).sum() >= SEVERAL:
        keep[np.argmax(np.where(y, -np.inf, z))] = False
    return keep


def _calibrate(z: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Turn scores of units the learner had not seen into probabilities (Platt). The fewer examples, the closer it stays
    to the learner's own scale: one odd counter-example among five units is not evidence that everything is uncertain."""
    yes, no = y.sum(), (~y).sum()
    goal = np.where(y, (yes + 1) / (yes + 2), 1 / (no + 2))
    weight = _weights(y) * 2 * min(yes, no)

    def loss(p):
        a, b = math.exp(p[0]), p[1]
        s = a * z + b
        return (weight * (np.logaddexp(0, s) - goal * s)).sum() + 4 * p[0] ** 2 + 0.5 * b ** 2

    p = minimize(loss, np.zeros(2), method="Nelder-Mead", options={"maxiter": 400}).x
    return math.exp(p[0]), float(p[1])


def learn_by_style(units: list[Unit], chosen: list[bool], source: list[int]) -> dict | None:
    """Texts of one role share their typography. Where that alone tells the chosen texts from all others, also from those left
    out while learning, how long they are, how they begin and what they are about is coincidence and must not count."""
    plain = [replace(u, numbers={n: u.numbers.get(n, 0.0) for n in STYLE}) for u in units]
    order = sorted(range(len(plain)), key=lambda i: tuple(plain[i].numbers.values()))      # equal ones are left out in turn, never all titles at once
    target = learn_target([plain[i] for i in order], [chosen[i] for i in order], [source[i] for i in order], meant=False)
    check = target and target.get("check")
    if not check or check["found"] < check["of"] or check["wrong"] > 1:
        return None
    judged = probabilities(plain, target) >= SURE
    return target | {"by": "style"} if (judged == np.array(chosen, bool)).all() else None


def learn_target(units: list[Unit], chosen: list[bool], source: list[int], meant: bool = True) -> dict | None:
    """A recogniser for the chosen units, as plain numbers that can be stored. `source`: which example each is from."""
    y = np.array(chosen, bool)
    if not y.any():
        return None
    if (~y).sum() > MOST_LEFT_ALONE:                 # near misses all stay; of the others an even selection
        near = {(s, u.element) for u, c, s in zip(units, chosen, source) if c}
        others = [i for i in range(len(units)) if not y[i] and (source[i], units[i].element) not in near]
        keep = set(np.linspace(0, len(others) - 1, MOST_LEFT_ALONE).astype(int)) if len(others) > MOST_LEFT_ALONE else set(range(len(others)))
        dropped = {o for n, o in enumerate(others) if n not in keep}
        index = [i for i in range(len(units)) if i not in dropped]
        units, y, source = [units[i] for i in index], y[index], [source[i] for i in index]
    names = sorted({n for u in units for n in u.numbers})
    look = _look(units, names)
    middle, spread = look.mean(0), look.std(0)
    spread[spread < 1e-6] = np.inf                   # what never varied in the examples says nothing
    spread = np.maximum(spread, 0.15) / np.array([AROUND_COUNTS if _outside(n) else 1.0 for n in names])
    look = _scaled(look, middle, spread)
    meaning = _meaning(units) if meant and language.available() else np.zeros((len(units), 0))
    centre = meaning.mean(0) if meaning.shape[1] else np.zeros(0)
    meaning = meaning - centre
    mixes = MIXES if meaning.shape[1] else ((1.0, 0.0),)
    base = {"names": names, "middle": middle.round(5).tolist(), "spread": [None if not math.isfinite(s) else round(float(s), 5) for s in spread], "centre": centre.round(5).tolist(),
            "language": language.NAME if meaning.shape[1] else None, "seen": int(y.sum()), "left_alone": int((~y).sum())}
    if y.all():                                      # nothing was left alone: only likeness to the examples can decide
        mix = (1.0, 1.0) if meaning.shape[1] else (1.0, 0.0)
        return base | {"mix": list(mix), "weights": None} | _likeness(np.hstack([mix[0] * look, mix[1] * meaning]) * 4)
    groups = list(zip(source, (u.group for u in units)))
    best, tried = None, []
    if len({g for g, c in zip(groups, y) if c}) > 1 and len({g for g, c in zip(groups, y) if not c}) > 1:
        part = _parts(groups, y)
        tells = {mix: _tells_apart(np.hstack([mix[0] * look, mix[1] * meaning]) * 4, y) for mix in mixes}
        for mix in [m for m in mixes if tells[m] >= max(tells.values()) - 1e-9]:     # what cannot even tell the examples apart is no explanation
            x, z = np.hstack([mix[0] * look, mix[1] * meaning]) * 4, np.zeros(len(y))
            for k in range(part.max() + 1):
                train, test = part != k, part == k
                if not (~y[train]).any():            # a part holding every counter-example cannot be judged without them
                    train = train | ~y
                w, b = _fit(x[train], y[train], _weights(y[train]))
                z[test] = x[test] @ w + b
            usual = _usual(z, y)
            quality = float((_weights(y[usual]) * np.logaddexp(0, np.where(y, -z, z)[usual])).sum())
            tried.append((quality, mix, z))
        best = next(t for t in tried if t[0] <= min(q for q, _, _ in tried) + CLEARLY)
    mix = best[1] if best else (1.0, 1.0) if meaning.shape[1] else (1.0, 0.0)
    x = np.hstack([mix[0] * look, mix[1] * meaning]) * 4
    w, b = _fit(x, y, _weights(y))
    slope, shift = _calibrate(best[2][_usual(best[2], y)], y[_usual(best[2], y)]) if best else (1.0, 0.0)
    recogniser = base | {"mix": list(mix), "weights": w.round(5).tolist(), "bias": round(b, 5), "slope": round(slope, 5), "shift": round(shift, 5)}
    if best:
        p = 1 / (1 + np.exp(-(slope * best[2] + shift)))
        right = int((p[y] >= SURE).sum())
        recogniser["check"] = {"found": right, "of": int(y.sum()), "wrong": int((p[~y] >= SURE).sum())}
    return recogniser | _likeness(x[y])


def _likeness(chosen: np.ndarray) -> dict:
    kept = chosen[np.linspace(0, len(chosen) - 1, min(MOST_KEPT, len(chosen))).astype(int)]
    apart = np.linalg.norm(kept[:, None] - kept[None], axis=2) + np.where(np.eye(len(kept)), np.inf, 0)
    reach = STRANGE * float(apart.min(1).max()) if len(kept) > 1 else 0.0
    return {"kept": kept.round(3).tolist(), "reach": round(max(reach, 2.5), 4)}


def probabilities(units: list[Unit], r: dict) -> np.ndarray:
    """How likely each unit is one the person would have chosen."""
    if not units:
        return np.zeros(0)
    spread = np.array([np.inf if s is None else s for s in r["spread"]])
    look = _scaled(_look(units, r["names"]), np.array(r["middle"]), spread)
    parts = [r["mix"][0] * look]
    if r["language"]:
        parts.append(r["mix"][1] * (_meaning(units) - np.array(r["centre"])))
    x = np.hstack(parts) * 4
    far = np.min([np.linalg.norm(x - k, axis=1) for k in np.array(r["kept"])], axis=0) / r["reach"]
    if r["weights"] is None:
        return np.where(far <= 1, 0.75, np.where(far <= 1.3, 0.4, 0.0))
    z = x @ np.array(r["weights"]) + r["bias"]
    p = 1 / (1 + np.exp(-np.clip(r["slope"] * z + r["shift"], -30, 30)))
    return np.where((far > 1) & (p >= SURE), (SURE + POSSIBLE) / 2, p)          # likely, but unlike anything in the examples: ask


def usable(r: dict) -> bool:
    return not r["language"] or language.available()


def best_apart(units: list[Unit], p: np.ndarray, least: float) -> list[tuple[Unit, float]]:
    """The most likely units that do not share words: 'Lincoln High School', not also 'High School'."""
    taken: set[int] = set()
    result = []
    for i in sorted(range(len(units)), key=lambda i: (-round(float(p[i]), 3), -len(units[i].words))):
        if p[i] < least:
            break
        own = {id(w) for w in units[i].words}
        if not own & taken:
            taken |= own
            result.append((units[i], float(p[i])))
    return sorted(result, key=lambda u: (u[0].page, u[0].box[1], u[0].box[0]))


def keys(rule: str, units: list[Unit]) -> list[str]:
    """A name for every unit that stays the same when the document is read again."""
    seen, result = Counter(), []
    for u in units:
        name = f"{rule}|{u.page + 1}|{u.text[:80]}"
        seen[name] += 1
        result.append(f"{name}|{seen[name]}")
    return result


@dataclass
class Doubt:
    """Something that may be meant. It is left alone unless the user says otherwise."""
    key: str
    rule: str
    page: int
    box: Box
    element: str
    what: str
    probability: float


def decide(rule: dict, units: list[Unit], accepted: set[str], doubts: list[Doubt], what: str, p: np.ndarray | None = None) -> list[tuple[Unit, float]]:
    """The units to edit. Uncertain ones go to `doubts`, or are edited when the user accepted them."""
    p = probabilities(units, rule["target"]) if p is None else p
    names = dict(zip(map(id, units), keys(rule["id"], units)))
    pairs = best_apart(units, p, POSSIBLE) if units and units[0].words else [(u, float(q)) for u, q in zip(units, p) if q >= POSSIBLE]
    result = []
    for u, q in pairs:
        if q >= SURE or names[id(u)] in accepted:
            result.append((u, q))
        elif not any(d.key == names[id(u)] for d in doubts):
            doubts.append(Doubt(names[id(u)], rule["id"], u.page, u.box, u.text[:120] or "Place to write", what, round(q, 2)))
    return result


def trust(r: dict, seen: float) -> float:
    """Confidence in a rule: the amount of evidence, lowered by what went wrong on examples left out."""
    check = r.get("check")
    share = (check["found"] + 1) / (check["of"] + check["wrong"] + 1) if check else 0.7
    return round(min(0.98, seen * (0.6 + 0.4 * share)), 2)


def reasons(r: dict) -> str:
    """What the learner relied on, in words."""
    if not r.get("weights"):
        return "likeness to the examples"
    if r.get("by") == "style":
        return "its style (size, weight and colour compared with the rest of the document)"
    look, meaning = r["mix"]
    source = "its look and surroundings" if not meaning else "its meaning" if not look else "mostly its meaning" if meaning > look else "its meaning, look and surroundings"
    return source

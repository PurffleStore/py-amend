"""Highlights and other markings on text: learns what kind of phrase or sentence was marked, and marks it in a new PDF."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import pymupdf

from engine.extract import extract
from engine.files import replace_file
from engine.match import match
from engine.properties import rgb
from engine.recognise import MOST_WORDS, Doubt, Unit, decide, forms_of, learn_target, phrases, reasons, sentences, trust
from engine.scene import Box, Element, Scene, Word, overlap_1d

MARKINGS = {"Highlight": "add_highlight_annot", "Underline": "add_underline_annot", "StrikeOut": "add_strikeout_annot", "Squiggly": "add_squiggly_annot"}
NAMES = {"Highlight": "highlight", "Underline": "underline", "StrikeOut": "strike out", "Squiggly": "underline with a wavy line"}

ORDINARY = 250                # phrases of other forms per example


@dataclass
class Marking:
    rule: dict
    element: int                 # of the document before anything is edited
    span: tuple[int, int]        # its words
    page: int
    box: Box
    text: str
    probability: float


@dataclass
class _Marked:
    pair: int
    element: Element             # in the original PDF
    span: tuple[int, int]
    changes: list[int]
    pads: list[list[float]]      # how far the marking reaches beyond the letters


def _words(e: Element) -> list[Word]:
    return [w for line in e.lines for w in line.words]


def _covered(e: Element, quads: list[Box]) -> list[int]:
    """The words of an element under a marking: more than half of the word, on the marked line."""
    result, n = [], 0
    for line in e.lines:
        for w in line.words:
            size = w.style["size"]
            if any(overlap_1d(q[0], q[2], w.x, w.x1) > 0.5 * (w.x1 - w.x) and q[1] <= line.baseline - 0.3 * size <= q[3] for q in quads):
                result.append(n)
            n += 1
    return result


def _look(e: Element) -> tuple:
    return e.props["subtype"], e.props["stroke"], e.props["opacity"]


def learn_markings(diffs: list, confidence) -> tuple[list[dict], dict[int, set[int]]]:
    """Rules for added markings, and per example the ids of the markings they explain."""
    clusters: dict[tuple, list[_Marked]] = defaultdict(list)
    explained: dict[int, set[int]] = defaultdict(set)
    for index, d in enumerate(diffs):
        back = d.matching.reverse
        added = {c.processed: c for c in d.changes if c.action == "added" and c.kind == "annotation" and not c.consequence}
        for eid, change in added.items():
            mark = d.processed.by_id[eid]
            if mark.props["subtype"] not in MARKINGS:
                continue
            quads = mark.raw.get("quads") or [mark.bbox]
            for text in d.processed.on_page(mark.page, "text"):
                covered = _covered(text, quads)
                if not covered or text.id not in back:
                    continue
                original = d.original.by_id[back[text.id]]
                if len(_words(original)) != len(_words(text)):
                    change.reason = "The wording under this marking was changed as well, so it cannot be compared."
                    continue
                words = _words(text)
                pads = []
                for q in quads:
                    row = [words[n] for n in covered if q[1] <= words[n].baseline - 0.3 * words[n].style["size"] <= q[3]]
                    if row:
                        size = max(w.style["size"] for w in row)
                        pads.append([(q[0] - row[0].x) / size, (q[1] - row[0].baseline) / size, (q[2] - row[-1].x1) / size, (q[3] - row[0].baseline) / size])
                clusters[_look(mark)].append(_Marked(index, original, (covered[0], covered[-1] + 1), [change.id], pads))
                explained[index].add(eid)
    rules = []
    for look, members in clusters.items():
        rule = _rule(look, members, diffs, confidence)
        if rule:
            rules.append(rule)
        else:
            for m in members:
                for c in m.changes:
                    explained[m.pair].discard(diffs[m.pair].changes[c].processed)
    return rules, explained


def _joined(members: list[_Marked]) -> list[_Marked]:
    """One marking per line, as some programs make them, is one marked phrase."""
    result: list[_Marked] = []
    for m in sorted(members, key=lambda m: (m.pair, m.element.id, m.span)):
        last = result[-1] if result else None
        if last and (last.pair, last.element.id) == (m.pair, m.element.id) and m.span[0] <= last.span[1]:
            words = _words(m.element)
            if m.span[0] == last.span[1] and words[m.span[0]].baseline == words[m.span[0] - 1].baseline:
                result.append(m)
                continue
            last.span, last.changes, last.pads = (last.span[0], max(last.span[1], m.span[1])), last.changes + m.changes, last.pads + m.pads
        else:
            result.append(m)
    return result


def _ordinary(scene: Scene, fitting: list[Unit], longest: int) -> list[Unit]:
    """An even selection of other phrases, so that the learner knows what an ordinary one is."""
    known = {(u.element, u.span) for u in fitting}
    others = [u for u in phrases(scene, None, longest) if (u.element, u.span) not in known]
    return others[::max(1, len(others) // ORDINARY)]


def _rule(look: tuple, members: list[_Marked], diffs: list, confidence) -> dict | None:
    members = _joined(members)
    pages = {i: set(d.matching.pages) for i, d in enumerate(diffs)}
    whole = {i: sentences(d.original) for i, d in enumerate(diffs)}
    starts = {i: {(u.element, u.span[0]) for u in us} for i, us in whole.items()}
    ends = {i: {(u.element, u.span[1]) for u in us} for i, us in whole.items()}
    full = [m for m in members if (m.element.id, m.span[0]) in starts[m.pair] and (m.element.id, m.span[1]) in ends[m.pair]]
    short = [m for m in members if m.span[1] - m.span[0] <= MOST_WORDS]
    extra: dict = {}
    if len(full) == len(members) or len(full) > len(short):
        kind, used, available = "sentence", full, whole
        chosen = lambda m, u: u.element == m.element.id and m.span[0] <= u.span[0] and u.span[1] <= m.span[1]
    elif short:
        kind, used = "phrase", short
        words = [_words(m.element)[m.span[0]:m.span[1]] for m in short]
        extra = {"forms": sorted(forms_of(words)), "longest": min(MOST_WORDS, max(map(len, words)) + 1)}
        fitting = {i: phrases(d.original, forms_of(words), extra["longest"]) for i, d in enumerate(diffs)}
        available = {i: us + _ordinary(diffs[i].original, us, extra["longest"]) for i, us in fitting.items()}
        chosen = lambda m, u: u.element == m.element.id and u.span == m.span
    else:
        return None
    units, picked, source = [], [], []
    for i, us in available.items():
        own = [m for m in used if m.pair == i]
        if not own:
            continue                                   # an example without such markings says nothing about them
        for u in us:
            if u.page in pages[i]:
                units.append(u)
                picked.append(any(chosen(m, u) for m in own))
                source.append(i)
    target = learn_target(units, picked, source)
    if target is None:
        return None
    for m in members:
        if not any(m is u for u in used):
            for c in m.changes:
                diffs[m.pair].changes[c].reason = "This marking covers neither whole sentences nor a short phrase, unlike the others."
    pads = [p for m in used for p in m.pads]
    documents = len({m.pair for m in used})
    trusted = trust(target, confidence(len(used), documents, False))
    samples = list(dict.fromkeys(" ".join(w.text for w in _words(m.element)[m.span[0]:m.span[1]]).strip(".,;: ") for m in used))
    shown = ", ".join(f"“{s[:50]}{'…' if len(s) > 50 else ''}”" for s in samples[:3])
    check = target.get("check")
    note = f"Tested on parts of the samples it had not seen: {check['found']} of {check['of']} found, {check['wrong']} wrong." if check else ""
    if not target["language"]:
        note += " The language model is not installed, so only the form of the text was used, not its meaning."
    return {"type": "mark", "role": None, "kind": "annotation", "property": "present", "where": "Phrases like " + shown if kind == "phrase" else "Sentences like " + shown,
            "what": f"{NAMES[look[0]]} them in {look[1] or 'the same colour'}, recognised by {reasons(target)}", "unit": kind, "target": target, **extra,
            "style": {"subtype": look[0], "stroke": look[1], "opacity": look[2]}, "pad": [round(median(p[k] for p in pads), 3) for k in range(4)],
            "confidence": trusted, "enabled": trusted >= 0.5, "warning": "" if trusted >= 0.5 else "The marked places have too little in common to recognise others like them.",
            "note": note.strip(), "alternatives": [], "slots": [], "seen": len(used), "documents": documents, "evidence": [(m.pair, c) for m in used for c in m.changes]}


def find_markings(rule: dict, scene: Scene, accepted: set[str], doubts: list[Doubt]) -> list[Marking]:
    units: list[Unit] = sentences(scene) if rule["unit"] == "sentence" else phrases(scene, {tuple(f) for f in rule["forms"]}, rule["longest"])
    present = [(a.page, a.raw.get("quads") or [a.bbox]) for a in scene.of_kind("annotation") if a.props["subtype"] == rule["style"]["subtype"]]
    units = [u for u in units if not any(page == u.page and len(_covered(scene.by_id[u.element], quads)) and set(range(*u.span)) <= set(_covered(scene.by_id[u.element], quads)) for page, quads in present)]
    return [Marking(rule, u.element, u.span, u.page, u.box, u.text, p) for u, p in decide(rule, units, accepted, doubts, NAMES[rule["style"]["subtype"]])]


def write_markings(output: Path, scene: Scene, markings: list[Marking], edited: bool) -> list[str]:
    """Into the finished file, where the words may stand elsewhere than in the original."""
    if not markings:
        return []
    now = extract(output) if edited else scene
    pairs = match(scene, now).pairs if edited else {m.element: m.element for m in markings}
    lost = 0
    partial = Path(output).with_suffix(".marking.pdf")
    with pymupdf.open(output) as doc:
        turned = {}
        for m in markings:
            e = now.by_id.get(pairs.get(m.element))
            words = _words(e) if e else []
            if len(words) != len(_words(scene.by_id[m.element])):
                lost += 1
                continue
            if e.page not in turned:
                turned[e.page] = (doc[e.page], doc[e.page].rotation)
                doc[e.page].set_rotation(0)
            rows: dict[float, list[Word]] = defaultdict(list)
            for w in words[m.span[0]:m.span[1]]:
                rows[w.baseline].append(w)
            left, top, right, bottom = m.rule["pad"]
            quads = []
            for n, (baseline, row) in enumerate(rows.items()):
                size = max(w.style["size"] for w in row)
                trail = _trailing(row[-1]) if m.rule["unit"] == "phrase" and n == len(rows) - 1 else 0.0
                quads.append(pymupdf.Rect(row[0].x + left * size, baseline + top * size, row[-1].x1 - trail + (right * size if not trail else 0), baseline + bottom * size).quad)
            style = m.rule["style"]
            annot = getattr(turned[e.page][0], MARKINGS[style["subtype"]])(quads=quads)
            if style["stroke"]:
                annot.set_colors(stroke=tuple(v / 255 for v in rgb(style["stroke"])))
            annot.update(opacity=style["opacity"])
        for page, rotation in turned.values():
            page.set_rotation(rotation)
        doc.save(partial, garbage=3, deflate=True)
    replace_file(partial, Path(output))
    return [f"{lost} marking(s) were left out because the text they belong to was changed."] if lost else []


def _trailing(w: Word) -> float:
    """Width of the punctuation after a phrase, which is not marked."""
    core = w.text.rstrip(".,;:!?)”\"]")
    if not core or core == w.text:
        return 0.0
    try:
        font = pymupdf.Font("hebo" if w.style["bold"] else "helv")
        return (w.x1 - w.x) * font.text_length(w.text[len(core):], 10) / font.text_length(w.text, 10)
    except Exception:
        return 0.0


def describe_marking(m: Marking) -> dict:
    style = m.rule["style"]
    return {"element": f"“{m.text[:70]}{'…' if len(m.text) > 70 else ''}”", "role": "", "page": m.page, "box": m.box, "property": f"Added {style['subtype'].lower()}", "is_color": False, "before": "",
            "after": f"{NAMES[style['subtype']]} ({m.probability:.0%} sure)", "rule": m.rule["id"]}

"""Which element of the processed PDF is which element of the original.

Elements are matched by content, looks and reading order together, over the whole document. Position alone never
decides, so a page whose text was enlarged and re-wrapped still matches line for line.
"""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import numpy as np
from scipy.optimize import linear_sum_assignment

from engine.extract import text_element
from engine.properties import color_distance
from engine.scene import Element, Scene, overlap_1d

ACCEPT = 0.55                # minimum similarity of a matched pair
ACCEPT_BETWEEN_NEIGHBOURS = 0.36   # enough when both neighbours are matched to each other as well
MAX_ASSIGNMENT = 900         # larger groups are matched in reading-order windows


@dataclass
class Matching:
    pairs: dict[int, int] = field(default_factory=dict)       # original id -> processed id
    pages: dict[int, int] = field(default_factory=dict)       # original page -> processed page

    @property
    def reverse(self) -> dict[int, int]:
        return {p: o for o, p in self.pairs.items()}


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def text_similarity(a: str, b: str) -> float:
    a, b = " ".join(a.casefold().split()), " ".join(b.casefold().split())
    if a == b:
        return 1.0
    ta, tb = Counter(tokens(a)), Counter(tokens(b))
    shared = sum((ta & tb).values())
    total = max(1, max(sum(ta.values()), sum(tb.values())))
    if not shared and min(len(a), len(b)) > 12:
        return 0.0
    chars = SequenceMatcher(None, a[:400], b[:400], autojunk=False).ratio()
    return max(0.0, min(1.0, 0.5 * shared / total + 0.5 * chars))


def _order(scene: Scene) -> dict[int, float]:
    flow = sorted((e for e in scene.elements if e.kind not in ("page", "document")), key=lambda e: (e.page, e.bbox[1], e.bbox[0]))
    return {e.id: i / max(1, len(flow) - 1) for i, e in enumerate(flow)}


def _closeness(a: Element, b: Element, sa: Scene, sb: Scene) -> float:
    wa, ha = sa.page_sizes[a.page]
    wb, hb = sb.page_sizes[b.page]
    dx = abs(a.bbox[0] / wa - b.bbox[0] / wb) + abs(a.bbox[2] / wa - b.bbox[2] / wb)
    dy = abs(a.bbox[1] / ha - b.bbox[1] / hb) + abs(a.page - b.page)
    return max(0.0, 1.0 - 1.2 * dx - 1.2 * dy)


def similarity(a: Element, b: Element, sa: Scene, sb: Scene, oa: dict, ob: dict) -> float:
    near = 0.5 * _closeness(a, b, sa, sb) + 0.5 * max(0.0, 1 - 9 * (oa[a.id] - ob[b.id]) ** 2)
    if a.kind == "text":
        return 0.8 * text_similarity(a.text, b.text) + 0.2 * near
    size = (min(a.width, b.width) + 1) / (max(a.width, b.width) + 1) * (min(a.height, b.height) + 1) / (max(a.height, b.height) + 1)
    if a.kind == "image":
        pa, pb = a.props.get("pixels"), b.props.get("pixels")
        content = 1.0 if pa and pb and pa.looks_like(pb) else 0.35
        return 0.65 * content + 0.25 * near + 0.1 * size
    shared = [k for k in a.props if k in b.props and k not in ("left", "top", "width", "height", "space_before", "align")]
    looks = 0.0
    for key in shared:
        va, vb = a.props[key], b.props[key]
        looks += (1 - min(1.0, color_distance(va, vb) / 300) if key in ("fill", "stroke", "color") and va and vb else float(va == vb))
    return 0.35 * looks / max(1, len(shared)) + 0.35 * near + 0.3 * size


def _assign(left: list[Element], right: list[Element], sa, sb, oa, ob, accept) -> list[tuple[int, int]]:
    if not left or not right:
        return []
    if max(len(left), len(right)) > MAX_ASSIGNMENT:
        half_l, half_r = len(left) // 2, len(right) // 2
        return (_assign(left[:half_l], right[:half_r], sa, sb, oa, ob, accept)
                + _assign(left[half_l:], right[half_r:], sa, sb, oa, ob, accept))
    score = np.array([[similarity(a, b, sa, sb, oa, ob) for b in right] for a in left])
    rows, cols = linear_sum_assignment(-score)
    return [(left[r].id, right[c].id) for r, c in zip(rows, cols) if score[r, c] >= accept]


def _exact_key(e: Element):
    if e.kind == "text":
        return " ".join(e.text.casefold().split())
    if e.kind == "shape":
        return e.props["shape"], e.props["fill"], e.props["stroke"], e.page, tuple(round(v) for v in e.bbox)
    if e.kind == "image" and e.props.get("pixels"):
        return e.props["pixels"].digest
    return None


def match(original: Scene, processed: Scene) -> Matching:
    _reconcile_paragraphs(original, processed)
    oa, ob = _order(original), _order(processed)
    result = Matching()
    result.pairs[original.of_kind("document")[0].id] = processed.of_kind("document")[0].id
    for kind in ("text", "image", "shape", "link", "field", "annotation"):
        left = sorted(original.of_kind(kind), key=lambda e: oa[e.id])
        right = sorted(processed.of_kind(kind), key=lambda e: ob[e.id])
        keys_l, keys_r = Counter(map(_exact_key, left)), Counter(map(_exact_key, right))
        by_key = {_exact_key(e): e for e in right}
        for e in left:
            key = _exact_key(e)
            if key is not None and keys_l[key] == keys_r[key] == 1:
                result.pairs[e.id] = by_key[key].id
        used = set(result.pairs.values())
        rest_l, rest_r = [e for e in left if e.id not in result.pairs], [e for e in right if e.id not in used]
        result.pairs.update(_assign(rest_l, rest_r, original, processed, oa, ob, ACCEPT))
    _match_between_neighbours(original, processed, oa, ob, result)
    _match_pages(original, processed, result)
    return result


def _match_between_neighbours(original, processed, oa, ob, result) -> None:
    """Rewritten text keeps its place in the document: the slot between the same two neighbours identifies it."""
    used = set(result.pairs.values())
    seq_l = sorted(original.of_kind("text", "image"), key=lambda e: oa[e.id])
    rest_r = [e for e in processed.of_kind("text", "image") if e.id not in used]
    for i, e in enumerate(seq_l):
        if e.id in result.pairs:
            continue
        before = next((result.pairs[x.id] for x in reversed(seq_l[:i]) if x.id in result.pairs), None)
        after = next((result.pairs[x.id] for x in seq_l[i + 1:] if x.id in result.pairs), None)
        lo = ob[before] if before is not None else -1
        hi = ob[after] if after is not None else 2
        slot = [r for r in rest_r if r.kind == e.kind and lo < ob[r.id] < hi and r.id not in used]
        scored = []
        for r in slot:
            score = similarity(e, r, original, processed, oa, ob)
            if e.kind == "text":
                looks = np.mean([e.props[k] == r.props[k] for k in ("font", "bold", "italic", "color")])
                score = 0.5 * text_similarity(e.text, r.text) + 0.25 * looks + 0.25 * _closeness(e, r, original, processed)
            scored.append((score, r.id))
        if scored and max(scored)[0] >= ACCEPT_BETWEEN_NEIGHBOURS + (0.1 if e.kind == "text" else 0.0):
            result.pairs[e.id] = max(scored)[1]
            used.add(max(scored)[1])


def _match_pages(original, processed, result) -> None:
    votes: dict[tuple[int, int], float] = defaultdict(float)
    for o, p in result.pairs.items():
        a, b = original.by_id[o], processed.by_id[p]
        if a.kind != "document":
            votes[a.page, b.page] += 1 + min(len(a.text), 200) / 50
    page_ids = [{e.page: e.id for e in s.of_kind("page")} for s in (original, processed)]      # without pages made from others
    used = set()
    for (o, p), _ in sorted(votes.items(), key=lambda kv: (-kv[1], kv[0])):
        if o not in result.pages and p not in used:
            result.pages[o] = p
            used.add(p)
    # A blank page has nothing to recognise it by; it is the unmatched page between the same neighbours, whether or
    # not something was printed on it since.
    for o in range(len(original.page_sizes)):
        if o in result.pages or o not in page_ids[0] or original.on_page(o, "text", "image", "shape"):
            continue
        before = max((result.pages[x] for x in result.pages if x < o), default=-1)
        candidate = before + 1
        if candidate in page_ids[1] and candidate not in used:
            result.pages[o] = candidate
            used.add(candidate)
    for o, p in result.pages.items():
        result.pairs[page_ids[0][o]] = page_ids[1][p]


def _split_joined(scene: Scene, whole: set[str]) -> bool:
    """Undo joins of neighbouring paragraphs that are separate paragraphs in the other file."""
    clean = lambda lines: " ".join(" ".join(l.text for l in lines).casefold().split())
    changed = False
    for e in scene.of_kind("text"):
        if len(e.lines) < 2 or clean(e.lines) in whole:
            continue
        cut = next((k for k in range(1, len(e.lines)) if clean(e.lines[:k]) in whole and clean(e.lines[k:]) in whole), None)
        if cut:
            index = scene.elements.index(e)
            rest = max(x.id for x in scene.elements) + 1
            scene.elements[index:index + 1] = [text_element(e.id, e.page, e.lines[:cut], e.z), text_element(rest, e.page, e.lines[cut:], e.z)]
            changed = True
    return changed


def _reconcile_paragraphs(original: Scene, processed: Scene) -> None:
    """The same paragraph may be segmented differently in the two files; join pieces when that restores the match."""
    from engine.extract import link_flow
    for scene, other in ((original, processed), (processed, original)):
        whole = {" ".join(e.text.casefold().split()) for e in other.of_kind("text")}
        changed = _split_joined(scene, whole)
        mine = {" ".join(e.text.casefold().split()) for e in scene.of_kind("text")}
        for page in range(len(scene.page_sizes)):
            texts = sorted(scene.on_page(page, "text"), key=lambda e: (e.bbox[1], e.bbox[0]))
            i = 0
            while i < len(texts):
                parts = [texts[i]]
                j = i + 1
                while j < len(texts) and len(parts) < 6:
                    if overlap_1d(texts[j].bbox[0], texts[j].bbox[2], parts[0].bbox[0], parts[0].bbox[2]) <= 0:
                        j += 1
                        continue
                    if texts[j].lines[0].baseline - parts[-1].lines[-1].baseline > 2.5 * parts[0].props["size"]:
                        break
                    parts.append(texts[j])
                    joined = " ".join(" ".join(p.text for p in parts).casefold().split())
                    if joined in whole and joined not in mine:
                        merged = text_element(parts[0].id, page, [l for p in parts for l in p.lines], parts[0].z)
                        scene.elements[scene.elements.index(parts[0])] = merged
                        for p in parts[1:]:
                            scene.elements.remove(p)
                        changed = True
                        break
                    j += 1
                i += 1
        if changed:
            scene.by_id = {e.id: e for e in scene.elements}
            link_flow(scene)

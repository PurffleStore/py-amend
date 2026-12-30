"""Proof of learning: apply the model to an example's original, read the result back, compare with the human's version."""
from pathlib import Path

from engine.derive import same_page, split
from engine.diff import Diff
from engine.execute import execute
from engine.extract import extract
from engine.learn import learn
from engine.match import match
from engine.plan import make_plan
from engine.properties import same, spec_of

POSITION_TOLERANCE = 4.0


def example_texts(model: dict) -> dict[str, str]:
    return {f"{r['id']}:{s['part']}": s["example"] for r in model["rules"] if r["type"] == "insert" for s in r["slots"]}


def replay(diff: Diff, model: dict, assets: Path, output: Path) -> dict:
    """How many of the human's changes the model reproduces, per change, judged on the produced file."""
    scene = extract(diff.original.path)
    notes = execute(scene, make_plan(scene, model, example_texts(model)), output, assets)
    result, derived = split(scene, extract(output))
    from_original, to_human = match(scene, result), match(result, diff.processed)
    results = {}
    for c in diff.changes:
        if c.status == "consequence" or c.action == "visual":
            continue
        if c.action == "derived":
            wanted = next((m for m in diff.derived.pages if m.page == c.processed_page), None)
            results[c.id] = bool(same_page(derived, wanted) if c.prop == "part" else derived and derived.canvas == diff.derived.canvas and c.page in derived.shifts)
            continue
        results[c.id] = _reproduced(c, diff, result, from_original, to_human)
    done = sum(results.values())
    return {"reproduced": done, "total": len(results), "missed": [i for i, ok in results.items() if not ok], "notes": notes}


def _reproduced(c, diff: Diff, result, from_original, to_human) -> bool:
    if c.action == "removed":
        return c.original not in from_original.pairs
    if c.action == "added":
        twin = to_human.reverse.get(c.processed)
        return twin is not None and twin not in from_original.reverse
    twin = result.by_id.get(from_original.pairs.get(c.original))
    if twin is None:
        return False
    got = twin.props.get(c.prop)
    if c.prop == "space_before":            # measured to whatever stands above, in both files alike
        human = diff.processed.by_id[c.processed].props["space_before"]
        if got is not None and human is not None and abs(got - human) <= POSITION_TOLERANCE:
            return True
    if c.prop in ("left", "right_inset", "top", "page_start", "space_before", "width", "height"):
        return got is not None and abs(got - c.after) <= max(POSITION_TOLERANCE, 0.02 * abs(c.after))
    if spec_of(c.prop, c.after).type == "runs":
        return sorted((r["text"].strip(".,;:"), repr(sorted(r["style"].items()))) for r in got or []) == sorted(
            (r["text"].strip(".,;:"), repr(sorted(r["style"].items()))) for r in c.after)
    return same(c.prop, got, c.after)


def held_out(pairs: list[tuple[str, str]], analysed: list[Diff], index: int, work: Path) -> dict:
    """Train on every other pair, then judge on this one: the only honest measure of what carries over."""
    from engine.learn import analyse
    others = [analyse(o, p, residual=False) for i, (o, p) in enumerate(pairs) if i != index]
    model = learn(others, work / "assets")
    return replay(analysed[index], model, work / "assets", work / f"held_out_{index}.pdf")

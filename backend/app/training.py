"""Training and applying as the interface uses them: engine calls plus stored results."""
import threading
from dataclasses import asdict
from pathlib import Path

from app import instructions, processing, store
from engine.execute import execute
from engine.extract import extract
from engine.functions import describe
from engine.guidance import HINT, apply_guidance, read_guidance
from engine.learn import MODEL_VERSION, analyse, learn
from engine.plan import make_plan, preview
from engine.verify import held_out, replay

_busy = threading.Lock()         # training is CPU-heavy; one at a time keeps the computer usable
_running: dict | None = None     # the training under way: which model, and how many of its steps are done


def progress() -> dict | None:
    return _running


def _step(done: int, total: int, info: dict, text: str) -> None:
    global _running
    _running = {"model": info["id"], "organisation": info.get("organisation"), "done": done, "total": total, "step": text}


def train(model_id: str) -> dict:
    global _running
    with _busy:
        try:
            return _train(model_id)
        finally:
            _running = None


def _train(model_id: str) -> dict:
    base = store.folder("models", model_id)
    info = store.read(base / "info.json")
    files = [(str(base / f"pair{i}_original.pdf"), str(base / f"pair{i}_processed.pdf")) for i in range(len(info["pairs"]))]
    count, diffs = len(files), []
    total = 2 * count + 1                                  # compare each sample, learn, check each sample
    for i, (o, p) in enumerate(files):
        _step(i, total, info, f"Comparing sample {i + 1} of {count}")
        diffs.append(analyse(o, p))
    _step(count, total, info, "Learning the patterns")
    guidance = read_guidance(info.get("instructions"))
    model = learn(diffs, base / "assets", guidance.zoom_from)
    pairs = []
    for i, diff in enumerate(diffs):
        _step(count + 1 + i, total, info, f"Checking sample {i + 1} of {count}")
        proof = replay(diff, model, base / "assets", base / f"pair{i}_replay.pdf")
        missed = set(proof["missed"])
        changes = [_on_processed_page(c.as_dict(), diff) | {"reproduced": None if c.status == "consequence" or c.action == "visual" else c.id not in missed} for c in diff.changes]
        entry = {"names": info["pairs"][i], "changes": changes, "proof": {k: proof[k] for k in ("reproduced", "total", "notes")},
                 "pages": [len(diff.original.page_sizes), len(diff.processed.page_sizes)], "sizes": [diff.original.page_sizes, diff.derived.real_sizes if diff.derived else diff.processed.page_sizes],
                 "notes": list(dict.fromkeys(diff.original.notes + diff.processed.notes))}
        if len(diffs) > 1:
            test = held_out(files, diffs, i, base / "held_out")
            entry["held_out"] = {k: test[k] for k in ("reproduced", "total")}
        pairs.append(entry)
    apply_guidance(model, guidance, base / "assets")       # after the proof, which is about what the samples show
    store.write(base / "model.json", model)
    store.write(base / "result.json", {"pairs": pairs})
    return detail(model_id)


def instructions_read(text: str) -> dict:
    """What the program will do with training instructions, and what it cannot use."""
    guidance = read_guidance(text)
    return {"understood": guidance.understood, "ignored": guidance.ignored, "hint": HINT if guidance.ignored else ""}


def _on_processed_page(change: dict, diff) -> dict:
    """Changes are measured where the content was; the interface marks them where it is in the processed PDF."""
    if diff.derived and change["property"] != "part" and change["after_box"]:
        back = {p: o for o, p in diff.derived.bases.items()}
        dx, dy = diff.derived.shifts.get(back.get(change["processed_page"]), (0.0, 0.0))
        x0, y0, x1, y1 = change["after_box"]
        change["after_box"] = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
    return change


def _up_to_date(model_id: str) -> None:
    """A model learned by an earlier version of the program is learned again from its stored example PDFs."""
    path = store.folder("models", model_id) / "model.json"
    if path.exists() and store.read(path)["version"] < MODEL_VERSION:
        train(model_id)


def detail(model_id: str) -> dict:
    base = store.folder("models", model_id)
    model = store.read(base / "model.json")
    rules = [{k: r.get(k) for k in ("id", "type", "kind", "role", "where", "what", "confidence", "enabled", "warning", "seen", "documents", "alternatives", "slots", "note")}
             | {"evidence": r["evidence"]} for r in model["rules"]]
    return {"info": store.read(base / "info.json"), "rules": rules, "layout": model["layout"], "outdated": model["version"] < MODEL_VERSION, **store.read(base / "result.json")}


def change_rule(model_id: str, rule_id: str, enabled: bool | None, alternative: int | None) -> dict:
    path = store.folder("models", model_id) / "model.json"
    model = store.read(path)
    rule = next((r for r in model["rules"] if r["id"] == rule_id), None)
    if rule is None:
        raise store.NotFound("This rule does not exist.")
    if enabled is not None:
        rule["enabled"] = enabled
    if alternative is not None:
        if not 0 <= alternative < len(rule["alternatives"]):
            raise ValueError("This reading of the rule does not exist.")
        branch = next(b for b in rule["branches"] if b["fn"]["op"] != "keep")
        previous = {"fn": branch["fn"], "what": describe(branch["fn"], rule["property"])}
        chosen = rule["alternatives"][alternative]
        branch["fn"], rule["what"] = chosen["fn"], chosen["what"]
        rule["alternatives"][alternative] = previous
    store.write(path, model)
    return detail(model_id)


def prepare(model_id: str, document_id: str) -> dict:
    """What the model would do to a new PDF, and which wording it needs from the user."""
    _up_to_date(model_id)
    base = store.folder("models", model_id)
    model = store.read(base / "model.json")
    with processing.started(document_id, model, base / "assets") as start:
        return _prepared(start, model)


def _prepared(start: processing.Start, model: dict) -> dict:
    scene = start.scene
    asked = [{"key": f"{r['id']}:{s['part']}", "caption": next((p["text"] for p in r["parts"] if p["kind"] == "text" and not p["slot"]), "Added text"),
              "example": s["example"]} for r in model["rules"] if r["type"] == "insert" and r["enabled"] for s in r["slots"]]
    plan = make_plan(scene, model, {a["key"]: a["example"] for a in asked}, marks=start.marks)
    used = {i.rule["id"] for i in plan.insertions}
    return {"steps": preview(scene, plan, model), "notes": plan.notes + scene.notes, "questions": [a for a in asked if a["key"].split(":")[0] in used],
            "unsure": [asdict(u) for u in sorted(plan.unsure, key=lambda u: -u.probability)], "instructions": instructions.shown(start.analysis) if start.analysis else None}


def apply_model(model_id: str, document_id: str, texts: dict[str, str], accepted: list[str] | None = None) -> dict:
    base, doc = store.folder("models", model_id), store.folder("documents", document_id)
    model = store.read(base / "model.json")
    with processing.started(document_id, model, base / "assets") as start:
        return _applied(start, model, model_id, doc, base / "assets", texts, accepted)


def _applied(start: processing.Start, model: dict, model_id: str, doc: Path, assets: Path, texts: dict[str, str], accepted: list[str] | None) -> dict:
    scene = start.scene
    plan = make_plan(scene, model, texts, set(accepted or ()), start.marks)
    notes = execute(scene, plan, doc / "v1.pdf", assets) + scene.notes
    if plan.unsure:
        notes.append(f"{len(plan.unsure)} place(s) were left alone because the model was not sure: " + ", ".join(f"“{u.element[:40]}” (page {u.page + 1}, {u.probability:.0%})" for u in plan.unsure[:6]) + ("…" if len(plan.unsure) > 6 else "") + ".")
    before = store.read(doc / "info.json")
    store.write(doc / "info.json", before | {"version": 1, "model": model_id})
    if start.analysis:
        try:
            processing.fields_on_enlarged_pages(doc / "v1.pdf", start.fields)
            notes = [*processing.finish(doc.name, start.analysis.jobs), *(f"Not done: “{i['text']}” – {i['why']}" for i in start.analysis.ignored), *notes]
        except Exception:
            store.write(doc / "info.json", before)
            raise
    info = store.read(doc / "info.json")
    return {"info": info, "steps": preview(scene, plan, model), "notes": notes, "original_pages": len(scene.page_sizes),
            "instructions": instructions.shown(start.analysis) if start.analysis else None}


def file_of(path: Path) -> Path:
    if not path.exists():
        raise store.NotFound("This file does not exist.")
    return path

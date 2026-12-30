"""Train on document A, apply to the unseen document B, compare with B as edited independently.
Usage: python -m tests.bench [name-part ...]"""
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from tests.build import BASE, SCENARIOS, cached

OUT = Path(__file__).parent.parent / ".bench"


def run(name: str) -> dict:
    from engine.diff import compare
    from engine.execute import execute
    from engine.extract import extract
    from engine.learn import analyse, learn
    from engine.match import match
    from engine.plan import make_plan
    from engine.verify import example_texts, replay
    started = time.time()
    folder = OUT / name
    folder.mkdir(parents=True, exist_ok=True)
    f = lambda n: folder / f"{n}.pdf"
    inputs = OUT / "inputs"
    a, a_edited, b, b_expected = (cached(inputs, c, s) for c in "AB" for s in (BASE, SCENARIOS[name]))
    d = analyse(a, a_edited)
    model = learn([d], folder / "assets")
    scene = extract(b)
    notes = execute(scene, make_plan(scene, model, example_texts(model)), f("b_result"), folder / "assets")
    got, want = extract(f("b_result")), extract(b_expected)
    left = compare(got, want, match(got, want), residual=False)
    wrong = [c for c in left.changes if c.status != "consequence"]
    untouched, expected = extract(b), extract(b_expected)
    needed = [c for c in compare(untouched, expected, match(untouched, expected), residual=False).changes if c.status != "consequence"]
    back = replay(d, model, folder / "assets", f("a_replay"))
    json.dumps([model, back, [c.as_dict() for c in d.changes]])          # the application stores exactly these
    return {"seconds": round(time.time() - started, 1), "name": name, "needed": len(needed), "wrong": [c.as_dict() for c in wrong], "notes": notes, "replay": back,
            "rules": [(r["enabled"], r["confidence"], r["where"], r["what"], r["warning"]) for r in model["rules"]],
            "not_learned": [c.as_dict() for c in d.changes if c.status == "not_learned"]}


def main(filters: list[str]) -> None:
    names = [n for n in SCENARIOS if not filters or any(f in n for f in filters)]
    start = time.time()
    with ProcessPoolExecutor(4) as pool:
        for name, future in [(n, pool.submit(run, n)) for n in names]:
            try:
                r = future.result()
            except Exception as error:      # one broken scenario must not hide the others
                import traceback
                print(f"CRASH {name}: {error!r}\n" + "".join(traceback.format_exception(error))[-900:])
                continue
            good = not r["wrong"]
            print(f"{'PASS' if good else 'DIFF'} {name}: {r['needed']} edits needed, {len(r['wrong'])} differ from expected; replay {r['replay']['reproduced']}/{r['replay']['total']}; not learned {len(r['not_learned'])}; {r['seconds']}s")
            if filters or not good:
                if filters:
                    for rule in r["rules"]:
                        print("    rule", *rule)
                for c in r["wrong"][:8]:
                    print("    differs:", c["title"], "|", c["what"][:50], "| got", c["before"][:40], "| want", c["after"][:40])
                for c in r["not_learned"][:3]:
                    print("    not learned:", c["title"], c["what"][:40], c["before"][:30], c["after"][:30], c["reason"][:120])
                for n in r["notes"][:4]:
                    print("    note:", n[:160])
    print(f"{time.time() - start:.0f}s")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    main(sys.argv[1:])

"""What was marked is learned by meaning and look: other names, fonts and positions in the new PDF, and lookalikes left alone."""
import numpy as np
import pymupdf
import pytest

from engine import language
from engine.execute import execute
from engine.extract import extract
from engine.learn import analyse, learn
from engine.plan import make_plan
from tests.patterns import DATES_A, DATES_B, FORM_A, LOOKS, SCHOOLS_A, SCHOOLS_B, TASKS_A, TASKS_B, build, found_in, headings, score
from tests.test_api import client, pdf  # noqa: F401  (fixture)

needs_language = pytest.mark.skipif(not language.available(), reason="the language model is not installed")


def trained(tmp_path, content):
    build(tmp_path / "a.pdf", content, LOOKS[0], False)
    build(tmp_path / "a2.pdf", content, LOOKS[0], True)
    return learn([analyse(tmp_path / "a.pdf", tmp_path / "a2.pdf")], tmp_path / "assets")


def applied(tmp_path, model, content, look=1, accepted=None):
    want = build(tmp_path / "b.pdf", content, LOOKS[look], False)
    scene = extract(tmp_path / "b.pdf")
    plan = make_plan(scene, model, accepted=accepted)
    execute(scene, plan, tmp_path / "b2.pdf", tmp_path / "assets")
    return score(want, found_in(tmp_path / "b2.pdf")), plan


@needs_language
def test_the_language_model_is_computed_correctly():
    v = language.encoder().texts(["The weather is lovely today.", "It's so sunny outside!", "He drove to the stadium."])
    assert np.allclose((v @ v.T)[np.triu_indices(3, 1)], [0.6660, 0.1046, 0.1411], atol=5e-4)       # the values its authors publish


@needs_language
def test_school_names_are_highlighted_in_another_document(tmp_path):
    (right, wrong, missed), plan = applied(tmp_path, trained(tmp_path, SCHOOLS_A), SCHOOLS_B)
    assert (wrong, missed) == (0, 0) and right >= 5
    assert not {m.text for m in plan.markings} & {"Central Hospital", "Peter Johnson", "Union Bank", "Silver Lake Industries"}


@pytest.mark.parametrize("content", [(DATES_A, DATES_B), (TASKS_A, TASKS_B)], ids=["dates", "tasks"])
def test_forms_of_text_are_learned(tmp_path, content):
    (_, wrong, missed), _ = applied(tmp_path, trained(tmp_path, content[0]), content[1])
    assert (wrong, missed) == (0, 0)


@pytest.mark.parametrize("edit", ["check", "box"])
def test_fields_follow_headings(tmp_path, edit):
    a, b = headings(edit)
    (right, _, missed), _ = applied(tmp_path, trained(tmp_path, a), b)
    assert (right, missed) == (4, 0)


def test_what_the_model_learned_from_is_reproduced(tmp_path):
    (_, wrong, missed), _ = applied(tmp_path, trained(tmp_path, FORM_A), FORM_A, look=0)
    assert (wrong, missed) == (0, 0)


@needs_language
def test_uncertain_places_are_left_alone_until_the_user_accepts_them(tmp_path):
    model = trained(tmp_path, SCHOOLS_A)
    _, plan = applied(tmp_path, model, SCHOOLS_B)
    doubt = next(u for u in plan.unsure if u.element == "Silver Lake Industries")
    _, second = applied(tmp_path, model, SCHOOLS_B, accepted={doubt.key})
    assert "Silver Lake Industries" in {m.text for m in second.markings} and doubt.key not in {u.key for u in second.unsure}


def test_nothing_is_marked_twice(tmp_path):
    model = trained(tmp_path, DATES_A)
    applied(tmp_path, model, DATES_B)
    again = make_plan(extract(tmp_path / "b2.pdf"), model)
    assert not again.markings and not again.insertions


@needs_language
def test_a_missing_language_model_is_reported(tmp_path, monkeypatch):
    model = trained(tmp_path, SCHOOLS_A)
    monkeypatch.setattr(language, "available", lambda: False)
    _, plan = applied(tmp_path, model, SCHOOLS_B)
    assert not plan.markings and any("language model" in n for n in plan.notes)
    assert learn([analyse(tmp_path / "a.pdf", tmp_path / "a2.pdf")], tmp_path / "assets")["rules"][0]["target"]["language"] is None


@needs_language
def test_uncertain_places_reach_the_interface(client, tmp_path):  # noqa: F811
    build(tmp_path / "a.pdf", SCHOOLS_A, LOOKS[0], False)
    build(tmp_path / "a2.pdf", SCHOOLS_A, LOOKS[0], True)
    build(tmp_path / "b.pdf", SCHOOLS_B, LOOKS[1], False)
    file = lambda n: (n, (tmp_path / n).read_bytes(), "application/pdf")
    model = client.post("/api/models", data={"name": "Schools"}, files=[("originals", file("a.pdf")), ("processed", file("a2.pdf"))]).json()["info"]["id"]
    counts = []
    for accept in (False, True):
        doc = client.post("/api/documents", files={"file": file("b.pdf")}).json()["id"]
        unsure = client.get(f"/api/documents/{doc}/plan/{model}").json()["unsure"]
        assert unsure and all(0.25 <= u["probability"] <= 0.6 for u in unsure)
        done = client.post(f"/api/documents/{doc}/apply/{model}", json={"accepted": [u["key"] for u in unsure] if accept else []})
        assert done.status_code == 200
        with pymupdf.open(stream=client.get(f"/api/documents/{doc}/download").content) as out:
            counts.append(sum(1 for page in out for _ in page.annots()))
    assert counts[1] == counts[0] + len(unsure)

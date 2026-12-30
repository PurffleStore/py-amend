"""Everything the user collected is applied together: edits, new things, zoom views and removed pages, as one step."""
import numpy as np
import pymupdf
import pytest

from engine.derive import jumps_in
from tests.build import picture, png
from tests.test_api import client  # noqa: F401  (fixture)
from tests.test_zoom import Lesson, post_changes, worksheet


def new(kind, on=0, box=None, **options):
    place = dict(zip(("left", "top", "width", "height"), (box[0], box[1], box[2] - box[0], box[3] - box[1]))) if box else {}
    return {"kind": kind, "page": on, "options": options | place}


def book(pages=4) -> bytes:
    with pymupdf.open() as doc:
        for n in range(1, pages + 1):
            page = doc.new_page(width=500, height=700)
            for k in range(3):
                page.insert_text((60, 100 + 200 * k), f"Page {n} part {k + 1} tells a story.", fontsize=14)
        return doc.tobytes()


@pytest.fixture
def lesson(client):  # noqa: F811
    return Lesson(client, book())


def apply_all(lesson, edits=(), additions=(), files=()):
    r = post_changes(lesson, [{"element": e["id"], "changes": c} for e, c in edits], additions, files)
    assert r.status_code == 200, r.text
    return r.json()["notes"]


def sheet(lesson, page):
    return lesson.find("page", page)


def test_all_kinds_of_changes_at_once(lesson):
    word = lesson.find("text", 0, "part 1")
    notes = apply_all(lesson, [(word, {"text": "A new beginning."}), (sheet(lesson, 1), None), (sheet(lesson, 2), None)], [
        new("enlarge", 0, (50, 280, 400, 320)), new("enlarge", 3, (50, 80, 400, 120)), new("field", 0, (60, 340, 300, 360)), new("text", 3, (60, 600, 300, 620), text="Added"),
        new("button", 0, (400, 20, 480, 50), page=4), new("numbers", 0), new("watermark", text="DRAFT"), new("image", 3, (60, 640, 100, 680)) | {"file": 0}, new("append") | {"file": 1}],
        [("p.png", png(picture(1)), "image/png"), ("extra.pdf", book(1), "application/pdf")])
    assert notes == []
    assert lesson.get()["info"]["version"] == 1
    pages = [lesson.text(n) for n in range(5)]
    assert len(lesson.get()["sizes"]) == 5
    assert "A new beginning." in pages[0] and "Page 4" in pages[1] and "Added" in pages[1]
    assert "Page 1 part 2" in pages[2] and "Page 4 part 1" in pages[3] and "Page 1 part 1" in pages[4]
    assert all("DRAFT" in text and str(n + 1) in text for n, text in enumerate(pages))
    zooms = lesson.get()["zooms"]
    assert [(z["page"], z["source"], len(z["openers"])) for z in zooms] == [(2, 0, 1), (3, 1, 1)]
    with lesson.file() as doc:
        targets = sorted((page, target) for page, there in jumps_in(doc).items() for _, target, _ in there)
        assert targets == [(0, 1), (0, 2), (1, 3), (2, 0), (3, 1)]
        assert [w.field_type_string for w in doc[0].widgets()].count("Text") == 1
        assert len(doc[1].get_images()) == 1
    lesson.undo()
    assert len(lesson.get()["sizes"]) == 4 and "Page 1 part 1" in lesson.text(0)


def test_a_zoom_button_goes_with_its_page(lesson):
    apply_all(lesson, additions=[new("enlarge", 0, (50, 80 + 200 * k, 400, 120 + 200 * k)) for k in range(3)])
    assert [z["page"] for z in lesson.get()["zooms"]] == [4, 5, 6]
    notes = apply_all(lesson, [(lesson.button(5), None), (sheet(lesson, 5), None)])
    assert notes == []                                       # nothing is left that the user has to look at
    assert [(z["page"], z["source"]) for z in lesson.get()["zooms"]] == [(4, 0), (5, 0)]
    assert "part 1" in lesson.text(4) and "part 3" in lesson.text(5)
    with lesson.file() as doc:
        assert sorted((page, target) for page, there in jumps_in(doc).items() for _, target, _ in there) == [(0, 4), (0, 5), (4, 0), (5, 0)]


def test_arrows_skip_a_removed_enlarged_page(lesson):
    apply_all(lesson, additions=[new("enlarge", 0, (50, 80 + 200 * k, 400, 120 + 200 * k)) for k in range(3)] )
    right, left = (450, 340, 480, 370), (20, 340, 50, 370)
    apply_all(lesson, additions=[new("button", 4, right, page=6), new("button", 5, right, page=7), new("button", 5, left, page=5), new("button", 6, left, page=6)])
    apply_all(lesson, [(lesson.button(5), None), (sheet(lesson, 5), None)])
    with lesson.file() as doc:
        there = {page: sorted(t for _, t, _ in jumps) for page, jumps in jumps_in(doc).items()}
    assert there == {0: [4, 5], 4: [0, 5], 5: [0, 4]}
    apply_all(lesson, [(lesson.button(5), None), (sheet(lesson, 5), None)])
    with lesson.file() as doc:                                # nothing left to go on to: the arrow is gone too
        assert {page: [t for _, t, _ in jumps] for page, jumps in jumps_in(doc).items()} == {0: [4], 4: [0]}


def test_several_zoom_views_are_moved_and_others_added(lesson):
    apply_all(lesson, additions=[new("enlarge", n, (50, 80, 400, 120)) for n in range(2)])
    apply_all(lesson, [(lesson.button(4), {"top": 285}), (lesson.button(5), {"top": 485})], [new("enlarge", 2, (50, 80, 400, 120))])
    assert "Page 1 part 2" in lesson.text(4) and "Page 2 part 3" in lesson.text(5) and "Page 3 part 1" in lesson.text(6)
    assert "part 1" not in lesson.text(4) and lesson.get()["info"]["version"] == 2


def test_a_failing_change_is_named_and_nothing_else_happens(lesson):
    word = lesson.find("text", 0, "part 1")
    edits = [{"element": word["id"], "changes": {"text": "New"}}]
    r = post_changes(lesson, edits, [new("enlarge", 0, (50, 280, 400, 320)), new("text", 1, (60, 600, 300, 620), text=" ")])
    assert r.status_code == 422
    assert "Text on page 2: Type the text to add." in r.json()["error"]["message"] and "still waiting" in r.json()["error"]["message"]
    assert lesson.get()["info"]["version"] == 0 and "Page 1 part 1" in lesson.text(0)
    assert sorted(p.name for p in lesson.path.parent.iterdir()) == ["info.json", "v0.pdf"]


@pytest.mark.parametrize("additions, words", [
    ([], "nothing to apply"), ([new("nonsense")], "Unknown tool"), ([new("text", 9, (1, 1, 9, 9), text="x")], "does not exist"), ([new("order", order="1, 9")], "existing page"),
    ([new("order", order="a")], "commas"), ([new("append")], "Choose the PDF"), ([new("image", 0, (1, 1, 9, 9)) | {"file": 3}], "file is missing"), ([new("button", 0, (1, 1, 90, 90), page=99)], "does not exist")])
def test_impossible_changes(lesson, additions, words):
    r = post_changes(lesson, additions=additions)
    assert r.status_code == 422 and words in r.json()["error"]["message"]
    assert lesson.get()["info"]["version"] == 0


def test_every_page_removed_is_refused(lesson):
    r = post_changes(lesson, [{"element": sheet(lesson, n)["id"], "changes": None} for n in range(4)])
    assert r.status_code == 422 and "At least one page" in r.json()["error"]["message"]


def test_order_blank_pages_and_removal_together(lesson):
    apply_all(lesson, [(sheet(lesson, 1), None)], [new("order", order="4, 3, 2, 1"), new("blank", 3), new("blank", 0), new("numbers", 2)])
    texts = [lesson.text(n) for n in range(5)]
    assert ["Page 4" in texts[0], texts[1].strip(), "Page 3" in texts[2], "Page 1" in texts[3], texts[4].strip()] == [True, "", True, True, "5"]


def test_cropped_and_grey_picture_waits_like_other_changes(client):  # noqa: F811
    with pymupdf.open() as doc:
        doc.new_page(width=400, height=400).insert_image((50, 50, 250, 250), stream=png(picture(3)), keep_proportion=False)
        lesson = Lesson(client, doc.tobytes())
    apply_all(lesson, [(lesson.find("image"), {"crop_left": 25, "greyscale": True, "top": 100})])
    box = lesson.find("image")["box"]
    assert box == pytest.approx([50, 100, 200, 300], abs=1.5)
    with lesson.file() as doc:
        pixels = np.frombuffer(doc[0].get_pixmap(alpha=False).samples, np.uint8).reshape(-1, 3).astype(int)
    assert abs(pixels[:, 0] - pixels[:, 2]).max() < 6


def test_text_box_of_a_removed_enlarged_page_stays_on_its_page(client):  # noqa: F811
    lesson = Lesson(client, worksheet().tobytes())
    apply_all(lesson, additions=[new("field", 0, (100, 220, 300, 240))])
    apply_all(lesson, additions=[new("enlarge", 0, (60, 60, 360, 260))])
    with lesson.file() as doc:
        assert [w.field_type_string for w in doc[1].widgets()].count("Text") == 1
    apply_all(lesson, [(lesson.button(1), None), (sheet(lesson, 1), None)])
    with lesson.file() as doc:
        page = doc[0]
        assert len(doc) == 1 and [w.field_type_string for w in page.widgets()] == ["Text"]
        field = next(page.widgets())
        field.field_value = "typed"
        field.update()
        assert next(page.widgets()).field_value == "typed"

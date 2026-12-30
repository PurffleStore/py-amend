"""Training instructions, and enlarged areas that follow what a person marked."""
import pymupdf
import pytest

from engine.execute import execute
from engine.extract import extract
from engine.guidance import HINT, apply_guidance, read_guidance
from engine.learn import analyse, learn
from engine.plan import make_plan
from tests.test_api import client, make_model  # noqa: F401  (fixture)

SPOTS = {0: [(50, 90), (50, 330)], 1: [(50, 90)], 2: [(50, 330), (50, 570)]}      # corner of each marked exercise, per page


def _exercise(page, x, y, n):
    page.insert_text((x + 10, y + 20), f"Exercise {n}", fontsize=16, color=(0, 0.4, 0.2))
    for k in range(5):
        page.insert_text((x + 10, y + 50 + 18 * k), f"Line {k} of exercise {n} with a few words to read.", fontsize=11)


def _pages(path, title, spots, pen):
    """Three exercises on every page; a pen loop around some of them, all strokes of a page in one annotation as pens make them."""
    with pymupdf.open() as doc:
        for number in range(3):
            page = doc.new_page(width=420, height=820)
            page.insert_text((60, 60), f"{title} {number + 1}", fontsize=24)
            for k, y in enumerate((90, 330, 570)):
                _exercise(page, 50, y, f"{number + 1}{k + 1}")
            loops = [[(x - 8, y - 4), (x + 330, y - 8), (x + 325, y + 150), (x - 4, y + 145), (x - 7, y)] for x, y in spots.get(number, [])]
            if pen and loops:
                ink = page.add_ink_annot(loops)
                ink.set_colors(stroke=(1, 0, 0))
                ink.update()
        doc.save(path)


def _lesson(source, path):
    """What a person makes of it: no pen marks, and each marked exercise large on a page of its own, opened by a click."""
    with pymupdf.open(source) as original, pymupdf.open(source) as doc:
        for page in doc:
            for annot in list(page.annots()):
                page.delete_annot(annot)
        for number, corners in SPOTS.items():
            for x, y in corners:
                box = pymupdf.Rect(x + 5, y, x + 300, y + 140)
                new = doc.new_page(width=900, height=520)
                new.show_pdf_page(pymupdf.Rect(40, 60, 40 + 295 * 2.7, 60 + 140 * 2.7), original, number, clip=box)
                doc[number].insert_link({"kind": pymupdf.LINK_GOTO, "from": box, "page": len(doc) - 1, "to": pymupdf.Point(0, 0)})
        doc.save(path)


@pytest.fixture(scope="module")
def marked(tmp_path_factory):
    folder = tmp_path_factory.mktemp("marked")
    _pages(folder / "a.pdf", "Animals", SPOTS, pen=True)
    _lesson(folder / "a.pdf", folder / "b.pdf")
    diff = analyse(str(folder / "a.pdf"), str(folder / "b.pdf"))
    return folder, diff


def _derive(model):
    return next(r for r in model["rules"] if r["type"] == "derive")


def _apply(folder, model, spots, pen=True):
    _pages(folder / "new.pdf", "Plants", spots, pen)
    scene = extract(folder / "new.pdf")
    plan = make_plan(scene, model)
    notes = execute(scene, plan, folder / "out.pdf", folder / "assets")
    return plan, notes, pymupdf.open(folder / "out.pdf")


def test_only_marked_areas_are_enlarged(marked):
    folder, diff = marked
    model = learn([diff], folder / "assets")
    rule = _derive(model)
    assert rule["policy"]["marks"] == {"types": ["Ink"], "required": True} and rule["matches"] == [5, 5]
    plan, notes, out = _apply(folder, model, {1: [(50, 330)]})
    assert len(out) == 4 and [p.page for p in plan.parts] == [1]
    text = out[3].get_text()
    assert "Exercise 22" in text and "Exercise 21" not in text and "Exercise 23" not in text
    assert [len(out[n].get_links()) for n in range(3)] == [0, 1, 0]          # unmarked pages get no button
    assert not any(list(out[n].annots()) for n in range(3))                  # the marks themselves are gone
    assert any("page 1, 3" in n for n in notes)


def test_nothing_marked_means_nothing_enlarged(marked):
    folder, diff = marked
    _, notes, out = _apply(folder, learn([diff], folder / "assets"), {})
    assert len(out) == 3 and any("no marked areas" in n for n in notes)


def test_marks_that_do_not_fit_the_parts_are_not_taken_as_the_reason(tmp_path):
    _pages(tmp_path / "a.pdf", "Animals", SPOTS, pen=False)
    _lesson(tmp_path / "a.pdf", tmp_path / "b.pdf")
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        doc[0].add_ink_annot([[(300, 700), (400, 700), (400, 780), (300, 780)]])
        doc.save(tmp_path / "c.pdf")
    model = learn([analyse(str(tmp_path / "c.pdf"), str(tmp_path / "b.pdf"))], tmp_path / "assets")
    assert _derive(model)["policy"]["marks"] is None


def test_instructions_decide_what_is_enlarged(marked):
    folder, diff = marked
    by_page = learn([diff], folder / "assets", read_guidance("Divide all pages automatically, ignore the pen marks.").zoom_from)
    assert _derive(by_page)["policy"]["marks"] is None
    plan, _, _ = _apply(folder, by_page, {}, pen=False)
    assert plan.parts


def test_instructions_change_the_result(marked):
    folder, diff = marked
    model = learn([diff], folder / "assets")
    apply_guidance(model, read_guidance("Leave 20 pt of space around each zoom area. Add previous and next arrows."), folder / "assets")
    _, _, plain = _apply(folder, learn([diff], folder / "assets"), {0: [(50, 90), (50, 330)]})
    size = lambda doc: max(s["size"] for b in doc[3].get_text("dict")["blocks"] for line in b.get("lines", ()) for s in line["spans"])
    large = size(plain)
    plain.close()
    _, _, out = _apply(folder, model, {0: [(50, 90), (50, 330)]})
    assert size(out) < large
    assert [link["page"] for link in out[3].get_links() if link["page"] >= 3] == [4] and [link["page"] for link in out[4].get_links() if link["page"] >= 3] == [3]
    out.close()
    apply_guidance(model, read_guidance("No zoom pages."), folder / "assets")
    _, _, out = _apply(folder, model, {0: [(50, 90)]})
    assert len(out) == 3


@pytest.mark.parametrize("text, wanted", [
    ("Leave 10 pt of space around each zoom area so no words are cut.", {"padding": 10.0}),
    ("Add previous and next arrows between the zoom pages.", {"arrows": True}),
    ("no arrows", {"arrows": False}),
    ("Learn all patterns from this one sample.", {"trust": True}),
    ("Do not add text fields.", {"skip": ["fields"]}),
    ("Don’t change colours or font sizes.", {"skip": ["colors"]}),
    ("The button sizes may vary from page to page, but all buttons within the same page should be of equal size.", {"even_buttons": True}),
    ("Each page should have consistent button sizing based on its content.", {"even_buttons": True}),
    ("Make all buttons the same size.", {"even_buttons": True}),
    ("There is no need to maintain the same button size across different pages.", {"even_buttons": False}),
    ("Only enlarge what I marked with the pen.", {"zoom_from": "marks"}),
])
def test_reading_instructions(text, wanted):
    guidance = read_guidance(text)
    assert guidance.understood and not guidance.ignored
    for name, value in wanted.items():
        found = getattr(guidance, name)
        assert found[:len(value)] == value if isinstance(value, list) else found == value


REQUIREMENTS = """**Zoomed Content Alignment and Spacing Requirements**

When a user clicks the toggle button to open an enlarged page, the enlarged content must remain completely within the boundaries of the toggle button.

Please follow these requirements:

1. **Fit within the button:** The enlarged content must never extend outside the toggle button's boundaries.
2. **Equal spacing:** Maintain balanced spacing on all four sides (top, bottom, left, and right) of the content within the button.
3. **Maximum enlargement:** Enlarge the content as much as possible while ensuring it stays completely within the button.
4. **Content-based adjustment:** The zoom level and spacing may vary depending on the size and layout of the content. Do not force the same zoom level or spacing values for every content item.
5. **Across all pages:** Apply this behaviour consistently to all enlarged pages. The actual spacing can vary based on the content, but the content must always remain properly aligned with balanced margins.

**Important:** The priority is to maximise the content size without clipping or overflowing, while maintaining visually balanced spacing at the top, bottom, left, and right within the toggle button."""


def test_requirements_copied_from_a_formatted_document_are_understood():
    guidance = read_guidance(REQUIREMENTS)
    assert guidance.balanced and not guidance.ignored and not guidance.skip          # “do not force the same zoom level” does not forbid enlarging


@pytest.mark.parametrize("text", ["Remove the content outside the frame.", "Do not center the content.", "Center the title.", "Write the content in red."])
def test_other_wishes_about_content_are_not_taken_for_balanced_ones(text):
    assert not read_guidance(text).balanced


@pytest.mark.parametrize("text", ["Make all buttons the same size across the whole PDF.", "Do not make the buttons the same size.", "Make the buttons on the same page a larger size."])
def test_other_wishes_about_button_sizes_are_not_taken_for_equal_ones(text):
    guidance = read_guidance(text)
    assert not guidance.even_buttons and guidance.ignored == [text]


def test_instructions_through_the_server(client):  # noqa: F811
    read = client.post("/api/instructions", json={"text": "Make it pretty. Do not change colours."}).json()
    assert read["understood"] == ["Do not change colours."] and read["ignored"] == ["Make it pretty."] and read["hint"] == HINT
    model = make_model(client)
    colors = lambda m: [r["enabled"] for r in m["rules"] if "colour to" in r["what"] or "text colour" in r["what"].lower()]
    assert any(colors(model))
    again = client.post(f"/api/models/{model['info']['id']}/train", json={"text": "Do not change colours."})
    assert again.status_code == 200 and again.json()["info"]["instructions"] == "Do not change colours."
    assert colors(again.json()) and not any(colors(again.json()))
    assert client.post(f"/api/models/{model['info']['id']}/train", json={"text": "x" * 2001}).status_code == 422

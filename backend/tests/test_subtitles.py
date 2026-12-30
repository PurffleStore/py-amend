"""A text box beside every subtitle, far from the text: learned from one pair, applied to other content in the same layout."""
import pymupdf
import pytest

from engine.execute import execute
from engine.extract import extract
from engine.learn import analyse, learn
from engine.plan import make_plan

TRAIN = [("STUDENT WORKSHEET", ["Section 1: Reading", "Section 2: Vocabulary", "Section 3: Questions"]),
         ("LEARNING ACTIVITIES", ["Activity 1: Observation", "Activity 2: Discussion", "Activity 3: Review"])]
NEW = {
    "other_words": [("CLASSROOM EXERCISE", ["Unit 1: Introduction", "Unit 2: Key Concepts", "Unit 3: Practice"])],
    "other_number": [("GARDEN BOOK", ["Soil", "Water", "Light", "Tools", "Harvest"]), ("NOTES", ["Weather"])],
    "long_subtitle": [("TRAVEL PLAN", ["Packing", "Everything you should know before you book a hotel", "Food"])],
}


def write(path, pages, edited, style="framed", spacing=105, left=58, first=125, gone=False):
    """Returns the boxes a person would add: (page, middle of the subtitle, its right end)."""
    expected = []
    with pymupdf.open() as doc:
        for number, (title, subtitles) in enumerate(pages):
            page = doc.new_page(width=595, height=842)
            page.insert_text((left - 6, 66), title, fontname="hebo", fontsize=20, color=(0.1, 0.2, 0.35))
            page.draw_line((left - 6, 82), (543, 82), color=(0.5, 0.65, 0.8))
            for i, text in enumerate(subtitles):
                y = first + i * spacing
                page.insert_text((left, y + 11), text, fontname="hebo", fontsize=12)
                expected.append((number, y + 7, left + pymupdf.get_text_length(text, "hebo", 12)))
                if not gone:
                    page.insert_text((left, y + 33), "Supporting paragraph text goes here.", fontname="helv", fontsize=9, color=(0.4, 0.4, 0.4))
                if edited:
                    r = pymupdf.Rect(left + 217, y - 7, left + 447, y + 16)
                    if style != "field":
                        page.draw_rect(r + (0.5, 0.5, -0.5, -0.5), color=(0.28, 0.47, 0.66), fill=(1, 1, 1))
                    w = pymupdf.Widget()
                    w.field_type, w.field_name, w.rect, w.text_fontsize = pymupdf.PDF_WIDGET_TYPE_TEXT, f"f{number}_{i}", r, 10
                    w.border_color, w.fill_color, w.text_maxlen = (0.28, 0.47, 0.66), (1, 1, 1), 100
                    page.add_widget(w)
            page.insert_text((518, 810), f"Page {number + 1}", fontname="helv", fontsize=8)
        doc.save(path)
    return expected


@pytest.mark.parametrize("style", ["framed", "field"])
@pytest.mark.parametrize("name", NEW)
@pytest.mark.parametrize("layout", [{}, {"spacing": 83, "first": 160}, {"left": 80, "spacing": 97}])
def test_every_subtitle_gets_its_box(tmp_path, style, name, layout):
    f = lambda n: str(tmp_path / f"{n}.pdf")
    write(f("a"), TRAIN, False)
    write(f("b"), TRAIN, True, style)
    model = learn([analyse(f("a"), f("b"))], tmp_path / "assets")
    expected = write(f("new"), NEW[name], False, **layout)
    scene = extract(f("new"))
    plan = make_plan(scene, model)
    execute(scene, plan, f("out"), tmp_path / "assets")
    with pymupdf.open(f("out")) as doc:
        found = [(p.number, w.rect, w.text_maxlen) for p in doc for w in p.widgets()]
        assert "Supporting paragraph" in doc[0].get_text()
    assert len(found) == len(expected), plan.unsure
    for page, middle, end in expected:
        match = [r for n, r, limit in found if n == page and abs((r.y0 + r.y1) / 2 - middle) < 5 and limit == 100]
        assert len(match) == 1
        assert match[0].x0 > end and match[0].x1 < 595

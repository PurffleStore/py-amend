"""Enlarged pages show whole pictures only: one that the area cuts through is left out."""
import pymupdf
import pytest

from engine.cutoff import cut_pictures
from engine.extract import extract
from tests.test_api import client  # noqa: F401  (fixture)
from tests.test_zoom import Lesson

AREA = (100.0, 100.0, 400.0, 400.0)
PLACE = {"left": 100, "top": 100, "width": 300, "height": 300}
RED, BLUE, GREEN = (200, 30, 30), (30, 30, 200), (30, 120, 30)


def png(color, border=0, size=40):
    """One colour; `border`: empty pixels around it."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, size, size), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    pix.set_rect(pymupdf.IRect(border, border, size - border, size - border), color)
    return pix.tobytes("png")


def page_with(*pictures, rotation=0):
    """A line of text inside the area, and (box, picture) pairs."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    page.insert_text((150, 200), "Question text", fontsize=12)
    for box, stream in pictures:
        page.insert_image(pymupdf.Rect(box), stream=stream, keep_proportion=False)
    page.set_rotation(rotation)
    return doc


def cut_in(tmp_path, doc, area=AREA):
    path = tmp_path / "page.pdf"
    doc.save(path)
    scene = extract(path)
    with pymupdf.open(path) as saved:
        return [scene.by_id[i] for i in cut_pictures(saved, scene, 0, area)]


def colors(lesson, page=1):
    """Colours of the pictures that can be seen on a page."""
    with lesson.file() as doc:
        pix = doc[page].get_pixmap(dpi=50, alpha=False)
        seen = {pix.pixel(x, y) for x in range(pix.width) for y in range(pix.height)}
    return {name for name, wanted in (("red", RED), ("blue", BLUE), ("green", GREEN)) if any(max(abs(a - b) for a, b in zip(p, wanted)) < 12 for p in seen)}


@pytest.mark.parametrize("box, is_cut", [
    ((150, 250, 250, 290), False),           # inside
    ((350, 330, 470, 380), True),            # half of it
    ((395, 330, 470, 380), True),            # only a sliver
    ((350, 330, 401.5, 380), False),         # the area was drawn a little too small
    ((450, 330, 500, 380), False),           # somewhere else
    ((60, 60, 440, 440), False),             # the panel everything lies on
])
def test_what_counts_as_cut(tmp_path, box, is_cut):
    with page_with((box, png(RED))) as doc:
        assert bool(cut_in(tmp_path, doc)) is is_cut


def test_empty_borders_do_not_count(tmp_path):
    with page_with(((300, 300, 440, 400), png(RED, border=14))) as doc:      # its colour ends at 391
        assert cut_in(tmp_path, doc) == []


def test_a_picture_that_runs_off_the_page_is_whole(tmp_path):
    with page_with(((-20, 500, 200, 700), png(RED))) as doc:
        assert cut_in(tmp_path, doc, (0.0, 450.0, 400.0, 750.0)) == []


def test_the_frame_goes_with_its_picture(tmp_path):
    with page_with(((350, 330, 470, 380), png(RED))) as doc:
        doc[0].draw_rect((350, 330, 470, 380), color=(0, 0, 1), width=2)
        assert sorted(e.kind for e in cut_in(tmp_path, doc)) == ["image", "shape"]


def test_a_shadow_beyond_a_whole_frame_is_not_a_cut_picture(tmp_path):
    with page_with(((200, 200, 405, 405), png((225, 225, 225)))) as doc:
        doc[0].draw_rect((205, 205, 397, 397), color=(0, 0, 1), fill=(1, 1, 1))
        assert cut_in(tmp_path, doc) == []


@pytest.mark.parametrize("rotation", [0, 90])
def test_a_new_zoom_view_shows_whole_pictures_only(client, rotation):  # noqa: F811
    with page_with(((150, 250, 250, 290), png(RED)), ((350, 330, 470, 380), png(BLUE)), rotation=rotation) as doc:
        lesson = Lesson(client, doc.tobytes())
    notes = lesson.insert("enlarge", **PLACE)
    assert any("1 picture was left out of enlarged page 2" in n for n in notes)
    assert colors(lesson) == {"red"} and colors(lesson, 0) == {"red", "blue"}          # the original keeps both
    assert "Question text" in lesson.text(1)


def test_the_same_picture_twice_is_judged_by_its_place(client):  # noqa: F811
    with page_with() as doc:
        same = doc[0].insert_image((150, 250, 250, 290), stream=png(RED), keep_proportion=False)
        doc[0].insert_image((350, 330, 470, 380), xref=same, keep_proportion=False)
        lesson = Lesson(client, doc.tobytes())
    lesson.insert("enlarge", **PLACE)
    with lesson.file() as doc:
        shown = [i["bbox"] for i in doc[1].get_image_info() if i["width"] > 1]
    assert len(shown) == 1


def test_a_picture_written_into_the_page_is_taken_off_too(client):  # noqa: F811
    with page_with(((150, 250, 250, 290), png(RED))) as doc:
        inline = b"q 120 0 0 50 350 420 cm BI /W 1 /H 1 /CS /RGB /BPC 8 /F /AHx ID 1E1EC8> EI Q"
        pymupdf.TOOLS._insert_contents(doc[0], inline, 1)
        lesson = Lesson(client, doc.tobytes())
    assert colors(lesson, 0) == {"red", "blue"}
    lesson.insert("enlarge", **PLACE)
    assert colors(lesson) == {"red"}


def test_the_picture_comes_back_when_the_button_covers_it_whole(client):  # noqa: F811
    with page_with(((150, 250, 250, 290), png(RED)), ((350, 330, 470, 380), png(BLUE))) as doc:
        lesson = Lesson(client, doc.tobytes())
    lesson.insert("enlarge", **PLACE)
    assert colors(lesson) == {"red"}
    lesson.edit(lesson.button(1), width=400)
    assert colors(lesson) == {"red", "blue"}
    notes = lesson.edit(lesson.button(1), width=300)
    assert colors(lesson) == {"red"} and any("left out" in n for n in notes)
    assert lesson.edit(lesson.find("text", 0, "Question"), text="Answer") == []        # said once
    assert colors(lesson) == {"red"} and "Answer" in lesson.text(1)
    lesson.undo(), lesson.undo()
    assert colors(lesson) == {"red", "blue"}


def test_moving_a_picture_over_the_edge_and_back(client):  # noqa: F811
    with page_with(((150, 250, 250, 290), png(RED))) as doc:
        lesson = Lesson(client, doc.tobytes())
    lesson.insert("enlarge", **PLACE)
    lesson.edit(lesson.find("image"), left=380)
    assert colors(lesson) == set() and colors(lesson, 0) == {"red"}
    lesson.edit(lesson.find("image"), left=200)
    assert colors(lesson) == {"red"}


def test_a_picture_removed_by_hand_does_not_come_back(client):  # noqa: F811
    with page_with(((150, 250, 250, 290), png(RED))) as doc:
        lesson = Lesson(client, doc.tobytes())
    lesson.insert("enlarge", **PLACE)
    lesson.edit(next(e for e in lesson.get()["elements"] if e["kind"] == "image" and e["page"] == 1), "remove")
    lesson.edit(lesson.button(1), width=400)
    assert colors(lesson) == set()


FRAME = (97.0, 150.0, 380.0, 390.0)                                # begins 3 points beside the area
BESIDE = (0.0, 150.0, 194.0, 350.0)                                # its middle lies on the edge of the frame


def framed_page():
    """A panel with text in it, stored as a picture, and a picture next to it that reaches behind it."""
    frame = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 283, 240), False)
    frame.set_rect(frame.irect, BLUE)
    frame.set_rect(pymupdf.IRect(2, 2, 281, 238), (255, 255, 255))
    return page_with((BESIDE, png(RED)), (FRAME, frame.tobytes("png")))


def test_the_frame_beside_a_cut_picture_stays_whole(client):  # noqa: F811
    with framed_page() as doc:
        lesson = Lesson(client, doc.tobytes())
    lesson.insert("enlarge", left=0, top=100, width=400, height=300)
    assert colors(lesson) == {"red", "blue"}
    lesson.edit(lesson.button(1), left=100 - 2, width=300)
    zoom = next(z for z in lesson.get()["zooms"] if z["page"] == 1)
    assert zoom["area"][0] > FRAME[0]
    assert colors(lesson) == {"blue"} and "Question text" in lesson.text(1)
    with lesson.file() as doc:
        box = next(i["bbox"] for i in doc[1].get_image_info() if i["width"] == 283)
        pix = doc[1].get_pixmap(alpha=False)
        middle = round((box[1] + box[3]) / 2)
        left = [pix.pixel(x, middle) for x in range(round(box[0]), round(box[0]) + 4)]
    assert any(p[2] > p[0] + 60 for p in left)                     # its left line is there too


def test_removing_a_picture_by_hand_leaves_the_frame_beside_it(client):  # noqa: F811
    with framed_page() as doc:
        lesson = Lesson(client, doc.tobytes())
    picture = min((e for e in lesson.get()["elements"] if e["kind"] == "image"), key=lambda e: e["box"][0])
    lesson.edit(picture, "remove")
    assert colors(lesson, 0) == {"blue"}


def test_a_whole_picture_written_into_the_page_stays_after_edits(client):  # noqa: F811
    with page_with() as doc:
        pymupdf.TOOLS._insert_contents(doc[0], b"q 100 0 0 50 200 450 cm BI /W 1 /H 1 /CS /RGB /BPC 8 /F /AHx ID 1E1EC8> EI Q", 1)
        lesson = Lesson(client, doc.tobytes())
    lesson.insert("enlarge", **PLACE)
    lesson.edit(lesson.find("text", 0, "Question"), text="Answer")
    assert "Answer" in lesson.text(1) and colors(lesson) == {"blue"}

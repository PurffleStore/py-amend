"""Enlarged pages follow the original page: linking, cropping, synchronising, undo, and links that are not certain."""
import json

import pymupdf
import pytest

from app import store
from engine.zoomlinks import Zoom, links_of, read_zooms, write_zoom
from tests.test_api import client  # noqa: F401  (fixture)

LINES = ("Erik cycles to school.", "Moa takes the bus.", "Anna walks home.")


class Lesson:
    """One document in the workspace, edited through the API as the interface does it."""

    def __init__(self, client, data):
        self.client = client
        r = client.post("/api/documents", files={"file": ("lesson.pdf", data, "application/pdf")})
        assert r.status_code == 200, r.text
        self.id = r.json()["id"]
        self.url = f"/api/documents/{self.id}"

    def get(self):
        return self.client.get(self.url).json()

    def find(self, kind, page=0, words=""):
        return next(e for e in self.get()["elements"] if e["kind"] == kind and e["page"] == page and words in e["label"])

    def button(self, page=0):
        """The button that decides what enlarged `page` + 1 shows."""
        zoom = next(z for z in self.get()["zooms"] if z["page"] == page)
        return next(e for e in self.get()["elements"] if e["id"] == zoom["button"])

    def edit(self, element, action="change", **changes):
        r = self.client.post(self.url + "/edit", json={"element": element["id"], "action": action, "changes": changes})
        assert r.status_code == 200, r.text
        return r.json()["notes"]

    def insert(self, kind, on=0, **options):
        r = self.client.post(self.url + "/insert", data={"page": on, "kind": kind, "options": json.dumps(options)})
        assert r.status_code == 200, r.text
        return r.json()["notes"]

    def order(self, order):
        r = self.client.post(self.url + "/pages", data={"order": order})
        assert r.status_code == 200, r.text
        return r.json()["notes"]

    def undo(self):
        assert self.client.post(self.url + "/undo").status_code == 200

    @property
    def path(self):
        base = store.DATA / "documents" / self.id
        return base / f"v{store.read(base / 'info.json')['version']}.pdf"

    @property
    def updated(self):
        return self.get()["info"]["updated"]

    def file(self):
        return pymupdf.open(self.path)

    def text(self, page):
        with self.file() as doc:
            return " ".join(doc[page].get_text().split())

    def pixels(self, page):
        with self.file() as doc:
            return doc[page].get_pixmap(dpi=60).samples


def worksheet():
    """Three lines of text 60 points apart, each with a coloured square after it."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    for i, line in enumerate(LINES):
        page.insert_text((60, 140 + 60 * i), line, fontsize=12)
        page.draw_rect((250, 128 + 60 * i, 265, 143 + 60 * i), color=None, fill=[(1, 0, 0), (0, 0.6, 0), (0, 0, 1)][i])
    return doc


@pytest.fixture
def lesson(client):  # noqa: F811
    """The worksheet with a zoom view of its first two lines, made with the tool of the workspace."""
    with worksheet() as doc:
        made = Lesson(client, doc.tobytes())
    made.insert("enlarge", left=50, top=120, width=250, height=90)
    return made


def looks_like_its_area(lesson, page=1, below=5.0):
    """The enlarged page shows the same picture as its area on the original page."""
    import cv2
    import numpy as np
    with lesson.file() as doc:
        zoom = next(z for z in read_zooms(doc) if z.page == page)
        x0, y0, x1, y1 = zoom.area
        here = doc[zoom.source].get_pixmap(matrix=pymupdf.Matrix(zoom.scale, zoom.scale), clip=pymupdf.Rect(zoom.area), annots=False)
        there = doc[page].get_pixmap(clip=pymupdf.Rect(zoom.there((x0, y0, x1, y1))), annots=False)
        a, b = (np.frombuffer(p.samples, np.uint8).reshape(p.height, p.stride)[:, :p.width * 3].reshape(p.height, p.width, 3).astype(np.uint8) for p in (here, there))
        difference = float(np.abs(cv2.blur(cv2.resize(a, (b.shape[1], b.shape[0])), (3, 3)).astype(int) - cv2.blur(b, (3, 3))).mean())
    assert difference < below, difference
    return True


# -- moving, resizing and cropping --------------------------------------------------

def test_moving_the_button_shows_the_new_area(lesson):
    assert LINES[0] in lesson.text(1) and LINES[2] not in lesson.text(1)
    lesson.edit(lesson.button(1), top=175)
    assert lesson.updated == [1]
    assert LINES[0] not in lesson.text(1) and LINES[1] in lesson.text(1) and LINES[2] in lesson.text(1)
    assert looks_like_its_area(lesson)
    zoom = lesson.get()["zooms"][0]
    assert abs(zoom["area"][1] - 180) < 0.5 and zoom["source"] == 0


def test_resizing_the_button_crops_again_and_fills_the_page(lesson):
    with lesson.file() as doc:
        before = read_zooms(doc)[0]
    button = lesson.button(1)
    lesson.edit(button, height=button["box"][3] - button["box"][1] - 60)
    assert LINES[0] in lesson.text(1) and LINES[1] not in lesson.text(1)
    lesson.edit(lesson.button(1), width=150)
    with lesson.file() as doc:
        after = read_zooms(doc)[0]
        assert after.scale > 1.5 * before.scale
        x0, y0, x1, y1 = after.there(after.area)
        assert x0 >= 0 and y0 >= 0 and x1 <= doc[1].rect.width and y1 <= doc[1].rect.height
    assert looks_like_its_area(lesson)


def test_button_over_the_edge_of_the_page(lesson):
    lesson.edit(lesson.button(1), left=-40, top=-30)
    area = lesson.get()["zooms"][0]["area"]
    assert area[0] == 0 and area[1] == 0 and area[2] > area[0] and area[3] > area[1]
    lesson.edit(lesson.button(1), left=50, top=120)
    assert LINES[0] in lesson.text(1)


# -- content of the area --------------------------------------------------------------

def test_content_of_the_area_is_updated(lesson):
    lesson.edit(lesson.find("text", 0, "Moa"), text="Lisa takes the tram.", color="#ff0000")
    assert lesson.updated == [1]
    assert "Lisa takes the tram." in lesson.text(1) and "Moa" not in lesson.text(1)
    assert looks_like_its_area(lesson)
    square = next(e for e in lesson.get()["elements"] if e["kind"] == "shape" and e["page"] == 0)
    lesson.edit(square, fill="#ff00ff")
    assert looks_like_its_area(lesson)
    lesson.edit(lesson.find("text", 0, "Erik"), "remove")
    assert "Erik" not in lesson.text(1)
    lesson.insert("text", left=60, top=150, width=200, text="Read aloud", size=12)
    assert "Read aloud" in lesson.text(1)


def test_content_outside_the_area_changes_nothing(lesson):
    before = lesson.pixels(1)
    lesson.edit(lesson.find("text", 0, "Anna"), text="Anna runs home.")
    assert lesson.updated == [] and lesson.pixels(1) == before


def test_text_that_grows_stays_whole(lesson):
    long = "Erik cycles to school with his sister and both of his cousins."
    lesson.edit(lesson.find("text", 0, "Erik"), text=long)
    text = lesson.find("text", 0, "Erik")
    assert lesson.get()["zooms"][0]["area"][2] >= text["box"][2] - 0.5 > 300
    with lesson.file() as doc:
        words = [w for w in doc[1].get_text("words") if w[4] == "cousins."]
        assert words and words[0][2] <= doc[1].rect.width
    lesson.edit(text, text="Erik cycles.")
    assert abs(lesson.get()["zooms"][0]["area"][2] - 300) < 1                     # and the view is close again afterwards


def test_highlights_and_text_boxes_of_the_area(lesson):
    before = lesson.pixels(1)
    lesson.insert("highlight", left=60, top=130, width=100, height=14, fill="#ffff00")
    assert lesson.updated == [1] and lesson.pixels(1) != before
    lesson.insert("field", left=60, top=150, width=100, height=20, size=10)
    with lesson.file() as doc:
        zoom = read_zooms(doc)[0]
        here, = (w for w in doc[0].widgets() if w.field_type_string == "Text")
        there, = (w for w in doc[1].widgets() if w.field_type_string == "Text")
        assert here.field_name == there.field_name
        assert all(abs(a - b) < 1 for a, b in zip(zoom.there(tuple(here.rect)), there.rect))
        assert abs(there.text_fontsize - 10 * zoom.scale) < 0.2
    lesson.edit(lesson.find("field", 0, "Text box"), left=120, fill="#ccffcc")
    with lesson.file() as doc:
        there, = (w for w in doc[1].widgets() if w.field_type_string == "Text")
        assert abs(there.rect.x0 - read_zooms(doc)[0].there((120, 0, 0, 0))[0]) < 1 and there.fill_color[0] < 0.9
    lesson.edit(lesson.find("field", 0, "Text box"), "remove")
    with lesson.file() as doc:
        assert not [w for w in doc[1].widgets() if w.field_type_string == "Text"]


def test_a_new_zoom_view_has_the_text_boxes_of_its_area(client):  # noqa: F811
    with worksheet() as doc:
        lesson = Lesson(client, doc.tobytes())
    lesson.insert("field", left=60, top=150, width=100, height=20)
    lesson.insert("enlarge", left=50, top=120, width=250, height=90)
    with lesson.file() as doc:
        assert [w.field_type_string for w in doc[1].widgets()].count("Text") == 1


def test_a_watermark_is_written_once_on_enlarged_pages(lesson):
    lesson.insert("watermark", text="DRAFT", color="#808080")
    assert lesson.updated == [] and lesson.text(1).count("DRAFT") == 1
    lesson.edit(lesson.find("text", 0, "Moa"), text="Lisa waits.")
    assert lesson.text(1).count("DRAFT") == 1 and "Lisa waits." in lesson.text(1)


# -- the enlarged page itself -----------------------------------------------------------

def test_additions_on_the_enlarged_page_stay(lesson):
    lesson.insert("text", on=1, left=200, top=700, width=200, text="Well done", size=20)
    lesson.insert("field", on=1, left=100, top=600, width=200, height=30)
    lesson.edit(lesson.find("text", 0, "Moa"), text="Lisa takes the tram.")
    assert "Well done" in lesson.text(1) and "Lisa takes the tram." in lesson.text(1)
    with lesson.file() as doc:
        field, = (w for w in doc[1].widgets() if w.field_type_string == "Text")
        assert abs(field.rect.x0 - 100) < 1 and abs(field.rect.y0 - 600) < 1
        assert not [w for w in doc[0].widgets() if w.field_type_string == "Text"]       # not put on the original page
        assert len([d for d in doc[1].get_drawings() if d["rect"].x0 > 560]) == 3       # the close button


def test_wording_and_colour_changed_on_the_enlarged_page_reach_the_original(lesson):
    notes = lesson.edit(lesson.find("text", 1, "Moa"), text="Lisa takes the tram.", color="#0000ff")
    assert any("Page 1 was changed too" in n for n in notes)
    assert "Lisa takes the tram." in lesson.text(0) and "Lisa takes the tram." in lesson.text(1) and "Moa" not in lesson.text(0) + lesson.text(1)
    assert looks_like_its_area(lesson)
    lesson.undo()
    assert "Moa takes the bus." in lesson.text(0) and "Moa takes the bus." in lesson.text(1)


def test_place_and_size_changed_on_the_enlarged_page_stay_there(lesson):
    text = lesson.find("text", 1, "Moa")
    before = lesson.pixels(0)
    lesson.edit(text, top=text["box"][1] + 60, size=16)
    assert lesson.pixels(0) == before
    moved = lesson.find("text", 1, "Moa")
    lesson.edit(lesson.find("text", 0, "Erik"), text="Olle cycles to school.")
    kept = lesson.find("text", 1, "Moa")
    assert all(abs(a - b) < 0.5 for a, b in zip(moved["box"], kept["box"])) and "Olle" in lesson.text(1) and lesson.text(1).count("Moa") == 1
    lesson.edit(lesson.find("text", 0, "Moa"), text="Lisa takes the tram.")                # new wording, own place
    now = lesson.find("text", 1, "Lisa")
    assert abs(now["box"][1] - moved["box"][1]) < 1 and "Moa" not in lesson.text(1)


def test_removed_on_the_enlarged_page_stays_removed(lesson):
    lesson.edit(lesson.find("text", 1, "Moa"), "remove")
    assert "Moa" in lesson.text(0)
    lesson.edit(lesson.find("text", 0, "Erik"), text="Olle cycles.")
    assert "Moa" not in lesson.text(1) and "Olle cycles." in lesson.text(1)


def test_additions_move_with_their_content(lesson):
    with lesson.file() as doc:
        zoom = read_zooms(doc)[0]
    x, y = zoom.there((60, 210 - 25, 0, 0))[:2]
    lesson.insert("text", on=1, left=x, top=y, width=200, text="Mine", size=14)
    lesson.edit(lesson.button(1), top=130)
    with lesson.file() as doc:
        after = read_zooms(doc)[0]
    mine = lesson.find("text", 1, "Mine")
    assert abs(mine["box"][1] - after.there((60, 185, 0, 0))[1]) < 1 and abs(after.move[1] - zoom.move[1]) > 5
    notes = lesson.edit(lesson.button(1), top=300)                                   # its content is no longer shown
    assert "Mine" in lesson.text(1) and any("added on enlarged page 2" in n for n in notes)


# -- undo, several buttons, pages ----------------------------------------------------------

def test_one_undo_takes_back_the_edit_and_the_synchronised_page(lesson):
    pictures, version = [lesson.pixels(n) for n in (0, 1)], lesson.get()["info"]["version"]
    lesson.edit(lesson.button(1), top=175)
    assert lesson.get()["info"]["version"] == version + 1 and lesson.pixels(1) != pictures[1]
    lesson.undo()
    assert [lesson.pixels(n) for n in (0, 1)] == pictures and lesson.updated == []
    assert not [p.name for p in lesson.path.parent.iterdir() if "linked" in p.name or "synced" in p.name or p.name.startswith("sync-")]


def test_several_buttons_to_one_page(lesson):
    lesson.insert("button", left=400, top=500, width=80, height=30, page=2)
    second = next(e for e in lesson.get()["elements"] if e["kind"] == "field" and e["box"][0] > 390 and e["page"] == 0)
    before = lesson.pixels(1)
    lesson.edit(second, top=300)
    assert lesson.pixels(1) == before                                                  # it only opens the page
    lesson.edit(lesson.button(1), top=175)
    assert LINES[2] in lesson.text(1)


def test_deleting_the_button_keeps_the_page_and_a_new_button_takes_over(lesson):
    notes = lesson.edit(lesson.button(1), "remove")
    assert any("has lost its button" in n for n in notes) and LINES[0] in lesson.text(1)
    lesson.edit(lesson.find("text", 0, "Moa"), text="Lisa waits.")
    assert "Lisa waits." in lesson.text(1)                                             # still the same part of page 1
    lesson.insert("button", left=45, top=115, width=260, height=100, page=2)
    lesson.edit(lesson.find("text", 0, "Lisa"), text="Moa waits.")
    lesson.edit(lesson.button(1), top=175)
    assert LINES[2] in lesson.text(1) and LINES[0] not in lesson.text(1)


def test_copied_and_reordered_pages(lesson):
    lesson.order("2,1,1")                                                              # enlarged page first, its original twice
    zoom, = lesson.get()["zooms"]
    assert (zoom["page"], zoom["source"]) == (0, 1)
    lesson.edit(lesson.find("text", 1, "Moa"), text="Lisa waits.")
    assert "Lisa waits." in lesson.text(0) and "Lisa" not in lesson.text(2)
    copy = next(e for e in lesson.get()["elements"] if e["kind"] == "field" and e["page"] == 2)
    before = lesson.pixels(0)
    lesson.edit(copy, top=300)                                                         # the copied button only opens the page
    assert lesson.pixels(0) == before


def test_deleted_pages_are_told(lesson):
    assert any("leads nowhere" in n for n in lesson.order("1"))
    lesson.undo()
    assert any("stays as it is" in n for n in lesson.order("2"))
    assert LINES[0] in lesson.text(0) and lesson.get()["zooms"] == []


def test_two_zoom_views_of_one_page(lesson):
    lesson.insert("enlarge", left=50, top=185, width=250, height=90)
    first, second = lesson.pixels(1), lesson.pixels(2)
    lesson.edit(lesson.find("text", 0, "Anna"), text="Anna runs home.")
    assert lesson.updated == [2] and lesson.pixels(1) == first and "Anna runs home." in lesson.text(2)
    lesson.edit(lesson.button(2), top=300)
    assert lesson.pixels(1) == first and lesson.pixels(2) != second


def test_chat_edits_are_synchronised(lesson, monkeypatch):
    from app import local_ai
    monkeypatch.setattr(local_ai, "ask_for", lambda *_: (_ for _ in ()).throw(local_ai.Unavailable("off")))
    r = lesson.client.post(lesson.url + "/chat", json={"text": "change “Moa” to “Lisa”", "page": 0, "element": None}).json()
    assert r["applied"], r
    assert "Lisa takes the bus." in lesson.text(1) and lesson.updated == [1]


# -- PDFs made elsewhere ---------------------------------------------------------------------

def foreign(detached=False, picture=False, ground=False):
    """Enlarged page without anything of this program: text and shapes written straight on the page, opened by a plain link."""
    doc = worksheet()
    page = doc.new_page(width=800, height=600)
    if ground:
        page.draw_rect(page.rect, color=None, fill=(0.95, 0.95, 0.8))
        page.draw_rect((60, 80, 760, 420), color=(0, 0, 0), fill=(1, 1, 1))
    if picture:
        shot = doc[0].get_pixmap(dpi=200, clip=(50, 120, 300, 210))
        page.insert_image((100, 100, 700, 316), pixmap=shot)
    else:
        for i, line in enumerate(LINES[:2]):
            page.insert_text((100 + 2.4 * 10, 100 + 2.4 * (20 + 60 * i)), line, fontsize=28.8)
            page.draw_rect((100 + 2.4 * 200, 100 + 2.4 * (8 + 60 * i), 100 + 2.4 * 215, 100 + 2.4 * (23 + 60 * i)), color=None, fill=[(1, 0, 0), (0, 0.6, 0)][i])
        page.insert_text((100, 550), "Made by our team", fontsize=14)
    page.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(760, 5, 795, 40), "page": 0, "to": pymupdf.Point(0, 0)})
    place = pymupdf.Rect(400, 150, 430, 180) if detached else pymupdf.Rect(50, 120, 300, 210)
    doc[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": place, "page": 1, "to": pymupdf.Point(0, 0)})
    return doc


@pytest.mark.parametrize("ground", [False, True])
def test_pages_of_other_programs_are_linked_and_updated(client, ground):  # noqa: F811
    with foreign(ground=ground) as doc:
        lesson = Lesson(client, doc.tobytes())
    zoom, = lesson.get()["zooms"]
    assert (zoom["page"], zoom["source"]) == (1, 0) and zoom["button"] is not None and lesson.get()["unclear"] == []
    lesson.edit(lesson.find("text", 0, "Moa"), text="Lisa takes the tram.")
    assert "Lisa takes the tram." in lesson.text(1) and "Moa" not in lesson.text(1) and "Made by our team" in lesson.text(1)
    if not ground:
        assert looks_like_its_area(lesson)
    with lesson.file() as doc:
        if ground:
            shown = doc[1].get_pixmap(dpi=72)
            assert shown.pixel(20, 300)[2] < 220 and shown.pixel(400, 90) == (255, 255, 255)
            assert min(shown.pixel(x, y)[0] for x in range(120, 300) for y in range(280, 296)) < 60       # the text is not covered
        assert len(doc[1].get_links()) == 1
    lesson.edit(lesson.button(1), top=180)
    assert LINES[2] in lesson.text(1) and LINES[0] not in lesson.text(1) and "Made by our team" in lesson.text(1)
    lesson.edit(lesson.find("text", 0, "Anna"), text="Anna runs.")
    assert "Anna runs." in lesson.text(1)


def test_a_small_button_beside_the_content(client):  # noqa: F811
    with foreign(detached=True) as doc:
        lesson = Lesson(client, doc.tobytes())
    zoom, = lesson.get()["zooms"]
    assert zoom["button"] is None and zoom["area"][1] < 135 and 180 < zoom["area"][3] < 210
    link = lesson.find("link", 0)
    before = lesson.pixels(1)
    lesson.edit(link, top=300)
    assert lesson.pixels(1) == before                                                  # it does not lie on what it enlarges
    lesson.edit(lesson.find("text", 0, "Erik"), text="Olle cycles.")
    assert "Olle cycles." in lesson.text(1) and "Erik" not in lesson.text(1)


def test_a_picture_of_the_area_is_recognised_and_replaced(client):  # noqa: F811
    with foreign(picture=True) as doc:
        lesson = Lesson(client, doc.tobytes())
    assert len(lesson.get()["zooms"]) == 1
    lesson.edit(lesson.find("text", 0, "Moa"), text="Lisa takes the tram.")
    assert "Lisa takes the tram." in lesson.text(1)
    with lesson.file() as doc:
        assert not doc[1].get_image_info()


def test_a_page_arranged_by_hand_keeps_its_order(client):  # noqa: F811
    far = "Olle reads a long book about ships."
    with foreign() as doc:
        doc[0].insert_text((60, 290), far, fontsize=12)
        doc[1].insert_text((420, 480), far, fontsize=18)                               # smaller than the rest, and somewhere else
        doc[0].delete_link(doc[0].get_links()[0])
        doc[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(50, 120, 300, 305), "page": 1, "to": pymupdf.Point(0, 0)})
        write_zoom(doc, Zoom(1, 0, (50, 120, 300, 305), 2.4, (-20, -188), (740, 500), (400, 286), opener=doc[0].get_links()[0]["xref"]))
        lesson = Lesson(client, doc.tobytes())
    assert [z["page"] for z in lesson.get()["zooms"]] == [1]
    place = lesson.find("text", 1, "Olle")["box"]
    notes = lesson.edit(lesson.find("text", 0, "Olle"), text="Olle sings.", color="#ff0000")
    changed = lesson.find("text", 1, "Olle sings.")
    assert notes == [] and lesson.updated == [1] and {f["name"]: f["value"] for f in changed["fields"]}["color"] == "#ff0000"
    assert abs(changed["box"][0] - place[0]) < 1 and abs(changed["box"][1] - place[1]) < 1.5
    assert LINES[0] in lesson.text(1) and "Made by our team" in lesson.text(1)
    before = lesson.pixels(1)
    assert any("order of its own" in n for n in lesson.edit(lesson.button(1), top=200))
    assert lesson.pixels(1) == before and lesson.updated == []
    lesson.edit(lesson.find("text", 0, "Moa"), "remove")
    assert "Moa" not in lesson.text(1) and LINES[0] in lesson.text(1)


def test_uncertain_links_are_told_and_left_alone(client):  # noqa: F811
    with worksheet() as doc:
        page = doc.new_page(width=600, height=800)
        for i, line in enumerate(("Erik takes the bus to school.", "Moa cycles to the bus.")):      # the same words, put together in another way
            page.insert_text((60, 400 - 90 * i), line, fontsize=20 + 9 * i)
        doc[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(50, 120, 300, 210), "page": 1, "to": pymupdf.Point(0, 0)})
        lesson = Lesson(client, doc.tobytes())
    data = lesson.get()
    assert data["zooms"] == [] and [u["target"] for u in data["unclear"]] == [1]
    before = lesson.pixels(1)
    assert any("Page 2 was not updated" in n for n in lesson.edit(lesson.find("link"), top=200))
    assert lesson.pixels(1) == before
    lesson.undo()
    assert any("Page 2 was not updated" in n for n in lesson.edit(lesson.find("text", 0, "Moa"), text="Lisa"))


def test_ordinary_links_are_not_taken_for_enlarging_ones(client):  # noqa: F811
    with pymupdf.open() as doc:
        doc.new_page()
        for i in range(3):
            doc[0].insert_text((60, 100 + 30 * i), f"Chapter {i + 1} Animals of the forest")
            doc.new_page().insert_text((60, 100), f"Chapter {i + 1} Animals of the forest\nMany animals live among the trees, and every one of them needs food,\nwater and a safe place to sleep. " * 3)
        for i in range(3):
            doc[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(55, 85 + 30 * i, 300, 106 + 30 * i), "page": i + 1, "to": pymupdf.Point(0, 0)})
            doc[i + 1].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(500, 20, 560, 50), "page": 0, "to": pymupdf.Point(0, 0)})
        lesson = Lesson(client, doc.tobytes())
    data = lesson.get()
    assert data["zooms"] == [] and data["unclear"] == []
    assert lesson.edit(lesson.find("link"), top=200) == []


def test_the_link_is_kept_inside_the_pdf(lesson, client, tmp_path):  # noqa: F811
    """A PDF that was downloaded and opened again is linked at once, even where the pages no longer show the same."""
    lesson.edit(lesson.button(1), top=400)                                             # nothing there: the enlarged page is empty
    again = Lesson(client, client.get(lesson.url + "/download").content)
    assert [z.is_recorded for z in links_of(again.path).zooms] == [True]
    again.edit(again.button(1), top=115)
    assert LINES[0] in again.text(1)


# -- several changes applied together ---------------------------------------------

def post_changes(lesson, edits=(), additions=(), files=()):
    return lesson.client.post(lesson.url + "/changes", data={"changes": json.dumps({"edits": list(edits), "additions": list(additions)})}, files=[("files", f) for f in files] or None)


def apply_all(lesson, *changes):
    r = post_changes(lesson, [{"element": e["id"], "changes": c} for e, c in changes])
    assert r.status_code == 200, r.text
    return r.json()["notes"]


def test_several_changes_are_one_step(client):  # noqa: F811
    lesson = Lesson(client, worksheet().tobytes())
    lesson.insert("enlarge", left=60, top=60, width=300, height=200)
    before, version = lesson.text(0), lesson.get()["info"]["version"]
    button, first, second = lesson.button(1), lesson.find("text", 0, "Erik"), lesson.find("text", 0, "Moa")
    apply_all(lesson, (button, {"width": 320}), (first, {"text": "Erik walks."}), (second, None))
    assert lesson.get()["info"]["version"] == version + 1
    for page in (0, 1):
        assert "Erik walks." in lesson.text(page) and "Moa" not in lesson.text(page)
    zoom = lesson.get()["zooms"][0]
    assert zoom["area"][2] - zoom["area"][0] == pytest.approx(320, abs=15)
    lesson.undo()
    assert lesson.text(0) == before and "Moa" in lesson.text(1)


def test_changes_on_both_pages_together(client):  # noqa: F811
    lesson = Lesson(client, worksheet().tobytes())
    lesson.insert("enlarge", left=60, top=60, width=300, height=200)
    original, copied, moved = lesson.find("text", 0, "Erik"), lesson.find("text", 1, "Moa"), lesson.find("text", 1, "Anna")
    left = moved["box"][0] + 30
    apply_all(lesson, (original, {"text": "Erik walks."}), (copied, {"text": "Moa runs."}), (moved, {"left": left}))
    for page in (0, 1):
        assert "Erik walks." in lesson.text(page) and "Moa runs." in lesson.text(page) and lesson.text(page).count("Anna") == 1
    assert lesson.find("text", 1, "Anna")["box"][0] == pytest.approx(left, abs=2)


@pytest.mark.parametrize("edits, status", [([], 422), ([{"element": 99999, "changes": {}}], 404), ([{"element": 1, "changes": {"nonsense": 1}}], 422)])
def test_wrong_changes_leave_the_pdf_alone(client, edits, status):  # noqa: F811
    lesson = Lesson(client, worksheet().tobytes())
    assert post_changes(lesson, edits).status_code == status
    assert lesson.get()["info"]["version"] == 0

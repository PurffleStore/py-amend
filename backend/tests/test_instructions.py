"""One PDF processed by what the user wrote and what a client marked in a copy, before and beside what the model does."""
import numpy as np
import pymupdf
import pytest

from app import assistant, store
from app.instructions import pages_in, sentences
from engine.balance import balanced
from engine.derive import jumps_in
from engine.even import even_boxes
from engine.zoomlinks import button_boxes, read_zooms
from tests.build import picture, png
from tests.test_api import client, make_model  # noqa: F401  (fixture)
from tests.test_guidance import REQUIREMENTS

STORIES = ("Erik cycles to school every single morning.", "Moa takes the yellow bus on Mondays.", "Anna walks home with her small dog.")


def lesson(marks=None, order=None, width=500, baked=False) -> bytes:
    """Three pages with three texts each, a picture on page 2 and answer lines on page 3; `marks(doc)` is what a client adds."""
    with pymupdf.open() as doc:
        for n in range(3):
            page = doc.new_page(width=width, height=700)
            page.insert_text((60, 60), f"Chapter {'ABC'[n]}", fontsize=22)
            for k, story in enumerate(STORIES):
                page.insert_text((60, 120 + 110 * k), f"{'ABC'[n]}{k + 1} {story}", fontsize=13)
        doc[1].insert_image((60, 480, 220, 620), stream=png(picture(2)), keep_proportion=False)
        for y in (520, 560, 600):
            doc[2].draw_line((60, y), (400, y), width=0.8)
        if marks:
            marks(doc)
        if baked:
            doc.bake()
        if order:
            doc.select(order)
        return doc.tobytes()


def frame(page, box, color=(1, 0, 0), note=""):
    mark = page.add_rect_annot(box)
    mark.set_colors(stroke=color)
    mark.set_info(content=note)
    mark.update()


class Order:
    def __init__(self, client, main=None):
        self.client, self.model = client, make_model(client)["info"]["id"]
        self.main = main or lesson()
        r = client.post("/api/documents", files={"file": ("lesson.pdf", self.main, "application/pdf")})
        self.id = r.json()["id"]
        self.url = f"/api/documents/{self.id}"

    def ask(self, text="", reference=None, only=True, status=200):
        r = self.client.post(self.url + "/instructions", data={"text": text, "only": str(only).lower()}, files={"reference": ("r.pdf", reference, "application/pdf")} if reference else None)
        assert r.status_code == status, r.text
        return r.json()

    def process(self):
        plan = self.client.get(f"{self.url}/plan/{self.model}")
        assert plan.status_code == 200, plan.text
        r = self.client.post(f"{self.url}/apply/{self.model}", json={"texts": {}})
        assert r.status_code == 200, r.text
        assert r.json()["info"]["version"] == 1
        assert sorted(p.name for p in self.base.glob("v*.pdf")) == ["v0.pdf", "v1.pdf"]
        assert (self.base / "v0.pdf").read_bytes() == self.main             # the upload is never changed
        return r.json()

    @property
    def base(self):
        return store.DATA / "documents" / self.id

    def file(self):
        return pymupdf.open(self.base / "v1.pdf")

    def texts(self):
        with self.file() as doc:
            return [page.get_text() for page in doc]


@pytest.fixture
def order(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(assistant, "read_by_ai", lambda _: None)            # no language model needed here
    return Order(client)


def test_sentences_are_taken_apart():
    text = 'Enlarge the images on pages 2 and 5 and add text boxes next to the marked lines.\n- Change "A. B" to "C and remove D"\n1) Remove page 3; make the title bold'
    assert sentences(text) == ["Enlarge the images on pages 2 and 5", "add text boxes next to the marked lines.", 'Change "A. B" to "C and remove D"', "Remove page 3", "make the title bold"]


@pytest.mark.parametrize("sentence, pages", [("on pages 2 and 5", [1, 4]), ("pages 1-3", [0, 1, 2]), ("page 2, 4 and 6", [1, 3, 5]), ("on the last page", [5]), ("everything", None), ("pages 2 to 4", [1, 2, 3])])
def test_pages_named_in_a_sentence(sentence, pages):
    assert pages_in(sentence, 6) == pages


@pytest.mark.parametrize("baked", [False, True])
def test_marked_areas_of_the_reference_are_enlarged(order, baked):
    """Annotations, and markings that were printed into the pages; the reference has another page order."""
    def marks(doc):
        frame(doc[0], (50, 100, 420, 130))
        frame(doc[2], (50, 210, 420, 240))
    read = order.ask("Enlarge all the marked areas.", lesson(marks, order=[2, 0, 1], baked=baked))
    assert read["has_effect"] and read["ignored"] == []
    assert "2 red marked areas on pages 1, 3" in read["understood"][0]
    order.process()
    texts = order.texts()
    assert len(texts) == 5 and "A1 Erik" in texts[3] and "C2 Moa" in texts[4] and "A2" not in texts[3]
    with order.file() as doc:
        assert {page: [t for _, t, _ in there] for page, there in jumps_in(doc).items()} == {0: [3], 2: [4], 3: [0], 4: [2]}
        assert not list(doc[0].annots() or [])                               # the client's markings are not in the result


def test_markings_without_an_explanation_are_enlarged(order):
    def marks(doc):
        frame(doc[0], (50, 100, 420, 130))
        frame(doc[1], (50, 210, 420, 240), (0, 0, 1))
        frame(doc[2], (50, 210, 420, 240), note="Hmm, really?")
    read = order.ask(reference=lesson(marks))
    assert read["has_effect"] and "Enlarge 2 marked areas on pages 1, 2" in read["understood"][0]
    assert ["Hmm, really?" in i["why"] for i in read["ignored"]] == [True]
    done = order.process()
    assert len(order.texts()) == 5 and any("Hmm, really?" in note for note in done["notes"])


def test_instructions_about_some_markings_leave_the_others(order):
    def marks(doc):
        frame(doc[0], (50, 100, 420, 130))
        frame(doc[1], (50, 210, 420, 240), (0, 0, 1))
    read = order.ask("Enlarge the red marked areas.", lesson(marks))
    assert "1 red marked area on page 1" in read["understood"][0] and "blue marked area on page 2" in read["ignored"][0]["text"]
    order.process()
    assert len(order.texts()) == 4


def test_a_text_box_goes_on_the_marking_where_no_line_is(order):
    order.ask("Add text boxes at the marked places.", lesson(lambda doc: frame(doc[0], (60, 560, 300, 600))))
    order.process()
    with order.file() as doc:
        boxes = [w.rect for w in doc[0].widgets()]
    assert len(boxes) == 1 and abs(boxes[0].y0 - 560) < 8 and abs(boxes[0].x1 - 300) < 8


EVEN = ("The button sizes may vary from page to page, but all buttons within the same page should be of equal size. "
        "There is no need to maintain the same button size across different pages. Each page should have consistent button sizing based on its content.")


def _uneven(doc):
    frame(doc[0], (50, 100, 420, 130))
    frame(doc[0], (50, 210, 250, 240))
    frame(doc[0], (40, 320, 400, 350))
    frame(doc[1], (50, 470, 230, 630))


def _buttons(order):
    """Per page of the upload: the buttons that open an enlarged page, from the top."""
    with order.file() as doc:
        return [sorted((box for box, target, _ in jumps_in(doc).get(n, ()) if target > 2), key=lambda b: b[1]) for n in range(3)]


def _edges(boxes):
    return {(round(b[0]), round(b[2])) for b in boxes}


def test_buttons_of_one_page_get_the_same_size(order):
    order.ask("Enlarge the marked areas.", lesson(_uneven))
    order.process()
    plain, texts = _buttons(order), order.texts()
    assert len(_edges(plain[0])) > 1
    read = order.ask(EVEN, lesson(_uneven))
    assert read["ignored"] == [] and any("same width" in u for u in read["understood"])
    order.process()
    even = _buttons(order)
    assert len(even[0]) == 3 and _edges(even[0]) == {(round(min(b[0] for b in plain[0])), round(max(b[2] for b in plain[0])))}
    assert [(round(b[1]), round(b[3])) for b in even[0]] == [(round(b[1]), round(b[3])) for b in plain[0]]
    assert _edges(even[1]) == _edges(plain[1]) != _edges(even[0])            # every page has its own size
    assert order.texts() == texts                                            # the enlarged pages show what they showed before
    with order.file() as doc:                                                # the button and the area it stands for stay connected
        for zoom in read_zooms(doc):
            button = next(b for b, target, _ in jumps_in(doc)[zoom.source] if target == zoom.page)
            assert all(abs(b + i - a) < 0.1 for b, i, a in zip(button, zoom.inset, zoom.area))


def test_equal_buttons_only_on_the_pages_named(order):
    def marks(doc):
        for n in (0, 1):
            frame(doc[n], (50, 100, 420, 130))
            frame(doc[n], (50, 210, 250, 240))
    read = order.ask("Enlarge the marked areas. Make the buttons on page 2 the same size.", lesson(marks))
    assert any("same width" in u and "on page 2" in u for u in read["understood"])
    order.process()
    first, second, _ = _buttons(order)
    assert len(_edges(second)) == 1


def test_equal_buttons_without_any_button_is_told(order):
    order.ask("Make all buttons the same size.")
    assert any("no buttons to size" in note for note in order.process()["notes"])


def test_equal_sizes_of_boxes():
    stacked = [(10, 0, 300, 100), (20, 100, 280, 150), (15, 160, 320, 300)]
    assert even_boxes(stacked, 600) == [(10, 0, 320, 100), (10, 100, 320, 150), (10, 160, 320, 300)]
    beside = [(10, 0, 500, 100), (10, 110, 200, 300), (260, 120, 500, 290)]
    assert even_boxes(beside, 600) == [(10, 0, 500, 100), (10, 110, 250, 300), (260, 110, 500, 300)]
    assert even_boxes([(10, 0, 500, 400), (400, 50, 430, 80)], 600) == [(10, 0, 500, 400), (400, 50, 430, 80)]      # a detail inside stays
    low_row = [(40, 50, 170, 100), (290, 20, 600, 230), (45, 110, 560, 690)]                # equal heights would cover the text below
    assert even_boxes(low_row, 890) == [(0, 50, 290, 100), (290, 20, 600, 230), (45, 110, 560, 690)]
    assert even_boxes([], 600) == []


def _margins(order):
    """Free points left, right, above and below what can be seen on every enlarged page, and whether its buttons cover anything."""
    found = []
    with order.file() as doc:
        for zoom in read_zooms(doc):
            page = doc[zoom.page]
            boxes = button_boxes(doc, zoom.page)
            pix = page.get_pixmap(dpi=144, annots=False, colorspace=pymupdf.csGRAY)
            ink = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width] < 231
            for x0, y0, x1, y1 in boxes:
                ink[int(2 * y0):int(2 * y1) + 1, int(2 * x0):int(2 * x1) + 1] = False
            rows, columns = np.flatnonzero(ink.any(axis=1)), np.flatnonzero(ink.any(axis=0))
            found.append((columns[0] / 2, (pix.width - 1 - columns[-1]) / 2, rows[0] / 2, (pix.height - 1 - rows[-1]) / 2, zoom.scale))
    return found


def test_enlarged_content_is_centred_and_as_large_as_possible(order):
    def marks(doc):
        frame(doc[0], (50, 100, 420, 130))
        frame(doc[1], (50, 470, 230, 630))
        frame(doc[2], (50, 100, 420, 350))
    order.ask("Enlarge the marked areas.", lesson(marks))
    order.process()
    plain = _margins(order)
    read = order.ask("Enlarge the marked areas.\n\n" + REQUIREMENTS, lesson(marks))
    assert read["ignored"] == [] and sum("in the middle of its page" in u for u in read["understood"]) == 1
    order.process()
    done = _margins(order)
    assert len(done) == 3
    for left, right, above, below, _ in done:
        assert abs(left - right) <= 2 and abs(above - below) <= 2 and min(left, right, above, below) >= 7
        assert min(left, above) <= 60                                        # large: it fills the page in one direction, clear of the button
    assert all(new[4] >= old[4] * 0.97 for new, old in zip(done, plain))
    with order.file() as doc:                                                # and the text on it can still be found where the record says
        zoom = read_zooms(doc)[0]
        here, there = doc[zoom.source].search_for("Erik cycles")[0], doc[zoom.page].search_for("Erik cycles")[0]
        assert all(abs(a - b) < 1.5 for a, b in zip(zoom.there(tuple(here)), there))


def test_a_button_is_avoided_by_what_can_be_seen():
    with pymupdf.open() as doc:
        page = doc.new_page(width=300, height=200)
        page.draw_rect((20, 40, 280, 160), color=None, fill=(0, 0, 0))
        clip = (10, 10, 290, 190)
        free = balanced(doc, clip, [], (600, 400), (560, 360), 0, [])
        assert free[1] == (300, 200) and abs(free[0] - 560 / 260) < 0.02
        assert balanced(doc, clip, [], (600, 400), (560, 360), 0, [(560, 10, 590, 40)])[0] == free[0]          # the button lies above it
        page.draw_rect((100, 20, 100.4, 20.4), color=None, fill=(0, 0, 0))
        assert balanced(doc, clip, [], (600, 400), (560, 360), 0, [])[2] == pytest.approx((20, 40, 280, 160), abs=0.5)      # a speck does not count
        smaller = balanced(doc, clip, [], (600, 400), (560, 360), 0, [(540, 70, 590, 120)])[0]
        assert 200 + 60 * smaller <= 400 and (300 + 130 * smaller <= 540 or 200 - 60 * smaller >= 120)
        assert balanced(doc, clip, [(20, 40, 280, 190)], (600, 400), (560, 360), 0, [])[2] == pytest.approx((20, 40, 280, 190), abs=0.5)      # text boxes count


def test_notes_beside_markings_say_what_to_do(order):
    def marks(doc):
        frame(doc[0], (50, 100, 420, 130), note="Please enlarge")
        frame(doc[0], (50, 210, 420, 240), note="remove this")
        frame(doc[2], (55, 495, 410, 525), note="text box here")
        page = doc[1]
        page.add_strikeout_annot(page.search_for("yellow")[0])
        page.add_freetext_annot((250, 640, 480, 660), "Change \"Chapter B\" to \"Chapter Two\"", fontsize=9)
    read = order.ask("Follow the markings in the reference PDF.", lesson(marks))
    assert any("Remove" in u and "page" in u for u in read["understood"]) and read["ignored"] == []
    order.process()
    texts = order.texts()
    assert "A2 Moa" not in texts[0] and "A1 Erik" in texts[3]
    assert "Chapter Two" in texts[1] and "yellow" not in texts[1] and "B2 Moa takes the bus" in " ".join(texts[1].split())
    with order.file() as doc:
        assert len([w for w in doc[2].widgets() if w.field_type_string == "Text"]) == 1


def test_instructions_in_words(order):
    read = order.ask("Enlarge the images on page 2. Add text boxes on the answer lines. Remove partially cropped images.\nDelete page 1. Make the title red on page 3. Sing a song. Enlarge the pictures on page 9.")
    assert [i["text"] for i in read["ignored"]] == ["Sing a song.", "Enlarge the pictures on page 9."]
    assert "only 3 pages" in read["ignored"][1]["why"]
    done = order.process()
    assert any("Sing a song" in note for note in done["notes"])
    texts = order.texts()
    assert len(texts) == 3 and "Chapter B" in texts[0] and "Chapter C" in texts[1] and not texts[2].strip()
    with order.file() as doc:
        assert len([w for w in doc[1].widgets() if w.field_type_string == "Text"]) == 3
        assert doc[2].get_images()
        colors = {s["text"]: s["color"] for b in doc[1].get_text("dict")["blocks"] if b["type"] == 0 for line in b["lines"] for s in line["spans"]}
        assert colors["Chapter C"] >> 16 > 150 and colors["Chapter C"] & 0xFF < 100
        assert not any(doc.xref_get_key(page.xref, "FormeraOrigin")[0] != "null" for page in doc)


def test_text_boxes_are_enlarged_with_their_place(order):
    order.ask("Enlarge the marked area. Add text boxes on the answer lines.", lesson(lambda doc: frame(doc[2], (50, 500, 420, 610))))
    order.process()
    with order.file() as doc:
        names = [sorted(w.field_name for w in doc[n].widgets() if w.field_type_string == "Text") for n in (2, 3)]
    assert len(names[0]) == 3 and names[0] == names[1]


def test_different_instructions_give_different_pdfs(order):
    order.ask("Enlarge the images.")
    order.process()
    first = order.texts()
    order.ask("Remove page 2.")
    order.process()
    assert len(first) == 4 and len(order.texts()) == 2


def test_the_model_works_too_unless_told_otherwise(order):
    order.ask("Delete page 3.", only=False)
    done = order.process()
    assert len(order.texts()) == 2 and "Do only this" not in str(done["instructions"])
    order.ask("", only=True, status=422)
    assert order.ask("", only=False) is None                  # nothing special is wanted any more
    order.process()
    assert len(order.texts()) == 3


def test_a_page_of_the_reference_that_is_not_in_the_pdf(order):
    with pymupdf.open(stream=lesson()) as doc:
        page = doc.new_page(width=500, height=700)
        page.insert_text((60, 100), "Something else entirely with several words", fontsize=13)
        frame(page, (50, 80, 420, 130))
        read = order.ask("Enlarge the marked areas.", doc.tobytes())
    assert not read["has_effect"] and "Page 4 of the reference PDF" in read["ignored"][0]["text"]


def test_a_reference_without_markings_is_told(order):
    read = order.ask("Enlarge the marked areas.", lesson())
    assert not read["has_effect"] and "no markings" in read["ignored"][0]["why"]


def test_a_highlighted_word_enlarges_its_whole_text(order):
    def marks(doc):
        page = doc[0]
        page.add_highlight_annot(page.search_for("school")[0])
    order.ask("Add Zoom Buttons to the highlighted sections.", lesson(marks))
    order.process()
    texts = order.texts()
    assert len(texts) == 4 and "A1 Erik cycles to school every single morning." in texts[3] and "Moa" not in texts[3]


def test_the_frame_of_a_cut_picture_goes_too(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(assistant, "read_by_ai", lambda _: None)
    with pymupdf.open(stream=lesson()) as doc:
        doc[1].draw_rect((60, 480, 220, 620), color=(0, 0, 1), width=2)
        main = doc.tobytes()
        frame(doc[1], (180, 220, 480, 640))
        copy = doc.tobytes()
    order = Order(client, main)
    order.ask("Enlarge the marked areas.", copy)
    order.process()
    with order.file() as doc:
        assert len(doc) == 4
        pixels = doc[3].get_pixmap(alpha=False)
        blue = sum(pixels.pixel(x, y)[2] > 200 and pixels.pixel(x, y)[0] < 80 for x in range(0, pixels.width, 2) for y in range(0, pixels.height, 2))
    assert blue == 0

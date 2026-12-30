"""A reference PDF that is a scan: printed, marked with a pen, and put on a scanner sideways."""
import cv2
import numpy as np
import pymupdf
import pytest

from engine.reference import read_reference
from engine.scene import Box
from tests.build import picture, png
from tests.test_api import client  # noqa: F401  (fixture)
from tests.test_instructions import Order, lesson

DPI = 200
PAPER, SMALLER = (595, 842), 0.9                              # the page is printed a little smaller on A4
TEXTS = ("The museum opens at nine and closes at five in winter.", "Bring a warm jacket, because the old cellar is cold.", "Every group gets a guide who speaks three languages.",
         "Lunch is served in the garden when the sun is shining.", "Please leave large bags and umbrellas at the entrance.", "Photographs are allowed, but only without a flash.")
UPPER, LOWER = (45, 60, 470, 250), (45, 265, 470, 450)


def leaflet(pages=2) -> bytes:
    with pymupdf.open() as doc:
        for n in range(pages):
            page = doc.new_page(width=500, height=700)
            for k in range(6):
                page.insert_text((60, 90 + 62 * k), f"{'KLM'[n]}{k + 1}  {TEXTS[(k + 2 * n) % 6]}", fontsize=12 + (k + n) % 3)
            page.insert_image((80 + 60 * n, 480, 280 + 60 * n, 640), stream=png(picture(n + 1)), keep_proportion=False)
        return doc.tobytes()


def loop(box: Box, gap: float = 0) -> list[tuple[float, float]]:
    """A hand-drawn line around a place, with rounded corners; `gap` points of the right side are missing."""
    x0, y0, x1, y1 = box
    middle, half = np.array([(x0 + x1) / 2, (y0 + y1) / 2]), np.array([(x1 - x0) / 2, (y1 - y0) / 2])
    turn = np.linspace(0, 2 * np.pi, 400)
    points = middle + half * np.stack([np.sign(f) * np.abs(f) ** 0.25 for f in (np.cos(turn), np.sin(turn))], axis=1)
    return [tuple(p) for p in points if not (p[0] > middle[0] and abs(p[1] - middle[1]) < gap / 2)]


def scanned(content: bytes, drawn: dict[int, list], color=(90, 90, 95), turned=True) -> bytes:
    """`drawn`: per page the lines drawn on its paper, in points of the page."""
    with pymupdf.open(stream=content) as doc, pymupdf.open() as result:
        for page in doc:
            with pymupdf.open() as paper:
                sheet = paper.new_page(width=PAPER[0], height=PAPER[1])
                sheet.show_pdf_page(pymupdf.Rect(40, 60, 40 + 500 * SMALLER, 60 + 700 * SMALLER), doc, page.number)
                pix = sheet.get_pixmap(dpi=DPI)
            pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).copy()
            for line in drawn.get(page.number, []):
                at = (np.array(line) * SMALLER + (40, 60)) * DPI / 72
                jumps = np.flatnonzero(np.linalg.norm(np.diff(at, axis=0), axis=1) > 40)
                for part in np.split(at, jumps + 1):
                    cv2.polylines(pixels, [part.round().astype(np.int32)], False, color, 3, cv2.LINE_AA)
            slanted = cv2.getRotationMatrix2D((pix.width / 2, pix.height / 2), 0.4, 1)
            pixels = cv2.warpAffine(pixels, slanted, (pix.width, pix.height), borderValue=(255, 255, 255))
            pixels = np.clip(pixels.astype(float) + np.random.default_rng(1).normal(0, 2, pixels.shape), 0, 255).astype(np.uint8)
            if turned:
                pixels = cv2.rotate(pixels, cv2.ROTATE_90_CLOCKWISE)
            image = cv2.imencode(".jpg", pixels[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()
            size = PAPER[::-1] if turned else PAPER
            result.new_page(width=size[0], height=size[1]).insert_image((0, 0, *size), stream=image)
        return result.tobytes()


@pytest.fixture
def read(tmp_path):
    def run(main: bytes, copy: bytes):
        (tmp_path / "main.pdf").write_bytes(main)
        (tmp_path / "copy.pdf").write_bytes(copy)
        return read_reference(tmp_path / "main.pdf", tmp_path / "copy.pdf")
    return run


def is_near(a: Box, b: Box, by=8) -> bool:
    return all(abs(x - y) <= by for x, y in zip(a, b))


@pytest.mark.parametrize("turned", [True, False])
def test_pen_loops_on_a_scan_are_found_at_their_place(read, turned):
    found = read(leaflet(), scanned(leaflet(), {0: [loop(UPPER), loop(LOWER)], 1: [loop(LOWER)]}, turned=turned))
    assert [m.page for m in found.marks] == [0, 0, 1]
    assert all(is_near(m.box, b) for m, b in zip(found.marks, (UPPER, LOWER, LOWER)))
    assert {m.kind for m in found.marks} == {"frame"} and not found.unknown and not found.loose


def test_a_loop_that_was_not_closed_counts(read):
    found = read(leaflet(), scanned(leaflet(), {0: [loop(UPPER, gap=25)]}))
    assert len(found.marks) == 1 and is_near(found.marks[0].box, UPPER)


def test_a_loop_that_runs_off_the_page_is_closed_at_its_edge(read):
    """The paper has more room than the page, so the line ends beyond the edge of the page."""
    line = [p for p in loop((250, 60, 560, 250)) if p[0] < 520]
    found = read(leaflet(), scanned(leaflet(), {0: [line]}))
    assert len(found.marks) == 1 and is_near(found.marks[0].box, (250, 60, 500, 250)) and not found.loose


def test_two_lines_off_the_page_that_do_not_belong_together_surround_nothing(read):
    lines = [[(x, y) for x in range(300, 520, 5)] for y in (75, 260)]
    assert read(leaflet(), scanned(leaflet(), {0: lines})).marks == []


def framed() -> bytes:
    """A page with a frame printed in orange around its lower texts."""
    with pymupdf.open(stream=leaflet()) as doc:
        doc[0].draw_rect(LOWER, color=(0.95, 0.6, 0.2), width=1.5)
        return doc.tobytes()


def test_a_pen_line_on_a_line_printed_in_colour_is_seen(read):
    x0, y0, x1, y1 = LOWER
    line = [(x, y0 - 12) for x in range(x0 - 12, x1, 4)] + [(x1, y) for y in range(y0 - 12, y1 + 12, 4)] + [(x, y1 + 12) for x in range(x1, x0 - 12, -4)] + [(x0 - 12, y) for y in range(y1 + 12, y0 - 13, -4)]
    found = read(framed(), scanned(framed(), {0: [line]}))
    assert len(found.marks) == 1 and is_near(found.marks[0].box, (x0 - 12, y0 - 12, x1, y1 + 12))
    assert read(framed(), scanned(framed(), {})).marks == []


def test_a_word_that_was_circled_counts(read):
    word = (55, 76, 110, 98)
    found = read(leaflet(), scanned(leaflet(), {0: [loop(word)]}))
    assert len(found.marks) == 1 and is_near(found.marks[0].box, word)


def test_a_line_that_surrounds_nothing_is_reported(read):
    found = read(leaflet(), scanned(leaflet(), {0: [[(x, 460) for x in range(60, 460, 5)]]}))
    assert found.marks == [] and found.loose == [0]


def test_colours_of_pens(read):
    found = read(leaflet(), scanned(leaflet(), {0: [loop(UPPER)]}, color=(120, 190, 245)))
    assert [m.color for m in found.marks] == ["blue"]


def test_a_scan_without_markings_has_none(read):
    found = read(leaflet(), scanned(leaflet(), {}))
    assert (found.marks, found.notes, found.unknown, found.loose) == ([], [], [], [])


def test_pages_are_recognised_in_another_order_and_others_reported(read):
    with pymupdf.open(stream=leaflet(3)) as doc:
        doc.select([1, 2, 0])
        copy = scanned(doc.tobytes(), {0: [loop(UPPER)], 1: [loop(UPPER)], 2: [loop(LOWER)]})             # pages 2, 3 and 1
    found = read(leaflet(2), copy)
    assert [m.page for m in found.marks] == [0, 1] and is_near(found.marks[0].box, LOWER) and is_near(found.marks[1].box, UPPER) and found.unknown == [1]


def test_the_user_is_told_about_a_scan_of_something_else(client):  # noqa: F811
    order = Order(client, lesson())
    copy = scanned(leaflet(), {0: [loop(UPPER)]})
    for text in ("", "Enlarge the marked areas."):
        read = order.ask(text, copy, only=False)
        assert read["understood"] == [] and any("Pages 1, 2 of the reference PDF" in i["text"] for i in read["ignored"])
        assert any("no markings" in i["why"] for i in read["ignored"])


def test_marked_areas_of_a_scan_are_enlarged(client):  # noqa: F811
    order = Order(client, leaflet())
    read = order.ask("Enlarge the marked areas.", scanned(leaflet(), {0: [loop(UPPER), loop(LOWER)]}))
    assert "Enlarge 2" in read["understood"][0] and read["ignored"] == []
    order.process()
    assert len(order.texts()) == 4                            # two pages and two enlarged areas

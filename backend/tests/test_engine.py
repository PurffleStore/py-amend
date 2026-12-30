"""Learning is judged on a document it never saw, against an independent edit of that document."""
from dataclasses import replace

import pymupdf
import pytest

from engine.diff import compare
from engine.execute import edit_page, execute
from engine.extract import extract
from engine.learn import analyse, learn
from engine.match import match
from engine.plan import Plan, make_plan
from engine.verify import held_out, replay
from tests.bench import OUT, run
from tests.build import BASE, BLUE, SCENARIOS, build, cached

INPUTS = OUT / "inputs"


@pytest.mark.parametrize("name", SCENARIOS)
def test_unseen_document_gets_the_same_edit(name):
    result = run(name)
    assert result["needed"] > 0
    assert result["wrong"] == []
    assert result["replay"]["reproduced"] == result["replay"]["total"]


def test_reported_solar_system_pair(tmp_path):
    """The pair that the previous application called an 'enlarged part'."""
    d = analyse("samples/01_original_solar_system.pdf", "samples/02_processed_solar_system.pdf")
    found = {(c.label, c.prop): (c.before, c.after) for c in d.changes}
    assert found["“1. The Sun”", "size"] == (14.0, 16.0)
    assert found["“1. The Sun”", "color"] == ("#000000", "#087e8b")
    assert found["“The Solar System”", "size"] == (20.0, 25.0)
    scene = extract("samples/03_new_water_cycle.pdf")
    execute(scene, make_plan(scene, learn([d], tmp_path)), tmp_path / "out.pdf", tmp_path)
    after = {e.text: e.props for e in extract(tmp_path / "out.pdf").of_kind("text")}
    assert (after["2. Condensation"]["size"], after["2. Condensation"]["color"]) == (16.0, "#087e8b")
    assert (after["THE WATER CYCLE"]["size"], after["THE WATER CYCLE"]["color"]) == (25.0, "#17365d")
    assert not any("planet" in t.lower() for t in after)          # contents of the example never leak


def test_document_with_other_sizes_keeps_roles(tmp_path):
    """Learned on 14 pt headings, applied where headings are 18 pt and main text is 13 pt."""
    other = replace(BASE, title=replace(BASE.title, size=28), head=replace(BASE.head, size=18, font="tibo"), body=replace(BASE.body, size=13, font="tiro"))
    build(tmp_path / "c.pdf", "C", other)
    d = analyse(cached(INPUTS, "A", BASE), cached(INPUTS, "A", SCENARIOS["heading_color_size_in_place"]))
    scene = extract(tmp_path / "c.pdf")
    execute(scene, make_plan(scene, learn([d], tmp_path)), tmp_path / "out.pdf", tmp_path)
    colors = {e.text: e.props["color"] for e in extract(tmp_path / "out.pdf").of_kind("text")}
    assert colors["Feeding"] == colors["Nest boxes"] == "#003399"
    assert colors["Birds in the Garden"] == "#000000"


def test_identical_files_teach_nothing(tmp_path):
    a = cached(INPUTS, "A", BASE)
    d = analyse(a, a)
    assert d.changes == [] and learn([d], tmp_path)["rules"] == []


def test_more_examples_settle_ambiguity(tmp_path):
    """14 -> 18 alone may mean 'set to 18' or 'x 1.29'; a second document with other sizes decides."""
    big = replace(BASE, head=replace(BASE.head, size=20))
    pairs = []
    for name, content, before, size in (("one", "A", BASE, 18), ("two", "C", big, 18)):
        build(tmp_path / f"{name}.pdf", content, before)
        build(tmp_path / f"{name}_p.pdf", content, replace(before, head=replace(before.head, size=size)))
        pairs.append((str(tmp_path / f"{name}.pdf"), str(tmp_path / f"{name}_p.pdf")))
    diffs = [analyse(*p) for p in pairs]
    rule = next(r for r in learn(diffs, tmp_path)["rules"] if r["property"] == "size")
    assert rule["branches"][0]["fn"] == {"op": "set", "value": 18.0} and rule["alternatives"] == []


def test_held_out_pair_is_reproduced(tmp_path):
    style = SCENARIOS["heading_color_size_reflow"]
    pairs = [(str(cached(INPUTS, c, BASE)), str(cached(INPUTS, c, style))) for c in "AC"]
    result = held_out(pairs, [analyse(*p) for p in pairs], 1, tmp_path)
    assert result["reproduced"] == result["total"] > 0


def test_inseparable_treatment_is_reported_not_guessed(tmp_path):
    from engine.roles import separators
    same = {"is_first": False, "words": ["a"], "n_top": 0.5}
    assert separators([same], [dict(same)]) == []


def test_changes_outside_the_model_are_reported(tmp_path):
    import pymupdf
    a = cached(INPUTS, "A", BASE)
    with pymupdf.open(a) as doc:                      # an inline gradient-like pattern the scene does not model
        ops = " ".join(f"q 40 0 0 40 {400 + 0} 60 cm BI /W 1 /H 1 /CS /G /BPC 8 ID \x20 EI Q" for _ in range(1))
        pymupdf.TOOLS._insert_contents(doc[0], ops.encode("latin-1"), 1)
        doc.save(tmp_path / "p.pdf")
    d = analyse(a, tmp_path / "p.pdf")
    learn([d], tmp_path)
    assert d.changes and all(c.reason for c in d.changes if c.status == "not_learned")
    assert compare(d.original, d.original, match(d.original, d.original)).changes == []
    assert BLUE


def test_spacing_does_not_pull_text_out_of_its_frame(tmp_path):
    """Found on a real textbook page: the frame was a drawing, not a plain rectangle."""
    import pymupdf
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((60, 60), "Header text of the page that is long enough to count as main text here")
        page.draw_polyline([(50, 100), (300, 103), (540, 100), (542, 200), (50, 202), (50, 100)], color=(0, 0.5, 0), width=1)
        page.insert_text((60, 125), "First question inside the frame, also written as ordinary main text")
        doc.save(tmp_path / "x.pdf")
    d = analyse("samples/01_original_solar_system.pdf", "samples/02_processed_solar_system.pdf")
    scene = extract(tmp_path / "x.pdf")
    execute(scene, make_plan(scene, learn([d], tmp_path)), tmp_path / "out.pdf", tmp_path)
    question = next(e for e in extract(tmp_path / "out.pdf").of_kind("text") if e.text.startswith("First"))
    assert question.bbox[1] > 103


def _workbook(path, titles, color, lines):
    """Pages with a running header, a title, a framed exercise and a second framed exercise."""
    import pymupdf
    with pymupdf.open() as doc:
        for n, title in enumerate(titles):
            page = doc.new_page(width=400, height=500)
            page.insert_text((150, 20), f"RUNNING HEADER {n + 1}", fontsize=6)
            page.insert_text((40, 70), title, fontsize=22, color=color)
            for top, height in ((100, 150), (290, 170)):
                page.draw_rect(pymupdf.Rect(40, top, 360, top + height), color=color)
                for k in range(lines):
                    page.insert_text((55, top + 30 + 25 * k), f"{title} exercise {top} question {k + 1} to answer", fontsize=11)
        doc.save(path)


def _screen_lesson(source, path):
    """The human edit: every page on a wide canvas, both exercises (upper one with the title) enlarged on linked pages with a close button."""
    import pymupdf
    parts = [pymupdf.Rect(35, 45, 365, 255), pymupdf.Rect(35, 285, 365, 465)]
    with pymupdf.open(source) as src, pymupdf.open() as doc:
        cross = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20))
        cross.set_rect(cross.irect, (90, 90, 90))
        for n in range(len(src)):
            doc.new_page(width=800, height=500).show_pdf_page(pymupdf.Rect(200, 0, 600, 500), src, n)
        for n in range(len(src)):
            for part in parts:
                page = doc.new_page(width=800, height=500)
                scale = min(740 / part.width, 440 / part.height)
                w, h = part.width * scale / 2, part.height * scale / 2
                page.show_pdf_page(pymupdf.Rect(400 - w, 250 - h, 400 + w, 250 + h), src, n, clip=part)
                page.insert_image(pymupdf.Rect(765, 5, 795, 35), pixmap=cross)
                new, box = page.number, part + (200, 0, 200, 0)
                doc[new].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(765, 5, 795, 35), "page": n, "to": pymupdf.Point(0, 0)})
                doc[n].insert_link({"kind": pymupdf.LINK_GOTO, "from": box, "page": new, "to": pymupdf.Point(0, 0)})
        doc.save(path)


def test_pages_made_from_parts_of_pages(tmp_path):
    """The reported textbook case: enlarged, linked pages are recognised, learned and made for an unseen document."""
    import pymupdf
    _workbook(tmp_path / "a.pdf", ["Animals", "Plants", "Weather"], (0, 0.4, 0), 4)
    _screen_lesson(tmp_path / "a.pdf", tmp_path / "a2.pdf")
    _workbook(tmp_path / "b.pdf", ["Trains", "Bicycles"], (0.7, 0, 0.3), 3)
    d = analyse(tmp_path / "a.pdf", tmp_path / "a2.pdf")
    assert [c.prop for c in d.changes if c.action == "derived"].count("part") == 6
    assert not [c for c in d.changes if c.action != "derived" and c.status != "consequence"]
    model = learn([d], tmp_path)
    assert sorted(r["type"] for r in model["rules"]) == ["button", "canvas", "derive"]
    assert replay(d, model, tmp_path, tmp_path / "a_again.pdf")["missed"] == []
    scene = extract(tmp_path / "b.pdf")
    execute(scene, make_plan(scene, model), tmp_path / "b2.pdf", tmp_path)
    with pymupdf.open(tmp_path / "b2.pdf") as out:
        assert len(out) == 2 + 4 and {tuple(p.rect[2:]) for p in out} == {(800, 500)}
        assert [sorted(l["page"] for l in p.get_links()) for p in out] == [[2, 3], [4, 5], [0], [0], [1], [1]]
        assert "Trains" in out[2].get_text() and "exercise 100" in out[2].get_text()
        assert "exercise 290" in out[3].get_text() and "exercise 100" not in out[3].get_text()      # nothing hidden travels along
        assert all("RUNNING HEADER" not in out[n].get_text() for n in range(2, 6))
        assert len(out[4].get_images()) == 1
        size = max(s["size"] for b in out[3].get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"])
        assert size > 20


def test_erasing_a_header_line_keeps_the_letters_it_crosses(tmp_path):
    """Found on a real textbook page: a speech bubble reached into the running header and lost a line of text."""
    import pymupdf
    from engine.expand import _only
    from engine.segment import Part
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=500)
        page.draw_line((30, 40), (370, 40))
        page.insert_text((150, 43), "Speak loudly", fontsize=10)
        page.insert_text((40, 300), "Another part", fontsize=10)
        doc.save(tmp_path / "x.pdf")
    scene = extract(tmp_path / "x.pdf")
    line = next(e for e in scene.elements if e.kind == "shape")
    with pymupdf.open(tmp_path / "x.pdf") as source, _only(source, scene, Part(0, (140, 25, 250, 60), [line.id])) as single:
        assert "Speak loudly" in single[0].get_text() and "Another" not in single[0].get_text()
        assert not single[0].get_drawings()


def test_ordinary_edits_are_not_taken_for_made_pages():
    d = analyse("samples/01_original_solar_system.pdf", "samples/02_processed_solar_system.pdf")
    assert d.derived is None


def _worksheet(path, exercises, gap):
    """Writing lines after questions, a line with a printed example, a decorative line and answer boxes."""
    import pymupdf
    with pymupdf.open() as doc:
        for n, questions in enumerate(exercises):
            page = doc.new_page(width=600, height=800)
            page.insert_text((60, 50), f"Chapter {len(questions)}" if n == 0 else "More", fontsize=20)
            page.draw_line((60, 60), (540, 60), color=(0.1, 0.4, 0.1), width=3)
            for k, question in enumerate(questions):
                y = 130 + gap * k
                page.insert_text((60, y), question, fontsize=12)
                page.draw_line((300, y), (540, y), color=(0.7, 0.7, 0.7), width=0.7)
            page.draw_line((60, 600), (300, 600), color=(0.7, 0.7, 0.7), width=0.7)
            page.insert_text((62, 597), "This one shows how it is done here", fontsize=13)
            for k in range(4):
                page.draw_rect(pymupdf.Rect(60 + 40 * k, 660, 100 + 40 * k, 700), color=(0.3, 0.6, 0.8))
            page.insert_text((72, 688), "a", fontsize=20)
        doc.save(path)


def test_text_boxes_follow_lines_and_boxes(tmp_path):
    """The reported workbook case: which places get a text box, and its size, font, colour and limit, carry over."""
    import pymupdf
    from engine.forms import FormWriter
    _worksheet(tmp_path / "a.pdf", [["First?", "Second?", "Third?"], ["Fourth?", "Fifth?"]], 60)
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        forms, number = FormWriter(doc, None), 1
        style = {"font": "Helv", "color": "#0000ff", "fill": "#ffffcc", "stroke": None, "stroke_width": 0, "field_type": "Text", "flags": 0}
        for page, count in ((0, 3), (1, 2)):
            for k in range(count):
                forms.text_field(page, (299, 104 + 60 * k, 541, 138 + 60 * k), f"ch{3}-text{number}", style | {"size": 20, "align": 0, "limit": 0})
                number += 1
            for k in range(1, 4):
                forms.text_field(page, (60 + 40 * k, 660, 100 + 40 * k, 700), f"ch{3}-text{number}", style | {"size": 28, "align": 1, "limit": 1})
                number += 1
        doc.save(tmp_path / "a2.pdf")
    d = analyse(tmp_path / "a.pdf", tmp_path / "a2.pdf")
    model = learn([d], tmp_path)
    assert [r["type"] for r in model["rules"]] == ["fields", "fields"]
    assert replay(d, model, tmp_path, tmp_path / "again.pdf")["missed"] == []
    _worksheet(tmp_path / "b.pdf", [["One?", "Two?", "Three?", "Four?"]], 25)
    scene = extract(tmp_path / "b.pdf")
    execute(scene, make_plan(scene, model), tmp_path / "b2.pdf", tmp_path)
    with pymupdf.open(tmp_path / "b2.pdf") as out:
        boxes = list(out[0].widgets())
        lines, cells = [w for w in boxes if not w.text_maxlen], [w for w in boxes if w.text_maxlen == 1]
        assert len(lines) == 4 and len(cells) == 3 and cells[0].rect.x0 > 98
        assert boxes[0].field_name == "ch4-text1"
        assert all(w.rect.height <= 25.1 and w.text_fontsize < 20 for w in lines)      # tighter lines: smaller boxes and letters
        assert all(w.text_color == [0.0, 0.0, 1.0] and w.fill_color[2] < 0.9 for w in boxes)


def test_hover_colour_is_learned_and_text_boxes_reach_existing_enlarged_pages(tmp_path):
    import pymupdf
    from engine.derive import shown_parts
    from engine.forms import FormWriter, read_looks
    _workbook(tmp_path / "a.pdf", ["Animals", "Plants", "Weather"], (0, 0.4, 0), 4)
    _screen_lesson(tmp_path / "a.pdf", tmp_path / "links.pdf")
    look = {"hover": "#ffff00 at 20 %", "pressed": "#ffff00 at 20 %"}
    with pymupdf.open(tmp_path / "links.pdf") as doc:         # the same lesson with form buttons instead of links
        forms = FormWriter(doc, None)
        for page in range(len(doc)):
            for link in doc[page].get_links():
                forms.button(page, tuple(link["from"]), "Area" if page < 3 else "Back", link["page"], look)
                doc[page].delete_link(link)
        doc.save(tmp_path / "a2.pdf")
    model = learn([analyse(tmp_path / "a.pdf", tmp_path / "a2.pdf")], tmp_path)
    _workbook(tmp_path / "b.pdf", ["Trains", "Bicycles"], (0.7, 0, 0.3), 3)
    scene = extract(tmp_path / "b.pdf")
    execute(scene, make_plan(scene, model), tmp_path / "b2.pdf", tmp_path)
    with pymupdf.open(tmp_path / "b2.pdf") as out:
        buttons = [(p.number, w) for p in out for w in p.widgets()]
        assert [n for n, _ in buttons] == [0, 0, 1, 1, 2, 3, 4, 5]
        assert all(read_looks(out, w.xref) == look for _, w in buttons)
    made = extract(tmp_path / "b2.pdf")
    assert [(m.page, m.source) for m in shown_parts(made)] == [(2, 0), (3, 0), (4, 1), (5, 1)]
    plan = make_plan(made, model)                             # applied to its own result: nothing is enlarged twice
    execute(made, plan, tmp_path / "b3.pdf", tmp_path)
    with pymupdf.open(tmp_path / "b3.pdf") as out:
        assert len(out) == 6


def test_restyled_text_boxes(tmp_path):
    """Every property of text boxes the original already has carries over, not only their colours."""
    import pymupdf
    from engine.forms import FormWriter

    def form(path, count, **changes):
        style = {"font": "Helv", "size": 12, "color": "#000000", "fill": None, "stroke": "#808080", "stroke_width": 1, "align": 0, "flags": 0, "limit": 0} | changes
        with pymupdf.open() as doc:
            page = doc.new_page(width=600, height=800)
            forms = FormWriter(doc, None)
            for n in range(count):
                page.insert_text((60, 100 + 60 * n), f"Question {n}", fontsize=12)
                forms.text_field(0, (250, 80 + 60 * n, 500, 110 + 60 * n), f"t{n}", style)
            doc.save(path)

    form(tmp_path / "a.pdf", 4)
    form(tmp_path / "a2.pdf", 4, font="TiRo", size=18, color="#0000ff", fill="#ffffcc", align=1, limit=5)
    form(tmp_path / "b.pdf", 6)
    d = analyse(tmp_path / "a.pdf", tmp_path / "a2.pdf")
    model = learn([d], tmp_path)
    assert replay(d, model, tmp_path, tmp_path / "again.pdf")["missed"] == []
    scene = extract(tmp_path / "b.pdf")
    assert execute(scene, make_plan(scene, model), tmp_path / "b2.pdf", tmp_path) == []
    looks = [{k: e.props[k] for k in ("font", "size", "color", "fill", "align", "limit")} for e in extract(tmp_path / "b2.pdf").of_kind("field")]
    assert looks == [{"font": "TiRo", "size": 18, "color": "#0000ff", "fill": "#ffffcc", "align": "center", "limit": 5}] * 6


def test_outlines_that_touch_are_removed_without_a_trace(tmp_path):
    """MuPDF counts long sharp corners as part of a line, and leaves shapes that lie partly in another cleared place."""
    path = tmp_path / "frames.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        ops = "".join(f"q 3 w 4 M 0 0 1 RG {x} 600 80 60 re S Q " for x in (100, 170, 240))       # each reaches into the next one
        doc.update_stream(page.get_contents()[0] if page.get_contents() else _content_of(doc, page), ops.encode())
        page.draw_rect((400, 100, 500, 200), color=(1, 0, 0))
        doc.save(path)
    scene = extract(path)
    frames = [e for e in scene.on_page(0, "shape") if e.props["stroke"] == "#0000ff"]
    assert len(frames) == 3
    plan = Plan(fixed={e.id for e in scene.elements})
    for e in frames:
        plan.set(e, "present", False)
    with pymupdf.open(path) as doc:
        edit_page(doc, scene, plan, 0, [])
        assert [d["color"] for d in doc[0].get_drawings()] == [(1.0, 0.0, 0.0)]


def _content_of(doc, page):
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, b" ")
    page.set_contents(xref)
    return xref

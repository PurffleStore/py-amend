"""The chat beside a PDF: from a message to a changed file."""
import pymupdf
import pytest

from app import local_ai, store
from app.chat_request import ChatRequest, asks_for_several, by_words
from engine.properties import color_distance
from tests.test_api import client  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    def refuse(*_):
        raise local_ai.Unavailable("The language assistant (Ollama) is not running on this computer.")
    monkeypatch.setattr(local_ai, "ask", refuse)
    monkeypatch.setattr(local_ai, "ask_for", refuse)


@pytest.fixture
def chat(client):  # noqa: F811
    with pymupdf.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((60, 80), "Trafik", fontsize=28)
        for i, line in enumerate(("Erik cyklar till skolan.", "Moa tar bussen.", "Erik är glad.")):
            page.insert_text((60, 140 + 60 * i), line, fontsize=12)
        for y in (400, 440, 480):
            page.draw_line((60, y), (500, y), color=(0.5, 0.5, 0.5))
        doc.new_page(width=600, height=800).insert_text((60, 80), "Kompisar", fontsize=28)
        doc.new_page(width=600, height=800).insert_text((60, 80), "Slut", fontsize=28)
        data = doc.tobytes()
    doc_id = client.post("/api/documents", files={"file": ("lesson.pdf", data, "application/pdf")}).json()["id"]

    class Chat:
        id = doc_id

        def say(self, text, page=0, element=None):
            r = client.post(f"/api/documents/{doc_id}/chat", json={"text": text, "page": page, "element": element})
            assert r.status_code == 200, r.text
            return r.json()

        def do(self, text, page=0, element=None):
            reply = self.say(text, page, element)
            assert reply["applied"], reply["message"]
            return reply

        def elements(self, kind, page=0):
            return [e for e in client.get(f"/api/documents/{doc_id}").json()["elements"] if e["kind"] == kind and e["page"] == page]

        def file(self):
            return pymupdf.open(store.DATA / "documents" / doc_id / f"v{self.version()}.pdf")

        def version(self):
            return store.read(store.DATA / "documents" / doc_id / "info.json")["version"]

        def value(self, element, name):
            return next(f["value"] for f in element["fields"] if f["name"] == name)
    return Chat()


def test_text_changes(chat):
    reply = chat.do("Make the title bold")
    assert chat.value(chat.elements("text")[0], "bold") is True and reply["element"]["kind"] == "text"
    chat.do("change the font size of the title to 30")
    chat.do("make the title dark blue")
    title = chat.elements("text")[0]
    assert abs(chat.value(title, "size") - 30) < 0.3 and chat.value(title, "color") == "#11388e"
    chat.do("change “Moa” to “Lisa”")
    assert "Lisa tar bussen." in chat.file()[0].get_text()
    assert chat.say("remove “Erik”")["applied"] is False                    # two places: it asks
    chat.do("remove all “Erik”")
    assert "Erik" not in chat.file()[0].get_text() and "cyklar till skolan." in chat.file()[0].get_text()


def test_fields_and_buttons(chat):
    chat.do("Put text boxes on the answer lines")
    assert len(chat.elements("field")) == 3
    assert "3 text boxes" in chat.say("how many text boxes are on this page?")["message"]
    before = chat.elements("field")[1]
    chat.do("Move the second text box slightly to the right")
    assert abs(chat.elements("field")[1]["box"][0] - before["box"][0] - 10) < 1
    chat.do("make the first text box yellow")
    assert chat.value(chat.elements("field")[0], "fill") == "#ffff00"
    asked = chat.say("make the text box bigger")
    assert not asked["applied"] and "Which one" in asked["message"]
    chat.do("make it bigger", element=chat.elements("field")[2]["id"])
    chat.do("zoom in on the title")
    assert len(chat.file()) == 4
    chat.do("change the colour of the button to blue")
    button = next(e for e in chat.elements("field") if any(f["name"] == "hover" for f in e["fields"]))
    assert color_distance(chat.value(button, "hover")[:7], "#1a56db") < 12       # read back from how it is drawn
    chat.do("make the button open page 2")
    link = [w for w in chat.file()[0].widgets() if w.rect.y0 < 100][0]
    file = chat.file()
    assert f"{file.page_xref(1)} 0 R" in file.xref_get_key(link.xref, "A")[1]
    chat.do("remove all text boxes")
    assert len(chat.elements("field")) == 1


def test_pages(chat):
    first = lambda: [p.get_text().split()[0] if p.get_text().strip() else "" for p in chat.file()]
    chat.do("move page 3 to the beginning")
    assert first() == ["Slut", "Trafik", "Kompisar"]
    chat.do("delete page 1")
    assert first() == ["Trafik", "Kompisar"]
    chat.do("undo")
    assert len(chat.file()) == 3
    chat.do("rotate page 2")
    assert chat.file()[1].rotation == 90
    assert chat.do("add a blank page")["page"] == 1
    assert "only 4 pages" in chat.say("delete page 9")["message"]


def test_marks_links_and_document(chat):
    chat.do("Highlight “bussen” in green")
    assert [a.type[1] for a in chat.file()[0].annots()] == ["Highlight"]
    chat.do("remove the highlights")
    assert not list(chat.file()[0].annots())
    assert chat.do("link “Kompisar” to page 3")["page"] == 1                 # found on another page than the shown one
    assert chat.file()[1].get_links()[0]["page"] == 2
    chat.do("write “Name:” at the bottom")
    assert chat.file()[0].search_for("Name:")[0].y0 > 700
    chat.do("add a watermark saying “DRAFT”")
    chat.do("add page numbers")
    assert "DRAFT" in chat.file()[2].get_text() and "3" in chat.file()[2].get_text().split()
    chat.do("set the pdf title to Trafik workbook")
    assert chat.file().metadata["title"] == "Trafik workbook"


def test_questions_change_nothing(chat):
    assert "3 pages" in chat.say("how many pages are there?")["message"]
    assert "Moa tar bussen." in chat.say("extract the text of page 1")["message"]
    assert "page 2" in chat.say("which page has the word “Kompisar”?")["message"]
    assert "not in this PDF" in chat.say("which page has “giraff”?")["message"]
    assert chat.version() == 0 and "nothing" not in chat.say("undo")["message"].lower() and chat.version() == 0


def test_unclear_or_impossible_requests_change_nothing(chat, monkeypatch):
    for text in ("make it blue", "remove the second button", "remove the title and add page numbers", "make the title “Trafik” sparkling", "delete everything"):
        assert not chat.say(text)["applied"], text
    assert "one at a time" in chat.say("remove the title and add page numbers")["message"]
    assert "not running" in chat.say("sing a song")["message"]
    guesses = iter([ChatRequest(action="remove", kind="title"), ChatRequest(action="write_text", new_text="invented"), ChatRequest(action="unknown")])
    monkeypatch.setattr(local_ai, "ask_for", lambda *_: next(guesses))
    assert "say it with" in chat.say("I dislike that headline")["message"]   # nothing is deleted because of a guess
    assert "not sure" in chat.say("put something nice there")["message"]
    assert "cannot do that" in chat.say("capital of France")["message"]
    assert chat.version() == 0


def test_the_local_ai_understands_other_wording(chat, monkeypatch):
    monkeypatch.setattr(local_ai, "ask_for", lambda *_: ChatRequest(action="change", kind="title", bold=True))
    chat.do("gör rubriken fet")
    assert chat.value(chat.elements("text")[0], "bold") is True
    monkeypatch.setattr(local_ai, "ask", lambda *_: "It is about traffic.")
    reply = chat.say("What is this page about?")
    assert "traffic" in reply["message"] and "can be wrong" in reply["message"] and not reply["applied"]


@pytest.mark.parametrize("text, wanted", [
    ("Remove all buttons from page 2", {"action": "remove", "kind": "button", "every": True, "page": 2}),
    ("remove the bold from the title", {"action": "change", "kind": "title", "bold": False}),
    ("move page 1 after page 3", {"action": "move_page", "page": 1, "target_page": 3}),
    ("move page 5 before page 2", {"action": "move_page", "page": 5, "target_page": 2}),
    ("remove all text boxes in the whole pdf", {"action": "remove", "kind": "text box", "every": True, "whole": True}),
    ("change the title to blue", {"action": "change", "kind": "title", "color": "blue"}),
])
def test_wording(text, wanted):
    assert by_words(text).model_dump(exclude_defaults=True) == wanted


def test_wording_left_to_the_ai_or_refused():
    assert by_words("remove the colour of the button") is None and by_words("delete everything") is None
    assert asks_for_several("make it blue and move it up") and not asks_for_several("make it bold and blue")
    assert not asks_for_several("write “fix and add more”")


def test_guesses_of_the_ai_need_support_in_the_message(chat, monkeypatch):
    guesses = iter([ChatRequest(action="move_page", page=2, target_page=3), ChatRequest(action="change", kind="title", bold=False, italic=False, font_size=10),
                    ChatRequest(action="delete_page", page=2), ChatRequest(action="remove", kind="text", every=True, page=1)])
    monkeypatch.setattr(local_ai, "ask_for", lambda *_: next(guesses))
    assert not chat.say("flytta den andra knappen")["applied"]
    assert not chat.say("make the content smaller")["applied"]
    assert not chat.say("ta bort alla textrutor på sidan 2")["applied"]
    assert not chat.say("ta bort alla textrutor på sidan 1")["applied"]
    assert chat.version() == 0


@pytest.fixture
def worksheet(client):  # noqa: F811
    from tests.test_subtitles import TRAIN, write
    path = store.DATA / "worksheet.pdf"
    write(str(path), TRAIN, False)
    return client.post("/api/documents", files={"file": ("w.pdf", path.read_bytes(), "application/pdf")}).json()["id"]


@pytest.mark.parametrize("words, count", [("Put text boxes for all subtitles", 6), ("please add a text box beside every subheading", 6), ("add text boxes next to all subtitles on page 2", 3),
                                          ("put text boxes beside all subtitles on this page", 3), ("add a text field beside the second subtitle", 1), ("put a text box beside the title", 1)])
def test_text_boxes_beside_texts(client, worksheet, words, count):  # noqa: F811
    say = lambda text: client.post(f"/api/documents/{worksheet}/chat", json={"text": text, "page": 0, "element": None}).json()
    reply = say(words)
    assert reply["applied"], reply["message"]
    info = store.DATA / "documents" / worksheet
    with pymupdf.open(info / "v1.pdf") as doc:
        boxes = [w.rect for p in doc for w in p.widgets()]
        assert len(boxes) == count and all(r.width >= 40 and r.x1 < 595 and not p.get_textbox(r).strip() for p in doc for r in [w.rect for w in p.widgets()])
    if count == 1 and "second" in words:                                     # the others follow the one that is there
        assert say("put text boxes for all subtitles")["applied"]
        with pymupdf.open(info / "v2.pdf") as doc:
            assert len({(round(w.rect.x0), round(w.rect.width), round(w.rect.height)) for p in doc for w in p.widgets()}) == 1 and sum(len(list(p.widgets())) for p in doc) == 6
    elif count == 6:
        assert "already" in say(words)["message"]

"""What is wanted for one PDF, in the user's words and in a copy marked by the client.

The user is not asked anything: a marking nobody explained is enlarged, or removed when it crosses something out. What cannot
be used is left alone and reported with the result.
"""
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from app import assistant, store
from app.chat_request import HOLE, QUOTED, SEVERAL, ChatRequest, by_words
from engine.extract import extract
from engine.guidance import NEGATED, SENTENCE_END, Guidance, read_guidance, without_markup
from engine.reference import COLORS, Mark, Reference, own_marks, read_reference
from engine.scene import Box, Scene, area, contains, overlap_1d
from engine.segment import iou

log = logging.getLogger("patterns")

ENLARGE, BOXES, REMOVE, HIGHLIGHT = "enlarge", "boxes", "remove", "highlight"
VERBS = {ENLARGE: re.compile(r"\b(?:enlarg\w*|zoom\w*|magnif\w*|bigger|larger|blow(?:n)? up|förstor\w*)\b", re.I),
         BOXES: re.compile(r"\b(?:text ?box(?:es)?|(?:text|form|input|answer|writing) ?(?:fields?|box(?:es)?)|fill[- ]in|write here|writable|textrut\w*|skrivfält)\b", re.I),
         REMOVE: re.compile(r"\b(?:remov\w*|delet\w*|eras\w*|take (?:out|away)|get rid|ta bort|radera)\b", re.I),
         HIGHLIGHT: re.compile(r"\bhighlight(?:ing)?\b", re.I)}
DONE = {ENLARGE: ("Enlarge", "each with a Zoom Button that opens it on a new page"), BOXES: ("Add a text box at", ""), REMOVE: ("Remove what is under", ""), HIGHLIGHT: ("Highlight the text at", "")}
MARKED = re.compile(r"\b(?:marked|markings?|marks|highlighted|circled|outlined|framed|underlined|rectangles?|circles|loops?|annotat\w+|crossed out|struck)\b", re.I)
MARK_WORDS = {"highlight": re.compile(r"\b(?:highlighted|underlined)\b", re.I), "frame": re.compile(r"\b(?:circled|outlined|framed|rectangles?|circles|loops?)\b", re.I),
              "strike": re.compile(r"\b(?:crossed out|struck)\b", re.I)}
FOLLOW = re.compile(r"\b(?:follow|apply|use|see|do|as (?:shown|marked|described))\b.*\b(?:reference|markings?|marks|instructions?|annotations?|notes?|comments?)\b", re.I)
CUT_PICTURES = re.compile(r"\b(?:partial\w*|incomplete\w*|cut[- ]?off|half|broken|cropped)\b.*\b(?:pictures?|images?|photos?)\b", re.I)
PICTURES = re.compile(r"\b(?:pictures?|images?|photos?|illustrations?|bilder\w*)\b", re.I)
LINES = re.compile(r"\b(?:lines?|answers?|blanks?|gaps?)\b", re.I)
PAGES = re.compile(r"\bpages? (?:number |no\.? )?(\d+(?:\s*(?:,\s*and|,|and|&|to|-|–)\s*(?:pages? )?\d+)*)", re.I)
BULLET = re.compile(r"^\s*(?:[-–•*▪]|\d{1,2}[.)])\s+")
ALLOWED = ("enlarge", "change", "remove", "replace_text", "write_text", "add_text_boxes", "highlight", "link", "open_page", "page_numbers", "watermark", "delete_page", "move_page", "rotate_page",
           "blank_page", "set_title")
WHOLE_PDF = ("page_numbers", "watermark", "set_title")
NEEDS_PAGE = ("write_text", "delete_page", "move_page", "rotate_page", "blank_page")
LAST = ("delete_page", "move_page", "rotate_page", "blank_page", "page_numbers", "watermark", "set_title")

SMALLEST_PICTURE = 20.0      # points; smaller ones are icons
BACKGROUND = 0.8             # share of the page a picture covers when it is the background
REACH = 12.0                 # points a marking may miss the line it is about
SAME_AREA = 0.7
UNDER = 0.6                  # share of an element that has to lie under a marking


@dataclass
class Job:
    """One thing to do. Places are those of the PDF as it was uploaded."""
    task: str                                                 # enlarge | field | remove | highlight | request
    page: int = 0
    box: Box = (0.0, 0.0, 0.0, 0.0)
    outline: list = field(default_factory=list)
    request: ChatRequest | None = None
    said: str = ""


@dataclass
class Analysis:
    understood: list[str] = field(default_factory=list)
    ignored: list[dict] = field(default_factory=list)         # text, why
    jobs: list[Job] = field(default_factory=list)
    limits: Guidance = field(default_factory=Guidance)        # what the model should leave out
    is_only: bool = False                                     # nothing of what the model learned
    has_effect: bool = False                                  # whether anything that was asked for can be done


def _base(document_id: str) -> Path:
    return store.folder("documents", document_id)


def keep(document_id: str, text: str, is_only: bool, reference: bytes | None) -> None:
    """Stores what is wanted beside the PDF, instead of what was stored before."""
    base = _base(document_id)
    if is_only and not text.strip() and reference is None:
        raise ValueError("Write instructions or add a reference PDF, or let the model work as well.")
    if reference is not None:
        (base / "reference.pdf").write_bytes(reference)
    else:
        (base / "reference.pdf").unlink(missing_ok=True)
    if not text.strip() and reference is None:
        (base / "request.json").unlink(missing_ok=True)
        return
    store.write(base / "request.json", {"text": text.strip(), "is_only": is_only, "read": {}})


@lru_cache(maxsize=8)
def _read_once(main: Path, copy: Path, changed: int) -> Reference:
    return read_reference(main, copy)


def _read(main: Path, copy: Path) -> Reference:
    """Comparing the pages takes a while, and is needed for every look at the same reference PDF."""
    return _read_once(main, copy, copy.stat().st_mtime_ns)


def analyse(document_id: str, may_ask_ai: bool = False) -> Analysis | None:
    """None when nothing special was asked for this PDF."""
    base = _base(document_id)
    if not (base / "request.json").exists():
        return None
    request = store.read(base / "request.json")
    before = dict(request["read"])
    analysis = _Reader(base, request, may_ask_ai).run()
    if request["read"] != before:                             # what the language model read stays the same until the PDF is made
        store.write(base / "request.json", request)
    return analysis


def shown(analysis: Analysis) -> dict:
    return {"understood": analysis.understood, "ignored": analysis.ignored, "has_effect": analysis.has_effect}


# ---------------------------------------------------------------------------
# Sentences
# ---------------------------------------------------------------------------

def sentences(text: str) -> list[str]:
    """One wish each: lines, sentences, and the parts of “do this and add that”. Quoted words are never taken apart."""
    quoted: list[str] = []

    def hide(found: re.Match) -> str:
        quoted.append(found[0])
        return HOLE
    plain = QUOTED.sub(hide, without_markup(text).replace("“", '"').replace("”", '"').replace("„", '"').replace("’", "'"))
    found = []
    for line in plain.splitlines():
        for sentence in SENTENCE_END.split(BULLET.sub("", line)):
            starts = [0, *(m.start() for m in SEVERAL.finditer(sentence.lower()))]
            for start, end in zip(starts, [*starts[1:], len(sentence)]):
                found.append(re.sub(r"^(?:[,;]\s*)?(?:and|then|also)\b\s*(?:then |also )?", "", sentence[start:end].strip(" ,;"), flags=re.I).strip())
    queue = iter(quoted)
    return [s for s in (re.sub(HOLE, lambda _: next(queue), s) for s in found) if re.search(r"\w", s) and not (s.endswith(":") and len(s.split()) < 5)]


def pages_in(sentence: str, count: int) -> list[int] | None:
    """Pages a sentence names, from 0. None: it names none. Numbers the PDF does not have raise ValueError."""
    if re.search(r"\b(?:first|last) page\b", sentence, re.I) and not PAGES.search(sentence):
        return [0 if re.search(r"\bfirst page\b", sentence, re.I) else count - 1]
    found = PAGES.search(sentence)
    if not found:
        return None
    numbers: list[int] = []
    for start, joint, end in re.findall(r"(\d+)(?:\s*(to|-|–)\s*(?:pages? )?(\d+))?", found[1]):
        numbers += range(int(start), min(int(end), count + 1) + 1) if joint else [int(start)]
    if any(not 1 <= n <= count for n in numbers):
        raise ValueError(f"This PDF has only {count} page{'' if count == 1 else 's'}.")
    return sorted({n - 1 for n in numbers})


def tasks_in(text: str) -> list[str]:
    """What the words ask for. “Highlighted” describes a marking and is no task."""
    return [task for task, words in VERBS.items() if words.search(text)]


def _task(text: str) -> str | None:
    if NEGATED.search(text):
        return None
    tasks = tasks_in(text)
    if len(tasks) > 1 and HIGHLIGHT in tasks:
        tasks.remove(HIGHLIGHT)
    return tasks[0] if len(tasks) == 1 else None


def describe(r: ChatRequest) -> str:
    """A request in the program's words, so the user sees how it was read."""
    where = "in the whole PDF" if r.whole or r.action in WHOLE_PDF else f"on page {r.page}" if r.page and r.page > 0 else "on the last page"
    number = f"number {r.which} of the " if r.which and r.which > 0 else "the last of the " if r.which else "every " if r.every else "the "
    who = f"“{r.text}”" if r.text else f"{number}{r.kind or 'element'}{'s' if r.which else ''}"
    look = [v for v in (r.color, f"{r.font_size:g} pt" if r.font_size else "", f"{abs(r.percent):g} % {'larger' if r.percent > 0 else 'smaller'}" if r.percent else "",
                        "" if r.bold is None else "bold" if r.bold else "not bold", "" if r.italic is None else "italic" if r.italic else "not italic", f"aligned {r.align}" if r.align else "",
                        f"moved {r.distance:g} pt {r.direction}" if r.direction and r.distance else "") if v]
    return {"enlarge": f"Enlarge {who} {where}, {DONE[ENLARGE][1]}", "change": f"Make {who} {', '.join(look)} {where}", "remove": f"Remove {who} {where}", "replace_text": f"Change {who} to “{r.new_text}” {where}", "write_text": f"Write “{r.new_text}” {where}",
            "add_text_boxes": f"Put text boxes {f'beside {who}' if r.kind else 'on the answer lines'} {where}", "highlight": f"Highlight {who} {where}", "link": f"Link {who} to page {r.target_page}",
            "open_page": f"Let {who} open page {r.target_page}", "page_numbers": "Add page numbers", "watermark": f"Add the watermark “{r.new_text}”", "delete_page": f"Delete the page: {where[3:]}",
            "move_page": f"Move the page {where[3:]} to place {r.target_page}", "rotate_page": f"Rotate the page {where[3:]} by {r.distance or 90:g}°", "blank_page": f"Add an empty page after {where[3:]}",
            "set_title": f"Set the title of the PDF to “{r.new_text}”"}[r.action] + "."


# ---------------------------------------------------------------------------
# Wishes and markings together
# ---------------------------------------------------------------------------

class _Reader:
    def __init__(self, base: Path, request: dict, may_ask_ai: bool):
        self.path, self.reference_path = base / "v0.pdf", base / "reference.pdf"
        self.text, self.read, self.may_ask_ai = request["text"], request["read"], may_ask_ai
        self.result = Analysis(is_only=request["is_only"])
        self.count = len(extract(self.path, set()).page_sizes)
        self.scenes: dict[int, Scene] = {}
        self.reference = Reference()
        self.about_marks: list[tuple[str, str, list[int] | None]] = []          # task, sentence, pages

    def run(self) -> Analysis:
        if self.reference_path.exists():
            self._open_reference()
        is_following = False
        for sentence in sentences(self.text):
            is_following |= self._sentence(sentence, None)
        for note in self.reference.notes:
            self._sentence(note.text, note.page)
        self._markings(is_following)
        self._drop_doubles()
        self.result.has_effect = bool(self.result.understood)
        if self.result.is_only:
            self.result.understood.append("Do only this, and nothing of what the model learned.")
        elif any(j.task == ENLARGE for j in self.result.jobs):
            self.result.understood.append("Only these places get an enlarged page in this PDF. The model does not choose others.")
        return self.result

    def _scene(self, page: int) -> Scene:
        if page not in self.scenes:
            self.scenes[page] = extract(self.path, {page})
        return self.scenes[page]

    def _skip(self, text: str, why: str) -> None:
        self.result.ignored.append({"text": text, "why": why})

    def _open_reference(self) -> None:
        self.reference = _read(self.path, self.reference_path)
        if self.reference.unknown:
            self._skip(_pages_of_reference(self.reference.unknown), "I could not find this in your PDF, so markings there are not used. Check that the reference PDF belongs to this PDF, or describe the changes in the instructions.")
        if self.reference.loose:
            self._skip(f"A pen line on {_pages_of_reference(self.reference.loose, 'page')}", "It does not surround an area, so I do not know what it is about.")
        for number in self.reference.unreadable:
            self._skip(f"Page {number + 1} of the reference PDF", "It differs too much from your PDF to tell the markings apart, for example because it is a scan. Describe them in the instructions.")

    # -- sentences --------------------------------------------------------------

    def _sentence(self, sentence: str, note_page: int | None) -> bool:
        """Reads one wish. True when it says to follow the markings."""
        try:
            pages = pages_in(sentence, self.count)
        except ValueError as error:
            self._skip(sentence, str(error))
            return False
        task, is_about_marks = _task(sentence), bool(MARKED.search(sentence))
        if note_page is not None and pages is None:
            pages = [note_page]
        if CUT_PICTURES.search(sentence) and REMOVE in tasks_in(sentence):
            self.result.understood.append("Leave out pictures that an enlarged page would show only in part.")
        elif self._limit(sentence, pages):
            if is_about_marks and task and read_guidance(sentence).is_about_layout:
                self.about_marks.append((task, sentence, pages))              # “enlarge the marked areas with buttons of equal size”
        elif NEGATED.search(sentence):
            self._skip(sentence, "I do not know how to leave this out.")
        elif is_about_marks and task:
            self.about_marks.append((task, sentence, pages))
        elif FOLLOW.search(sentence) and note_page is None:
            if not self.reference_path.exists():
                self._skip(sentence, "There is no reference PDF. Add one, or describe the changes in words.")
            return True
        elif task == ENLARGE and PICTURES.search(sentence):
            self._pictures(sentence, pages)
        elif task == BOXES and LINES.search(sentence):
            self._lines(sentence, pages)
        else:
            self._request(sentence, pages, note_page)
        return False

    def _limit(self, sentence: str, pages: list[int] | None) -> bool:
        """What the model can be told: leave something out, more space, arrows."""
        found, limits = read_guidance(sentence), self.result.limits
        if found.zoom_from == "marks":
            self.about_marks.append((ENLARGE, sentence, None))
            return True
        if found.is_about_layout:
            for wish in ("even_buttons", "balanced"):
                if getattr(found, wish):
                    where = "even_pages" if wish == "even_buttons" else "balanced_pages"
                    is_everywhere = pages is None or getattr(limits, wish) and getattr(limits, where) is None
                    setattr(limits, where, None if is_everywhere else sorted({*(getattr(limits, where) or []), *pages}))
                    setattr(limits, wish, True)
            limits.padding = found.padding or limits.padding
            self.result.understood += [text if pages is None else f"{text.rstrip('.')}{_on(pages)}." for text in found.understood if text not in self.result.understood]
            return True
        if not (found.skip or found.padding or found.arrows is not None):
            return False
        limits.skip += [key for key in found.skip if key not in limits.skip]
        limits.padding = found.padding or limits.padding
        limits.arrows = found.arrows if found.arrows is not None else limits.arrows
        self.result.understood += [f"{text.rstrip('.')} (for what the model does)." for text in found.understood]
        return True

    def _pictures(self, sentence: str, pages: list[int] | None) -> None:
        empty, total = [], 0
        for page in range(self.count) if pages is None else pages:
            scene = self._scene(page)
            width, height = scene.page_sizes[page]
            sheet, found = (0.0, 0.0, width, height), []
            for e in scene.on_page(page, "image"):
                box = max(0.0, e.bbox[0]), max(0.0, e.bbox[1]), min(width, e.bbox[2]), min(height, e.bbox[3])
                if min(box[2] - box[0], box[3] - box[1]) >= SMALLEST_PICTURE and area(box) < BACKGROUND * area(sheet) and not any(contains(o, box) for o in found):
                    found = [o for o in found if not contains(box, o)] + [box]
            if not found:
                empty.append(str(page + 1))
            self.result.jobs += [Job(ENLARGE, page, box, _corners(box), said=sentence) for box in found]
            total += len(found)
        if total:
            self.result.understood.append(f"Enlarge {_n(total, 'picture')}{_on(pages)}, {DONE[ENLARGE][1]}.")
        if pages is not None and empty or not total:
            self._skip(sentence, f"There is no picture on page {', '.join(empty)}." if pages is not None else "There are no pictures to enlarge in this PDF.")

    def _lines(self, sentence: str, pages: list[int] | None) -> None:
        jobs = [Job("field", page, box, said=sentence) for page in (range(self.count) if pages is None else pages) for box in assistant.answer_lines(self._scene(page), page)]
        if jobs:
            self.result.jobs += jobs
            self.result.understood.append(f"Put {_n(len(jobs), 'text box', 'text boxes')} on the answer lines{_on(pages)}.")
        else:
            self._skip(sentence, f"There are no free answer lines{_on(pages)}.")

    def _request(self, sentence: str, pages: list[int] | None, note_page: int | None) -> None:
        """Everything the chat can do. A sentence about several pages is one request for each."""
        named = PAGES.search(sentence)
        single = [f"{sentence[:named.start()]}page {n + 1}{sentence[named.end():]}" for n in pages] if named and pages else [sentence]
        for one in single:
            r = by_words(one)
            is_guess = r is None
            if r is None:
                r = self._by_ai(one)
            if r is None or r.action not in ALLOWED:
                why = "There is no marking beside this note. Describe in the instructions what is meant." if note_page is not None else "I did not understand this, so nothing is done about it."
                self._skip(sentence, why)
                return
            if r.page is None and note_page is not None and r.action not in WHOLE_PDF:
                r = r.model_copy(update={"page": note_page + 1})
            if r.page is None and r.action not in WHOLE_PDF:
                if r.action in NEEDS_PAGE or r.which:
                    self._skip(sentence, "Please say on which page.")
                    return
                r = r.model_copy(update={"whole": True, "every": True})
            elif r.which is None and r.action not in WHOLE_PDF:
                r = r.model_copy(update={"every": True})
            if (r.target_page or 0) > self.count:
                self._skip(sentence, f"This PDF has only {_n(self.count, 'page')}.")
                return
            if r.action == "enlarge":
                if why := self._enlarge_elements(r, sentence):
                    self._skip(sentence, why)
                    return
            else:
                self.result.jobs.append(Job("request", request=r, said=sentence))
            self.result.understood.append(describe(r) + (f" (I read this from “{sentence}”. Please check it.)" if is_guess else ""))

    def _enlarge_elements(self, r: ChatRequest, sentence: str) -> str | None:
        """Every element meant gets an enlarged page. Returns why not, or None."""
        found, why = assistant.meant(extract(self.path), r)
        self.result.jobs += [Job(ENLARGE, e.page, e.bbox, _corners(e.bbox), said=sentence) for e in found]
        return why

    def _by_ai(self, sentence: str) -> ChatRequest | None:
        if sentence not in self.read:
            if not self.may_ask_ai:
                return None
            self.read[sentence] = (r := assistant.read_by_ai(sentence)) and r.model_dump()
        known = self.read[sentence]
        return ChatRequest(**known) if known else None

    # -- markings ---------------------------------------------------------------

    def _markings(self, is_following: bool) -> None:
        marks = self.reference.marks
        if self.about_marks and not marks:
            marks = own_marks(self.path)                      # the PDF itself may be marked
        if self.about_marks and not marks:
            for _, sentence, _ in self.about_marks:
                self._skip(sentence, "I found no markings in the reference PDF or in the PDF itself." if self.reference_path.exists() else "I found no markings in this PDF. Add a reference PDF with markings.")
            return
        if (is_following or not self.text.strip()) and self.reference_path.exists() and not marks and not self.reference.notes:
            self._skip("The reference PDF", "I found no markings in it.")
        unused = {sentence for _, sentence, _ in self.about_marks}
        wanted: dict[str, list[Mark]] = defaultdict(list)     # by task
        left: dict[str, list[Mark]] = defaultdict(list)       # by the reason why nothing is done
        for m in marks:
            fitting = [(task, sentence) for task, sentence, pages in self.about_marks if _fits(m, sentence, pages, marks)]
            unused -= {sentence for _, sentence in fitting}
            task = (_task(m.note) if m.note else None) or self._one_of(m, {t for t, _ in fitting})
            if task:
                wanted[task].append(m)
            elif not self.reference.marks:
                continue                                      # a marking the PDF had already, and nobody spoke about
            elif fitting:
                left["Several of your instructions fit, and they ask for different things."].append(m)
            elif m.note:
                left[f"I did not understand the note “{m.note}”."].append(m)
            elif self.about_marks:
                left["Your instructions are about other markings."].append(m)
            else:
                wanted[REMOVE if m.kind == "strike" else ENLARGE].append(m)
        for sentence in unused:
            self._skip(sentence, "None of the markings fits this description.")
        for why, group in left.items():
            self._skip(_marks(group), why)
        for task in VERBS:
            if wanted[task]:
                self._carry(task, wanted[task])

    def _one_of(self, m: Mark, tasks: set[str]) -> str | None:
        """“Enlarge the marked areas” and “add text boxes at the marked lines” in one text: the content under the marking decides."""
        if len(tasks) > 1 and tasks <= {ENLARGE, BOXES}:
            scene = self._scene(m.page)
            print_ = [e for e in scene.on_page(m.page, "text", "image") if _share(e.bbox, m.box) > UNDER]
            return BOXES if self._answer_lines(m) and not print_ else ENLARGE
        return next(iter(tasks)) if len(tasks) == 1 else None

    def _answer_lines(self, m: Mark) -> list[Box]:
        x0, y0, x1, y1 = m.box
        near = x0 - REACH, y0 - REACH, x1 + REACH, y1 + REACH
        lines = [b for b in assistant.answer_lines(self._scene(m.page), m.page) if near[1] <= b[3] <= near[3] and overlap_1d(b[0], b[2], near[0], near[2]) > 0.5 * min(b[2] - b[0], x1 - x0)]
        return lines

    def _carry(self, task: str, group: list[Mark]) -> None:
        jobs, done = [], []
        for m in group:
            if task == ENLARGE:
                jobs.append(Job(ENLARGE, m.page, m.box, m.outline))
                done.append(m)
            elif task == BOXES:
                lines = self._answer_lines(m)
                jobs += [Job("field", m.page, box) for box in lines or [m.box]]      # without an answer line the marking is the place
                done.append(m)
            elif any(_share(e.bbox, m.box) > UNDER or _share(m.box, e.bbox) > UNDER for e in self._scene(m.page).on_page(m.page, "text", "image", "shape")):
                jobs.append(Job(task, m.page, m.box, said=m.kind))
                done.append(m)
            else:
                self._skip(_marks([m]), "There is nothing under it.")
        if jobs:
            self.result.jobs += jobs
            start, end = DONE[task]
            self.result.understood.append(f"{start} {_marks(done)}{f', {end}' if end else ''}.")

    def _drop_doubles(self) -> None:
        kept: list[Job] = []
        for j in self.result.jobs:
            if j.task == "request" or not any(k.task == j.task and k.page == j.page and iou(k.box, j.box) > SAME_AREA for k in kept):
                kept.append(j)
        self.result.jobs = kept


def _fits(m: Mark, sentence: str, pages: list[int] | None, marks: list[Mark]) -> bool:
    """Whether a sentence is about this marking: its page, its colour and its kind, as far as it names them."""
    if pages is not None and m.page not in pages:
        return False
    colors = [c for c in COLORS if re.search(rf"\b{c}\b", sentence, re.I)]
    if colors and m.color not in colors:
        return False
    kinds = [kind for kind, words in MARK_WORDS.items() if words.search(sentence) and any(o.kind == kind for o in marks)]
    return not kinds or m.kind in kinds


def _share(a: Box, b: Box) -> float:
    """How much of `a` lies in `b`."""
    return max(0.0, overlap_1d(a[0], a[2], b[0], b[2])) * max(0.0, overlap_1d(a[1], a[3], b[1], b[3])) / max(area(a), 0.01)


def _corners(box: Box) -> list:
    x0, y0, x1, y1 = box
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _n(count: int, one: str, many: str = "") -> str:
    return f"{count} {one if count == 1 else many or one + 's'}"


def _pages_of_reference(numbers: list[int], word: str = "Page") -> str:
    return f"{word}{'s' if len(numbers) > 1 else ''} {', '.join(str(n + 1) for n in numbers)} of the reference PDF"


def _on(pages: list[int] | None) -> str:
    return "" if pages is None else f" on page{'s' if len(pages) > 1 else ''} {', '.join(str(p + 1) for p in pages)}"


def _marks(group: list[Mark]) -> str:
    """"3 red frames on pages 1, 2"."""
    kinds, colors = {m.kind for m in group}, {m.color for m in group}
    name = {"frame": "marked area", "highlight": "highlighted place", "strike": "crossed-out place"}[kinds.pop()] if len(kinds) == 1 else "marked place"
    color = f"{colors.pop()} " if len(colors) == 1 and "" not in colors else ""
    count = f"{len(group)} {color}{name}{'' if len(group) == 1 else 's'}"
    return count + _on(sorted({m.page for m in group}))

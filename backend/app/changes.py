"""Everything the user changed since the last time, carried out together: one step, which one undo takes back.

Pages and elements are named by the numbers they have before anything is changed. If one change is not possible, nothing is
changed at all, and the error says which one it was.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from app import store, tools
from app.tools import DOCUMENT_TOOLS, ON_EVERY_PAGE, Step
from engine.cutoff import cut_note
from engine.derive import jumps_in
from engine.execute import execute
from engine.extract import extract
from engine.pages import arrange_pages
from engine.plan import Plan
from engine.scene import Box, Scene
from engine.segment import iou
from engine.zoomlinks import links_of

SAME_SPOT = 0.5              # overlap of arrows that stand at the same place on two enlarged pages
ON_BUTTON = 0.6              # overlap of a button with the picture drawn for it
WHOLE_PAGES = ("order", "append", "blank")


class Refused(ValueError):
    """One of the changes is not possible. The text names it."""


@dataclass
class Addition:
    """Something new: drawn on a page, written on every page, or done with whole pages."""
    kind: str
    page: int
    options: dict = field(default_factory=dict)
    file: bytes | None = None


NAMES = {"field": "Text box", "button": "Button", "enlarge": "Zoom view", "highlight": "Highlight", "text": "Text", "image": "Picture", "box": "Box", "line": "Line", "link": "Web link",
         "numbers": "Page numbers", "watermark": "Watermark", "blank": "Blank page", "order": "Page order", "append": "Append PDF", "bookmarks": "Bookmarks"}


@contextmanager
def _named(what: str, page: int):
    """Says which of many changes was refused."""
    try:
        yield
    except Refused:
        raise
    except (ValueError, TypeError) as error:
        raise Refused(f"{what} on page {page + 1}: {error} Nothing was changed yet, and your other changes are still waiting.") from error


def apply_all(document_id: str, edits: dict[int, dict | None], additions: list[Addition]) -> list[str]:
    """`edits`: element -> new values, or None to remove it; removing a page element removes the page."""
    if unknown := next((a.kind for a in additions if a.kind not in NAMES), None):
        raise ValueError(f"Unknown tool: {unknown[:30]}.")
    work = _Work(document_id, edits, additions)
    steps = [Step(work.elements_and_pages, expected=work.gone_with_button)]
    if work.everywhere:
        steps.append(Step(work.on_every_page, is_everywhere=True))
    return tools.save_steps(document_id, steps)


class _Work:
    def __init__(self, document_id: str, edits: dict[int, dict | None], additions: list[Addition]):
        self.id, self.edits, self.additions = document_id, edits, additions
        self.everywhere = [a for a in additions if a.kind in ON_EVERY_PAGE]
        self.gone_with_button: set[int] = set()               # enlarged pages removed together with what opened them
        self.new_number: dict[int, int] = {}                  # page before -> page after

    # -- first step -------------------------------------------------------------

    def elements_and_pages(self, source: Path, target: Path) -> list[str]:
        scene = extract(source)
        if any(element_id not in scene.by_id for element_id in self.edits):
            raise store.NotFound("This element does not exist.")
        order = self._order(scene)
        removed = set(range(len(scene.page_sizes))) - set(order)
        for a in self.additions:
            if a.kind not in (*WHOLE_PAGES, *ON_EVERY_PAGE) and not 0 <= a.page < len(scene.page_sizes):
                raise ValueError("This page does not exist.")
        source, edits = self._leave_no_loose_ends(source, target, scene, removed)
        scene.path = str(source)
        notes = self._edit(scene, edits, removed, target)
        self._draw(target, removed)
        cuts = self._enlarge(target, removed)
        self._arrange(target, order, len(scene.page_sizes))
        return notes + [cut_note(pictures, self.new_number[made]) for pictures, made in cuts]

    def _order(self, scene: Scene) -> list[int]:
        """The pages to keep, in the order wanted."""
        count, wanted = len(scene.page_sizes), next((a for a in reversed(self.additions) if a.kind == "order"), None)
        order = list(range(count))
        if wanted:
            with _named("Page order", 0):
                order = tools.page_numbers(str(wanted.options.get("order") or ""))
                if not order or any(not 0 <= n < count for n in order):
                    raise ValueError("Give at least one existing page number.")
        gone = {scene.by_id[i].page for i, changes in self.edits.items() if changes is None and scene.by_id[i].kind == "page"}
        order = [n for n in order if n not in gone]
        if not order:
            raise ValueError("At least one page has to stay in the PDF.")
        return order

    def _leave_no_loose_ends(self, source: Path, target: Path, scene: Scene, removed: set[int]) -> tuple[Path, dict[int, dict | None]]:
        """Arrows on the enlarged pages that stay skip the removed ones; an arrow that led only to those goes."""
        edits, zooms = dict(self.edits), {z.page: z for z in links_of(tools.current(self.id)).zooms}
        gone = {n for n in removed if n in zooms}
        if not gone:
            return source, edits
        by_object = {e.raw["xref"]: e for e in scene.of_kind("link", "field")}
        with pymupdf.open(source) as doc:
            jumps, is_changed = jumps_in(doc), False
            for page, there in jumps.items():
                for box, to, xref in there:
                    if to in gone and page in zooms and page not in removed and xref in by_object:
                        onward = _onward(jumps, gone, page, box, to)
                        if onward is None:
                            pictures = [e.id for e in scene.on_page(page, "image") if iou(e.bbox, box) > ON_BUTTON]
                            edits |= dict.fromkeys([by_object[xref].id, *pictures])
                        else:
                            tools.open_page(doc, xref, onward)
                            is_changed = True
            if is_changed:
                source = target.with_suffix(".relinked.pdf")
                doc.save(source, garbage=0)                   # object numbers stay, so the scene still fits
        for number in gone:
            openers = [by_object[x] for page, there in jumps.items() if page not in zooms for _, to, x in there if to == number and x in by_object]
            if all(edits.get(e.id, ...) is None or e.page in removed for e in openers):
                self.gone_with_button.add(number)
        return source, edits

    def _edit(self, scene: Scene, edits: dict[int, dict | None], removed: set[int], target: Path) -> list[str]:
        """Changed elements and drawn things of the page content, in one plan."""
        plan, notes = Plan(fixed={e.id for e in scene.elements}), []
        for element_id, changes in edits.items():
            e = scene.by_id[element_id]
            if e.kind == "page" and changes is None or (e.page in removed and e.kind != "document"):
                continue
            if changes is None:
                plan.set(e, "present", False)
            else:
                with _named(e.label(), e.page):
                    notes += tools.planned(self.id, scene, plan, {e.id: changes})
        base = store.folder("documents", self.id)
        for number, a in enumerate(self.additions):
            if a.kind in tools.DRAWN and a.page not in removed:
                with _named(NAMES[a.kind], a.page):
                    plan.insertions.append(tools.drawn(a.kind, a.page, a.options, a.file, base, f"picture{number}.bin"))
        if not plan.targets and not plan.insertions:
            target.write_bytes(Path(scene.path).read_bytes())
            return notes
        touched = [scene.by_id[i] for i in edits if scene.by_id[i].page not in removed]
        return execute(scene, plan, target, base) + notes + tools.unclear_notes(self.id, touched)

    def _draw(self, path: Path, removed: set[int]) -> None:
        wanted = [a for a in self.additions if a.kind in DOCUMENT_TOOLS and a.kind not in (*WHOLE_PAGES, *ON_EVERY_PAGE) and a.page not in removed]
        if not wanted:
            return
        with pymupdf.open(path) as doc:
            for a in wanted:
                with _named(NAMES[a.kind], a.page):
                    if a.kind == "button" and int(float(a.options.get("page") or 0)) - 1 in removed:
                        raise ValueError(f"It opens page {a.options['page']}, which you are removing.")
                    DOCUMENT_TOOLS[a.kind](doc, a.page, tools.place_of(a.options), a.options)
            content = doc.tobytes(garbage=3, deflate=True)
        path.write_bytes(content)

    def _enlarge(self, path: Path, removed: set[int]) -> list[tuple[int, int]]:
        """Pictures that were left out, and the new page, for each zoom view with such pictures."""
        cuts = []
        for number, a in enumerate(a for a in self.additions if a.kind == "enlarge" and a.page not in removed):
            made = path.with_name(f"zoom{number}.pdf")
            with _named(NAMES["enlarge"], a.page):
                pictures, page = tools.enlarge(path, made, a.page, tools.place_of(a.options), a.options)
            path.write_bytes(made.read_bytes())
            made.unlink()
            if pictures:
                cuts.append((pictures, page))
        return cuts

    def _arrange(self, path: Path, order: list[int], count: int) -> None:
        blanks, files = ([a for a in self.additions if a.kind == kind] for kind in ("blank", "append"))
        with pymupdf.open(path) as doc:
            order = [*order, *range(count, len(doc))]         # enlarged pages just made
            for position, number in enumerate(order):
                self.new_number.setdefault(number, position)
            if order == list(range(len(doc))) and not blanks and not files:
                return
            if order != list(range(len(doc))):
                arrange_pages(doc, order)
            places = sorted((max((k for k, n in enumerate(order) if n <= a.page and n < count), default=0) if a.page not in order else self.new_number[a.page] for a in blanks), reverse=True)
            for place in places:
                doc.new_page(place + 1, width=doc[place].rect.width, height=doc[place].rect.height)
                self.new_number = {n: at + (at > place) for n, at in self.new_number.items()}
            for a in files:
                with pymupdf.open(stream=a.file or b"", filetype="pdf") as other:
                    doc.insert_pdf(other)
            content = doc.tobytes(garbage=3, deflate=True)
        path.write_bytes(content)

    # -- second step ------------------------------------------------------------

    def on_every_page(self, source: Path, target: Path) -> None:
        with pymupdf.open(source) as doc:
            for a in self.everywhere:
                first = self.new_number[min((n for n in self.new_number if n >= a.page), default=max(self.new_number))]
                with _named(NAMES[a.kind], a.page):
                    DOCUMENT_TOOLS[a.kind](doc, first, (0, 0, 0, 0), a.options)
            doc.save(target, garbage=3, deflate=True)


def _onward(jumps: dict, gone: set[int], page: int, box: Box, to: int) -> int | None:
    """Where an arrow leads when the pages in between are removed."""
    passed = set()
    while to in gone:
        passed.add(to)
        ahead = [target for b, target, _ in jumps.get(to, ()) if iou(b, box) > SAME_SPOT]
        if not ahead or ahead[0] in passed:
            return None
        to = ahead[0]
    return to if to != page else None

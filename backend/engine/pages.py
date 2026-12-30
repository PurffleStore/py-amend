"""Putting the pages of a document in another order, with real copies of pages that are wanted more than once."""
import pymupdf

from engine.forms import FormWriter, inherited

INHERITABLE = ("Resources", "MediaBox", "CropBox", "Rotate")


def arrange_pages(doc: pymupdf.Document, order: list[int]) -> None:
    """Listing one page object twice makes a file that strict readers refuse, so every repeat gets a page of its own."""
    placed, wanted = set(), []
    for number in order:
        wanted.append(_copy_page(doc, number) if number in placed else number)
        placed.add(number)
    doc.select(wanted)


def _copy_page(doc: pymupdf.Document, number: int) -> int:
    """Adds a copy at the end and returns its number. Its fields share what is typed with the original's."""
    original = doc[number].xref
    for key in INHERITABLE:                                   # the copy may end up in another group of pages
        kind, value = inherited(doc, original, key)
        if kind != "null":
            doc.xref_set_key(original, key, value)
    doc.fullcopy_page(number)
    copy = len(doc) - 1
    pairs = list(zip(_widgets(doc[number]), _widgets(doc[copy]), strict=True))
    if pairs:
        forms = FormWriter(doc, None)
        for source, new in pairs:
            forms.share(source, new, doc[copy].xref)
    return copy


def _widgets(page: pymupdf.Page) -> list[int]:
    return [xref for xref, kind, _ in page.annot_xrefs() if kind == pymupdf.PDF_ANNOT_WIDGET]

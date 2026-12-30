"""Training instructions in plain words: what the program can act on, and how that changes a learned model.

Instructions only steer what was learned from the samples. Sentences that nothing here can act on are returned to the
user as such, so that nobody believes they had an effect.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

MAX_INSTRUCTIONS = 2000
MAX_PADDING = 72.0           # points
MORE_SPACE = 12.0            # for "some space" without a number
ARROW_SIZE = 56.0
ARROW_EDGE = 36.0

SENTENCE_END = re.compile(r"(?<=[.!?;])\s+|\n+")
NOT = r"(?:no|not|don['’]?t|never|without|skip|ignore|avoid|leave out|stop)"
NEGATED = re.compile(rf"\b{NOT}\b", re.I)
SPACE = r"(?:margin|padding|space|spacing|gap|room|border)"
SPACE_NUMBER = re.compile(rf"(\d{{1,3}}(?:\.\d+)?)\s*(?:pt|points?|px|pixels?)?\s*(?:of\s+)?(?:\w+\s+)?{SPACE}\b|\b{SPACE}\s*(?:of|=|:)?\s*(\d{{1,3}}(?:\.\d+)?)", re.I)
SOME_SPACE = re.compile(rf"\b(?:more|extra|some|little|bit of)\s+(?:\w+\s+)?{SPACE}\b|\bbreathing room\b", re.I)
ARROWS = re.compile(r"\b(?:arrows?|next (?:and|or|/) prev\w*|prev\w* (?:and|or|/) next|next button|previous button)\b", re.I)
ONE_SAMPLE = re.compile(r"\b(?:one|single|1|this)\s+(?:sample|example|pdf|pair)\b|\blearn (?:all|every)\w*\b|\b(?:all|every) (?:the )?(?:patterns?|changes?)\b", re.I)
MARKS = r"(?:marks?|marked|pen|red|drawn|draw|loops?|circled?|outlined?)"
ONLY_MARKED = re.compile(rf"\b(?:only|just)\b.*\b{MARKS}\b|\b{MARKS}\b.*\bonly\b|\b{NOT}\b.*\b(?:unmarked|not marked|without marks?)\b", re.I)
IGNORE_MARKS = re.compile(rf"\bignore\b.*\b{MARKS}\b|\b(?:even|also)\b.*\b(?:unmarked|without marks?|not marked)\b|\b(?:every|all|whole) pages?\b.*\b(?:automatically|enlarge|zoom|divide)", re.I)

BUTTONS = re.compile(r"\b(?:buttons?|clickable areas?)\b", re.I)
SIZES = re.compile(r"\b(?:siz\w*|widths?|wide|dimensions?)\b", re.I)
EVEN = re.compile(r"\b(?:equal\w*|same(?! pages?\b)|consisten\w*|uniform\w*|identical\w*)\b", re.I)
ON_ONE_PAGE = re.compile(r"\b(?:same|each|every|per|one|single|a|that) page\b|\bpages? \d", re.I)
ON_ALL_PAGES = re.compile(r"\b(?:across|between|throughout|different pages|(?:all|other) (?:the )?pages|page to page|(?:whole|entire) (?:pdf|document))\b", re.I)

CONTENT = re.compile(r"\bcontents?\b|\b(?:enlarged|zoom(?:ed)?) (?:pages?|areas?|views?|parts?|levels?)\b", re.I)
OTHER_WORK = re.compile(r"\b(?:remov|delet|eras|highlight|replac|chang|add|writ)\w*\b", re.I)
FITS_IN = re.compile(r"\b(?:must|should|stays?|remains?|keep|kept|fits?|ensur\w+)\b.*\b(?:within|inside|in the middle|completely visible)\b|\bfits? (?:on|in)\b", re.I)
NOT_BEYOND = re.compile(rf"\b{NOT}\b.*\b(?:outside|beyond|clip\w*|overflow\w*|cut|exceed\w*|crop\w*)\b", re.I)
SPACES = r"(?:spac(?:es?|ing)|margins?|padding|borders?)"
BALANCED = re.compile(rf"\b(?:balanced|equal|even|same|symmetric\w*|consistent)\b(?:\s+\w+)?\s+{SPACES}\b|\b{SPACES}\b.*\b(?:balanced|equal|even|symmetric\w*|the same)\b|\bcent(?:er|re)(?:ed|d)?\b", re.I)
LARGEST = re.compile(r"\bas (?:large|big|much|far) as possible\b|\bmaximi[sz]e\w*\b|\blargest possible\b", re.I)
MAY_VARY = re.compile(rf"\b(?:zoom levels?|{SPACES})\b.*\b(?:may|can|could|might)\b.*\b(?:vary|differ|be different)\b|\b{NOT} (?:force|require|need|use)\b.*\bsame (?:zoom|{SPACES})", re.I)
ALIKE = re.compile(r"\bapply (?:this|these|that|it)\b.*\b(?:all|every|each) (?:enlarged|zoom(?:ed)?) pages?\b", re.I)
BOLD = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
HEADING = re.compile(r"^\s*(?:#+\s|(\*\*|__)).*\b(?:requirements?|instructions?|guidelines?|rules?|notes?|specifications?)\W*$", re.I)

TEXT_STYLE = ("font", "size", "bold", "italic", "color", "emphasis", "line_spacing", "align")
# What a sentence such as "no text boxes" or "do not change colours" can switch off: words, how to say it, and which rules it means.
TASKS = {
    "fields": (r"text ?(?:boxes|box|fields?)|form fields?|fields|check ?box(?:es)?", "add or change text boxes",
               lambda r: r["type"] == "fields" or r["kind"] == "field" or _adds(r, "field")),
    "marks": (r"highlight\w*|underlin\w*|strike ?outs?", "highlight or underline text", lambda r: r["type"] == "mark" or _adds(r, "annotation")),
    "zoom": (r"zoom\w*|enlarg\w*|bigger pages?", "make enlarged pages", lambda r: r["type"] in ("derive", "button")),
    "canvas": (r"page size|larger pages?|canvas", "change the page size", lambda r: r["type"] == "canvas" or r["property"] in ("page_width", "page_height")),
    "colors": (r"colou?rs?", "change colours", lambda r: r["type"] == "property" and r["property"] in ("color", "fill", "stroke", "background")),
    "sizes": (r"(?:font|text) sizes?", "change text sizes", lambda r: r["type"] == "property" and r["property"] == "size"),
    "fonts": (r"fonts?(?! sizes?)|typeface", "change fonts", lambda r: r["type"] == "property" and r["property"] == "font"),
    "styles": (r"text styles?|styling|formatting|headings?|titles?", "restyle text", lambda r: r["type"] == "property" and r["kind"] == "text" and r["property"] in TEXT_STYLE),
    "pictures": (r"pictures?|images?|photos?", "add or change pictures", lambda r: r["kind"] == "image" or _adds(r, "image")),
    "shapes": (r"shapes?|frames?|boxes|lines?", "add or change shapes", lambda r: r["kind"] == "shape" or _adds(r, "shape")),
    "links": (r"links?", "add or change links", lambda r: r["kind"] == "link" or _adds(r, "link")),
    "pages": (r"(?:add|extra|new|cover) pages?", "add pages", lambda r: r["type"] == "page"),
}
HINT = ("I can act on: space around enlarged areas (“leave 10 pt of space”), equal button sizes within each page, enlarged content as large as possible with balanced margins, arrows between enlarged pages, enlarging only marked areas, trusting one sample, "
        "and leaving something out (“no text boxes”, “do not change colours”).")


@dataclass
class Guidance:
    padding: float = 0.0
    arrows: bool | None = None
    even_buttons: bool = False                                # buttons of one page get the same size
    even_pages: list[int] | None = None                       # only on these pages, from 0; None: on all
    trust: bool = False
    zoom_from: str | None = None                              # "marks" | "pages"
    balanced: bool = False                                    # enlarged content in the middle of its page, as large as possible
    balanced_pages: list[int] | None = None                   # only from these pages, from 0; None: from all
    is_about_layout: bool = False                             # the sentences are about buttons or enlarged content and were understood
    skip: list[str] = field(default_factory=list)
    understood: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)          # sentences without effect


def _adds(rule: dict, kind: str) -> bool:
    return rule["type"] == "insert" and any(p["kind"] == kind for p in rule["parts"])


def without_markup(text: str) -> str:
    """Text copied from a formatted document: no list numbers, no asterisks around bold words, and no headings that only announce a list."""
    return "\n".join(re.sub(r"^\s*(?:#+|[-–•*▪]|\d{1,2}[.)])\s+", "", BOLD.sub(r"\2", line)) for line in text.splitlines() if not HEADING.match(line))


def read_guidance(text: str | None) -> Guidance:
    result = Guidance()
    for sentence in (s.strip() for s in SENTENCE_END.split(without_markup((text or "").strip()[:MAX_INSTRUCTIONS]))):
        announces_list = sentence.endswith(":") and len(sentence.split()) < 5
        if sentence and not announces_list and not _read_sentence(sentence, result):
            result.ignored.append(sentence)
    result.understood = list(dict.fromkeys(result.understood))
    return result


def _read_sentence(sentence: str, result: Guidance) -> bool:
    before = len(result.understood)
    say = result.understood.append
    is_negated = bool(NEGATED.search(sentence))
    if BUTTONS.search(sentence) and SIZES.search(sentence) and EVEN.search(sentence):
        is_on_one_page = bool(ON_ONE_PAGE.search(sentence))
        if is_negated and (is_on_one_page or not ON_ALL_PAGES.search(sentence)) or not is_negated and not is_on_one_page and ON_ALL_PAGES.search(sentence):
            return False                                      # different sizes on one page, or one size for the whole PDF: not possible
        if is_negated:
            say("Button sizes may differ from page to page.")
        else:
            result.even_buttons = True
            say("Give the buttons on the same page the same width, and also the same height where they stand side by side.")
        result.is_about_layout = True
        return True
    if _is_about_enlarged_content(sentence, is_negated, result):
        number = SPACE_NUMBER.search(sentence)
        if number and not is_negated:
            result.padding = min(MAX_PADDING, float(number[1] or number[2]))
            say(f"Keep {result.padding:g} pt of extra space around every enlarged area.")
        return True
    if IGNORE_MARKS.search(sentence):
        result.zoom_from = "pages"
        say("Divide every page into parts by itself, whether something is marked or not.")
        return True
    if ONLY_MARKED.search(sentence):
        result.zoom_from = "marks"
        say("Enlarge only the areas marked in the PDF; pages without marks stay as they are.")
        return True
    number = SPACE_NUMBER.search(sentence)
    space = number or SOME_SPACE.search(sentence)
    if space and not NEGATED.search(sentence[:space.start()]):
        result.padding = min(MAX_PADDING, float(number[1] or number[2]) if number else MORE_SPACE)
        say(f"Keep {result.padding:g} pt of extra space around every enlarged area.")
        return True
    if ARROWS.search(sentence):
        result.arrows = not is_negated
        say("Put previous and next arrows on enlarged pages that come from the same page." if result.arrows else "Put no previous and next arrows on enlarged pages.")
        return True
    if is_negated:
        for key, (words, label, _) in TASKS.items():
            if re.search(rf"\b{NOT}\b[^,;]*?\b(?:{words})\b", sentence, re.I) and key not in result.skip and not _is_covered(key, result.skip):
                result.skip.append(key)
                say(f"Do not {label}.")
    elif ONE_SAMPLE.search(sentence):
        result.trust = True
        say("Apply every pattern found, also those seen only once.")
    return len(result.understood) > before


def _is_about_enlarged_content(sentence: str, is_negated: bool, result: Guidance) -> bool:
    if ALIKE.search(sentence) and not is_negated:
        result.understood.append("Treat all enlarged pages alike.")
    elif MAY_VARY.search(sentence) and not BALANCED.search(MAY_VARY.sub("", sentence)):
        result.understood.append("Zoom level and spacing may differ from one enlarged page to the next.")
    elif CONTENT.search(sentence) and not OTHER_WORK.search(sentence) and (NOT_BEYOND.search(sentence) and not SPACE_NUMBER.search(sentence) and not SOME_SPACE.search(sentence) or not is_negated and (FITS_IN.search(sentence) or BALANCED.search(sentence) or LARGEST.search(sentence))):
        result.balanced = True
        result.understood.append("Show every enlarged part as large as possible in the middle of its page: the same space left and right, the same above and below, nothing cut off or under a button.")
    else:
        return False
    result.is_about_layout = True
    return True


def _is_covered(key: str, skip: list[str]) -> bool:
    """"No text boxes" is not also about boxes, nor "no font sizes" about fonts."""
    return (key == "shapes" and "fields" in skip) or (key in ("fonts", "styles") and bool({"sizes", "colors", "fonts"} & set(skip)))


def apply_guidance(model: dict, guidance: Guidance, assets: Path) -> None:
    """Changes the learned rules in place."""
    rules = model["rules"]
    derive = next((r for r in rules if r["type"] == "derive"), None)
    if guidance.trust:
        for rule in rules:
            rule["enabled"] = True
    if guidance.padding and derive:
        derive["padding"] = guidance.padding
        derive["what"] += f"; with {guidance.padding:g} pt of extra space around it"
    if guidance.even_buttons and derive:
        derive["even_buttons"], derive["even_pages"] = True, guidance.even_pages
        derive["what"] += "; buttons of one page get the same size"
    if guidance.balanced and derive:
        derive["balanced"], derive["balanced_pages"] = True, guidance.balanced_pages
        derive["what"] += "; as large as possible in the middle of the page"
    if guidance.arrows is not None and derive:
        _set_arrows(rules, derive, guidance.arrows, assets)
    for key in guidance.skip:
        for rule in rules:
            if TASKS[key][2](rule):
                rule["enabled"], rule["note"] = False, "Switched off by your instructions."


def _set_arrows(rules: list[dict], derive: dict, wanted: bool, assets: Path) -> None:
    known = {r["leads"]: r for r in rules if r["type"] == "button" and r["leads"] in ("next", "previous")}
    if not wanted:
        for rule in known.values():
            rule["enabled"], rule["note"] = False, "Switched off by your instructions."
        return
    close = next((r for r in rules if r["type"] == "button" and r["leads"] == "source"), derive)
    width, height = derive["size"]
    for leads in ("previous", "next"):
        what = f"add a button (to the {leads} part) whenever the same page has one"
        if leads in known:
            known[leads] |= {"when": leads, "enabled": True, "what": what, "note": "Widened by your instructions."}
            continue
        left = ARROW_EDGE if leads == "previous" else width - ARROW_EDGE - ARROW_SIZE
        rules.append({"id": f"arrow_{leads}", "type": "button", "role": None, "kind": "page", "property": "present", "alternatives": [], "slots": [], "warning": "", "enabled": True,
                      "where": "Pages made from a part", "what": what, "note": "Added by your instructions.", "when": leads, "leads": leads, "asset": _draw_arrow(leads, assets),
                      "box": [left, (height - ARROW_SIZE) / 2, left + ARROW_SIZE, (height + ARROW_SIZE) / 2], "button": leads.capitalize() if close.get("button") else None,
                      "looks": close.get("looks") or {}, "confidence": 1.0, "seen": 0, "documents": 0, "evidence": []})


def _draw_arrow(leads: str, assets: Path) -> str:
    name = f"arrow_{leads}.png"
    tip, tail = (22, 36) if leads == "previous" else (34, 20)
    with pymupdf.open() as doc:
        page = doc.new_page(width=ARROW_SIZE, height=ARROW_SIZE)
        middle = ARROW_SIZE / 2
        page.draw_circle((middle, middle), middle - 2, color=(0.7, 0.7, 0.7), fill=(0.93, 0.93, 0.93))
        page.draw_polyline([(tail, 16), (tip, middle), (tail, ARROW_SIZE - 16)], color=(0.25, 0.25, 0.25), width=4)
        page.get_pixmap(dpi=216, alpha=True).save(assets / name)
    return name

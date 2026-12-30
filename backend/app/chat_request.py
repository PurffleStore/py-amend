"""A chat message as one structured request. Words come first; only what they cannot settle goes to the local AI."""
import re
from typing import Literal

from pydantic import BaseModel, Field

Action = Literal["change", "remove", "replace_text", "write_text", "add_text_boxes", "enlarge", "highlight", "link", "open_page", "page_numbers", "watermark",
                 "delete_page", "move_page", "rotate_page", "blank_page", "set_title", "undo", "count", "show_text", "find_text", "question", "unknown"]
Kind = Literal["title", "heading", "subtitle", "text", "button", "text box", "picture", "shape", "highlight", "link"]


class ChatRequest(BaseModel):
    action: Action
    kind: Kind | None = None
    which: int | None = Field(None, ge=-1, le=500)            # 1 = first, -1 = last
    every: bool = False
    whole: bool = False                                       # in the whole PDF, not on one page
    page: int | None = Field(None, ge=-1, le=5000)            # as the user counts, -1 = last
    text: str | None = Field(None, max_length=500)            # printed text the request is about
    new_text: str | None = Field(None, max_length=1000)
    color: str | None = Field(None, max_length=30)
    text_color: bool = False
    font_size: float | None = Field(None, ge=1, le=500)
    percent: float | None = Field(None, ge=-90, le=400)       # bigger or smaller
    bold: bool | None = None
    italic: bool | None = None
    align: Literal["left", "center", "right"] | None = None
    direction: Literal["left", "right", "up", "down"] | None = None
    distance: float | None = Field(None, ge=0, le=2000)       # points
    target_page: int | None = Field(None, ge=-1, le=5000)
    position: Literal["top", "middle", "bottom"] | None = None


COLORS = {"red": "#e02020", "green": "#1e8e3e", "blue": "#1a56db", "yellow": "#ffff00", "orange": "#ff8c00", "purple": "#7b2cbf", "violet": "#7b2cbf", "pink": "#ff69b4",
          "brown": "#8b5a2b", "black": "#000000", "white": "#ffffff", "grey": "#808080", "gray": "#808080", "turquoise": "#40e0d0", "navy": "#0b2545", "gold": "#d4a017",
          "magenta": "#d6006c", "röd": "#e02020", "grön": "#1e8e3e", "blå": "#1a56db", "gul": "#ffff00", "svart": "#000000", "vit": "#ffffff"}
SHADES = {"light": 0.6, "dark": -0.35}
KINDS: list[tuple[Kind, str]] = [("text box", r"text ?boxe?s?|text fields?|form fields?|fields?|input boxe?s?"), ("button", r"buttons?|clickable areas?"),
                                 ("highlight", r"highlights?|highlighting|annotations?|pen marks?"), ("subtitle", r"sub[- ]?titles?|sub[- ]?headings?"), ("title", r"title"), ("heading", r"headings?|headlines?"),
                                 ("picture", r"pictures?|images?|photos?"), ("link", r"links?"), ("shape", r"shapes?|lines?|frames?|boxe?s?|rectangles?"),
                                 ("text", r"texts?|paragraphs?|words?|sentences?")]
ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "last": -1}
ORDINAL = "|".join(ORDINALS)
REMOVE = r"(?:remove|delete|erase|clear|get rid of|take away|take out)"
CHANGE = r"(?:change|make|set|turn|colou?r|resize|increase|decrease|reduce|enlarge|shrink|move|shift|align|put|give)"
STYLE_WORDS = re.compile(r"\b(?:colou?rs?|bold|italics?|size|font|space|spacing|margin|background|border)\b", re.I)
WHOLE = re.compile(r"\b(?:(?:whole|entire|complete) (?:pdf|document|file)|(?:all|every|each) pages?|everywhere|in total|(?:in|from) the (?:pdf|document|file))\b")
SEVERAL = re.compile(rf"(?:\band\b|\bthen\b|,|;)\s+(?:then |also )*(?:{REMOVE}|{CHANGE}|add|insert|create|write|type|highlight|link|rotate|replace)\b")
BESIDE_KINDS = ("title", "heading", "subtitle")              # texts a text box can be put beside
SMALL_STEP, STEP, BIG_STEP = 10.0, 25.0, 70.0                # points
DEFAULT_GROWTH = 20.0                                        # per cent
POLITE = re.compile(r"^(?:please|kindly|hey|hi|hello|ok(?:ay)?|now|and|also|then|can you|could you|would you|will you|i want (?:you )?to|i want|i need (?:you )?to|i would like (?:you )?to)\b[\s,]*", re.I)
QUOTED = re.compile(r"\"([^\"]+)\"|(?<!\w)'([^']+)'(?!\w)")
HOLE = "\x00"


def hex_of(color: str | None) -> str | None:
    """'#1a2b3c' for a colour name, a shade of it ("light blue") or a hex code; None when it is not known."""
    if not color:
        return None
    words = color.lower().strip()
    if re.fullmatch(r"#[0-9a-f]{6}", words):
        return words
    shade, _, name = words.rpartition(" ")
    if name not in COLORS:
        return None
    value, mix = COLORS[name], SHADES.get(shade, 0.0)
    channels = [int(value[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(c + (255 - c) * mix if mix > 0 else c * (1 + mix)):02x}" for c in channels)


def asks_for_several(message: str) -> bool:
    """Two requests in one message: carrying out only the first would be a silent mistake."""
    return bool(SEVERAL.search(QUOTED.sub(HOLE, message.replace("“", '"').replace("”", '"')).lower()))


def by_words(message: str) -> ChatRequest | None:
    """The request, when its wording leaves no doubt; otherwise None."""
    text = message.strip().replace("“", '"').replace("”", '"').replace("„", '"').replace("‘", "'").replace("’", "'")
    while (shorter := POLITE.sub("", text)) != text:
        text = shorter
    quotes = [a or b for a, b in QUOTED.findall(text)]
    plain = re.sub(r"\s+", " ", QUOTED.sub(HOLE, text)).lower().strip(" .!")
    if not plain:
        return None
    for read in (_question, _whole_page, _on_text, _add, _remove, _change):
        found = read(plain, quotes, text)
        if found:
            return found
    return None


def _page(plain: str) -> int | None:
    if found := re.search(r"\bpage (?:number |no\.? )?(\d{1,4})\b", plain):
        return int(found[1])
    if found := re.search(r"\b(first|second|third|last) page\b", plain):
        return ORDINALS[found[1]]
    return None


def _where(plain: str) -> dict:
    """Which elements a request is about."""
    without_page = re.sub(r"\b(?:on|in|from|of|at)? ?(?:the )?(?:(?:first|second|third|last|this) page|page (?:number |no\.? )?\d+)\b", " ", plain)
    result: dict = {"page": _page(plain), "every": bool(re.search(r"\b(?:all|every|each|both)\b", without_page)), "whole": bool(WHOLE.search(plain))}
    result["every"] |= result["whole"]
    for kind, words in KINDS:
        if found := re.search(rf"\b(?:{words})\b", without_page):
            result["kind"] = kind
            number = re.search(rf"\b({ORDINAL}|\d+(?:st|nd|rd|th))\b(?: \w+)? (?:{words})\b", without_page) or re.search(rf"\b(?:{words}) (?:number |no\.? )?(\d+)\b", without_page)
            if number:
                result["which"] = ORDINALS.get(number[1]) or int(re.sub(r"\D", "", number[1]))
            elif found[0].endswith("s") and kind not in ("title",) and re.search(rf"\bthe (?:{words})\b|{REMOVE} (?:{words})\b", without_page):
                result["every"] = True
            break
    return result


def _question(plain: str, quotes: list[str], text: str) -> ChatRequest | None:
    if re.fullmatch(r"(?:undo|undo (?:that|this|it|the last (?:change|step))|go back|revert(?: that| it)?|ångra)", plain):
        return ChatRequest(action="undo")
    if re.match(r"how many\b", plain):
        about = _where(plain)
        if "kind" in about or re.match(r"how many pages\b", plain):
            return ChatRequest(action="count", kind=about.get("kind"), page=about["page"], whole=about["whole"])
        return ChatRequest(action="question", new_text=text)
    if re.match(r"(?:extract|show|give|read|copy)\b.*\btext (?:of|on|from|in)\b.*\bpage", plain):
        return ChatRequest(action="show_text", page=_page(plain))
    if quotes and re.match(r"(?:(?:on )?(?:which|what) pages?|where|find|search)\b", plain):
        return ChatRequest(action="find_text", text=quotes[0])
    if found := re.match(r"(?:which|what) pages? (?:has|have|contains?|mentions?) (?:the (?:word|text) )?(.+?)\??$", plain):
        return ChatRequest(action="find_text", text=found[1])
    if re.match(r"(?:what|who|why|when|where|which|how|is|are|does|do|summari[sz]e|explain)\b", plain) and HOLE not in plain:
        return ChatRequest(action="question", new_text=text, page=_page(plain))
    return None


def _whole_page(plain: str, quotes: list[str], text: str) -> ChatRequest | None:
    the_page = r"(?:the |this |current )?(?:(?:first|second|third|last|current) )?page(?: (?:number |no\.? )?\d+)?"
    if re.fullmatch(rf"{REMOVE} {the_page}", plain):
        return ChatRequest(action="delete_page", page=_page(plain))
    if re.match(rf"rotate {the_page}\b", plain):
        turn = re.search(r"\b(90|180|270)\b(?! ?pages)", re.sub(r"page (?:number )?\d+", "", plain))
        angle = int(turn[1]) if turn else 90
        return ChatRequest(action="rotate_page", page=_page(plain), distance=360 - angle if re.search(r"\b(?:left|counter)", plain) else angle)
    if found := re.match(rf"(?:move|put) {the_page} (?:to|as|before|after)\b(.*)", plain):
        source, rest = plain[:found.start(1)], found[1]
        number = re.search(r"\d+", rest)
        target = 1 if re.search(r"\b(?:beginning|start|front|first)\b", rest) else -1 if re.search(r"\b(?:end|last)\b", rest) else int(number[0]) if number else None
        if target is None:
            return None
        at = _page(source)
        if number and source.endswith("before") and at and at < target:
            target -= 1
        elif number and source.endswith("after") and not (at and at < target):
            target += 1
        return ChatRequest(action="move_page", page=at, target_page=target)
    if re.search(r"\b(?:blank|empty) page\b", plain) and re.match(r"(?:add|insert|put|create)\b", plain):
        return ChatRequest(action="blank_page", page=_page(plain))
    if re.match(r"(?:add|insert|put|write|show)\b.*\bpage numbers?\b(?! ?\d)", plain):
        return ChatRequest(action="page_numbers", color=_color(plain))
    if "watermark" in plain and re.match(r"(?:add|insert|put|create|make)\b", plain):
        words = quotes[0] if quotes else (found[1] if (found := re.search(r"\bwatermark (?:saying|with the text|with|that says|text)? ?(.+)$", text.strip(" .!"), re.I)) else None)
        return ChatRequest(action="watermark", new_text=words, color=_color(plain))
    if found := re.match(r"set the (?:pdf|document|file)(?:'s)? title to (.+)$", text.strip(" ."), re.I):
        return ChatRequest(action="set_title", new_text=found[1].strip("\"' "))
    return None


def _on_text(plain: str, quotes: list[str], text: str) -> ChatRequest | None:
    page = _page(plain)
    if found := re.match(rf"(?:link|connect)\b.*{HOLE}.*\bto page (\d+)", plain):
        return ChatRequest(action="link", text=quotes[0], target_page=int(found[1]), page=page if page != int(found[1]) else None)
    if found := re.search(r"\b(?:open|opens|go to|lead to|leads to|jump to)\b (?:the )?page (?:number )?(\d+)", plain):
        about = _where(plain[:found.start()])
        if quotes:
            return ChatRequest(action="link", text=quotes[0], target_page=int(found[1]), page=about["page"])
        return ChatRequest(action="open_page", target_page=int(found[1]), **{"kind": "button"} | about)
    if quotes and re.match(r"(?:highlight|mark)\b", plain):
        return ChatRequest(action="highlight", text=quotes[0], page=page, color=_color(plain), every=bool(re.search(r"\b(?:all|every)\b", plain)))
    if found := re.match(r"highlight (?:the )?(?:words? |text )?(.+?)(?: in \w+(?: \w+)?)?$", plain):
        about = _where(plain[len("highlight"):])
        if "kind" not in about or found[1].split()[0] not in ("title", "heading", "headings", "first", "second", "last", "text"):
            words = re.sub(r"\s+(?:on|in) (?:the )?(?:\w+ )?page(?: \d+)?$", "", found[1])
            return ChatRequest(action="highlight", text=words, page=page, color=_color(plain[found.end(1):]))
        return ChatRequest(action="highlight", color=_color(plain), **about)
    if len(quotes) == 2 and re.match(rf"(?:change|replace|correct|rename)\b.*{HOLE}.*\b(?:to|with|by|into)\b.*{HOLE}", plain):
        return ChatRequest(action="replace_text", text=quotes[0], new_text=quotes[1], page=page, every=bool(re.search(r"\b(?:all|every|everywhere)\b", plain)))
    if len(quotes) == 1 and re.match(rf"(?:change|replace|set|make)\b.*\btitle\b.* (?:to|with) {HOLE}", plain) and not _style(plain):
        return ChatRequest(action="replace_text", kind="title", new_text=quotes[0], page=page)
    if quotes and re.match(rf"(?:write|type|add|insert|put)\b(?: the)?(?: text| words?)? {HOLE}", plain):
        place = re.search(r"\b(top|middle|center|centre|bottom)\b", plain)
        return ChatRequest(action="write_text", new_text=quotes[0], page=page, position={"center": "middle", "centre": "middle"}.get(place[1], place[1]) if place else None, color=_color(plain))
    # "change Erik to Moa": both sides are plain words, not something like "change the title to blue"
    if not quotes and (found := re.match(r"(?:change|replace) (?:the (?:word|text|name) )?(\S+(?: \S+){0,3}) (?:to|with|by) (\S+(?: \S+){0,5}?)(?: on page \d+)?[.!]?$", text.strip(), re.I)):
        left, right = found[1], found[2]
        if "kind" not in _where(left.lower()) and not re.search(r"\b(?:colou?r|size|font|it|this|that|page|everything)\b", left, re.I) and not hex_of(right):
            return ChatRequest(action="replace_text", text=left, new_text=right, page=page)
    return None


def _add(plain: str, quotes: list[str], text: str) -> ChatRequest | None:
    if re.match(r"(?:add|put|create|insert|place|make)\b.*\b(?:text ?box(?:es)?|text fields?|fields?)\b", plain) and re.search(r"\b(?:lines?|answers?)\b", plain):
        return ChatRequest(action="add_text_boxes", page=_page(plain), whole=bool(WHOLE.search(plain)))
    beside = re.match(r"(?:add|put|create|insert|place|make|give|draw)\b.*?\b(?:text ?box(?:es)?|(?:text |input |form )?fields?)\b(.*)", plain)
    if beside and not re.search(r"\b(?:check|tick)", plain):
        about = _where(beside[1])
        if about.get("kind") in BESIDE_KINDS:                 # "all subtitles" without a page means all of them
            everywhere = about["every"] and about["page"] is None and not re.search(r"\bthis page\b", plain)
            return ChatRequest(action="add_text_boxes", **about | {"whole": about["whole"] or everywhere})
    zoom = re.match(r"(?:zoom(?: in)?(?: on)?|(?:add|put|create|make|insert) (?:a |an )?(?:zoom|enlarg\w+|crop)(?: button| page)?(?: for| on| of| to)?)\b(.*)", plain)
    if zoom:
        return ChatRequest(action="enlarge", text=quotes[0] if quotes else None, **_where(zoom[1]))
    return None


def _remove(plain: str, quotes: list[str], text: str) -> ChatRequest | None:
    if not re.match(rf"{REMOVE}\b", plain):
        return None
    about = _where(plain)
    if off := re.search(r"\b(bold|italics?)\b", plain):       # "remove the bold from the title"
        return ChatRequest(action="change", text=quotes[0] if quotes else None, **about, **{"bold" if off[1] == "bold" else "italic": False})
    if STYLE_WORDS.search(plain):
        return None
    if quotes:
        return ChatRequest(action="remove", text=quotes[0], **{k: about[k] for k in ("page", "every", "whole")})
    if "kind" in about or re.fullmatch(rf"{REMOVE} (?:it|this|that|this one|the selected (?:one|element))", plain):
        return ChatRequest(action="remove", **about)
    return None


def _color(plain: str) -> str | None:
    found = re.search(rf"(?:\b({'|'.join(SHADES)}) )?\b({'|'.join(COLORS)})\b|(#[0-9a-f]{{6}})\b", plain)
    return found and (found[3] or f"{found[1] or ''} {found[2]}".strip())


def _style(plain: str) -> dict:
    result: dict = {}
    if color := _color(plain):
        result |= {"color": color, "text_color": bool(re.search(r"\btext colou?r\b|\bletters?\b", plain))}
    if found := re.search(r"\b(?:size|to|at)\b(?: of)?(?: the)?(?: \w+){0,3}? (\d{1,3}(?:\.\d+)?)(?: ?(?:pt|points?))?$", plain):
        if "size" in plain or "pt" in plain or "point" in plain:
            result["font_size"] = float(found[1])
    share = re.search(r"(\d{1,3}) ?(?:%|per ?cent)", plain)
    slightly = bool(re.search(r"\b(?:slightly|a (?:little|bit)|a little bit)\b", plain))
    if "font_size" not in result:
        size = float(share[1]) if share else DEFAULT_GROWTH / 2 if slightly else DEFAULT_GROWTH
        if re.search(r"\b(?:bigger|larger|increase|enlarge)\b", plain):
            result["percent"] = size
        elif re.search(r"\b(?:smaller|decrease|reduce|shrink)\b", plain):
            result["percent"] = -min(size, 90)
    if re.search(r"\bbold\b", plain):
        result["bold"] = not re.search(r"\b(?:not|un|no longer|remove) ?bold\b", plain)
    if re.search(r"\bitalics?\b", plain):
        result["italic"] = not re.search(r"\b(?:not|no longer) italic", plain)
    if found := re.search(r"\b(?:align\w*(?: \w+){0,3} (left|right|center|centre)|(center|centre)(?:ed)?)\b", plain):
        result["align"] = {"centre": "center"}.get(found[1] or found[2], found[1] or found[2])
    elif re.search(r"\b(?:move|shift|nudge|push)\b", plain) and (found := re.search(r"\b(left|right|up|down)\b", plain)):
        exact = re.search(r"(\d{1,4}(?:\.\d+)?) ?(?:pt|points?|px|pixels?)", plain)
        far = re.search(r"\b(?:a lot|far|much)\b", plain)
        result |= {"direction": found[1], "distance": float(exact[1]) if exact else SMALL_STEP if slightly else BIG_STEP if far else STEP}
    return result


def _change(plain: str, quotes: list[str], text: str) -> ChatRequest | None:
    style = _style(plain)
    if not style or not re.match(rf"{CHANGE}\b", plain):
        return None
    about = _where(re.sub(r"\btext colou?r\b|\b(?:font|text) sizes?\b", " ", plain))
    if quotes:
        about = {k: about[k] for k in ("page", "every", "whole")}
    elif "kind" not in about and not re.search(r"\b(?:it|this|that|selected)\b", plain):
        return None
    return ChatRequest(action="change", text=quotes[0] if quotes else None, **about, **style)

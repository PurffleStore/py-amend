"""Fonts for rewriting text: the PDF's own embedded fonts first, then installed fonts, then the PDF standard fonts."""
import os
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Callable

import pymupdf

from engine.extract import font_family

FONT_DIRS = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts", Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts",
             Path("/usr/share/fonts"), Path("/Library/Fonts"), Path("/System/Library/Fonts")]
SERIF = re.compile(r"times|serif|roman|georgia|garamond|minion|cambria|palatino|book|century|caslon|didot|baskerville", re.I)
MONO = re.compile(r"cour|mono|consol|typewriter|code", re.I)
STANDARD = {"sans": ("helv", "hebo", "heit", "hebi"), "serif": ("tiro", "tibo", "tiit", "tibi"), "mono": ("cour", "cobo", "coit", "cobi")}
# Free fonts with exactly the same letter widths, for computers without the Microsoft fonts (Linux servers).
SAME_WIDTHS = {"arial": "liberationsans", "timesnewroman": "liberationserif", "couriernew": "liberationmono", "calibri": "carlito", "cambria": "caladea"}
STANDARD_FAMILIES = {"helvetica": "sans", "times": "serif", "timesnewroman": "serif", "courier": "mono"}


@dataclass
class FontHandle:
    name: str                               # resource name used in the page
    register: Callable[[pymupdf.Page], str]
    encode: Callable[[str], str | None]     # text -> hex string, None when a character is missing
    measure: Callable[[str], float]         # width at 1 pt
    substituted_for: str = ""


def _normal(family: str) -> str:
    return re.sub(r"[^a-z0-9]", "", family.lower())


@lru_cache(maxsize=1)
def installed_fonts() -> dict[tuple[str, bool, bool], str]:
    """(family, bold, italic) -> font file, read from the name tables of the installed fonts."""
    from fontTools.ttLib import TTFont, TTLibError
    result: dict[tuple[str, bool, bool], str] = {}
    own = os.environ.get("PATTERN_FONTS")          # for a server without the Microsoft fonts: whoever has a licence can put them there
    for folder in [Path(own), *FONT_DIRS] if own else FONT_DIRS:
        if not str(folder) or not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            if path.suffix.lower() not in (".ttf", ".otf"):
                continue
            try:
                with TTFont(path, lazy=True) as font:
                    names = font["name"]
                    style = (names.getDebugName(2) or "").lower()
                    family = names.getDebugName(1) or ""
            except (TTLibError, KeyError, OSError, AssertionError):
                continue            # an unreadable font file is simply not offered
            result.setdefault((_normal(family), "bold" in style, "italic" in style or "oblique" in style), str(path))
    return result


class FontBook:
    def __init__(self, doc: pymupdf.Document):
        self.doc = doc
        self.substitutions: set[str] = set()
        self._handles: dict = {}
        self._own: list[tuple[str, FontHandle]] = []
        seen = set()
        for page in doc:
            for xref, ext, kind, basefont, _, encoding, *_ in page.get_fonts(full=True):
                if xref in seen or kind == "Type3":
                    continue
                seen.add(xref)
                handle = self._own_font(xref, ext, kind, basefont, encoding)
                if handle:
                    self._own.append((basefont.split("+", 1)[-1], handle))

    def resolve(self, basefont: str | None, style: dict, text: str, same_face: bool) -> FontHandle:
        key = (basefont if same_face else None, style["font"], style["bold"], style["italic"], text)
        if key not in self._handles:
            self._handles[key] = self._resolve(basefont, style, text, same_face)
        handle = self._handles[key]
        if handle.substituted_for:
            self.substitutions.add(handle.substituted_for)
        return handle

    def _resolve(self, basefont, style, text, same_face) -> FontHandle:
        if same_face and basefont:
            for name, handle in self._own:
                if name == basefont.split("+", 1)[-1] and handle.encode(text) is not None:
                    return handle
        wanted = (_normal(style["font"]), bool(style["bold"]), bool(style["italic"]))
        for name, handle in self._own:
            low = name.lower()
            face = (_normal(font_family(name)), any(k in low for k in ("bold", "black", "heavy")), "italic" in low or "oblique" in low)
            if face == wanted and handle.encode(text) is not None:
                return handle
        group = STANDARD_FAMILIES.get(wanted[0])
        if group:
            handle = self._standard(group, *wanted[1:])
            if handle.encode(text) is not None:
                return handle
        fonts = installed_fonts()
        path = fonts.get(wanted)
        if path and (handle := self._installed(path)).encode(text) is not None:
            return handle
        group = "mono" if MONO.search(style["font"]) else "serif" if SERIF.search(style["font"]) else "sans"
        note = f"{style['font']}{' bold' if style['bold'] else ''}{' italic' if style['italic'] else ''}"
        twin = None if path else fonts.get((SAME_WIDTHS.get(wanted[0], ""), *wanted[1:]))
        if twin and (handle := self._installed(twin)).encode(text) is not None:
            return replace(handle, substituted_for=note)
        handle = self._standard(group, *wanted[1:])
        if handle.encode(text) is None:
            family = {"sans": "arial", "serif": "timesnewroman", "mono": "couriernew"}[group]
            path = fonts.get((family, *wanted[1:])) or fonts.get((SAME_WIDTHS[family], *wanted[1:]))
            handle = self._installed(path) if path else handle
        return FontHandle(handle.name, handle.register, lambda t, h=handle: h.encode(t) or h.encode("".join(c if h.encode(c) else "?" for c in t)),
                          handle.measure, note)

    @lru_cache(maxsize=None)
    def _standard(self, group: str, bold: bool, italic: bool) -> FontHandle:
        code = STANDARD[group][bold + 2 * italic]
        font = pymupdf.Font(code)

        def encode(text: str) -> str | None:
            try:
                return text.encode("cp1252").hex()
            except UnicodeEncodeError:
                return None

        name = f"LS{code}"
        return FontHandle(name, lambda page: (page.insert_font(fontname=code), code)[1], encode, lambda t: font.text_length(t, 1))

    @lru_cache(maxsize=None)
    def _installed(self, path: str) -> FontHandle:
        font = pymupdf.Font(fontfile=path)
        name = "LF" + re.sub(r"\W", "", Path(path).stem)

        def encode(text: str) -> str | None:
            glyphs = [font.has_glyph(ord(c)) for c in text]
            return "".join(f"{g:04x}" for g in glyphs) if all(glyphs) else None

        return FontHandle(name, lambda page: (page.insert_font(fontname=name, fontfile=path), name)[1], encode, lambda t: font.text_length(t, 1))

    def _own_font(self, xref: int, ext: str, kind: str, basefont: str, encoding: str) -> FontHandle | None:
        """The document's own font: its ToUnicode table read backwards says which code draws which character."""
        codes = self._codes(xref, kind, encoding)
        widths = self._widths(xref, kind, basefont, ext)
        if not codes or widths is None:
            return None
        name = f"LO{xref}"

        def encode(text: str) -> str | None:
            parts = [codes.get(c) for c in text]
            return None if None in parts else "".join(parts)

        def register(page: pymupdf.Page) -> str:
            return add_resource(self.doc, page, "Font", name, f"{xref} 0 R")

        return FontHandle(name, register, encode, lambda t: sum(widths(codes[c]) for c in t if c in codes) / 1000)

    def _codes(self, xref: int, kind: str, encoding: str) -> dict[str, str]:
        ref = self.doc.xref_get_key(xref, "ToUnicode")
        if ref[0] == "xref":
            codes = _reverse_cmap(self.doc.xref_stream(int(ref[1].split()[0])).decode("latin-1"))
            if kind == "Type0" and encoding not in ("Identity-H", ""):
                return {}
            return codes
        if kind != "Type0" and encoding in ("WinAnsiEncoding", "MacRomanEncoding"):
            codec = "cp1252" if encoding.startswith("Win") else "mac_roman"
            return {bytes([i]).decode(codec, "ignore"): f"{i:02x}" for i in range(32, 256) if bytes([i]).decode(codec, "ignore")}
        return {}

    def _widths(self, xref: int, kind: str, basefont: str, ext: str) -> Callable[[str], float] | None:
        doc = self.doc
        if kind == "Type0":
            child = int(re.search(r"(\d+) 0 R", doc.xref_get_key(xref, "DescendantFonts")[1] if doc.xref_get_key(xref, "DescendantFonts")[0] == "array"
                                  else doc.xref_object(int(doc.xref_get_key(xref, "DescendantFonts")[1].split()[0]))).group(1))
            default = float(doc.xref_get_key(child, "DW")[1]) if doc.xref_get_key(child, "DW")[0] in ("int", "real") else 1000.0
            table = _cid_widths(_array_text(doc, child, "W"))
            return lambda code: table.get(int(code, 16), default)
        values = _array_text(doc, xref, "Widths")
        if values:
            first = int(doc.xref_get_key(xref, "FirstChar")[1])
            table = [float(v) for v in re.findall(r"-?[\d.]+", values)]
            return lambda code: table[int(code, 16) - first] if 0 <= int(code, 16) - first < len(table) else 500.0
        family = STANDARD_FAMILIES.get(_normal(font_family(basefont)))
        if ext == "n/a" and family:
            low = basefont.lower()
            font = pymupdf.Font(STANDARD[family][("bold" in low) + 2 * ("italic" in low or "oblique" in low)])
            return lambda code: font.text_length(bytes.fromhex(code).decode("cp1252", "ignore"), 1000)
        return None


def _array_text(doc, xref: int, key: str) -> str:
    kind, value = doc.xref_get_key(xref, key)
    if kind == "xref":
        return doc.xref_object(int(value.split()[0]))
    return value if kind == "array" else ""


def _cid_widths(text: str) -> dict[int, float]:
    table: dict[int, float] = {}
    parts = re.findall(r"\[|\]|-?[\d.]+", text.strip()[1:-1])
    i = 0
    while i < len(parts):
        first = int(float(parts[i]))
        if i + 1 < len(parts) and parts[i + 1] == "[":
            end = parts.index("]", i)
            for k, v in enumerate(parts[i + 2:end]):
                table[first + k] = float(v)
            i = end + 1
        elif i + 2 < len(parts):
            for cid in range(first, int(float(parts[i + 1])) + 1):
                table[cid] = float(parts[i + 2])
            i += 3
        else:
            break
    return table


def _reverse_cmap(cmap: str) -> dict[str, str]:
    codes: dict[str, str] = {}

    def put(target: str, code: str) -> None:
        try:
            text = bytes.fromhex(target).decode("utf-16-be")
        except (ValueError, UnicodeDecodeError):
            return
        if text and text not in codes:
            codes[text] = code.lower()

    for block in re.findall(r"beginbfchar(.*?)endbfchar", cmap, re.S):
        for code, target in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            put(target, code)
    for block in re.findall(r"beginbfrange(.*?)endbfrange", cmap, re.S):
        for lo, hi, single, many in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(?:<([0-9A-Fa-f]+)>|\[(.*?)\])", block, re.S):
            start, end = int(lo, 16), min(int(hi, 16), int(lo, 16) + 65535)
            targets = re.findall(r"<([0-9A-Fa-f]+)>", many) if many else None
            for k, code in enumerate(range(start, end + 1)):
                if targets is not None:
                    if k < len(targets):
                        put(targets[k], f"{code:0{len(lo)}x}")
                else:
                    put(f"{int(single, 16) + k:0{len(single)}x}", f"{code:0{len(lo)}x}")
    return codes


def add_resource(doc: pymupdf.Document, page: pymupdf.Page, category: str, name: str, value: str) -> str:
    """Make an object usable from the page's content (its resource dictionary may be shared or inherited).

    Returns the name to use: when `name` already stands for something else on the page, another one is chosen.
    """
    holder, path = page.xref, "Resources"
    kind, found = doc.xref_get_key(page.xref, "Resources")
    if kind == "null":
        parent = page.xref
        while kind == "null":
            up = doc.xref_get_key(parent, "Parent")
            if up[0] != "xref":
                break
            parent = int(up[1].split()[0])
            kind, found = doc.xref_get_key(parent, "Resources")
        doc.xref_set_key(page.xref, "Resources", found if kind != "null" else "<<>>")
    if kind == "xref":
        holder, path = int(found.split()[0]), ""
    key = f"{path}/{category}" if path else category
    kind, found = doc.xref_get_key(holder, key)
    if kind == "xref":
        holder, key = int(found.split()[0]), ""
    elif kind == "null":
        doc.xref_set_key(holder, key, "<<>>")
    free, n = name, 2
    while True:
        path = f"{key}/{free}" if key else free
        kind, found = doc.xref_get_key(holder, path)
        if kind == "null":
            doc.xref_set_key(holder, path, value)
            return free
        if _tokens(found) == _tokens(value):
            return free
        free, n = f"{name}_{n}", n + 1


def _tokens(value: str) -> list:
    """A PDF value without its spelling: '.5' and '0.50' are the same number."""
    return [float(t) if t[0] not in "/<>[]R" else t for t in re.findall(r"/[^\s/<>\[\]]+|<<|>>|[\[\]R]|-?[\d.]+", value)]

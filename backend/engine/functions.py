"""The hypothesis language: what may have been done to a value, independent of which property it belongs to.

`candidates` proposes functions that explain one observed before -> after; `agrees` tests a function on other
observations. Learning is choosing the function that explains the most evidence. Functions are plain dicts, so a
learned model can be stored, read and edited as JSON.
"""
import re
from difflib import SequenceMatcher

import cv2
import numpy as np

from engine.extract import ImageRef
from engine.properties import rgb, same, show, spec_of

KEEP = {"op": "keep"}
SCALE_TOLERANCE = 0.015
CASE_OPS = {"upper": str.upper, "lower": str.lower, "title": str.title, "sentence": lambda t: t[:1].upper() + t[1:].lower()}
WORD_CHOICES = {"first_word": r"^\W*\w+", "before_colon": r"^[^:]{1,60}:", "numbers": r"\d+(?:[.,]\d+)*",
                "in_quotes": r"[“\"][^”\"]+[”\"]", "in_brackets": r"\([^)]+\)", "capitals": r"\b[A-ZÅÄÖ]{2,}\b"}
PIXEL_FIT_ERROR = 9.0        # mean colour error (0-255) up to which one colour formula explains an edited picture
CROP_MATCH = 0.93


def candidates(prop: str, before, after) -> list[dict]:
    """Functions that turn `before` into `after`, preferred explanation first."""
    spec = spec_of(prop, after if after is not None else before)
    if same(prop, before, after):
        return [KEEP]
    options: list[dict] = []
    if spec.type == "number" and before is not None and after is not None:
        forms = {"absolute": {"op": "set", "value": after}, "offset": {"op": "add", "value": round(after - before, 3)}}
        if before > 0 and after > 0:
            forms["scale"] = {"op": "scale", "value": round(after / before, 4)}
        order = [spec.prefer] + [k for k in ("absolute", "scale", "offset") if k != spec.prefer]
        options = [forms[k] for k in order if k in forms]
    elif spec.type == "text":
        options = _text_candidates(before or "", after or "")
    elif spec.type == "runs":
        options = _run_candidates(before, after)
    elif spec.type == "image":
        options = _image_candidates(before, after)
    else:
        options = [{"op": "set", "value": after}]
    return options


def _text_candidates(before: str, after: str) -> list[dict]:
    options = [{"op": name} for name, fn in CASE_OPS.items() if fn(before) == after]
    if before and after.endswith(before):
        options.append({"op": "prefix", "value": after[:-len(before)]})
    if before and after.startswith(before):
        options.append({"op": "suffix", "value": after[len(before):]})
    a, b = re.findall(r"\s+|\w+|[^\w\s]", before), re.findall(r"\s+|\w+|[^\w\s]", after)
    edits = [o for o in SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if o[0] != "equal"]
    if len(edits) == 1:
        _, i0, i1, j0, j1 = edits[0]
        find, replace = "".join(a[i0:i1]), "".join(b[j0:j1])
        if re.search(r"\w", find):
            options.append({"op": "substitute", "find": find, "replace": replace})
    options.append({"op": "set", "value": after})
    return options


def _key(run: dict) -> tuple:
    return run["text"].strip(" .,;:!?"), tuple(sorted(run["style"].items()))


def _run_candidates(before: list, after: list) -> list[dict]:
    if not after:
        return [{"op": "clear_runs"}]
    known = {_key(r) for r in before}
    new = [r for r in after if _key(r) not in known]
    if not new or any(r["style"] != new[0]["style"] for r in new):
        return []
    style = new[0]["style"]
    return ([{"op": "style_words", "choose": name, "style": style} for name in WORD_CHOICES]
            + [{"op": "style_words", "choose": "words", "words": sorted({_key(r)[0] for r in new}), "style": style}])


def styled_words(fn: dict, text: str) -> list[str]:
    if fn["choose"] == "words":
        return [m.group(0) for w in fn["words"] for m in re.finditer(rf"(?<!\w){re.escape(w)}(?!\w)", text)]
    return [m.group(0) for m in re.finditer(WORD_CHOICES[fn["choose"]], text)]


def _image_candidates(before: ImageRef, after: ImageRef) -> list[dict]:
    options = []
    crop = _find_crop(before.array(), after.array())
    if crop:
        options.append({"op": "crop", "box": crop})
    fitted = _fit_colors(before.array(), after.array())
    if fitted:
        options.append({"op": "recolor", "matrix": fitted})
    options.append({"op": "set", "value": after})
    return options


def _find_crop(whole: np.ndarray, part: np.ndarray) -> list[float] | None:
    """The share of the original picture that is left, found by looking for the new picture inside the old one."""
    gray_w, gray_p = (cv2.cvtColor(i, cv2.COLOR_RGB2GRAY) for i in (whole, part))
    unit = 260 / max(gray_w.shape)
    small = cv2.resize(gray_w, None, fx=unit, fy=unit, interpolation=cv2.INTER_AREA)
    best = (0.0, None)
    for width in range(max(16, small.shape[1] // 6), small.shape[1] + 1, 2):
        height = round(width * gray_p.shape[0] / gray_p.shape[1])
        if not 12 <= height <= small.shape[0]:
            continue
        candidate = cv2.resize(gray_p, (width, height), interpolation=cv2.INTER_AREA)
        if candidate.std() < 4:
            return None
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(small, candidate, cv2.TM_CCOEFF_NORMED))
        if score > best[0]:
            best = (score, (x, y, width, height))
    if best[0] < CROP_MATCH:
        return None
    x, y, w, h = best[1]
    box = [x / small.shape[1], y / small.shape[0], (x + w) / small.shape[1], (y + h) / small.shape[0]]
    return None if box[2] - box[0] > 0.97 and box[3] - box[1] > 0.97 else [round(v, 3) for v in box]


def _fit_colors(a: np.ndarray, b: np.ndarray) -> list[list[float]] | None:
    """One linear colour formula for the whole picture: covers greyscale, brightness, contrast, tint and inversion."""
    if abs(a.shape[1] / a.shape[0] - b.shape[1] / b.shape[0]) > 0.04:
        return None
    x, y = (cv2.resize(i, (64, 64), interpolation=cv2.INTER_AREA).reshape(-1, 3).astype(float) for i in (a, b))
    design = np.hstack([x, np.ones((len(x), 1))])
    matrix, *_ = np.linalg.lstsq(design, y, rcond=None)
    error = np.abs(np.clip(design @ matrix, 0, 255) - y).mean()
    explained = np.abs(y - y.mean(axis=0)).mean()       # a nearly uniform result would "fit" any picture
    if error > PIXEL_FIT_ERROR or error > 0.35 * explained:
        return None
    return [[round(v, 4) for v in row] for row in matrix.T.tolist()]


def apply(fn: dict, value, text: str = ""):
    op = fn["op"]
    if op == "keep":
        return value
    if op == "set":
        return {"edit": fn, "of": value} if "asset" in fn else fn["value"]
    if op in ("add", "scale"):
        if value is None:
            return None
        return round(value + fn["value"], 2) if op == "add" else round(value * fn["value"], 2)
    if op in CASE_OPS:
        return CASE_OPS[op](value)
    if op == "prefix":
        return value if value.startswith(fn["value"]) else fn["value"] + value
    if op == "suffix":
        return value if value.endswith(fn["value"]) else value + fn["value"]
    if op == "substitute":
        left, right = (r"(?<!\w)" if fn["find"][:1].isalnum() else ""), (r"(?!\w)" if fn["find"][-1:].isalnum() else "")
        return re.sub(left + re.escape(fn["find"]) + right, lambda _: fn["replace"], value)
    if op == "clear_runs":
        return []
    if op == "style_words":
        known = {_key(r) for r in value}
        return value + [r for w in styled_words(fn, text) if _key(r := {"text": w, "style": fn["style"]}) not in known]
    return {"edit": fn, "of": value}                    # picture edits are carried out by the executor


def agrees(fn: dict, prop: str, before, after, text: str = "") -> bool:
    op = fn["op"]
    if op == "crop":
        found = None if same(prop, before, after) else _find_crop(before.array(), after.array())
        return bool(found) and max(abs(a - b) for a, b in zip(found, fn["box"])) < 0.04
    if op == "recolor":
        x = cv2.resize(before.array(), (32, 32), interpolation=cv2.INTER_AREA).reshape(-1, 3).astype(float)
        y = cv2.resize(after.array(), (32, 32), interpolation=cv2.INTER_AREA).reshape(-1, 3).astype(float)
        return float(np.abs(recolor(x, fn["matrix"]) - y).mean()) < PIXEL_FIT_ERROR * 1.5
    if op in ("style_words", "clear_runs"):
        got = sorted(_key(r) for r in apply(fn, before, text))
        return got == sorted(_key(r) for r in after)
    got = apply(fn, before, text)
    if op == "scale" and got is not None and after is not None:
        return abs(got - after) <= max(spec_of(prop, after).tolerance, SCALE_TOLERANCE * abs(after))
    return same(prop, got, after)


def recolor(pixels: np.ndarray, matrix) -> np.ndarray:
    m = np.array(matrix)
    return np.clip(pixels @ m[:, :3].T + m[:, 3], 0, 255)


def describe(fn: dict, prop: str) -> str:
    op, spec = fn["op"], spec_of(prop, fn.get("value"))
    if "asset" in fn:
        return "replace the picture with the one from the example"
    name = spec.label.lower()
    if op == "keep":
        return f"leave {name} as it is"
    if op == "set":
        if prop == "present":
            return "remove it"
        if spec.type == "image":
            return "replace the picture with the one from the example"
        if spec.type == "bool":
            return f"make it {name}" if fn["value"] else f"make it not {name}"
        return f"set {name} to {show(prop, fn['value'])}"
    if op == "add":
        return f"{'increase' if fn['value'] > 0 else 'decrease'} {name} by {show(prop, abs(fn['value']))}"
    if op == "scale":
        return f"multiply {name} by {fn['value']:.3g}"
    if op in CASE_OPS:
        return {"upper": "write in capitals", "lower": "write in lower case", "title": "capitalise every word",
                "sentence": "capitalise only the first letter"}[op]
    if op in ("prefix", "suffix"):
        return f"add “{fn['value'].strip()}” {'before' if op == 'prefix' else 'after'} the text"
    if op == "substitute":
        return f"replace “{fn['find']}” with “{fn['replace']}”"
    if op == "clear_runs":
        return "remove the separate styling of words"
    if op == "style_words":
        which = {"first_word": "the first word", "before_colon": "the words before the colon", "numbers": "numbers", "in_quotes": "quoted words",
                 "in_brackets": "words in brackets", "capitals": "words in capitals"}.get(fn["choose"]) or "the words " + ", ".join(f"“{w}”" for w in fn["words"])
        return f"style {which}: " + ", ".join(f"{spec_of(k).label.lower()} {show(k, v)}" for k, v in fn["style"].items())
    if op == "crop":
        l, t, r, b = fn["box"]
        return f"crop the picture ({l:.0%} left, {t:.0%} top, {1 - r:.0%} right, {1 - b:.0%} bottom)"
    if op == "recolor":
        rows = np.array(fn["matrix"])[:, :3]
        grey = np.abs(rows - rows.mean(axis=0)).max() < 0.06
        return "turn the picture into greyscale" if grey else "adjust the colours of the picture (learned colour formula)"
    return op


__all__ = ["KEEP", "candidates", "apply", "agrees", "describe", "recolor", "styled_words", "rgb"]

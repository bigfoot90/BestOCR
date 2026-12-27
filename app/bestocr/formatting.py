"""Formatting inside a text block: lines, paragraphs, lists and the bold and italic of each word.

OCR models return the words but not how they look, so the look is measured on the scan. The lines found by the
classic OCR say where each word is; the words stay those of the chosen model.
"""
import re
import statistics

import cv2
import numpy as np
from PIL import Image, ImageDraw
from rapidfuzz.distance import Levenshtein

from . import config, recon, textfmt

GLYPHS = "-•–—*·∙●○∘⚬■□▪▫◦‣▸►➢✓❖°oO"  # how OCR models write a bullet
ORDERED = re.compile(r"(?:\d{1,3}|[a-z]|[ivxl]{1,5})[.)]|\((?:\d{1,3}|[a-z])\)|\d{1,2}(?:\.\d{1,2}){1,3}\.?")
WORD = re.compile(r"(?:\$\$?[^\n]+?\$\$?|\\\([^\n]+?\\\)|\S)+")  # a formula inside the text stays in one piece
SLANTS = np.linspace(-0.08, 0.36, 12)


def tokens(text):
    text = re.sub(r"\*\*([^\n]+?)\*\*", r"\1", text)
    return WORD.findall(re.sub(r"^\s*([•●○■□▪▫◦‣▸►➢✓❖·])(?=\S)", r"\1 ", text, flags=re.M))


def rows_of(words, lines):
    """Index of the line each word is on, or None if the text does not match the lines."""
    squash = lambda s: re.sub(r"\s", "", s).casefold()
    a, owner = "", []
    for i, w in enumerate(words):
        a += squash(w)
        owner += [i] * (len(a) - len(owner))
    b, line = "", []
    for i, l in enumerate(lines):
        b += squash(l)
        line += [i] * (len(b) - len(line))
    if not a or not b or Levenshtein.normalized_similarity(a, b) < 0.6:
        return None
    votes = [{} for _ in words]
    for op in Levenshtein.opcodes(a, b):
        if op.tag in ("equal", "replace"):
            for i, j in zip(range(op.src_start, op.src_end), range(op.dest_start, op.dest_end)):
                v = votes[owner[i]]
                v[line[j]] = v.get(line[j], 0) + (1 if op.tag == "equal" else 0.3)
    out, last = [], 0
    for v in votes:
        last = max(last, max(v, key=v.get)) if v else last
        out.append(last)
    return out


def darkness(img):
    """Ink between 0 and 1, with paper and ink levels taken from the image itself, and the contrast between the two."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    paper, ink = np.median(g), np.percentile(g, 1)
    if paper < 128:  # light text on a dark background
        ink = np.percentile(g, 99)
    contrast = paper - ink if abs(paper - ink) > 20 else 255
    d = np.clip((paper - g) / contrast, 0, 1)
    d[d < 0.15] = 0
    return d, abs(float(contrast)) / 255


def _runs(d, level=0.35):
    """Columns with ink, as [start, end) intervals."""
    on = np.concatenate([[0], (d.max(axis=0) > level).astype(np.int8), [0]]) if d.size else np.zeros(2, np.int8)
    step = np.diff(on)
    return list(zip(np.flatnonzero(step == 1).tolist(), np.flatnonzero(step == -1).tolist()))


def split_words(runs, widths, space, height):
    """Assigns the intervals of a line to its words: wide gaps, close to where the fonts say they should be."""
    n = len(widths)
    if n == 1 or not runs:
        return [(runs[0][0], runs[-1][1])] * n if runs else None
    x1, x2 = runs[0][0], runs[-1][1]
    if len(runs) < n:
        return None
    scale = (x2 - x1) / (sum(widths) + space * (n - 1))
    ends, x = [], x1
    for w in widths[:-1]:
        x += w * scale
        ends.append(x + space * scale / 2)
        x += space * scale
    gaps = [((a[1] + b[0]) / 2, b[0] - a[1]) for a, b in zip(runs, runs[1:])]
    cost = np.full((n, len(gaps) + 1), np.inf)
    back = np.zeros((n, len(gaps) + 1), int)
    cost[0, 0] = 0
    for k in range(1, n):
        best, at = np.inf, 0
        for j in range(1, len(gaps) + 1):
            if cost[k - 1, j - 1] < best:
                best, at = cost[k - 1, j - 1], j - 1
            c, g = gaps[j - 1]
            cost[k, j] = best + abs(c - ends[k - 1]) / height - 4 * min(g / height, 0.4)
            back[k, j] = at
    j, cuts = int(np.argmin(cost[n - 1])), []
    for k in range(n - 1, 0, -1):
        cuts.append(j)
        j = back[k, j]
    cuts = [0, *reversed(cuts), len(runs)]
    return [(runs[a][0], runs[b - 1][1]) for a, b in zip(cuts, cuts[1:])]


def stroke(d):
    """Mean stroke width in pixels: area over half the perimeter, on grey levels to go below the pixel."""
    p = np.pad(d, 2)
    gy, gx = np.gradient(p)
    edge = np.sqrt(gx * gx + gy * gy).sum()
    return 2 * float(p.sum()) / float(edge) if edge else 0.0


def slant(d):
    """How much sharper the vertical strokes become when an italic slant is undone. Above 1: slanted."""
    h, w = d.shape
    pad = int(h * 0.4) + 2
    p = cv2.copyMakeBorder(d, 0, 0, pad, pad, cv2.BORDER_CONSTANT, value=0)
    score = []
    for s in SLANTS:
        m = np.float32([[1, s, -s * h / 2], [0, 1, 0]])
        c = cv2.warpAffine(p, m, (p.shape[1], h)).sum(axis=0)
        score.append(float((np.diff(c) ** 2).sum()))
    up, lean = max(v for s, v in zip(SLANTS, score) if abs(s) < 0.09), max(v for s, v in zip(SLANTS, score) if s > 0.14)
    return lean / up if up else 0.0


# ---- Look of each word, against the same word set with the known fonts ----

def _sample(word, px, serif, bold, italic):
    """Stroke width and slant of a word set in type and slightly blurred like a scan."""
    key = (word, px, serif, bold, italic)
    if key not in _samples:
        if len(_samples) > 20000:
            _samples.clear()
        f = recon.font(serif, bold, px, italic)
        im = Image.new("L", (int(f.getlength(word)) + 2 * px, 2 * px), 0)
        ImageDraw.Draw(im).text((px // 2, px // 3), word, 255, f)
        a = np.asarray(im)
        ys, xs = np.nonzero(a)
        if not len(ys):
            _samples[key] = None
        else:
            a = a[max(0, ys.min() - 2):ys.max() + 3, max(0, xs.min() - 2):xs.max() + 3].astype(np.float32) / 255
            a = cv2.GaussianBlur(a, (3, 3), 0.7)
            _samples[key] = stroke(a), slant(a), float(a.sum())
    return _samples[key]


_samples = {}


def _look(words, serif, dpi):
    """Sets w["i"] and w["r"], the stroke width compared to the regular one; None if the word does not tell.

    w["r2"] is the same for the amount of ink, which still tells when the strokes are about one pixel wide.
    """
    for w in words:
        px = max(8, round(w["size"] * dpi / 72))
        up, lean = (_sample(w["t"], px, serif, False, i) for i in (False, True))
        w["i"] = w["r"] = None
        if not up or not lean or w["math"] or not re.search(r"\w", w["t"]):
            continue
        if lean[1] > 1.2 * up[1]:
            w["i"] = w["slant"] > (lean[1] * up[1]) ** 0.5
        base = lean if w["i"] else up
        heavy = _sample(w["t"], px, serif, True, bool(w["i"]))
        w["r"], w["heavy"] = w["stroke"] / base[0], heavy[0] / base[0]
        w["r2"], w["heavy2"] = w["ink"] / base[2] * (px / (w["size"] * dpi / 72)) ** 2, heavy[2] / base[2]


def _agree(words, key):
    """Words too short to tell take the style shared by their neighbours."""
    known = [w[key] for w in words]
    for i, w in enumerate(words):
        if w[key] is None:
            a = next((v for v in reversed(known[:i]) if v is not None), None)
            z = next((v for v in known[i + 1:] if v is not None), None)
            w[key] = bool(a if z is None else z if a is None else a and z)


# ---- Rows, with their words ----

def _bullet(d, runs, em, first):
    """(shape, right end) if the row starts with an isolated mark that is not part of the text."""
    if len(runs) < 2:
        return None
    k = 1
    while k < len(runs) and runs[k][0] - runs[k - 1][1] < 0.12 * em:
        k += 1
    if k == len(runs):
        return None
    x1, x2, gap = runs[0][0], runs[k - 1][1], runs[k][0] - runs[k - 1][1]
    w = x2 - x1
    if not 0.15 * em < w < 0.8 * em or gap < 0.33 * em:
        return None
    if first not in GLYPHS and w > 0.45 * recon.text_width(first, em):
        return None  # it is the first word itself
    c = d[:, x1:x2]
    ys = np.flatnonzero(c.max(axis=1) > 0.2)
    h = ys[-1] - ys[0] + 1
    if h > 0.6 * em or first in "oO" and h > 0.47 * em and gap < 0.7 * em:  # a letter, such as the Italian "o" (or)
        return None
    if w > 1.8 * h:
        return ("–" if w > 0.42 * em else "-"), x2
    c = c[ys[0]:ys[-1] + 1]
    mid = c[h // 3:max(h // 3 + 1, h - h // 3), w // 3:max(w // 3 + 1, w - w // 3)].min()
    if mid < 0.5 * c.max():
        return ("◦" if h < 0.45 * em else "○"), x2
    c = c[np.ix_(c.max(axis=1) > 0.35, c.max(axis=0) > 0.35)]
    if not c.size:
        return "•", x2
    h, w = c.shape
    # In a square each corner is as dark as its two sides allow; in a disc it is lighter.
    top, end, left, right = c[0, w // 2], c[-1, w // 2], c[h // 2, 0], c[h // 2, -1]
    square = np.mean([c[y, x] / max(0.05, a * b) for y, a in ((0, top), (-1, end)) for x, b in ((0, left), (-1, right))])
    return ("▪" if square * c.max() > 0.56 else "•"), x2


def _rows(img, b, dpi, serif, taken):
    """Rows of a block: extent, bullet and words with position, stroke and slant. None if the text cannot be placed."""
    lines = [sorted(r, key=lambda l: l["bbox"][0]) for r in recon.visual_rows(b["lines"])]
    words = tokens(b["text"])
    own = rows_of(words, [" ".join(l["text"] for l in r) for r in lines])
    if own is None:
        return None
    for i in range(len(words) - 2, -1, -1):  # the bullet, which the classic OCR often skips, goes with its text
        if len(words[i]) == 1 and words[i] in GLYPHS and own[i + 1] > own[i]:
            own[i] = own[i + 1]
    out = []
    for n, r in enumerate(lines):
        ws = [w for w, o in zip(words, own) if o == n]
        if not ws:
            continue
        x1, y1 = (min(l["bbox"][k] for l in r) for k in (0, 1))
        x2, y2 = (max(l["bbox"][k] for l in r) for k in (2, 3))
        em = 0.78 * (y2 - y1)
        free = max((t[2] for t in taken if t is not b["bbox"] and t[2] <= x1 + 2 and t[1] < y2 and t[3] > y1), default=0)
        left = max(0, int(max(free, min(x1, b["bbox"][0]) - 2.5 * em)))
        d, contrast = darkness(img[max(0, int(y1)):int(y2) + 1, left:int(x2) + 7])
        runs = _runs(d)
        # What is left of the text counts only if it looks like a bullet.
        edge, mark = min(x1, b["bbox"][0]) - 2 - left, None
        faint = _runs(d, 0.2) if b["type"] == "text" else []  # hollow bullets are light
        start = next((k for k, v in enumerate(faint) if v[1] > edge), len(faint))
        for k in dict.fromkeys((max(0, start - 1), start)):
            if mark := _bullet(d, faint[k:], em, ws[0]):
                start = k
                break
        runs = [v for v in runs if v[0] >= mark[1]] if mark else [v for v in runs if v[1] > edge]
        if not runs:
            continue
        row = {"x1": left + runs[0][0], "x2": left + runs[-1][1], "y1": y1, "y2": y2, "mark": None, "words": []}
        if mark:
            row["mark"], row["mx"] = mark[0], left + faint[start][0]
            if len(ws) > 1 and ws[0] in GLYPHS:
                ws = ws[1:]
        widths = [max(1, recon.text_width(w, 10, serif)) for w in ws]
        boxes = split_words(runs, widths, recon.text_width(" ", 10, serif), y2 - y1)
        if boxes is None:  # letters all joined: position from the widths only
            k, x, boxes = (runs[-1][1] - runs[0][0]) / (sum(widths) + 2.5 * (len(widths) - 1)), runs[0][0], []
            for v in widths:
                boxes.append((int(x), int(x + v * k) + 1))
                x += (v + 2.5) * k
        for w, (a, z) in zip(ws, boxes):
            c = d[:, a:z]
            row["words"].append({"t": w, "x1": left + a, "x2": left + z, "math": bool(re.search(r"\$.*[\\^_={}].*\$|\\\(", w)),
                                 "stroke": stroke(c), "slant": slant(c), "ink": float(c.sum()) * contrast, "contrast": contrast})
        out.append(row)
    return out or None


def table_size(img, b, dpi, serif):
    """Size in points of the text of a table, measured on the scan or, without lines to measure, taken from the height of the rows."""
    row, sizes = (b["bbox"][3] - b["bbox"][1]) * 72 / dpi / len(b["table"]), []
    for l in b.get("lines", []):
        text, (x1, y1, x2, y2) = l["text"].strip(), [max(0, round(v)) for v in l["bbox"]]
        runs = _runs(darkness(img[y1:y2, x1:x2])[0]) if len(text) > 2 and x2 > x1 and y2 > y1 else []
        if runs:
            sizes.append((runs[-1][1] - runs[0][0]) * 72 / dpi / recon.text_width(text, 1, serif))
    size = statistics.median(sizes) if sizes else row * 0.5
    return max(5.0, round(min(size, row * 0.8) * 2) / 2)


def _size(rows, dpi, serif):
    """Size in points for which the fonts give the measured word widths."""
    v = [(w["x2"] - w["x1"]) * 72 / dpi / recon.text_width(w["t"], 1, serif, bool(w.get("b")), bool(w.get("i")))
         for r in rows for w in r["words"] if len(w["t"]) > 2 and not w["math"]]
    return statistics.median(v) * 1.01 if v else None  # ink is a little narrower than the advance width


# ---- Paragraphs ----

def _marker(row, words):
    """Marker of a list item and the words that follow it."""
    first = words[0]
    if row["mark"]:
        return row["mark"], words
    if len(words) > 1 and (ORDERED.fullmatch(first["t"]) or first["t"] in "-–—•●○■□▪▫◦‣▸►➢✓❖·*"):
        return first["t"], words[1:]
    return None, words


def _paragraphs(b, rows, col, em, serif, k):
    """Splits the rows into paragraphs, with alignment and indents. Positions in pixels."""
    cx1, cx2 = col
    items = []
    for r in rows:
        mark, words = _marker(r, r["words"]) if b["type"] == "text" else (None, r["words"])
        mx = r["mx"] if r["mark"] else r["x1"]
        items.append({**r, "marker": mark, "mx": mx, "words": words, "x1": words[0]["x1"]})
    free = [r for r in items if not r["marker"]]
    align, listed = "left", len(free) < len(items)
    if not listed:
        align = _alignment(items, col, em)
    rights = [r["x2"] for r in items]
    edge = max(rights)
    narrow = len(items) > 2 and sum(edge - x < 0.08 * (edge - items[0]["x1"]) for x in rights[:-1]) * 2 >= len(items) - 1
    limit = edge if narrow and align == "left" and not listed else max(cx2, edge)
    pitch = statistics.median(z["y1"] - a["y1"] for a, z in zip(items, items[1:])) if len(items) > 1 else 0
    space = recon.text_width(" ", em, serif)
    out = []
    for prev, r in zip([None, *items], items):
        new = prev is None or bool(r["marker"])
        if not new:
            p, first = out[-1], r["words"][0]
            room = limit - prev["x2"] if align == "left" else cx2 - cx1 - (prev["x2"] - prev["x1"])
            new = r["y1"] - prev["y1"] > 1.4 * pitch \
                or space + first["x2"] - first["x1"] + 0.3 * em <= room \
                or align == "left" and not p["marker"] and r["x1"] > min(q["x1"] for q in p["rows"]) + 0.8 * em \
                or p["marker"] and r["x1"] < p["mx"] + 0.3 * em
        if new:
            out.append({"rows": [], "marker": r["marker"], "mx": r["mx"], "before": max(0, r["y1"] - prev["y1"] - pitch) if prev else 0})
        out[-1]["rows"].append(r)
    for p in out:
        rs = p.pop("rows")
        lefts = [r["x1"] for r in rs]
        x = min(lefts[1:]) if len(rs) > 1 and not p["marker"] else lefts[0]
        a = align
        if len(rs) > 1 and align == "left":
            full = [r["x2"] for r in rs[:-1]]
            if limit - min(full) < 0.35 * em and (len(rs) > 2 or _stretched(rs[:-1], space, em)):
                a = "justify"
        p.update(align=a, x=x, first=lefts[0] - x if abs(lefts[0] - x) > 0.5 * em and a in ("left", "justify") else 0,
                 pad=max(0, cx2 - limit) if a in ("left", "justify") and len(rs) > 2 else 0, runs=_join(rs))
        if a in ("center", "right"):
            p["x"] = cx1
        if p["before"] < 0.3 * pitch:
            p["before"] = 0
    return out


def _stretched(rows, space, em):
    """True if the spaces are wider than the natural ones, as in justified text."""
    gaps = [z["x1"] - a["x2"] for r in rows for a, z in zip(r["words"], r["words"][1:])]
    return bool(gaps) and statistics.median(gaps) > 1.2 * space + 0.1 * em  # the letters have some room at their sides


def _alignment(rows, col, em):
    cx1, cx2 = col
    lefts, rights = [r["x1"] for r in rows], [r["x2"] for r in rows]
    mids = [(a + z) / 2 for a, z in zip(lefts, rights)]
    spread = lambda v: max(v) - min(v)
    if len(rows) > 1:
        if spread(mids) < 0.8 * em and spread(lefts) > em:
            return "center"
        if spread(rights) < 0.6 * em and spread(lefts) > em and min(lefts) - cx1 > 2 * em:
            return "right"
        if spread(lefts) > em or min(lefts) - cx1 < em:
            return "left"
    a, z, tol = min(lefts) - cx1, cx2 - max(rights), max(6, (cx2 - cx1) * 0.02)
    if a > 2 * tol and abs(a - z) < max(2 * tol, 0.06 * (cx2 - cx1)):
        return "center"
    return "right" if a > 4 * tol and z < tol else "left"


def _join(rows):
    """Words of the paragraph as [text, style] runs; style is made of "b" and "i"."""
    words = []
    for r in rows:
        for w in r["words"]:
            if words and r is not rows[0] and w is r["words"][0] and re.search(r"[^\W\d_]-$", words[-1]["t"]) and w["t"][0].islower():
                words[-1] = {**words[-1], "t": words[-1]["t"][:-1] + w["t"]}  # hyphenated at the end of the line
            else:
                words.append(w)
    runs = []
    for w in words:
        style = ("b" if w["b"] else "") + ("i" if w["i"] else "")
        if runs and runs[-1][1] == style:
            runs[-1][0] += " " + w["t"]
            continue
        lead = " " if runs else ""
        if runs and runs[-1][1]:  # spaces and final punctuation stay out of the bold or italic
            end = re.search(r"[,;:.]*$", runs[-1][0]).group()
            if end and len(end) < len(runs[-1][0]):
                runs[-1][0], lead = runs[-1][0][:-len(end)], end + lead
        if lead and style:
            runs.append([lead, ""]) if runs[-1][1] else runs.__setitem__(-1, [runs[-1][0] + lead, ""])
            lead = ""
        runs.append([lead + w["t"], style])
    return runs


# ---- Lists ----

ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def _roman(s):
    v = [ROMAN[c] for c in s]
    return sum(-a if a < z else a for a, z in zip(v, v[1:] + [0]))


def _parse(marker, last):
    """(format, pattern, value) of a marker; last is the previous item of the same list."""
    core = marker.strip("().")
    if not core:
        return "bullet", "", 0
    pattern = marker.replace(core, "%", 1) if core else marker
    if not re.fullmatch(r"\d+|[a-z]+", core):
        return "bullet", marker if core[0].isdigit() else "", 0  # 1.2 is written as it is
    if core.isdigit():
        return "decimal", pattern, int(core)
    letter = ord(core) - 96 if len(core) == 1 else 0
    if set(core) <= set(ROMAN) and not (letter and last and last["format"] == "lowerLetter" and last["value"] == letter - 1) \
            and (core[0] == "i" or not letter or last and last["format"] == "lowerRoman"):
        return "lowerRoman", pattern, _roman(core)
    return "lowerLetter", pattern, letter


def number_lists(blocks, em):
    """Level of every item, from where its text starts, and items of the same list, also across blocks."""
    stack, n, lists = [], 0, {}
    for b in blocks:
        if not b.get("paras"):
            stack = []
        for p in b.get("paras") or []:
            if not p["marker"]:
                stack = []
                continue
            while stack and p["x"] < stack[-1]["x"] - 0.6 * em:
                stack.pop()
            same = stack and p["x"] <= stack[-1]["x"] + 0.6 * em
            fmt, pattern, value = _parse(p["marker"], stack[-1] if same else None)
            if same and (stack[-1]["format"], stack[-1]["pattern"]) == (fmt, pattern) and (fmt == "bullet" or value == stack[-1]["value"] + 1):
                stack[-1]["value"] = value
            else:
                n += 1
                if same:
                    stack.pop()
                stack.append({"x": p["x"], "format": fmt, "pattern": pattern, "value": value, "list": n})
            lists.setdefault(stack[-1]["list"], []).append(p)
            p.update(level=len(stack) - 1, list=stack[-1]["list"], format=fmt, pattern=pattern, value=value)
    for items in lists.values():  # small marks are easily confused: one list has one bullet
        if items[0]["format"] == "bullet" and not items[0]["pattern"]:
            marks = [p["marker"] for p in items]
            for p in items:
                p["marker"] = max(marks, key=marks.count)


def paragraphs(b):
    """b["paras"], or their equivalent for blocks whose text could not be placed on the scan."""
    if b.get("paras"):
        return b["paras"]
    st = b.get("style") or {}
    style = ("b" if st.get("bold", b["type"] in ("title", "heading")) else "") + ("i" if b["type"] == "caption" else "")
    return [{"marker": None, "align": st.get("align", "left"), "x": None, "first": 0, "pad": 0, "before": 0,
             "runs": [[c, "b" + style.strip("b") if kind == "bold" else "" if kind == "math" else style]
                      for kind, c in textfmt.inline(t, True)]} for t in b["text"].split("\n")]


def plain(paras):
    return "\n".join((p["marker"] + " " if p["marker"] else "") + "".join(t for t, _ in p["runs"]) for p in paras)


def _regular(found, key):
    """What the regular words of this page measure: the scan makes all strokes a little thicker or thinner."""
    values = [(b["type"], w[key]) for b, _, words in found for w in words if w["r"] and len(w["t"]) > 2]
    body = [v for kind, v in values if kind == "text"]
    values = body if len(body) >= 15 else [v for _, v in values]
    return min(max(statistics.median(values), 0.6), 1.7) if len(values) >= 15 else 1.0


def _bold(w, regular):
    """None if the word is too short or in between. 0 is as heavy as the regular font, 1 as the bold one."""
    if w["r"] is None or len(re.sub(r"\W", "", w["t"])) < 3:
        return None
    width, ink = ((w[k] / regular[k] - 1) / max(w[h] - 1, 0.01) for k, h in (("r", "heavy"), ("r2", "heavy2")))
    if w["heavy"] < 1.15:  # small letters at a low resolution: regular and bold strokes are almost equally wide
        return None if 0.4 < ink < 0.55 else ink > 0.5
    if w["contrast"] < 0.85 * regular["contrast"]:  # grey or coloured text has less ink whatever its weight
        return width > 0.5
    return (width + ink) / 2 > 0.5


def format_page(img, page, serif, columns):
    """Adds b["paras"] to the blocks with text and corrects size and text. columns: {block id: (left, right)}."""
    dpi, found = page["dpi"], []
    taken = [b["bbox"] for b in page["blocks"]]
    for b in page["blocks"]:
        if b["type"] in config.DESCRIBED or not b.get("lines") or not b["text"].strip():
            continue
        rows = _rows(img, b, dpi, serif, taken)
        size = rows and _size(rows, dpi, serif)
        if size:
            words = [w for r in rows for w in r["words"]]
            for w in words:
                w["size"] = size
            _look(words, serif, dpi)
            found.append((b, rows, words))
    regular = {key: _regular(found, key) for key in ("r", "r2")}
    regular["contrast"] = statistics.median([w["contrast"] for _, _, words in found for w in words] or [1])
    for b, rows, words in found:
        for w in words:
            w["b"] = _bold(w, regular)
        _agree(words, "i")
        _agree(words, "b")
        size = _size(rows, dpi, serif)
        b["style"]["size"] = max(5.0, round(size * 2) / 2)
        b["style"]["lines"] = len(rows)
        b["style"]["bold"] = False  # from here on each run says it
        b["paras"] = _paragraphs(b, rows, columns[b["id"]], size * dpi / 72, serif, 72 / dpi)
    sizes = [b["style"]["size"] for b, _, _ in found if b["type"] == "text"]
    number_lists(page["blocks"], (statistics.median(sizes) if sizes else 11) * dpi / 72)
    for b, _, _ in found:
        b["text"] = plain(b["paras"])

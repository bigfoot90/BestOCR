"""Formatting inside a text block: lines, paragraphs, lists and the bold and italic of each word.

OCR models return the words but not how they look, so the look is measured on the scan. The lines found by the
classic OCR say where each word is; the words stay those of the chosen model.
"""
import re
import statistics
from math import log

import cv2
import numpy as np
from PIL import Image, ImageDraw
from rapidfuzz.distance import Levenshtein

from . import config, imaging, layout, recon, textfmt

GLYPHS = "-•–—*·∙●○∘⚬■□▪▫◦‣▸►➢✓❖°oO"  # how OCR models write a bullet
ORDERED = re.compile(r"(?:\d{1,3}|[a-z]|[ivxl]{1,5})[.)]|\((?:\d{1,3}|[a-z])\)|\d{1,2}(?:\.\d{1,2}){1,3}\.?")
SHORT = re.compile(r"(?:n|nn|art|artt|c|co|lett|par|p|pp|pag|cap|sez|fig|tab|no|nr|sec|ust|poz)\.", re.I)  # words that want a number or a letter after them
WORD = re.compile(r"(?:\$\$?[^\n]+?\$\$?|\\\([^\n]+?\\\)|\S)+")  # a formula inside the text stays in one piece
SLANTS = np.linspace(-0.08, 0.36, 12)
FINE = 200  # DPI: the look of the words is measured at this resolution at most. Above it a scan has more blur than detail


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
    """Ink, about 0 to 1, with paper and ink levels taken from the image itself, and the contrast between the two."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    # Not the median for the paper: blurred bold capitals and their halo can take more than half of a row.
    paper, ink = np.percentile(g, (80, 1) if np.median(g) >= 128 else (20, 99))  # the second for light text on a dark background
    contrast = paper - ink if abs(paper - ink) > 20 else 255
    d = np.maximum((paper - g) / contrast, 0)  # a few points can be above 1: cutting them would take ink away from some rows only
    d[d < 0.15] = 0
    return d, abs(float(contrast)) / 255


def _runs(d, level=0.35):
    """Columns with ink, as [start, end) intervals."""
    on = np.concatenate([[0], (d.max(axis=0) > level).astype(np.int8), [0]]) if d.size else np.zeros(2, np.int8)
    step = np.diff(on)
    return list(zip(np.flatnonzero(step == 1).tolist(), np.flatnonzero(step == -1).tolist()))


def _reduce(img, k):
    return cv2.resize(img, (max(1, round(img.shape[1] * k)), max(1, round(img.shape[0] * k))), interpolation=cv2.INTER_AREA) if k < 1 else img


def underlines(d, em, text):
    """Takes the lines under the words out of d, the ink of a row, and returns their extents. text: where the row starts and ends."""
    top, long = int(0.6 * len(d)), np.ones((1, max(8, round(0.9 * em))), np.uint8)  # higher up it is not an underline
    ruled = lambda m: cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, long)
    low, ink = d[top:], d.copy()
    row = lambda y, x: ink[np.clip(np.round(y).astype(int), 0, len(d) - 1), x]
    n, part, box, _ = cv2.connectedComponentsWithStats(ruled(low > 0.3), connectivity=8)
    solid = np.zeros(low.shape, bool)
    for i in range(1, n):  # blur joins the feet of the letters too, but they are not as even as a line
        x, _, w, _, _ = box[i]
        own = np.where(part == i, low, 0)
        solid |= ruled(own > 0.8 * np.median(own[:, x:x + w].max(axis=0))) > 0
    n, part, box, _ = cv2.connectedComponentsWithStats(solid.astype(np.uint8), connectivity=8)
    found = []
    for i, (x, _, w, h, _) in enumerate(box[1:], 1):
        if h > 0.2 * em + 0.01 * w:  # not a line: the sheet may be a little askew
            continue
        cols = np.arange(x, x + w)
        first = top + np.argmax(part[:, cols] == i, axis=0)
        last = len(d) - 1 - np.argmax(part[::-1, cols] == i, axis=0)
        above = [float(row(first - k, cols).mean()) for k in range(max(2, round(0.42 * em)), -1, -1)]
        if max(np.maximum.accumulate(above) - above) < 0.05:  # no lighter row between the letters and the line: it is their feet
            continue
        if w < 2.5 * em:  # long enough to be the feet of a few letters: it has to be lower than those of the rest of the row
            rest = np.delete(ink, np.s_[max(0, x - 2):x + w + 2], axis=1).sum(axis=1)
            feet = np.flatnonzero(rest > 0.5 * rest.max())
            if len(feet) and rest.max() > em and np.median(first + last) / 2 < feet[-1] + 0.06 * em:
                continue
        found.append((cols, first, last))
    out = []
    while found:
        found.sort(key=lambda f: -len(f[0]))
        cols, first, last = found[0]
        slope, y = np.polyfit(cols, (first + last) / 2, 1) if len(cols) > 4 * em else (0, float(np.median(first + last) / 2))
        at = lambda x: y + slope * x
        found = [f for f in found[1:] if abs(np.median((f[1] + f[2]) / 2 - at(f[0]))) > 0.12 * em]
        # The same line goes on where a descender or a darker letter hid it.
        every = np.arange(d.shape[1])
        on = np.max([row(at(every) + k, every) for k in (-1, 0, 1)], axis=0) > 0.75 * np.median(row(at(cols), cols))
        on = cv2.morphologyEx(on[None].astype(np.uint8), cv2.MORPH_CLOSE, np.ones((1, 2 * round(0.15 * em) + 1), np.uint8))
        half = max(1.0, float(np.median(last - first)) / 2)

        def edge(side):
            """How far the blurred line goes: to the first row almost without ink, or to the lightest one before the letters."""
            v = [np.percentile(row(at(cols) + side * (half + k), cols), 25) for k in range(1, max(3, round(0.2 * em)))]
            return half + next((k for k, q in enumerate(v) if q < 0.15), int(np.argmin(v)))

        up, down = edge(-1), edge(1)
        for x, end in _runs(ruled(on).astype(np.float32)):
            for a in range(x, end):
                y1, y2 = max(1, round(at(a) - up)), min(len(d), round(at(a) + down) + 1)
                d[y1:y2, a] = 0
                d[y1:max(y1, round(at(a) - half)), a] = ink[y1 - 1, a]  # what touches the line goes on straight
            if x > text[0] - em and end < text[1] + em:  # a longer one is the edge of a frame
                out.append((x, end))
    return out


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
    """Compares each word with the known fonts. None if the word has nothing to measure.

    w["lean"]: 0 upright, 1 italic; w["gap"] tells how different the two are.
    w["ink"], w["wide"]: logarithm of the ink and of the stroke width compared to the regular font; w["heavy"], w["thick"]: the same for the bold one.
    """
    for w in words:
        px = max(8, round(w["size"] * dpi / 72))
        up, it = (_sample(w["t"], px, serif, False, i) for i in (False, True))
        ink, w["lean"], w["ink"] = w["ink"], None, None
        if not up or not it or w["math"] or not re.search(r"\w", w["t"]) or not min(ink, w["stroke"], w["slant"], up[1], it[1]) > 0:
            continue
        if it[1] > 1.2 * up[1]:
            w["lean"], w["gap"] = log(w["slant"] / up[1]) / log(it[1] / up[1]), log(it[1] / up[1])
        base = it if (w["lean"] or 0) > LEANING else up
        bold = _sample(w["t"], px, serif, True, base is it)
        w["wide"], w["thick"] = log(w["stroke"] / base[0]), max(0.05, log(bold[0] / base[0]))
        w["ink"], w["heavy"] = log(ink / base[2] * (px / (w["size"] * dpi / 72)) ** 2), max(0.1, log(bold[2] / base[2]))


def _letters(w):
    return len(re.sub(r"\W", "", w["t"]))


def _bold_rows(rows, serif):
    """Share of the rows whose words are as wide as in the bold font, whatever the ink; None if the font of the page is too different.

    r["wider"] tells it for each row: above 0 bold, below regular."""
    fits = []
    for r in rows:
        words = [w for w in r["words"] if len(w["t"]) > 2 and not w["math"]]
        r["wider"] = 0
        if len(words) > 3:
            err = []
            for bold in (False, True):
                k = np.log([(w["x2"] - w["x1"]) / max(1, recon.text_width(w["t"], 10, serif, bold)) for w in words])
                err.append(float(np.abs(k - np.median(k)).mean()))
            r["wider"] = (err[0] - err[1]) / 0.002
            fits.append((r["wider"], min(err)))
    if len(fits) < 2 or np.median([e for _, e in fits]) > 0.022:
        for r in rows:
            r["wider"] = 0
        return None
    return float(np.mean([1 / (1 + np.exp(-v)) for v, _ in fits]))


def _weights(rows, serif):
    """What regular words measure on this page, how much bold ones add to it, and how uneven the ink is.

    Worn strokes are thicker and bold ones may be only a little more so, and a page can be mostly in bold: the two weights are looked for
    together, among all the words, instead of taking the usual one as regular. A photocopy has darker and lighter areas, that must not be
    taken for two weights: the width of the words, which wear does not change, tells how much of the page is bold. If the font is not known,
    two weights are believed only when they are well apart.
    """
    words = [w for r in rows for w in r["words"] if w["ink"] is not None]
    long = [w for w in words if _letters(w) > 2] or words
    if not long:
        return {"ink": 0, "wide": 0, "step": 1, "contrast": 1, "spread": 0.05, "usual": 0}
    ink, heavy = (np.array([w[k] for w in long]) for k in ("ink", "heavy"))
    share, best = _bold_rows(rows, serif), None
    for spread in (0.05, 0.08, 0.12, 0.17, 0.24):
        near = lambda v: np.exp(-0.5 * (v / spread) ** 2) * 0.05 / spread
        for regular in np.arange(-0.45, 0.75, max(0.01, spread / 5)):
            a = near(ink - regular)
            for step in (0.4, 0.5, 0.6, 0.75, 0.9, 1.05):
                b = near(ink - regular - step * heavy)
                doubt = 30 * max(0, 3 - step * np.median(heavy) / spread) if share is None else 0
                for p in (0.03, 0.3, 0.7, 0.97):
                    fit = np.log((1 - p) * a + p * b + 1e-3).sum() - 0.5 * ((regular - 0.1) / 0.15) ** 2 - (p > 0.9) * 4 - max(0, 0.6 - step) * 40 \
                        - (0.03 < p < 0.97) * doubt
                    if share is not None:
                        fit -= max(20, len(long)) * abs(float((b > a).mean()) - share)
                    if best is None or fit > best[0]:
                        best = fit, regular, step, spread, p
    _, regular, step, spread, p = best
    plain = [w for w in long if w["ink"] < regular + step * w["heavy"] / 2]
    of = lambda k, usual: statistics.median(w[k] for w in plain) if plain else usual
    return {"ink": regular, "wide": of("wide", regular), "step": step, "contrast": of("contrast", 1), "spread": spread, "usual": log(p / (1 - p))}


LEANING = 0.6  # between upright, 0, and italic, 1


def _evidence(w, page, coloured=False, wider=0):
    """How likely the word is bold and italic: above 0 yes, below no. Short words tell less, and so does the ink where it is uneven.

    wider: what the widths of its row say."""
    n, uneven = max(1, _letters(w)), 1 - (0.05 / page["spread"]) ** 2  # where the ink is even it needs no help
    out = {"b": uneven * 0.5 * (page["usual"] + max(-4, min(4, wider))), "i": 0.0}
    if w["ink"] is not None:
        if coloured and w["contrast"] < 0.85 * page["contrast"]:  # grey or coloured text has less ink whatever its weight
            v = (w["wide"] - page["wide"]) / w["thick"] / page["step"]
        else:
            v = (w["ink"] - page["ink"]) / w["heavy"] / page["step"]
        out["b"] += (v - 0.5) / ((0.12 + 0.25 / n) ** 2 + (page["spread"] ** 2 - 0.05 ** 2) / (w["heavy"] * page["step"]) ** 2)
    if w["lean"] is not None:
        out["i"] = (w["lean"] - LEANING) / ((0.15 + 0.15 / n) ** 2 + (0.05 / w["gap"]) ** 2)  # A, V and W lean both ways
    return out


def _settle(rows, key):
    """Style of every word of a block. A change needs evidence: a short word alone does not differ from its neighbours for a slip of the measure."""
    cost, back = [0.0, 0.0], []
    words = [(w, i == 0) for r in rows for i, w in enumerate(r["words"])]
    for w, first in words:
        change = 1.5 if first else 3
        came = [0 if cost[0] >= cost[1] - change else 1, 1 if cost[1] >= cost[0] - change else 0]
        back.append(came)
        v = max(-10.0, min(10.0, w["clue"][key])) / 2
        cost = [cost[came[k]] - (change if came[k] != k else 0) + (v if k else -v) for k in (0, 1)]
    k = int(cost[1] > cost[0])
    for (w, _), came in zip(reversed(words), reversed(back)):
        w[key], k = bool(k), came[k]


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
    if not 0.25 < (ys[0] + h / 2) / len(c) < 0.85 or ys[0] == 0:  # the foot of a number of the row above
        return None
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


def _unread(runs, words, em, serif):
    """How many intervals, at the start of a row, are ink that the text does not have: a number set apart, as in "4)   that he can"."""
    n = next((i + 1 for i, (a, z) in enumerate(zip(runs, runs[1:])) if z[0] - a[1] > 0.4 * em), 0)
    if not n or len(words) < 2 or runs[n - 1][1] - runs[0][0] > 1.8 * em:
        return 0

    widths = [max(1, recon.text_width(w, 10, serif)) for w in words]
    misfit = lambda runs: _misfit(words, widths, split_words(runs, widths, recon.text_width(" ", 10, serif), em / 0.78))
    return n if misfit(runs[n:]) < 0.5 * misfit(runs) else 0


def _misfit(words, widths, boxes):
    """How far the words are from the widths the fonts give them: about 0.02 if they are in the right places."""
    k = np.log([(z - a) / v for w, v, (a, z) in zip(words, widths, boxes or []) if z > a and len(w) > 1] or [1, 9])
    return float(np.abs(k - np.median(k)).mean())


def _boxes(d, runs, words, widths, space, height):
    """Where each word is. Blur can close the space between two words: if they do not fit, they are looked for in the darkest part of the ink."""
    boxes = split_words(runs, widths, space, height)
    error = _misfit(words, widths, boxes)
    for level in (0.5, 0.65) if error > 0.06 else ():
        inner = [(a + runs[0][0], z + runs[0][0]) for a, z in _runs(d[:, runs[0][0]:runs[-1][1]], level)]
        found = split_words(inner, widths, space, height)
        if (e := _misfit(words, widths, found)) < 0.7 * error:
            mid = [runs[0][0], *((a[1] + b[0] + 1) // 2 for a, b in zip(found, found[1:])), runs[-1][1]]
            boxes, error = [(max(a - 2, m), min(z + 2, n)) for (a, z), m, n in zip(found, mid, mid[1:])], e  # with their faint edges
    return boxes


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
    out, fine = [], min(1, FINE / dpi)
    for n, r in enumerate(lines):
        ws = [w for w, o in zip(words, own) if o == n]
        if not ws:
            continue
        x1, y1 = (min(l["bbox"][k] for l in r) for k in (0, 1))
        x2, y2 = (max(l["bbox"][k] for l in r) for k in (2, 3))
        em = 0.78 * (y2 - y1) * fine
        free = max((t[2] for t in taken if t is not b["bbox"] and t[2] <= x1 + 2 and t[1] < y2 and t[3] > y1), default=0)
        left = max(0, int(max(free, min(x1, b["bbox"][0]) - 2.5 * em / fine)))
        d, contrast = darkness(_reduce(img[max(0, int(y1)):int(y2) + 1, left:int(x2 + 1.3 * em / fine) + 7], fine))
        under = underlines(d, em, ((x1 - left) * fine, (x2 - left) * fine))
        d = d[:, :round((x2 - left) * fine) + 6]
        runs = _runs(d)
        # What is left of the text counts only if it looks like a bullet.
        # The box of a text that goes around a picture has the picture inside: there only the line tells where the text begins.
        edge, mark = ((x1 if free > b["bbox"][0] else min(x1, b["bbox"][0])) - left) * fine - 2, None
        faint = _runs(d, 0.2) if b["type"] == "text" else []  # hollow bullets are light
        start = next((k for k, v in enumerate(faint) if v[1] > edge), len(faint))
        for k in dict.fromkeys((max(0, start - 1), start)):
            if mark := _bullet(d, faint[k:], em, ws[0]):
                start = k
                break
        runs = [v for v in runs if v[0] >= mark[1]] if mark else [v for v in runs if v[1] > edge]
        if not runs:
            continue
        row = {"x1": left + runs[0][0] / fine, "x2": left + runs[-1][1] / fine, "y1": y1, "y2": y2, "mark": None, "words": []}
        if mark:
            row["mark"], row["mx"] = mark[0], left + faint[start][0] / fine
            if len(ws) > 1 and ws[0] in GLYPHS:
                ws = ws[1:]
        elif b["type"] == "text" and (n := _unread(runs, ws, em, serif)):
            a, z = left + runs[0][0] / fine, left + runs[n - 1][1] / fine
            text, score = layout.read_line(imaging.crop(img, [a, y1, z, y2], round(4 / fine)))
            if ORDERED.fullmatch(text) and score > 0.6:
                ws = [text, *ws]
            else:  # not a number: the words do not begin here
                runs = runs[n:]
        widths = [max(1, recon.text_width(w, 10, serif)) for w in ws]
        boxes = _boxes(d, runs, ws, widths, recon.text_width(" ", 10, serif), (y2 - y1) * fine)
        if boxes is None:  # letters all joined: position from the widths only
            wide, x, boxes = (runs[-1][1] - runs[0][0]) / (sum(widths) + 2.5 * (len(widths) - 1)), runs[0][0], []
            for v in widths:
                boxes.append((int(x), int(x + v * wide) + 1))
                x += (v + 2.5) * wide
        for w, (a, z) in zip(ws, boxes):
            c = d[:, a:z]
            row["words"].append({"t": w, "x1": left + a / fine, "x2": left + z / fine, "u": sum(max(0, min(z, e) - max(a, s)) for s, e in under) > 0.6 * (z - a), "math": bool(re.search(r"\$.*[\\^_={}].*\$|\\\(", w)),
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


def _sizes(rows, dpi, serif):
    """Sets the size of each row and returns the one of most of the text: a title and its subtitle can be in the same box."""
    groups = []
    for r in rows:
        long = sum(_letters(w) for w in r["words"] if len(w["t"]) > 2 and not w["math"])
        size = _size([r], dpi, serif) if long > 7 else None  # too short to tell: as the row above
        if size and groups and groups[-1]["sizes"] and abs(size / statistics.median(groups[-1]["sizes"]) - 1) > 0.13 or not groups:
            groups.append({"rows": [], "sizes": [], "long": 0})
        groups[-1]["rows"].append(r)
        groups[-1]["long"] += long
        if size:
            groups[-1]["sizes"].append(size)
    for g in groups:
        g["size"] = _size(g["rows"], dpi, serif)
    main = max((g for g in groups if g["size"]), key=lambda g: g["long"])["size"]
    for g in groups:
        for r in g["rows"]:
            r["size"] = g["size"] if g["size"] and abs(g["size"] / main - 1) > 0.13 else main
    return main


# ---- Paragraphs ----

def _marker(row, words):
    """Marker of a list item and the words that follow it."""
    first = words[0]
    if row["mark"]:
        return row["mark"], words
    if len(words) > 1 and (ORDERED.fullmatch(first["t"]) or first["t"] in "-–—•●○■□▪▫◦‣▸►➢✓❖·*"):
        return first["t"], words[1:]
    return None, words


def _edges(found, columns):
    """Left and right side of the text of each column {column: (left, right)}: boxes are wider than their text, and a stamp or a number can stick out."""
    out = {}
    for col in {columns[b["id"]] for b, _ in found}:
        long = [r for b, rows in found if b["type"] == "text" and columns[b["id"]] == col for r in rows if r["x2"] - r["x1"] > 0.6 * (col[1] - col[0])]
        out[col] = (min(r["x1"] for r in long), max(r["x2"] for r in long)) if len(long) > 2 else col
    return out


def _paragraphs(b, rows, col, box, em, serif):
    """Splits the rows into paragraphs. Sides of the column in pixels, col: of its text, box: of its boxes."""
    cx1, cx2 = col
    items = []
    for r in rows:
        mark, words = _marker(r, r["words"]) if b["type"] == "text" else (None, r["words"])
        look = _style(r["words"][0]) if mark and not r["mark"] else ""
        mx = r["mx"] if r["mark"] else r["x1"]
        items.append({**r, "marker": mark, "mx": mx, "words": words, "all": r["words"], "x1": words[0]["x1"], "mark_style": look})
    free = [r for r in items if not r["marker"]]
    align, listed = "left", len(free) < len(items)
    if not listed:
        align = next((a for a in (_alignment(items, col, em), _alignment(items, box, em)) if a != "left"), "left")
    rights = [r["x2"] for r in items]
    edge = max(rights)
    narrow = len(items) > 2 and sum(edge - x < 0.08 * (edge - items[0]["x1"]) for x in rights[:-1]) * 2 >= len(items) - 1
    limit = edge if narrow and align == "left" and not listed else max(cx2, edge)
    for r in items:  # where the text goes around a picture its rows are shorter
        mine = [s["x2"] for s in items if s["beside"] == r["beside"]]
        r["limit"] = limit if r["beside"] is None else max(mine) if len(mine) > 1 else r["beside"]
    pitch = statistics.median(z["y1"] - a["y1"] for a, z in zip(items, items[1:])) if len(items) > 1 else 0
    space, slim = recon.text_width(" ", em, serif), edge < limit - 1.5 * em
    out = []
    for prev, r in zip([None, *items], items):
        wants = bool(prev and SHORT.fullmatch(prev["words"][-1]["t"]))
        ended = bool(prev) and prev["words"][-1]["t"][-1] in ".:;!?" and not wants
        if prev and not ended and r["marker"] and not r["mark"] and ORDERED.fullmatch(r["marker"]) and prev["limit"] - prev["x2"] < 2 * em:
            r.update(marker=None, words=r["all"], x1=r["mx"])  # "art. 5, n." and "1) of the law" on the next row
        new = prev is None or bool(r["marker"])
        if not new:
            p, first = out[-1], r["words"][0]
            room = prev["limit"] - prev["x2"] if align == "left" else cx2 - cx1 - (prev["x2"] - prev["x1"])
            # In a box narrower than the others a sentence that goes on after a long row is not a new paragraph.
            goes_on = align == "left" and prev["x2"] - prev["x1"] > 10 * em and not ended and (wants or slim and first["t"][0].islower())
            new = r["y1"] - prev["y1"] > 1.4 * pitch or r["size"] != prev["size"] \
                or space + first["x2"] - first["x1"] + 0.3 * em <= room and not goes_on \
                or align == "left" and not p["marker"] and r["x1"] > min(q["x1"] for q in p["rows"]) + 0.8 * em
            if not new and p["marker"] and r["x1"] < p["mx"] + 0.3 * em:
                if p["rows"][0]["mark"] or len(p["rows"]) > 1:
                    new = True
                else:  # "1) " and a text that goes on under the number: a paragraph like the others
                    p["marker"], p["rows"][0] = None, {**prev, "words": prev["all"], "x1": prev["mx"]}
        if new:
            own = max(5.0, round(r["size"] * 2) / 2)
            out.append({"rows": [], "align": align, "limit": limit, "em": em, "space": space / em, "pitch": pitch, **({"size": own} if own != b["style"]["size"] else {}), "marker": r["marker"], "mark_style": r["mark_style"], "mx": r["mx"], "before": max(0, r["y1"] - prev["y1"] - pitch) if prev else 0})
        out[-1]["rows"].append(r)
    return out


def _place(p, col):
    """Indents of a paragraph in the column, and its text."""
    rows, a, limit, pitch = p.pop("rows"), p["align"], p.pop("limit"), p.pop("pitch")
    del p["space"]
    lefts, em = [r["x1"] for r in rows], p.pop("em")
    x = min(lefts[1:]) if len(rows) > 1 and not p["marker"] else lefts[0]
    p.update(x=x, first=0, pad=0, runs=_join(rows))
    if a in ("left", "justify"):
        p["first"] = lefts[0] - x if abs(lefts[0] - x) > 0.5 * em else 0
        if a == "justify":
            limit = max(r["x2"] for r in rows[:-1])
        p["pad"] = max(0, col[1] - limit) if a == "justify" or len(rows) > 2 else 0
    else:
        p["x"] = col[0]
    if p["before"] < 0.3 * pitch:
        p["before"] = 0


def _wide(p):
    """How much wider than the natural ones are the spaces of a paragraph, without its last row, as a part of the size."""
    gaps = lambda rows: [(z["x1"] - a["x2"]) / p["em"] for r in rows for a, z in zip(r["words"], r["words"][1:])]
    full, last = gaps(p["rows"][:-1]), gaps(p["rows"][-1:])
    return statistics.mean(full) - (statistics.mean(last) if len(last) > 2 else p["space"] + 0.05) if full else 0  # letters have some room at their sides


def _justify(paras):
    """Finds the justified paragraphs of a column. Their rows, but the last, all end at the same place, which in a bent sheet changes along the page.

    One or two rows can get there by chance: it needs wider spaces too, or a page where the other paragraphs are justified. The page can also have
    narrower texts, beside the pictures: a row is compared only with those that end where it does."""
    paras, sure, ragged, short = [p for p in paras if p["align"] == "left" and len(p["rows"]) > 1], [], 0, []
    for p in paras:
        ends = [r["x2"] for r in p["rows"][:-1]]
        out = sum(abs(x - statistics.median(ends[max(0, i - 2):i + 3])) > 0.2 * p["em"] for i, x in enumerate(ends))
        if len(ends) > 1 and out > len(ends) // 5:
            ragged += 1
        elif len(ends) > 2 or len(ends) == 2 and _wide(p) > 0.04:
            p["align"] = "justify"
            sure += [r for r in p["rows"][:-1] if r["beside"] is None]
        else:
            short.append(p)
    usual = sum(p["align"] == "justify" and p["rows"][0]["beside"] is None for p in paras) > 2 * ragged
    for p in short:
        r = p["rows"][-2]
        same = lambda x: abs(r["x2"] - x) < 0.35 * p["em"]
        near = r["beside"] is None and sum(same(s["x2"]) for s in sorted(sure, key=lambda s: abs(s["y1"] - r["y1"]))[:12]) > 1
        if near and usual or (near or same(r["limit"])) and _wide(p) > 0.06:
            p["align"] = "justify"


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
        if spread(lefts) > em or min(lefts) - cx1 < em or spread(rights) > em:
            return "left"
    a, z, tol = min(lefts) - cx1, cx2 - max(rights), max(6, (cx2 - cx1) * 0.02)
    if a > 2 * tol and abs(a - z) < max(2 * tol, 0.06 * (cx2 - cx1)):
        return "center"
    return "right" if a > 4 * tol and z < tol else "left"


def _style(w):
    return "".join(k for k in "biu" if w[k])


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
        style = _style(w)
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


def format_page(img, page, serif, columns):
    """Adds b["paras"] to the blocks with text and corrects size and text. columns: {block id: (left, right)}."""
    dpi, found = page["dpi"], []
    taken = [b["bbox"] for b in page["blocks"]]
    figures = [b["bbox"] for b in page["blocks"] if b["type"] in config.DESCRIBED]
    for b in page["blocks"]:
        if b["type"] in config.DESCRIBED or not b.get("lines") or not b["text"].strip():
            continue
        rows = _rows(img, b, dpi, serif, taken)
        if rows and _size(rows, dpi, serif):
            _sizes(rows, dpi, serif)
            for r in rows:
                h = r["y2"] - r["y1"]  # a picture has some blank space around it
                r["beside"] = min((x1 for x1, y1, _, y2 in figures if y1 - h < r["y2"] and y2 + h > r["y1"] and x1 > r["x2"] - h / 2), default=None)
                for w in r["words"]:
                    w["size"] = r["size"]
                _look(r["words"], serif, min(dpi, FINE))
            found.append((b, rows))
    edges = _edges(found, columns)
    page_ = _weights([r for _, rows in found for r in rows], serif)
    for b, rows in found:
        for r in rows:
            for w in r["words"]:
                w["clue"] = _evidence(w, page_, bool(b["style"].get("color")), r["wider"])
        for key in "bi":
            _settle(rows, key)
        size = _sizes(rows, dpi, serif)
        b["style"]["size"] = max(5.0, round(size * 2) / 2)
        b["style"]["lines"] = len(rows)
        b["style"]["bold"] = False  # from here on each run says it
        b["paras"] = _paragraphs(b, rows, edges[columns[b["id"]]], columns[b["id"]], size * dpi / 72, serif)
    for col in edges:
        _justify([p for b, _ in found if columns[b["id"]] == col for p in b["paras"]])
    for b, _ in found:
        for p in b["paras"]:
            _place(p, columns[b["id"]])
    sizes = [b["style"]["size"] for b, _ in found if b["type"] == "text"]
    number_lists(page["blocks"], (statistics.median(sizes) if sizes else 11) * dpi / 72)
    for b, _ in found:
        b["text"] = plain(b["paras"])

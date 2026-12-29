"""Page reconstruction: horizontal bands, columns, font size and alignment."""
import re
import statistics
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import DESCRIBED
from .layout import inside
from .textfmt import plain

FONTS = "/usr/share/fonts/truetype/liberation/Liberation"


@lru_cache(maxsize=512)
def font(serif, bold, px, italic=False):
    style = ("Bold" if bold else "") + ("Italic" if italic else "") or "Regular"
    return ImageFont.truetype(f"{FONTS}{'Serif' if serif else 'Sans'}-{style}.ttf", px)


def text_width(s, pt, serif=False, bold=False, italic=False):
    return font(serif, bold, 100, italic).getlength(s) * pt / 100


def _ink(gray):
    m = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    ys, xs = np.where(m > 0)
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1] if len(ys) else None


def serif_score(img, line):
    """Compares the scanned line with the same text set with and without serifs. Positive: with serifs."""
    x1, y1, x2, y2 = (int(v) for v in line["bbox"])
    c = img[max(0, y1 + 3):y2 - 3, max(0, x1 + 3):x2 - 3]
    a = _ink(cv2.cvtColor(c, cv2.COLOR_BGR2GRAY)) if min(c.shape[:2]) > 8 else None
    if a is None:
        return 0.0
    size = (max(8, round(a.shape[1] * 32 / a.shape[0])), 32)
    vec = lambda m: cv2.GaussianBlur(cv2.resize(m, size, interpolation=cv2.INTER_AREA).astype(np.float32), (3, 3), 0).ravel()
    fit, va = [], vec(a)
    for serif in (True, False):
        f = font(serif, False, 64)
        im = Image.new("L", (int(f.getlength(line["text"])) + 40, 110), 255)
        ImageDraw.Draw(im).text((10, 15), line["text"], 0, f)
        b = _ink(np.array(im))
        if b is None:
            return 0.0
        fit.append(float(np.corrcoef(va, vec(b))[0, 1]))
    return fit[0] - fit[1] if max(fit) > 0.6 else 0.0


def page_serif(img, blocks):
    """One choice per page: single lines are not enough to decide."""
    ls = [l for b in blocks if b["type"] in ("text", "title", "heading") for l in b.get("lines", [])
          if l["score"] > 0.95 and 4 < len(l["text"]) < 90]
    s = [v for v in (serif_score(img, l) for l in ls[:30]) if v]
    return bool(s) and sum(s) / len(s) > 0.05


def wrap_count(s, pt, width, serif=False, bold=False):
    n, sp = 0, text_width(" ", pt, serif, bold)
    for par in s.split("\n"):
        n, cur = n + 1, 0.0
        for w in par.split():
            wl = text_width(w, pt, serif, bold)
            if cur and cur + sp + wl > width:
                n, cur = n + 1, wl
            else:
                cur += (sp if cur else 0) + wl
    return n


def _groups(items, lo, hi, gap):
    """Groups the items whose [lo, hi] intervals overlap by more than gap."""
    out = []
    for b in sorted(items, key=lambda b: b["bbox"][lo]):
        if out and b["bbox"][lo] < out[-1]["hi"] - gap:
            out[-1]["items"].append(b)
            out[-1]["hi"] = max(out[-1]["hi"], b["bbox"][hi])
        else:
            out.append({"lo": b["bbox"][lo], "hi": b["bbox"][hi], "items": [b]})
    return out


def bands(blocks, page_w, page_h):
    """Splits the page into bands [{cols: [{x1, x2, blocks}]}]; each band has one or more columns."""
    tol = page_h * 0.004
    out = []
    for row in _groups(blocks, 1, 3, tol):
        cols = _groups(row["items"], 0, 2, page_w * 0.006)
        cur = [{"x1": c["lo"], "x2": c["hi"], "blocks": sorted(c["items"], key=lambda b: b["bbox"][1])} for c in cols]
        prev = out[-1]["cols"] if out else None
        if prev and (len(prev) > 1 or len(cur) > 1):
            merged = _merge(prev, cur, page_w)
            if merged:
                out[-1]["cols"] = merged
                continue
        out.append({"cols": cur})
    return [{"cols": b["cols"], "y1": min(x["bbox"][1] for c in b["cols"] for x in c["blocks"]),
             "y2": max(x["bbox"][3] for c in b["cols"] for x in c["blocks"])} for b in out]


def widen(f, right, page_w):
    """Widens the columns that only hold figures up to the next one, to make room for descriptions."""
    cols = f["cols"]
    if len(cols) < 2:
        return cols
    out = []
    for i, c in enumerate(cols):
        lim = cols[i + 1]["x1"] - page_w * 0.025 if i + 1 < len(cols) else right
        wide = all(b["type"] in ("image", "chart", "signature", "stamp", "table", "formula", "caption") for b in c["blocks"])
        out.append({**c, "x2": max(c["x2"], lim) if wide else c["x2"]})
    return out


def harmonize(blocks):
    """Gives the same size to paragraphs that only differ by measurement error."""
    for kind in ("text", "heading"):
        txt = [b["style"] for b in blocks if b["type"] == kind and b.get("style", {}).get("size")]
        if len(txt) > 1:
            mid = statistics.median_low([s["size"] for s in txt])
            for s in txt:
                if abs(s["size"] - mid) <= 0.13 * mid:
                    s["size"] = mid
            leads = [s["leading"] for s in txt if s.get("leading") and s["size"] == mid]
            usual = statistics.median_low(leads) if len(leads) > 1 else None
            for s in txt:
                if usual and s.get("leading") and abs(s["leading"] - usual) <= 0.1 * usual:
                    s["leading"] = usual


def body_size(blocks):
    """Usual size of the text, in points. Formulas are set in this size too."""
    sizes = [b["style"]["size"] for b in blocks if b["type"] == "text" and (b.get("style") or {}).get("size")]
    return statistics.median(sizes) if sizes else 11


def _merge(a, b, page_w):
    """Merges two consecutive bands if they share the same gutters."""
    big, small = (a, b) if len(a) >= len(b) else (b, a)
    slot = {}
    for i, c in enumerate(small):
        hit = [k for k, g in enumerate(big)
               if min(c["x2"], g["x2"]) - max(c["x1"], g["x1"]) > page_w * 0.01]
        if len(hit) != 1 or hit[0] in slot.values():
            return None
        slot[i] = hit[0]
    if len(small) == 1 and len(big) > 1:
        # A short title above the columns does not belong to the first one.
        c, g = small[0], big[slot[0]]
        if any(x["type"] in ("title", "heading", "header", "footer", "page_number") for x in c["blocks"]) \
                or c["x2"] > g["x2"] + page_w * 0.02 or c["x1"] < g["x1"] - page_w * 0.02:
            return None
    inv = {v: k for k, v in slot.items()}
    out = []
    for k, g in enumerate(big):
        s = small[inv[k]] if k in inv else None
        parts = [p for p in ((g, s) if big is a else (s, g)) if p]
        out.append({"x1": min(p["x1"] for p in parts), "x2": max(p["x2"] for p in parts),
                    "blocks": [x for p in parts for x in p["blocks"]]})
    return out


def reading_order(blocks, page_w, page_h, model_order):
    if model_order:
        return blocks
    return [b for f in bands(blocks, page_w, page_h) for c in f["cols"] for b in c["blocks"]]


def attach_lines(blocks, lines):
    """Assigns each line read by the classic OCR to the block that contains it, a text and the smallest one if there are more."""
    rest, area = [], lambda b: (b["bbox"][2] - b["bbox"][0]) * (b["bbox"][3] - b["bbox"][1])
    for l in lines:
        best = max(blocks, key=lambda b: (round(inside(l["bbox"], b["bbox"]), 1), b["type"] not in DESCRIBED, -area(b)), default=None)
        if best is not None and inside(l["bbox"], best["bbox"]) > 0.5:
            best.setdefault("lines", []).append(l)
        else:
            rest.append(l)
    return rest


def text_area(b, blocks, pad=8):
    """Area to read for a block of text: boxes can overlap, and a line of the next one would be transcribed twice."""
    x1, y1, x2, y2 = b["bbox"]
    top, end = y1 - pad, y2 + pad
    own = b.get("lines") or []
    if not own:
        return [x1 - pad, top, x2 + pad, end]
    first, last = min(l["bbox"][1] for l in own), max(l["bbox"][3] for l in own)
    mid = lambda l: (l["bbox"][1] + l["bbox"][3]) / 2
    for o in blocks:
        for l in o.get("lines") or [] if o is not b else []:
            a, z = l["bbox"][0], l["bbox"][2]
            if min(x2, z) - max(x1, a) < 0.3 * (z - a):
                continue
            if mid(l) > max(map(mid, own)):
                end = min(end, (last + l["bbox"][1]) / 2)
            elif mid(l) < min(map(mid, own)):
                top = max(top, (first + l["bbox"][3]) / 2)
    return [x1 - pad, top, x2 + pad, end]


def read_areas(blocks, lines):
    """What each block shows of the page: {id: box}. Where two texts overlap, each line belongs to one of them only."""
    own = [{k: v for k, v in b.items() if k != "lines"} for b in blocks]
    attach_lines(own, lines)
    return {b["id"]: b["bbox"] if b["type"] in DESCRIBED else text_area(b, own, 0) for b in own}


def unread(b):
    """A text that its model did not read. An empty box has nothing to show."""
    return b["type"] not in DESCRIBED and b["status"] == "failed" and not b["text"] and not any(n["key"] == "blank_box" for n in b.get("notes") or [])


def visual_rows(lines):
    return [[i for i in g["items"]] for g in _groups(lines, 1, 3, statistics.median(
        l["bbox"][3] - l["bbox"][1] for l in lines) * 0.5)] if lines else []


def style_text(b, col, dpi, serif=False):
    """Size, leading and alignment: derived from the measured lines, not made up."""
    x1, y1, x2, y2 = b["bbox"]
    st = b.setdefault("style", {})
    rows = visual_rows(b.get("lines", []))
    n = max(1, len(rows))
    k = 72 / dpi
    txt = plain(b.get("text") or "")
    bold = st.get("bold", b["type"] in ("title", "heading"))
    width, height = (x2 - x1) * k, (y2 - y1) * k
    if rows:
        spans = [(min(i["bbox"][0] for i in r), max(i["bbox"][2] for i in r),
                  max(i["bbox"][3] - i["bbox"][1] for i in r)) for r in rows]
        tops = [min(i["bbox"][1] for i in r) for r in rows]
        pitch = statistics.median(b - a for a, b in zip(tops, tops[1:])) * k if n > 1 else None
        cap = statistics.median(s[2] for s in spans) * k * 0.92
    else:
        spans, pitch, cap = [], None, max(6, min(12, height / n * 0.8))
    lo, hi = 5.0, max(5.5, min(cap, 72))
    if txt:
        for _ in range(12):  # largest size that keeps the original number of lines
            mid = (lo + hi) / 2
            ok = wrap_count(txt, mid, width * 1.01, serif, bold) <= max(n, txt.count("\n") + 1)
            lo, hi = (mid, hi) if ok else (lo, mid)
    size = round(lo * 2) / 2
    if hi - lo < 0.1 and abs(lo - min(cap, 72)) < 0.2:
        size = round(min(cap, 72) * 2) / 2
    st["size"], st["serif"] = max(5.0, size), serif
    if pitch and 0.9 * size < pitch < 3 * size:
        st["leading"] = round(pitch, 1)
    st["align"] = "left"
    cx1, cx2 = col
    tol = max(6, (cx2 - cx1) * 0.02)
    if len(spans) >= 3:
        lefts = [s[0] for s in spans]
        rights = [s[1] for s in spans[:-1]]
        mids = [(s[0] + s[1]) / 2 for s in spans]
        if max(rights) - min(rights) < tol and max(lefts[1:]) - min(lefts[1:]) < tol:
            st["align"] = "justify"
        elif max(mids) - min(mids) < tol and max(lefts) - min(lefts) > 2 * tol:
            st["align"] = "center"
        elif max(s[1] for s in spans) - min(s[1] for s in spans) < tol and max(lefts) - min(lefts) > 3 * tol:
            st["align"] = "right"
    else:
        a = min((s[0] for s in spans), default=x1) - cx1
        z = cx2 - max((s[1] for s in spans), default=x2)
        if a > 2 * tol and abs(a - z) < max(2 * tol, 0.06 * (cx2 - cx1)):
            st["align"] = "center"
        elif a > 4 * tol and z < tol:
            st["align"] = "right"
        elif a > 2 * tol:
            st["indent"] = round(a * k, 1)


# Labels such as "Figure 1", in Italian, English and Polish.
LABEL = re.compile(r"^\W*(fig(?:ura|ure|\.)?|graf(?:ico)?\.?|immagine|foto|chart|image|tab(?:ella|ela|le|\.)?|rys(?:unek|\.)?|wykres|zdj(?:ęcie|\.)|fot(?:ografia|\.)?|schemat)"
                   r"\s*[\dIVX]+[\d.a-z]*\W*", re.I)


def says_something(text):
    """False for a bare label, for example "Figure 1": it does not say what is shown."""
    label = LABEL.match(text)
    return len(re.findall(r"[^\W\d_]{2,}", text[label.end():] if label else text)) >= 2


def own_captions(blocks, page_h):
    """{figure id: caption id} for images and charts with a meaningful caption of their own.

    A label with no other text ("Figure 1") says nothing about the content and does not count.
    """
    out = {}
    for c in blocks:
        text = plain(c.get("text") or "").strip()
        label = LABEL.match(text)
        # The layout sometimes classifies the caption as text: in that case the label is required.
        if c.get("raw") == "vision_footnote" or not (c["type"] == "caption" or c["type"] == "text" and label):
            continue
        near = []
        for f in blocks:
            if f["type"] not in ("image", "chart", "table"):
                continue
            gap, side = _beside(c["bbox"], f["bbox"])
            if side and gap < 0.04 * page_h:
                near.append((max(0, gap), side, f))
        if not near:
            continue
        gap, side, best = min(near, key=lambda n: n[0])
        table = label and label.group(1).lower().startswith("tab")
        if best["type"] == "table" or table or not says_something(text):
            continue
        for g, s, f in near:  # one caption can serve several figures side by side
            if s == side and g <= gap + 0.01 * page_h and f["type"] != "table":
                out[f["id"]] = c["id"]
    return out


def _beside(c, f):
    """Distance and side of the caption relative to the figure; side is None if they are not aligned."""
    ox = min(c[2], f[2]) - max(c[0], f[0])
    oy = min(c[3], f[3]) - max(c[1], f[1])
    if ox >= 0.4 * min(c[2] - c[0], f[2] - f[0]):
        return (c[1] - f[3], "below") if c[1] + c[3] > f[1] + f[3] else (f[1] - c[3], "above")
    if oy >= 0.6 * (c[3] - c[1]):
        return (c[0] - f[2], "right") if c[0] > f[0] else (f[0] - c[2], "left")
    return 0, None

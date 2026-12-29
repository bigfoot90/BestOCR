"""Comparison between the image of the rebuilt page and the deskewed original, over the whole page.

It looks for the pieces of the original that were left out. Nothing is read again, unless the words have to be checked too: PP-OCRv6 can
read both images, to compare the two readings, or a decision model can give its opinion on each box.
Descriptions and transcriptions added by the app are left out of the compared page.
"""
import copy
import ctypes
import re

import cv2
import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as raw
from rapidfuzz.distance import Levenshtein

from . import additions, config, export, layout, missing, recon, verify

NOT_READ = config.VISUAL | {"formula"}  # crops identical to the original, or content PP-OCR cannot read
BULLETS = re.compile("[•◦∘⚬∙▪▫■□●○。·]")  # PP-OCRv6 often misses or confuses bullet symbols, so they are left out of the comparison
IMAGE = {"id": "image", "engine": "image"}  # no check of the words
SAME = 0.4  # threshold of the opinions in the results of earlier versions
RED, BLUE = (44, 0, 240), (200, 90, 20)


def strip(page):
    """Copy of the page without the content added by the app."""
    p = {**page, "blocks": copy.deepcopy(page["blocks"])}
    for b in p["blocks"]:
        b["description"] = ""
        if recon.unread(b):  # its picture would look like the original, but the text is missing
            b["status"] = "ok"
        if b["type"] in config.VISUAL:
            b["text"], b["table"] = "", None
    return p


def render(page, rdir, phrases=()):
    """Page as in the downloadable PDF. Returns the image, the block positions {id: (x, y)} and where the phrases are, in pixels of the original."""
    pdf = pdfium.PdfDocument(export.office(export.docx({"pages": [page]}, rdir, bookmarks=True), "pdf", [page]))
    try:
        sheets, tops, spots, s = [], [], [], None
        for sheet in pdf:
            s = page["w"] / sheet.get_width()
            tops.append(sum(i.shape[0] for i in sheets))
            sheets.append(sheet.render(scale=s, rev_byteorder=False).to_numpy()[:, :, :3].copy())
            spots += [[x1 * s, tops[-1] + (sheet.get_height() - y2) * s, x2 * s, tops[-1] + (sheet.get_height() - y1) * s]
                      for x1, y1, x2, y2 in (_places(sheet, phrases) if phrases else [])]
        pos = {}
        for b in page["blocks"]:
            d = raw.FPDF_GetNamedDestByName(pdf.raw, b["id"].encode())
            if not d:
                continue
            i = raw.FPDFDest_GetDestPageIndex(pdf.raw, d)
            has, v = [ctypes.c_int() for _ in range(3)], [ctypes.c_float() for _ in range(3)]
            if i >= 0 and raw.FPDFDest_GetLocationInPage(d, *has, *v):
                pos[b["id"]] = (v[0].value * s, tops[i] + (pdf[i].get_height() - v[1].value) * s)
        width = max(i.shape[1] for i in sheets)
        sheets = [cv2.copyMakeBorder(i, 0, 0, 0, width - i.shape[1], cv2.BORDER_CONSTANT, value=(255,) * 3) for i in sheets]
        return np.vstack(sheets), pos, spots
    finally:
        pdf.close()


def _places(sheet, phrases):
    """Boxes of the phrases in a sheet of the PDF, one for each line: [x1, y1, x2, y2] in points, from the bottom."""
    chars, text, owner, out = sheet.get_textpage(), "", [], []
    for i in range(chars.count_chars()):
        k = additions.bare(chr(raw.FPDFText_GetUnicode(chars.raw, i)))
        text, owner = text + k, owner + [i] * len(k)
    for phrase in map(additions.bare, phrases):
        at = text.find(phrase)
        while at >= 0:
            rows = []
            for i in dict.fromkeys(owner[at:at + len(phrase)]):
                x1, y1, x2, y2 = chars.get_charbox(i, loose=True)
                if rows and x1 >= rows[-1][0] and min(y2, rows[-1][3]) > max(y1, rows[-1][1]):
                    rows[-1] = [rows[-1][0], min(y1, rows[-1][1]), x2, max(y2, rows[-1][3])]
                else:
                    rows.append([x1, y1, x2, y2])
            out += rows
            at = text.find(phrase, at + len(phrase))
    return out


def without(img, blocks, hidden, pad):
    """The page with the boxes left out by the user painted white. What is in no box stays."""
    out = img.copy()
    for paint in (True, False):  # then the other boxes are put back, because boxes may overlap
        for b in blocks:
            if (b["type"] in hidden) == paint:
                x1, y1, x2, y2 = (int(v) for v in b["bbox"])
                a = np.s_[max(0, y1 - pad):y2 + pad, max(0, x1 - pad):x2 + pad]
                out[a] = 255 if paint else img[a]
    return out


def unmerge(img, lines, boxes):
    """Reads again, one box at a time, the lines that the OCR has joined across two columns."""
    out = []
    for l in lines:
        x1, y1, x2, y2 = l["bbox"]
        hit = sorted((b for b in boxes.values() if _shared(l["bbox"], b) > 0.15 * (x2 - x1) * (y2 - y1)), key=lambda b: b[0])
        apart = all(b[0] - a[0] > 0.5 * (a[2] - a[0]) and b[0] > a[2] - 0.2 * (a[2] - a[0]) for a, b in zip(hit, hit[1:]))
        if len(hit) < 2 or not apart:
            out.append(l)
            continue
        cuts = [x1 - 4] + [(a[2] + b[0]) / 2 for a, b in zip(hit, hit[1:])] + [x2 + 4]
        top, parts = max(0, int(y1) - 4), []
        for a, b in zip(cuts, cuts[1:]):
            left = max(0, int(a))
            part = cv2.copyMakeBorder(img[top:int(y2) + 4, left:int(b)], 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=(255,) * 3)
            parts += [{**p, "bbox": [p["bbox"][0] + left - 20, p["bbox"][1] + top - 20, p["bbox"][2] + left - 20, p["bbox"][3] + top - 20]}
                      for p in layout.ocr_lines(part)]
        out += parts or [l]
    return out


def assign(lines, blocks, boxes):
    """Assigns each line to a box: {id: lines}. Lines outside every box are ignored."""
    out = {b["id"]: [] for b in blocks}
    for l in lines:
        x1, y1, x2, y2 = l["bbox"]
        best = max(boxes, default=None, key=lambda i: _shared(l["bbox"], boxes[i]))
        if best and _shared(l["bbox"], boxes[best]) > 0.4 * (x2 - x1) * (y2 - y1):
            out[best].append(l)
    return out


def _shared(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def rendered_boxes(blocks, pos, shape):
    """Boxes in the rebuilt page: from the start of the block to the next one in the same column."""
    out = {}
    for b in blocks:
        if b["id"] not in pos:
            continue
        x, y = pos[b["id"]]
        w = b["bbox"][2] - b["bbox"][0]
        # Centred or indented text starts after the edge: the sides stay wide, the column limits them.
        x1, x2 = min(x, b["bbox"][0]) - 0.02 * shape[1], max(x, b["bbox"][0]) + w + 0.02 * shape[1]
        below = [pos[o["id"]][1] for o in blocks if o["id"] in pos and pos[o["id"]][1] > y + 4
                 and min(x2, max(pos[o["id"]][0], o["bbox"][0]) + o["bbox"][2] - o["bbox"][0]) - max(x1, pos[o["id"]][0]) > 0.1 * w]
        out[b["id"]] = [x1, y - 6, x2, min(below, default=shape[0]) - 4]
    return out


def words(lines):
    """Words in reading order, each with its approximate box."""
    out, glue = [], False
    for row in recon.visual_rows(lines):
        for l in sorted(row, key=lambda l: l["bbox"][0]):
            text = l["text"].replace("’", "'").replace("‘", "'").replace("–", "-").replace("—", "-")
            text = BULLETS.sub(" ", text)
            x1, y1, x2, y2 = l["bbox"]
            step = (x2 - x1) / max(1, len(text))
            for m in re.finditer(r"\S+", text):
                box = [round(v) for v in (x1 + m.start() * step, y1, x1 + m.end() * step, y2)]
                if glue and m.group()[0].islower():  # word hyphenated at the end of the line
                    out[-1] = {"t": out[-1]["t"][:-1] + m.group(), "boxes": out[-1]["boxes"] + [box]}
                else:
                    out.append({"t": m.group(), "boxes": [box]})
                glue = False
            glue = len(text) > 2 and text[-1] == "-" and text[-2].isalpha()
    return out


def diff(a, b, table=False):
    """Character distance and differing words between the two readings of a box."""
    ta, tb = [w["t"] for w in a], [w["t"] for w in b]
    dist = Levenshtein.distance(" ".join(ta), " ".join(tb))
    if table and dist:  # cells with several lines may be read in a different order
        ra, rb = ta[:], tb[:]
        for t in ta:
            if t in rb:
                ra.remove(t)
                rb.remove(t)
        if (d := max(sum(map(len, ra)), sum(map(len, rb)))) < dist:
            dist, a, b = d, [w for w in a if w["t"] in ra], [w for w in b if w["t"] in rb]
            ta, tb = [w["t"] for w in a], [w["t"] for w in b]
    out = []
    for op in Levenshtein.opcodes(ta, tb):
        if op.tag == "equal":
            continue
        part = [a[op.src_start:op.src_end], b[op.dest_start:op.dest_end]]
        if out and out[-1]["end"] == (op.src_start, op.dest_start):
            part = [out[-1]["part"][i] + part[i] for i in (0, 1)]
            out.pop()
        out.append({"part": part, "end": (op.src_end, op.dest_end)})
    return dist, [{"orig": " ".join(w["t"] for w in o["part"][0]), "res": " ".join(w["t"] for w in o["part"][1]),
                   "a": [x for w in o["part"][0] for x in w["boxes"]], "b": [x for w in o["part"][1] for x in w["boxes"]]} for o in out]


def layout_similarity(a, b):
    """F1 of the inked areas on a grid of about 2.5 mm, with a tolerance of one cell."""
    h, w = max(a.shape[0], b.shape[0]), a.shape[1]
    cell = max(4, w / 80)
    size = (80, max(1, int(np.ceil(h / cell))))

    def grid(m):
        full = np.zeros((h, w), np.float32)
        full[:m.shape[0], :min(w, m.shape[1])] = m[:, :w]
        return cv2.resize(full, size, interpolation=cv2.INTER_AREA) > 0.01

    ga, gb = grid(a), grid(b)
    if not ga.any() and not gb.any():
        return None
    near = lambda g: cv2.dilate(g.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    p, r = (gb & near(ga)).sum() / max(1, gb.sum()), (ga & near(gb)).sum() / max(1, ga.sum())
    return round(float(2 * p * r / (p + r)), 4) if p + r else 0.0


def _mark(img, boxes):
    out = img.copy()
    for x1, y1, x2, y2 in boxes:
        a = out[max(0, y1 - 3):y2 + 3, max(0, x1 - 3):x2 + 3]
        a[:] = cv2.addWeighted(a, 0.65, np.full_like(a, (90, 200, 255)), 0.35, 0)
        cv2.rectangle(out, (x1 - 3, y1 - 3), (x2 + 3, y2 + 3), RED, 2)
    return out


def _number(img, places):
    """Frames the pieces to check, given as {number in the list: box}. The frame is thick, to be seen when the page is small."""
    out, s = img.copy(), max(0.5, img.shape[1] / 1300)
    for i, box in places.items():
        x1, y1, x2, y2 = (int(v) for v in box)
        cv2.rectangle(out, (x1 - 6, y1 - 6), (x2 + 6, y2 + 6), RED, max(3, round(7 * s)))
        (w, h), _ = cv2.getTextSize(str(i), cv2.FONT_HERSHEY_SIMPLEX, 0.8 * s, 2)
        x, y = max(0, x1 - w - 14), max(h + 8, y1 + h + 4)
        cv2.rectangle(out, (x, y - h - 6), (x + w + 8, y + 6), RED, -1)
        cv2.putText(out, str(i), (x + 4, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8 * s, (255, 255, 255), 2, cv2.LINE_AA)
    return out


def _read(orig, made, shown, boxes, lines):
    """Reads both images with PP-OCRv6: character distance, characters and differing words."""
    kinds = {b["id"]: b["type"] for b in shown}
    places = {b["id"]: b["bbox"] for b in shown}
    la = assign(unmerge(orig, lines, places), shown, places)
    lb = assign(unmerge(made, layout.ocr_lines(made), boxes), shown, boxes)
    dist = chars = 0
    diffs = []
    for i, kind in kinds.items():
        if kind in NOT_READ:
            continue
        a, b = words(la[i]), words(lb[i])
        d, found = diff(a, b, kind == "table")
        dist += d
        chars += max(len(" ".join(w["t"] for w in a)), len(" ".join(w["t"] for w in b)))
        diffs += [{"block": i, **f} for f in found]
    return dist, chars, diffs


def compare_page(page, rdir, hidden=(), check=IMAGE, judge=None):
    """Compares a page, saves the images and returns the measures. check: how the words are checked. judge: gives the opinion of its model, if it is a decision model and it is ready."""
    p = strip(page)
    shown = [b for b in p["blocks"] if b["type"] not in hidden]
    if p["blocks"] and not shown:  # a page without boxes is compared: everything on it is missing
        return None
    img = cv2.imread(str(rdir / f"page-{page['n']}.png"))
    pad = max(3, page["w"] // 300)
    orig = without(img, p["blocks"], hidden, pad)
    ia = verify.ink(orig)
    added = {i: a for i, a in additions.find(p["blocks"], page.get("lines") or [], ia, page["dpi"]).items() if any(b["id"] == i for b in shown)}
    made, pos, spots = render(p, rdir, [x for a in added.values() for x in a["added"]])  # whole page first, then hide: removing blocks earlier would move the others
    boxes = rendered_boxes(p["blocks"], pos, made.shape)
    for b in p["blocks"]:
        if b["type"] in hidden:
            x, y, x2, y2 = (max(0, int(v)) for v in boxes.pop(b["id"], (0, 0, 0, 0)))
            made[y:y2, x:x2] = 255
    dist, chars, diffs = 0, 0, []
    if check["engine"] == "ocr":  # the reading of the original made at the start still holds
        dist, chars, diffs = _read(orig, made, shown, boxes, page.get("lines") or layout.ocr_lines(orig))
    judged = lambda kind: kind not in (config.VISUAL if check["engine"] == "jev" else NOT_READ)  # the model made for OCR knows formulas too
    text = [b for b in shown if judged(b["type"]) and (b["text"] or b.get("table"))]
    if judge:  # opinions already given stay valid: only the boxes looked at change
        known = page.setdefault("opinions", {}).setdefault(check["ref"], {})
        known.update(judge(orig, made, [b for b in text if b["id"] not in known], boxes))
    ib = verify.ink(made)
    pieces, found = missing.find(ia, ib, p["blocks"], boxes, page["dpi"], hidden,
                                 recon.read_areas(p["blocks"], page.get("lines") or []), added)
    # The rebuilt page may continue further down, on a second sheet.
    rows = np.flatnonzero(ib.any(axis=1))
    h = max(ia.shape[0], int(rows[-1]) + 3 * pad if len(rows) else 0)
    out = {"dist": dist, "chars": chars, "text": round(max(0, 1 - dist / chars), 4) if chars else None, "found": found, "missing": pieces,
           "layout": layout_similarity(ia, ib[:h]), "diffs": [{k: d[k] for k in ("block", "orig", "res")} for d in diffs],
           "check": check["id"] if judge or check["engine"] in ("image", "ocr") else None}  # None: the model was not there
    # One number for the page: how much of the content is there, and how close it is to its place.
    out["fidelity"] = round(found * (1 if out["layout"] is None else out["layout"]), 4) if found is not None else None
    if judge:
        out.update(judged={b["id"]: known[b["id"]] for b in text if b["id"] in known}, judge=check["name"], same=check["same"])
    full = lambda m: np.vstack([m, np.zeros((h - m.shape[0], m.shape[1]), bool)]) if m.shape[0] < h else m[:h]
    ma, mb = full(ia), full(ib)
    w = min(ma.shape[1], mb.shape[1])
    over = np.full((h, w, 3), 255, np.uint8)
    over[ma[:, :w]], over[mb[:, :w]], over[ma[:, :w] & mb[:, :w]] = RED, BLUE, (30, 30, 30)
    in_added = lambda s: any(layout.inside(s, boxes[i]) > 0.5 for i in added if i in boxes)
    spots = [[int(v) for v in s] for s in spots if in_added(s)]
    made = _mark(made, [*(x for d in diffs for x in d["b"]), *spots])
    views = {"original": _number(_mark(orig, [x for d in diffs for x in d["a"]]), {i: m["bbox"] for i, m in enumerate(pieces, 1)}),
             "result": _number(made, {i: boxes[m["block"]] for i, m in enumerate(pieces, 1) if m["block"] in boxes})[:h],
             "overlay": over}
    for i, m in enumerate(pieces, 1):
        source, box = (made, boxes[m["block"]]) if "extra" in m and "with" not in m else (orig, m["bbox"])
        x1, y1, x2, y2 = (int(v) for v in box)
        views[f"missing-{i}"] = source[max(0, y1 - 6):y2 + 6, max(0, x1 - 6):x2 + 6]
    for k, v in views.items():
        cv2.imwrite(str(rdir / f"compare-{page['n']}-{k}.jpg"), v, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return out


def summary(pages):
    """Averages of the pages. The fidelity of the document is the average of the values shown beside the pages."""
    done = [p["compare"] for p in pages if p.get("compare")]
    mean = lambda values: round(sum(values) / len(values), 4) if values else None
    given = lambda key: [c[key] for c in done if c.get(key) is not None]
    chars = sum(c["chars"] for c in done)
    votes = [v >= c.get("same", SAME) for c in done for v in c.get("judged", {}).values()]
    pieces = [m for c in done for m in c.get("missing") or []]
    return {"fidelity": mean(given("fidelity")), "found": mean(given("found")), "missing": sum("found" in m for m in pieces) if done else None,
            "extra": sum("extra" in m for m in pieces) if done else None, "layout_sim": mean(given("layout")),
            "text_sim": round(max(0, 1 - sum(c["dist"] for c in done) / chars), 4) if chars else None,
            "diffs": sum(len(c["diffs"]) for c in done) if chars else None, "jev_sim": mean(votes)}

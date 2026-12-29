"""First phase of a document: straight pages and their boxes. It does not depend on the OCR model.

The boxes found here can be corrected by the user, and every model reads the same ones.
"""
import copy
import hashlib
import json
import logging
import re
import statistics
import threading
import time

import cv2

from . import config, imaging, layout, pages, recon
from .messages import msg

log = logging.getLogger("bestocr")
LAYOUTS = {}  # document id -> layout
_lock = threading.RLock()
ADDED = {"heuristic", "uncovered_line", "manual"}  # not from the layout model: their place in the reading order comes from geometry


PAGE_NUMBER = re.compile(r"\W*(?:(?:pagina|pag|page|p|strona|str)\b\.?)?\s*\d{1,4}(?:\s*(?:/|-|di|of|z)\s*\d{1,4})?\W*", re.I)


def folder(doc_id):
    return config.DATA / doc_id


def image(doc_id, n):
    return folder(doc_id) / "pages" / f"page-{n}.png"


def save(lay):
    with _lock:
        d = folder(lay["doc"])
        if lay["doc"] not in LAYOUTS or not d.exists():  # the document was deleted meanwhile
            return
        tmp = d / "layout.tmp"
        tmp.write_text(json.dumps(lay, ensure_ascii=False), "utf-8")
        tmp.replace(d / "layout.json")


def create(doc_id, options):
    lay = {"doc": doc_id, "options": options, "status": "queued", "phase": msg("queued"), "progress": 0, "model": "",
           "pages": [], "warnings": [], "error": None}
    LAYOUTS[doc_id] = lay
    save(lay)
    return lay


def active(lay):
    return lay["status"] in ("queued", "running")


def detect(lay, src, count, tick):
    """All the pages of a document."""
    with _lock:
        lay["pages"] = []
    for i in range(count):
        tick(msg("phase_page", page=i + 1, pages=count), 100 * i / count)

        def searching(percent=100):  # the first time the model is downloaded
            tick(msg("phase_layout", page=i + 1, pages=count) if percent == 100 else
                 msg("phase_layout_download", model=config.layout(lay["options"]["layout"])["name"], percent=percent), 100 * (i + 0.4) / count)

        page = _page(lay, src, i, searching)
        with _lock:
            lay["pages"].append(page)
        save(lay)


def detect_again(lay, src, n, turn, cut):
    """One page, with the orientation chosen by the user or without trimming. The corrections made on it are lost."""
    page = _page(lay, src, n - 1, lambda percent=100: None, turn, cut)
    with _lock:
        lay["pages"][n - 1] = page
    save(lay)


def _page(lay, src, i, searching, turn=None, cut=True):
    opt = lay["options"]
    p = pages.prepare(src, i, opt["dpi"], opt["sheet"], turn, cut)
    img = p["img"]
    data = imaging.png(img)
    path = image(lay["doc"], i + 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)  # a new file: the results already made keep the old one
    searching()
    start = time.perf_counter()
    lines, spent = layout.ocr_lines(img), round(time.perf_counter() - start, 2)
    blocks, lay["model"], warning = layout.detect(img, opt["layout"], searching)
    if warning and warning not in lay["warnings"]:
        lay["warnings"].append(warning)
    page = {"n": i + 1, "w": img.shape[1], "h": img.shape[0], "dpi": round(p["dpi"], 2), "angle": round(p["angle"], 2), "turn": p["turn"],
            "cut": p["cut"], "whole": not cut, "image": hashlib.md5(data).hexdigest()[:12], "native": p["native"], "lines_s": spent,
            "lines": [{"text": l["text"], "bbox": [round(v, 1) for v in l["bbox"]], "score": round(l["score"], 3)} for l in lines]}
    blocks = complete(img, blocks, lines)
    rename(blocks, page)
    blocks, page["columns"] = order(blocks, page, _ordered(lay))
    page["blocks"] = [{"id": f"p{i + 1}b{j + 1}", "type": b["type"], "raw": b["raw"], "bbox": [round(v, 1) for v in b["bbox"]],
                       "score": b.get("score")} for j, b in enumerate(blocks)]
    return page


def _ordered(lay):
    """Whether the detector also gives the reading order."""
    return lay["model"] in config.ORDERED


def complete(img, blocks, lines):
    """Fixes the cases the layout does not cover: stamps, signatures and lines left out."""
    for b in blocks:
        if b["type"] == "image" and imaging.looks_like_stamp(img, b["bbox"]):
            b["type"] = "stamp"
        elif b["type"] == "image" and imaging.looks_like_signature(img, b["bbox"]):
            b["type"] = "signature"
    good = [l for l in lines if l["score"] > 0.85]
    weak = [b for b in blocks if b["type"] in config.TYPES and b["type"] not in config.DESCRIBED
            and not any(layout.inside(l["bbox"], b["bbox"]) > 0.4 for l in good)]
    solid = [b["bbox"] for b in blocks if b not in weak] + [l["bbox"] for l in good]
    for m in imaging.find_marks(img, solid):
        blocks = [b for b in blocks if not (b in weak and layout.inside(b["bbox"], m["bbox"]) > 0.3)]
        blocks.append({**m, "raw": "heuristic", "score": None})
    for l in recon.attach_lines(blocks, lines):
        if l["score"] > 0.85 and len(l["text"].strip()) > 1:
            blocks.append({"type": "text", "raw": "uncovered_line", "bbox": l["bbox"], "score": None, "lines": [l]})
    # Where two texts overlap, a line would be in both.
    areas = [recon.text_area(b, blocks, 0) if b["type"] not in config.DESCRIBED else b["bbox"] for b in blocks]
    for b, area in zip(blocks, areas):
        b["bbox"] = area
    return blocks


def rename(blocks, page):
    """Page numbers and document title, which the layout model does not always tell from footers and headings."""
    size = lambda b: statistics.median(l["bbox"][3] - l["bbox"][1] for l in b["lines"])
    for b in blocks:
        if b["type"] in ("header", "footer") and PAGE_NUMBER.fullmatch(" ".join(l["text"] for l in b.get("lines", []))):
            b["type"] = "page_number"
    heads = [b for b in blocks if b["type"] == "heading" and b.get("lines")]
    if page["n"] == 1 and heads and not any(b["type"] == "title" for b in blocks):
        top = max(heads, key=size)
        rest = [size(b) for b in blocks if b is not top and b.get("lines") and b["type"] not in config.DESCRIBED]
        if top["bbox"][1] < page["h"] * 0.35 and rest and size(top) >= 1.25 * max(rest):
            top["type"] = "title"


def order(blocks, page, model_order):
    """Blocks in reading order, and columns of the page. Those added after the layout are placed by geometry."""
    W, H = page["w"], page["h"]
    out = geo = recon.reading_order(blocks, W, H, False)
    if model_order:
        added = [b for b in geo if b["raw"] in ADDED]
        out = [b for b in blocks if b["raw"] not in ADDED]
        for b in added:
            k = geo.index(b)
            prev = next((p for p in reversed(geo[:k]) if any(p is x for x in out)), None)
            out.insert(out.index(prev) + 1 if prev is not None else 0, b)
    columns = []
    for f in recon.bands(blocks, W, H):
        if len(f["cols"]) > 1:
            for c in f["cols"]:
                if any(b["type"] in ("text", "heading") for b in c["blocks"]):
                    columns.append([c["x1"], min(b["bbox"][1] for b in c["blocks"]), c["x2"], max(b["bbox"][3] for b in c["blocks"])])
    return out, columns


def replace(lay, n, wanted):
    """Boxes of a page as corrected by the user: [{id, type, bbox}]. Returns the page."""
    with _lock:
        page = lay["pages"][n - 1]
        old, blocks = {b["id"]: b for b in page["blocks"]}, []
        for w in wanted:
            x1, y1, x2, y2 = w["bbox"]
            box = [round(v, 1) for v in (max(0, min(x1, x2)), max(0, min(y1, y2)), min(page["w"], max(x1, x2)), min(page["h"], max(y1, y2)))]
            if box[2] - box[0] < 4 or box[3] - box[1] < 4:
                continue
            b = old.get(w["id"])
            # A box moved elsewhere has a new place in the reading order, like a new one.
            kept = b and min(layout.inside(box, b["bbox"]), layout.inside(b["bbox"], box)) > 0.2
            blocks.append({"id": w["id"], "type": w["type"], "bbox": box, "raw": b["raw"] if kept else "manual", "score": b["score"] if kept else None})
        ordered, columns = order(blocks, page, _ordered(lay))
        lay["pages"][n - 1] = page = {**page, "blocks": ordered, "columns": columns, "edited": True}
        save(lay)
        return page


def signature(lay):
    """Tells whether a result was made with the present boxes: putting a box back where it was gives the same value again."""
    data = [[p["image"], sorted([b["type"], *(round(v) for v in b["bbox"])] for b in p["blocks"])] for p in lay["pages"]]
    return hashlib.md5(json.dumps(data).encode()).hexdigest()[:12]


def for_run(lay):
    """Pages for a new result, with the boxes still to be read."""
    with _lock:
        out = copy.deepcopy(lay["pages"])
    for p in out:
        p.update(ready=False, ref_text=" ".join(l["text"] for l in p["lines"] if l["score"] > 0.8))
        for j, b in enumerate(p["blocks"]):
            b.update(id=f"p{p['n']}b{j + 1}", status="pending", text="", table=None, description="", secs=0, tokens=0)
    return out


def load(path):
    """Layout saved on disk. One interrupted by a restart keeps the pages already done, but cannot be confirmed."""
    lay = json.loads(path.read_text("utf-8"))
    if active(lay):
        lay.update(status="error", error=msg("interrupted"))
    LAYOUTS[lay["doc"]] = lay


def thumbnail(doc_id, n, width=220):
    img = cv2.imread(str(image(doc_id, n)))
    h, w = img.shape[:2]
    small = cv2.resize(img, (width, round(h * width / w)), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()

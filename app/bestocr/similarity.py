"""Similarity estimated by a decision model (JEV): for each box, do the original and the copy say the same text?

Two kinds of models can answer. The general ones, such as Jev-Vision, which can also find the captions, see the two crops one above the
other: a whole page is too small to notice a single wrong letter. MiniCPM-OCR Jev, made for this question only, sees the original, the
text and the copy.
"""
import cv2
import numpy as np

from . import llm, textfmt
from .captions import SYSTEM

QUESTION = ("The image shows the ORIGINAL text block and its COPY. Compare them word by word, digit by digit. "
            "Does the copy contain exactly the same text as the original?\n"
            "A. Yes, the text is identical\n"
            "B. No, at least one word, letter or digit is different, missing or added\n"
            "Answer with one letter.")

def _cut(img, box, trim=False):
    x1, y1, x2, y2 = (max(0, int(v)) for v in box)
    c = img[y1:y2, x1:x2]
    if trim and c.size:  # the rebuilt box extends to the next block, and starts a little early: there may be the feet of the line above
        ink = (c.min(axis=2) < 160).any(axis=1)
        rows = np.flatnonzero(ink)
        top = int(np.argmin(ink[:12])) if ink[0] else 0  # first white row
        c = c[top if ink[top:].any() else 0:rows[-1] + 8] if len(rows) else c[:20]
    return c


def _whole(img, i, boxes):
    """Rebuilt box of a block, widened if its lines go on to the right: they may be longer than in the original, and a word cut in two would look wrong."""
    x1, y1, x2, y2 = boxes[i]
    end = min((b[0] for k, b in boxes.items() if k != i and b[0] >= x2 - 1 and min(b[3], y2) > max(b[1], y1)), default=img.shape[1])
    ink = img[max(0, int(y1)):int(y2)].min(axis=2) < 160
    dark, step = ink[ink[:, max(0, int(x1)):int(x2)].any(axis=1)].any(axis=0), max(8, img.shape[1] // 60)  # only the rows of its own lines
    while x2 < end and dark[int(x2) - step:int(x2)].any():
        x2 = min(end, x2 + step)
    gap, last = max(4, img.shape[1] // 300), min(img.shape[1], end + img.shape[1] // 8)  # gap: wider than between two letters
    while x2 == end < last and dark[int(x2):int(x2) + gap].any():  # a word that goes on where the next box starts
        x2 = end = min(last, end + gap)
    return x1, y1, x2, y2


def pair(a, b):
    """The two crops one above the other, labelled ORIGINAL and COPY."""
    w = max(a.shape[1], b.shape[1], 420)
    out = []
    for c, name in ((a, "ORIGINAL"), (b, "COPY")):
        head = np.full((44, w, 3), 235, np.uint8)
        cv2.putText(head, name, (8, 32), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 200), 2)
        out += [head, cv2.copyMakeBorder(c, 0, 0, 0, w - c.shape[1], cv2.BORDER_CONSTANT, value=(255,) * 3)]
    return np.vstack(out)


def _ask(spec, a, c, b):
    """Opinion of a model on the original crop, the rebuilt one and the block."""
    if spec["engine"] == "jev":
        return llm.judge(spec, textfmt.table_html(b["table"]) if b.get("table") else b["text"], a, c)
    return llm.choose(spec, pair(a, c), SYSTEM, QUESTION, "AB").get("A", 0.0)


def judge(spec, orig, made, blocks, boxes, tick=lambda i, n: None):
    """{id: probability that the content is the same}."""
    out = {}
    for i, b in enumerate(blocks):
        tick(i, len(blocks))
        x1, y1, x2, y2 = b["bbox"]
        a = _cut(orig, (x1 - 4, y1 - 4, x2 + 4, y2 + 4))
        c = _cut(made, _whole(made, b["id"], boxes), trim=True) if b["id"] in boxes else np.empty((0, 0, 3), np.uint8)
        if a.size:
            out[b["id"]] = round(_ask(spec, a, c, b), 3) if c.size else 0.0
    return out

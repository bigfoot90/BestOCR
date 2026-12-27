"""Similarity estimated by a decision model (JEV): for each box, do the original and the copy say the same text?

The model sees the two crops one above the other. A whole page is too small to notice a single wrong letter.
"""
import cv2
import numpy as np

from . import dmr
from .captions import SYSTEM

QUESTION = ("The image shows the ORIGINAL text block and its COPY. Compare them word by word, digit by digit. "
            "Does the copy contain exactly the same text as the original?\n"
            "A. Yes, the text is identical\n"
            "B. No, at least one word, letter or digit is different, missing or added\n"
            "Answer with one letter.")
SAME = 0.4  # below this probability the box is reported as different


def _cut(img, box, trim=False):
    x1, y1, x2, y2 = (max(0, int(v)) for v in box)
    c = img[y1:y2, x1:x2]
    if trim and c.size:  # the rebuilt box extends to the next block
        rows = np.flatnonzero((c.min(axis=2) < 160).any(axis=1))
        c = c[:rows[-1] + 8] if len(rows) else c[:20]
    return c


def pair(a, b):
    """The two crops one above the other, labelled ORIGINAL and COPY."""
    w = max(a.shape[1], b.shape[1], 420)
    out = []
    for c, name in ((a, "ORIGINAL"), (b, "COPY")):
        head = np.full((44, w, 3), 235, np.uint8)
        cv2.putText(head, name, (8, 32), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 200), 2)
        out += [head, cv2.copyMakeBorder(c, 0, 0, 0, w - c.shape[1], cv2.BORDER_CONSTANT, value=(255,) * 3)]
    return np.vstack(out)


def judge(spec, orig, made, blocks, boxes, tick=lambda i, n: None):
    """{id: probability that the text is the same} for the text boxes."""
    out = {}
    for i, b in enumerate(blocks):
        tick(i, len(blocks))
        x1, y1, x2, y2 = b["bbox"]
        a = _cut(orig, (x1 - 4, y1 - 4, x2 + 4, y2 + 4))
        c = _cut(made, boxes[b["id"]], trim=True) if b["id"] in boxes else np.empty((0, 0, 3), np.uint8)
        if not a.size:
            continue
        out[b["id"]] = round(dmr.choose(spec, pair(a, c), SYSTEM, QUESTION, "AB").get("A", 0.0), 3) if c.size else 0.0
    return out

"""Similarity estimated by a decision model (JEV): for each box, do the original and the copy say the same text?

Two models can answer. Jev-Vision, a general one that also finds the captions, sees the two crops one above the other: a whole page is
too small to notice a single wrong letter. MiniCPM-OCR Jev, made for this question only, sees the original, the text and the copy.
"""
import cv2
import httpx
import numpy as np

from . import config, dmr, textfmt
from .captions import SYSTEM

QUESTION = ("The image shows the ORIGINAL text block and its COPY. Compare them word by word, digit by digit. "
            "Does the copy contain exactly the same text as the original?\n"
            "A. Yes, the text is identical\n"
            "B. No, at least one word, letter or digit is different, missing or added\n"
            "Answer with one letter.")
SAME = 0.4  # below this probability the box is reported as different


def threshold():
    return config.JUDGE["same"] if config.JUDGE else SAME


def _cut(img, box, trim=False):
    x1, y1, x2, y2 = (max(0, int(v)) for v in box)
    c = img[y1:y2, x1:x2]
    if trim and c.size:  # the rebuilt box extends to the next block
        rows = np.flatnonzero((c.min(axis=2) < 160).any(axis=1))
        c = c[:rows[-1] + 8] if len(rows) else c[:20]
    return c


def _whole(img, i, boxes):
    """Rebuilt box of a block, widened if its lines go on to the right: they may be longer than in the original, and a word cut in two would look wrong."""
    x1, y1, x2, y2 = boxes[i]
    end = min((b[0] for k, b in boxes.items() if k != i and b[0] >= x2 - 1 and min(b[3], y2) > max(b[1], y1)), default=img.shape[1])
    dark, step = (img[max(0, int(y1)):int(y2)].min(axis=2) < 160).any(axis=0), max(8, img.shape[1] // 60)
    while x2 < end and dark[int(x2) - step:int(x2)].any():
        x2 = min(end, x2 + step)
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


def judge(ask, orig, made, blocks, boxes, tick=lambda i, n: None):
    """{id: probability that the content is the same}. ask(original crop, rebuilt crop, block) gives the opinion of the model."""
    out = {}
    for i, b in enumerate(blocks):
        tick(i, len(blocks))
        x1, y1, x2, y2 = b["bbox"]
        a = _cut(orig, (x1 - 4, y1 - 4, x2 + 4, y2 + 4))
        c = _cut(made, _whole(made, b["id"], boxes), trim=True) if b["id"] in boxes else np.empty((0, 0, 3), np.uint8)
        if a.size:
            out[b["id"]] = round(ask(a, c, b), 3) if c.size else 0.0
    return out


def by_decision(a, c, b):
    """Opinion of the general decision model, through DMR."""
    return dmr.choose(config.DECIDER, pair(a, c), SYSTEM, QUESTION, "AB").get("A", 0.0)


def ready():
    """True if the service of the model made for OCR answers and has loaded it."""
    try:
        return httpx.get(config.JUDGE["url"] + "/health", timeout=3, trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


def by_judge(a, c, b):
    """Opinion of the model made for OCR, through /v1/systemone of llama.cpp. It takes no question: the only one it knows is built in."""
    text = textfmt.table_html(b["table"]) if b.get("table") else b["text"]
    body = {"state": text, "files": [dmr.data_url(config.JUDGE, x) for x in (a, c)], "questions": {"same": {"type": "noul"}}}
    try:
        r = httpx.post(config.JUDGE["url"] + "/v1/systemone", json=body, timeout=300, trust_env=False)
        if r.status_code >= 400:
            raise dmr.ModelError("judge_status", status=r.status_code, detail=r.text[:300])
        return r.json()["answers"]["same"]["noul"]
    except httpx.HTTPError as e:
        raise dmr.Unreachable("judge_unreachable", model=config.JUDGE["name"], url=config.JUDGE["url"]) from e
    except (ValueError, KeyError, TypeError) as e:
        raise dmr.ModelError("no_probabilities") from e

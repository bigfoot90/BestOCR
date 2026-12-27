"""Ink of a page, and error against a correct text provided by the user."""
import re
import unicodedata

import cv2
import numpy as np
from rapidfuzz.distance import Levenshtein

from . import config, textfmt


def block_text(b):
    if b["type"] == "table" and b.get("table"):
        return " ".join(c["text"] for r in b["table"] for c in r)
    return textfmt.plain(b.get("text") or "")


def ink(img):
    """Ink mask, without the black borders left by the scanner."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    s = min(1.0, 1200 / max(g.shape))
    small = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    bg = cv2.medianBlur(cv2.dilate(small, np.ones((15, 15), np.uint8)), 21)
    out = (cv2.resize(bg, g.shape[::-1]).astype(np.int16) - g) > 40
    m = max(2, int(0.012 * max(g.shape)))
    out[:m], out[-m:], out[:, :m], out[:, -m:] = False, False, False, False
    return out


def against_reference(pages, reference):
    """CER and WER against a correct text provided by the user."""
    clean = lambda s: re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s)).strip()
    text = clean(" ".join(block_text(b) for p in pages for b in p["blocks"]
                          if b["type"] not in config.VISUAL and b["type"] != "formula"))
    ref = clean(reference)
    if not ref:
        return None
    words = lambda s: re.findall(r"[^\W_]+(?:[.,'][^\W_]+)*", s.lower())
    rw = words(ref)
    return {"cer": round(Levenshtein.distance(text, ref) / len(ref), 4),
            "wer": round(Levenshtein.distance(words(text), rw) / max(1, len(rw)), 4), "chars": len(ref), "words": len(rw)}

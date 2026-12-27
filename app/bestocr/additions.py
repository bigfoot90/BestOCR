"""Text that a model wrote on its own: it is in the result, but the original does not have it.

The reference is the quick reading made once by PP-OCRv6 to find the boxes, so nothing is read again. It can misread a word or skip
a faint line, so an addition is reported and never removed: only the user, looking at the original, can be certain.
Formulas, stamps and pictures are left out, because the quick reading does not know them.
"""
import re
import unicodedata
from statistics import mean

import numpy as np
from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from . import config, layout, missing, recon, textfmt

LEAST = 3  # characters: less than this is a slip of the quick reading, such as a lost bullet or article
INVENTED = 8  # characters written in the place of others that have nothing in common
SURE = 0.8  # least confidence of the quick reading to be taken as a reference
LETTERS = str.maketrans("łøđßæœ", "lodsao")


def bare(s):
    """Letters and digits only, without accents and case: what two readings of the same word have in common."""
    s = unicodedata.normalize("NFKD", s.lower()).translate(LETTERS)
    return "".join(c for c in s if c.isalnum())


def _words(s):
    return [(w, k) for w in s.split() if (k := bare(w))]


def _support(new, old):
    """How much of each word of new is found, in order, in the characters of old: a list of shares from 0 to 1."""
    a, b = "".join(old), "".join(new)
    found = np.zeros(len(b), bool)
    for op in Levenshtein.opcodes(a, b):
        if op.tag == "equal":
            found[op.dest_start:op.dest_end] = True
    out, at = [], 0
    for w in new:
        out.append(float(found[at:at + len(w)].mean()))
        at += len(w)
    return out


def _phrases(words, odd):
    """Consecutive odd words together."""
    out, last = [], None
    for i in odd:
        if last is not None and i == last + 1:
            out[-1].append(words[i])
        else:
            out.append([words[i]])
        last = i
    return out


def _in_text(text, rows):
    """Phrases of a text that the rows of the quick reading do not have."""
    new = [w for kind, part in textfmt.inline(text) if kind != "math" for w in _words(part)]
    old = [k for row in rows for l in row for _, k in _words(l["text"])]
    hunks = []
    for op in Levenshtein.opcodes(old, [k for _, k in new]):
        if op.tag == "equal":
            continue
        if hunks and hunks[-1][1] == op.src_start and hunks[-1][3] == op.dest_start:
            hunks[-1][1], hunks[-1][3] = op.src_end, op.dest_end
        else:
            hunks.append([op.src_start, op.src_end, op.dest_start, op.dest_end])
    out = []
    for a, b, c, d in hunks:
        mine, theirs = [k for _, k in new[c:d]], old[a:b]
        more = sum(map(len, mine)) - sum(map(len, theirs))
        odd = [c + i for i, s in enumerate(_support(mine, theirs)) if s < 0.5]
        for phrase in _phrases(new, odd):
            size = sum(len(k) for _, k in phrase)
            if size >= LEAST and more >= LEAST or size >= INVENTED:
                out.append(phrase)
    return out


def _in_table(table, lines):
    """Cells whose content is not in the lines of the quick reading. Every piece of a line counts once: a repeated row is an addition."""
    left = [bare(l["text"]) for l in lines]
    key = lambda words: "".join(k for _, k in words)

    def take(k, near=False):
        """Takes a piece out of the lines, the same or, if near, a similar one."""
        for i, l in enumerate(left):
            m = fuzz.partial_ratio_alignment(k, l) if near and len(k) > 3 and len(l) >= 0.8 * len(k) else None
            at = (m.dest_start, m.dest_end) if m and m.score >= 75 else (l.find(k), l.find(k) + len(k)) if k in l else None
            if at:
                left[i] = l[:at[0]] + "\0" + l[at[1]:]
                return True
        return False

    cells = [words for r in table for c in r if (words := _words(re.sub(r"\$.*?\$", " ", c["text"])))]
    long = sorted(range(len(cells)), key=lambda i: -len(key(cells[i])))  # the short ones could take a piece of the long ones
    odd = {i for i in long if not take(key(cells[i]))}
    phrases = {i: _phrases(cells[i], [j for j, (_, k) in enumerate(cells[i]) if not take(k)]) for i in long if i in odd}
    out = [p for i in sorted(phrases) for p in phrases[i] if len(key(p)) >= LEAST and not take(key(p), near=True)]
    spare = sum(len(l.replace("\0", "")) for l in left)
    return out if sum(len(key(p)) for p in out) - spare >= LEAST else []


def _unread(ink, box, lines):
    """Characters that may be in the ink of the box that no line covers: the quick reading can skip a line."""
    x1, y1, x2, y2 = (max(0, int(v)) for v in box)
    m = ink[y1:y2, x1:x2].copy()
    total = m.sum()
    for l in lines:
        a, b, c, d = (int(v) for v in l["bbox"])
        m[max(0, b - 3 - y1):max(0, d + 3 - y1), max(0, a - 3 - x1):max(0, c + 3 - x1)] = False
    chars = sum(len(bare(l["text"])) for l in lines)
    return m.sum() / max(1, total - m.sum()) * chars if chars else np.inf if m.sum() > 20 else 0


def find(blocks, lines, ink, dpi):
    """{block id: {"added": [phrase, ...], "share": added characters / the others}} with the words that the original does not seem to have."""
    own, out = [{k: v for k, v in b.items() if k != "lines"} for b in blocks], {}
    recon.attach_lines(own, lines)
    ink = missing.unruled(ink, dpi) > 0
    for b in own:
        table = b.get("table") if b["type"] == "table" else None
        if b["type"] in config.DESCRIBED and not table or not table and not b["text"].strip():
            continue
        mine = b.get("lines") or []
        if mine and mean(l.get("score", 1) for l in mine) < SURE:
            continue
        if table:
            phrases = _in_table(table, [l for row in recon.visual_rows(mine) for l in sorted(row, key=lambda l: l["bbox"][0])])
        else:
            phrases = _in_text(b["text"], [sorted(row, key=lambda l: l["bbox"][0]) for row in recon.visual_rows(mine)])
        if not phrases:
            continue
        # A line can cross two boxes: it belongs to one of them, but its words are also in the other.
        beside = [bare(l["text"]) for l in lines if not any(l is m for m in mine) and layout.inside(l["bbox"], b["bbox"]) > 0.1]
        phrases = [p for p in phrases if not any(fuzz.partial_ratio("".join(k for _, k in p), l) >= 80 for l in beside if l)]
        area = b["bbox"] if table else recon.text_area(b, own, 0)
        size = sum(len(k) for p in phrases for _, k in p)
        if size > 2 * _unread(ink, area, mine):
            total = len(bare(" ".join(c["text"] for r in table for c in r) if table else textfmt.plain(b["text"])))
            out[b["id"]] = {"added": [" ".join(w for w, _ in p) for p in phrases], "share": min(1, size / max(1, total - size))}
    return out

"""Pieces of the original that are not in the rebuilt page, or are there in excess. It compares ink only: nothing is read.

Outside the boxes every group of ink is a missing piece. Inside a box the amount of ink is compared with the rebuilt block,
because a paragraph may wrap differently and its ink never falls on the same pixels.
"""
import statistics

import cv2
import numpy as np

from . import config
from .layout import inside

# Least share of ink a rebuilt block must have. Pictures, tables and formulas may be drawn at another size or without borders.
SHORT, LONG, TABLE, DRAWN = 0.75, 0.87, 0.65, 0.4
EXTRA = 1.35  # a rebuilt text with more ink than this has something that the original does not have


def unruled(ink, dpi):
    """Ink without ruling lines."""
    full = ink.astype(np.uint8)
    m, side = full.copy(), max(3, int(0.6 * dpi))
    for k in ((1, side), (side, 1)):  # both looked for in the whole ink: where they cross, one would break the other
        lines = cv2.morphologyEx(full, cv2.MORPH_OPEN, np.ones(k, np.uint8))
        m[cv2.dilate(lines, np.ones((3, 3), np.uint8)) > 0] = 0
    return m


def _spread(ink, dpi):
    """Ink without ruling lines, widened to fill the letters: it depends on the length of the text and not on its weight."""
    return cv2.dilate(unruled(ink, dpi), np.ones((1, max(3, int(0.06 * dpi))), np.uint8))


def _area(m, box, pad=0):
    x1, y1, x2, y2 = (int(v) for v in box)
    return int(m[max(0, y1 - pad):max(0, y2 + pad), max(0, x1 - pad):max(0, x2 + pad)].sum())


def outside(ink, blocks, dpi):
    """Boxes around the ink that no block contains, without specks, lone lines and page frames."""
    left, pad = ink.astype(np.uint8), int(0.04 * dpi)
    for b in blocks:
        x1, y1, x2, y2 = (int(v) for v in b["bbox"])
        left[max(0, y1 - pad):y2 + pad, max(0, x1 - pad):x2 + pad] = 0
    near = cv2.dilate(left, np.ones((max(3, int(0.12 * dpi)), max(3, int(0.2 * dpi))), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(near)
    out, (H, W) = [], ink.shape
    for i in range(1, count):
        x, y, w, h = stats[i][:4]
        ys, xs = np.nonzero((labels[y:y + h, x:x + w] == i) & (left[y:y + h, x:x + w] > 0))
        box = [int(x + xs.min()), int(y + ys.min()), int(x + xs.max()) + 1, int(y + ys.max()) + 1]
        w, h = box[2] - box[0], box[3] - box[1]
        if min(w, h) < 0.05 * dpi or max(w, h) < 0.1 * dpi or w > 0.7 * W and h > 0.7 * H and len(ys) < 0.03 * w * h:
            continue
        out.append(box)
    return sorted(out, key=lambda b: (b[1], b[0]))


def _letter(ink, box):
    """Usual height of a letter in the box, None if there are too few or if blur joins them: a word is as high as its highest letter."""
    x1, y1, x2, y2 = (max(0, int(v)) for v in box)
    stats = cv2.connectedComponentsWithStats(ink[y1:y2, x1:x2].astype(np.uint8))[2][1:]
    stats = stats[stats[:, cv2.CC_STAT_AREA] > 8]
    high = stats[:, cv2.CC_STAT_HEIGHT]
    if np.mean(stats[:, cv2.CC_STAT_WIDTH] > 1.5 * high) > 0.2:
        return None
    return float(np.mean(np.percentile(high, (40, 50, 60)))) if len(high) >= 60 else None


def _room(boxes, i, width):
    """Rebuilt box widened up to its neighbours, because a line may come out longer than in the original."""
    x1, y1, x2, y2 = boxes[i]
    beside = [b for k, b in boxes.items() if k != i and b[1] < y2 - 4 and b[3] > y1 + 4]
    left = max((b[2] for b in beside if b[0] < x1 and b[2] < x2), default=0)
    right = min((b[0] for b in beside if b[2] > x2 and b[0] > x1), default=width)
    return [min(x1, left), y1, max(x2, right), y2]


def twice(blocks, areas=None):
    """Blocks whose content is also in another block: {id of the inner one: id of the other}. areas: what was read of each one."""
    areas = areas or {b["id"]: b["bbox"] for b in blocks}
    out = {}
    for b in blocks:
        for o in blocks:
            if o is not b and b["type"] not in config.VISUAL and o["id"] not in out and inside(areas[b["id"]], areas[o["id"]]) > 0.7:
                out[b["id"]] = o["id"]
    return out


def find(original, rebuilt, blocks, boxes, dpi, hidden=(), areas=None, added=None):
    """Missing and extra pieces, and how much of the content is right, from 0 to 1.

    boxes: {block id: box in the rebuilt page}. areas: {block id: part of the original that was read}, the whole box if not given.
    added: words written by the model on its own, as found by additions.find."""
    a, b = _spread(original, dpi), _spread(rebuilt, dpi)
    pieces, total, lost, more, shares = [], 0, 0, 0, {}
    for k in blocks:
        if k["type"] in hidden or not (area := _area(a, k["bbox"], 4)):
            continue
        share, total = 0, total + area
        if k["id"] in boxes:
            room = _room(boxes, k["id"], b.shape[1])
            share = _area(b, room) / area
            if k["type"] not in config.DESCRIBED and (old := _letter(original, k["bbox"])) and (new := _letter(rebuilt, room)):
                share *= min(max(old / new, 1), 1.25) ** 2  # the same text in a smaller font has less ink
        shares[k["id"]] = area, share
    texts = [shares[k["id"]][1] for k in blocks if k["id"] in shares and k["type"] not in config.DESCRIBED]
    usual = min(max(statistics.median(texts), 0.8), 1.0) if len(texts) > 2 else 1.0  # the fonts may be a little lighter
    for k in blocks:
        if k["id"] not in shares:
            continue
        area, share = shares[k["id"]]
        drawn, long = k["type"] in config.DESCRIBED, k["bbox"][3] - k["bbox"][1] > 3.2 * (k.get("style") or {}).get("size", 11) * dpi / 72
        share = share if drawn else share / usual
        own = (added or {}).get(k["id"])
        if own or k["type"] not in config.DESCRIBED and share > EXTRA:
            size = max(share if k["type"] not in config.DESCRIBED else 1, 1 + own["share"] if own else 1)
            pieces.append({"block": k["id"], "bbox": [int(v) for v in k["bbox"]], "extra": round(size, 2), **({"added": own["added"]} if own else {})})
            more += area * (size - 1)
        elif share < (TABLE if k["type"] == "table" else DRAWN if drawn else LONG if long else SHORT):
            pieces.append({"block": k["id"], "bbox": [int(v) for v in k["bbox"]], "found": round(share, 2)})
            lost += area * (1 - share)
    for i, other in twice([k for k in blocks if k["id"] in shares], areas).items():
        pieces.append({"block": i, "bbox": [int(v) for v in next(k["bbox"] for k in blocks if k["id"] == i)], "extra": 2, "with": other})
        more += shares[i][0]
    for box in outside(original, blocks, dpi):
        area = max(1, _area(a, box))
        pieces.append({"block": None, "bbox": box, "found": 0})
        total, lost = total + area, lost + area
    return sorted(pieces, key=lambda p: (p["bbox"][1], p["bbox"][0])), round((total - lost) / (total + more), 4) if total else None

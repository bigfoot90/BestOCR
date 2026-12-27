"""From the file to a straight sheet: orientation, trimming, deskewing and paper size."""
import re

import cv2
import numpy as np

from . import config, imaging, layout

CUSTOM = re.compile(r"(\d{2,4})x(\d{2,4})")


def sheet_size(name):
    """Sides of the sheet in inches, the short one first. name: a key of config.SHEETS, or "WIDTHxHEIGHT" in mm."""
    m = CUSTOM.fullmatch(name or "")
    size = (int(m[1]), int(m[2])) if m else config.SHEETS.get(name)
    if not size or not all(40 <= v <= 1300 for v in size):
        raise ValueError(name)
    return tuple(v / 25.4 for v in sorted(size))


def _paper(img):
    """(centre, sides, angle) of the sheet when the scan also shows what is around it; None if the sheet fills the image."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    s = min(1.0, 700 / max(g.shape))
    g = cv2.medianBlur(cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA), 5)
    h, w = g.shape
    light = (g > 0.75 * np.percentile(g, 90)).astype(np.uint8)
    m = max(2, round(0.012 * max(h, w)))
    ring = np.concatenate([light[:m].ravel(), light[-m:].ravel(), light[:, :m].ravel(), light[:, -m:].ravel()])
    if (ring == 0).mean() < 0.1:
        return None
    # Text and pictures on the sheet are filled, and thin bridges to other light areas are cut.
    full = cv2.copyMakeBorder(cv2.morphologyEx(light, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)), 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    shapes = cv2.findContours(full, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not shapes:
        return None
    best = max(shapes, key=cv2.contourArea)
    (cx, cy), (a, b), angle = cv2.minAreaRect(best)
    if a * b < 0.3 * w * h or cv2.contourArea(best) < 0.88 * a * b:  # not a sheet: better to keep everything
        return None
    while angle > 45:
        a, b, angle = b, a, angle - 90
    while angle < -45:
        a, b, angle = b, a, angle + 90
    return ((cx - 1) / s, (cy - 1) / s), (a / s, b / s), angle


def trim(img):
    """Cuts away what is around the sheet. Returns the image and whether something was cut."""
    found = _paper(img)
    if not found:
        return img, False
    (cx, cy), (w, h), angle = found
    m = cv2.getRotationMatrix2D((cx, cy), angle, 1)
    edge = 0.003 * max(w, h)  # the border of the sheet is blurred
    w, h = w - 2 * edge, h - 2 * edge
    m[:, 2] += w / 2 - cx, h / 2 - cy
    out = cv2.warpAffine(img, m, (round(w), round(h)), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return out, True


def upright(img):
    """Quarter turns clockwise that make the text readable, 0 if there is too little text to tell."""
    s = min(1.0, 1200 / max(img.shape[:2]))
    small = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    boxes = layout.text_boxes(small)
    across = sum(x2 - x1 for x1, y1, x2, y2 in boxes if x2 - x1 > 1.5 * (y2 - y1))
    along = sum(y2 - y1 for x1, y1, x2, y2 in boxes if y2 - y1 > 1.5 * (x2 - x1))
    if len(boxes) < 3 or not across + along:
        return 0
    first, second = (1, 3) if along > 1.5 * across else (0, 2)
    long = sorted((b for b in boxes if (b[3] - b[1] > b[2] - b[0]) == (first == 1)), key=lambda b: -max(b[2] - b[0], b[3] - b[1]))[:6]
    crops = [imaging.crop(img, [v / s for v in b], 3) for b in long]
    read = lambda turn: float(np.mean([layout.reading_score(np.rot90(c, -turn).copy()) for c in crops]))
    a = read(first)
    return second if a < 0.9 and read(second) > a + 0.05 else first


def _sides(img, sheet):
    short, long = sheet_size(sheet)
    return (short, long) if img.shape[1] <= img.shape[0] else (long, short)


def real_dpi(img, dpi, sheet, known):
    """Resolution of the page once it is on the sheet.

    A page slightly smaller than the sheet, because of the cut, keeps its size when the resolution is known; any other fills it.
    """
    (h, w), (W, H) = img.shape[:2], _sides(img, sheet)
    share = max(w / dpi / W, h / dpi / H)
    return dpi if known and 0.93 < share <= 1 else dpi * share


def fit(img, dpi, sheet):
    """Page with the proportions of the sheet: what is missing is filled with the colour of the edges, that is of the paper."""
    (h, w), (W, H) = img.shape[:2], _sides(img, sheet)
    left, top = max(0, round(W * dpi) - w), max(0, round(H * dpi) - h)
    if left > 1 or top > 1:
        paper = tuple(int(v) for v in np.median(np.concatenate([img[0], img[-1], img[:, 0], img[:, -1]]), axis=0))
        img = cv2.copyMakeBorder(img, top // 2, top - top // 2, left // 2, left - left // 2, cv2.BORDER_CONSTANT, value=paper)
    return img


def prepare(path, i, dpi, sheet, turn=None, cut=True):
    """One page ready for the layout: {img, dpi, native, turn, angle, cut}. turn: quarter turns chosen by the user."""
    ask = dpi
    for _ in range(2):  # after a cut the sheet is smaller than the scan: it is loaded again to keep the resolution wanted
        img, got, native, known = imaging.load_page(path, i, ask, sheet_size(sheet))
        img, trimmed = trim(img) if cut and not native else (img, False)
        real = real_dpi(img, got, sheet, known)
        if real > 0.95 * dpi or got < 0.95 * ask:
            break
        ask = dpi * got / real
    if turn is None and not native:  # a page with its own text is already straight
        turn = upright(img)
    if turn:
        img = np.rot90(img, -turn).copy()
    angle = 0.0 if native else imaging.skew_angle(img)
    if angle:
        img = imaging.rotate(img, angle)
    return {"img": fit(img, real, sheet), "dpi": real, "native": native, "turn": turn or 0, "angle": angle, "cut": trimmed}

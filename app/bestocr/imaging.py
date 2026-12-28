"""Pages, deskewing, block style and search for signatures and stamps (OpenCV)."""
import io

import cv2
import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as raw
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 310_000_000  # Pillow stops at twice as many: an A4 page at 2400 DPI has 557 million
A4_IN = (8.27, 11.69)


def is_pdf(path):
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


def page_count(path):
    if is_pdf(path):
        doc = pdfium.PdfDocument(path)
        try:
            return len(doc)
        finally:
            doc.close()
    with Image.open(path) as im:
        im.verify()
    return 1


def _pdf_native(page):
    """DPI of the scan inside a PDF page, or None if the page has visible text or no large image."""
    W, H = page.get_size()
    best, cover = 0.0, 0.0
    for o in page.get_objects(max_depth=4):
        if o.type == raw.FPDF_PAGEOBJ_TEXT:
            if raw.FPDFTextObj_GetTextRenderMode(o.raw) != raw.FPDF_TEXTRENDERMODE_INVISIBLE:
                return None  # invisible text is the one added by an OCR
        elif o.type == raw.FPDF_PAGEOBJ_IMAGE:
            # Image sides on the sheet, in points: they also hold for rotated images.
            a, b, c, d, _, _ = o.get_matrix().get()
            w, h = (a * a + b * b) ** 0.5, (c * c + d * d) ** 0.5
            pw, ph = o.get_px_size()
            area = w * h / (W * H)
            if area > 0.05:
                cover = max(cover, area)
                best = max(best, 72 * pw / max(w, 1), 72 * ph / max(h, 1))
    return best if cover > 0.5 else None


def _image_native(im, sheet=A4_IN):
    """DPI of an image, and whether they are estimated from the size of the sheet, in inches."""
    meta = im.info.get("dpi", (0, 0))[0]
    # 72 and 96 are placeholders written by screens and cameras: the sheet chosen by the user is assumed.
    if meta and meta > 100:
        return float(meta), False
    return max(min(im.size) / sheet[0], max(im.size) / sheet[1]), True


def resolution(path, sheet=A4_IN):
    """{"dpi", "estimated"}: the resolution above which nothing is gained. dpi is None if there is no limit."""
    if not is_pdf(path):
        with Image.open(path) as im:
            dpi, guess = _image_native(im, sheet)
        return {"dpi": round(dpi), "estimated": guess}
    doc = pdfium.PdfDocument(path)
    try:
        best = 0.0
        for page in doc:
            v = _pdf_native(page)
            if v is None:
                return {"dpi": None, "estimated": False}
            best = max(best, v)
        return {"dpi": round(best) or None, "estimated": False}
    finally:
        doc.close()


def _reduced(im, native, dpi):
    """(image, its resolution): smaller by a whole number of times, before its colours are made. At 2400 DPI they would take gigabytes."""
    width, times = im.width, int(native / dpi + 0.01)  # files write 2399.99 for 2400
    if times < 2:
        return im, native
    im.draft(None, (im.width // times, im.height // times))  # a JPEG can be opened already smaller
    if im.mode in ("1", "P"):
        im = im.convert("L" if im.mode == "1" else "RGBA")
    if (left := int(times * im.width / width)) > 1 and im.mode in ("L", "LA", "RGB", "RGBA", "CMYK"):
        im = im.reduce(left)
    return im, native * im.width / width


def load_page(path, i, dpi, sheet=A4_IN):
    """Returns (BGR image, actual dpi, text already in the PDF or '', whether the dpi are certain)."""
    if is_pdf(path):
        doc = pdfium.PdfDocument(path)
        try:
            page = doc[i]
            w, h = page.get_size()
            # A PDF with huge pages must not exhaust the memory.
            eff = min(dpi, _pdf_native(page) or dpi, 72 * (40_000_000 / max(1, w * h)) ** 0.5)
            img = page.render(scale=eff / 72, rev_byteorder=False).to_numpy()[:, :, :3].copy()
            text = page.get_textpage().get_text_bounded()
            return img, eff, text.strip(), True
        finally:
            doc.close()
    with Image.open(path) as im:
        native, guess = _image_native(im, sheet)
        im, native = _reduced(im, native, dpi)
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, "white")
            im = Image.alpha_composite(bg, im)
        rgb = np.asarray(im.convert("RGB"))
    img = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    h, w = img.shape[:2]
    if native > dpi * 1.05:  # never enlarge: it adds no information
        s = dpi / native
        img = cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
        native = dpi
    return img, native, "", not guess


def preview(path, i, width=1400):
    img = load_page(path, i, 170)[0]
    h, w = img.shape[:2]
    if w > width:
        img = cv2.resize(img, (width, round(h * width / w)), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()


def skew_angle(img):
    """Angle in degrees (between -8 and 8) that gives the sharpest line profile."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    s = 800 / max(g.shape)
    g = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    ink = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    if (ink > 0).mean() > 0.4:
        return 0.0
    h, w = ink.shape

    def score(a):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1)
        p = cv2.warpAffine(ink, m, (w, h)).sum(axis=1, dtype=np.float64)
        return float(((p[1:] - p[:-1]) ** 2).sum())

    base = score(0)
    best = max(np.arange(-8, 8.1, 1), key=score)
    best = max(np.arange(best - 1, best + 1.01, 0.1), key=score)
    return float(best) if score(best) > base * 1.05 and abs(best) >= 0.2 else 0.0


def rotate(img, a):
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1)
    bg = tuple(int(v) for v in np.median(img[:: max(1, h // 200), :: max(1, w // 200)].reshape(-1, 3), axis=0))
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=bg)


def blank(img, box, least=20):
    """True if a box has nothing but paper: after a blur, hardly any difference between its darkest and its lightest point."""
    x1, y1, x2, y2 = (max(0, int(v)) for v in box)
    part = img[y1:y2, x1:x2]
    if min(part.shape[:2]) < 3:
        return False
    g = cv2.medianBlur(cv2.cvtColor(part, cv2.COLOR_BGR2GRAY), 3)
    return int(g.max()) - int(g.min()) < least


def crop(img, box, pad=4):
    h, w = img.shape[:2]
    x1, y1, x2, y2 = (int(round(v)) for v in box)
    return img[max(0, y1 - pad):min(h, y2 + pad), max(0, x1 - pad):min(w, x2 + pad)]


def _hex(bgr):
    b, g, r = (int(v) for v in bgr)
    return f"#{r:02x}{g:02x}{b:02x}"


def ink_style(img, box):
    """Text colour, background colour and relative stroke width."""
    c = crop(img, box, 0)
    if c.size == 0 or min(c.shape[:2]) < 6:
        return {}
    g = cv2.cvtColor(c, cv2.COLOR_BGR2GRAY)
    t, m = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    light = m > 0
    fg = ~light if light.mean() >= 0.5 else light
    if not 0.005 < fg.mean() < 0.6:
        return {}
    bg = np.median(c[~fg], axis=0)
    # The core of the stroke avoids the blurred edge pixels.
    dist = cv2.distanceTransform(fg.astype(np.uint8), cv2.DIST_L2, 3)
    core = dist >= max(1.0, np.percentile(dist[fg], 70))
    col = np.median(c[core], axis=0)
    style = {"stroke": float(2 * dist[fg].mean())}
    if max(col) - min(col) > 45 or min(col) > 115:
        style["color"] = _hex(col)
    if min(bg) < 215:
        style["bg"] = _hex(bg)
        if min(col) > 180:
            style["color"] = "#ffffff"
    return style


def _overlap(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy / max(1, (a[2] - a[0]) * (a[3] - a[1]))


def find_marks(img, occupied):
    """Looks for signatures and stamps in the ink not covered by other blocks.

    It is a heuristic: the layout detector has no class for signatures.
    """
    H, W = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    sat = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[:, :, 1]
    bg = cv2.medianBlur(cv2.resize(g, None, fx=0.25, fy=0.25), 31)
    bg = cv2.resize(bg, (W, H))
    ink = ((bg.astype(np.int16) - g) > 45).astype(np.uint8)
    # Rules and long borders are not signatures.
    for k in ((max(40, W // 12), 1), (1, max(40, H // 16))):
        lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((k[1], k[0]), np.uint8))
        ink[cv2.dilate(lines, np.ones((3, 3), np.uint8)) > 0] = 0
    for x1, y1, x2, y2 in occupied:
        p = max(3, W // 400)
        ink[max(0, int(y1) - p):int(y2) + p, max(0, int(x1) - p):int(x2) + p] = 0
    k = max(9, W // 70)
    joined = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(joined)
    found = []
    for i in range(1, n):
        x, y, w, h = (int(v) for v in st[i][:4])
        if w < 0.05 * W or h < 0.012 * H or w > 0.5 * W or h > 0.25 * H:
            continue
        m = (lab[y:y + h, x:x + w] == i) & (ink[y:y + h, x:x + w] > 0)
        fill = m.mean()
        if fill < 0.01 or fill > 0.45:
            continue
        colored = np.median(sat[y:y + h, x:x + w][m]) > 70
        ratio = w / h
        kind = "stamp" if colored and 0.6 < ratio < 1.7 and w > 0.07 * W else "signature" if ratio > 1.3 else None
        box = [x, y, x + w, y + h]
        if kind and all(_overlap(box, f["bbox"]) < 0.5 for f in found):
            found.append({"type": kind, "bbox": box})
    return found


def png(img):
    return cv2.imencode(".png", img)[1].tobytes()


def pil_png(img):
    return io.BytesIO(png(img))


def looks_like_stamp(img, box):
    """Coloured ink, compact shape and a lot of background: a stamp classified as a picture."""
    c = crop(img, box, 0)
    h, w = c.shape[:2]
    if not 0.5 < w / max(1, h) < 2.2 or w > 0.4 * img.shape[1]:
        return False
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    ink = hsv[:, :, 1] > 80
    if not 0.04 < ink.mean() < 0.45:
        return False
    hue = hsv[:, :, 0][ink].astype(int)
    peak = np.bincount(hue, minlength=180).argmax()
    near = np.minimum((hue - peak) % 180, (peak - hue) % 180) < 12  # a single colour
    paper = np.median(c[~ink], axis=0)
    # The solid bars of a chart are much thicker than the strokes of a stamp.
    if cv2.distanceTransform(ink.astype(np.uint8), cv2.DIST_L2, 3).max() > 0.045 * w:
        return False
    return bool(near.mean() > 0.9 and min(paper) > 180 and np.percentile(hsv[:, :, 2], 5) > 60)


def looks_like_signature(img, box):
    """A few thin continuous strokes on paper: a signature classified as a picture."""
    c = crop(img, box, 0)
    h, w = c.shape[:2]
    if w / max(1, h) < 1.3 or h > 0.16 * img.shape[0] or w > 0.6 * img.shape[1]:
        return False
    g = cv2.cvtColor(c, cv2.COLOR_BGR2GRAY)
    t, m = cv2.threshold(cv2.GaussianBlur(g, (3, 3), 0), 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    fill = (m > 0).mean()
    if np.median(g[m == 0]) < 180 or np.std(g[m == 0]) > 20 or not 0.01 < fill < 0.22:
        return False
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    big = st[1:][st[1:, 4] > 0.002 * w * h]
    # One stroke must cross most of the box; printed text has many small components.
    return bool(len(big) and len(big) <= 12 and big[:, 2].max() > 0.4 * w and st[1:, 4].max() / (m > 0).sum() > 0.4)

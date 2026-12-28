"""Exports: DOCX (python-docx), DOC and PDF (LibreOffice), Markdown."""
import copy
import io
import re
import shutil
import statistics
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path

import cv2
from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt, RGBColor
from lxml import etree

from . import config, formatting, imaging, recon, render, textfmt
from .messages import AppError

FONT, SERIF = "Liberation Sans", "Liberation Serif"
ALIGN = {"left": AL.LEFT, "center": AL.CENTER, "right": AL.RIGHT, "justify": AL.JUSTIFY}
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_office = threading.Lock()


class ExportError(AppError):
    pass


def equations(formulas):
    """LaTeX -> native Word equations, through pandoc. Invalid formulas stay as text."""
    uniq = list(dict.fromkeys(f for f in formulas if f))
    if not uniq or not shutil.which("pandoc"):
        return {}
    # The marker tells which formulas pandoc really converted.
    src = "\n\n".join(f"@@{i}@@ ${re.sub(chr(92) + 's+', ' ', f).replace('$', '').strip()}$" for i, f in enumerate(uniq))
    with tempfile.TemporaryDirectory() as d:
        p = subprocess.run(["pandoc", "-f", "markdown-raw_html-raw_tex", "-t", "docx", "-o", f"{d}/f.docx"],
                           input=src.encode(), capture_output=True, timeout=60)
        if p.returncode:
            return {}
        root = etree.fromstring(zipfile.ZipFile(f"{d}/f.docx").read("word/document.xml"))
    out = {}
    for par in root.iter(qn("w:p")):
        m = re.match(r"@@(\d+)@@", "".join(t.text or "" for t in par.iter(qn("w:t"))))
        eq = par.find(".//" + M + "oMath")
        if m and eq is not None:
            out[uniq[int(m.group(1))]] = eq
    return out


def _sized(eq, size):
    """Copy of an equation with the given size, in points."""
    eq, half = copy.deepcopy(eq), round(size * 2)
    for r in eq.iter(M + "r"):
        for old in r.findall(qn("w:rPr")):
            r.remove(old)
        look = parse_xml(f'<w:rPr {nsdecls("w")}><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/><w:sz w:val="{half}"/><w:szCs w:val="{half}"/></w:rPr>')
        math = r.find(M + "rPr")
        r.insert(0 if math is None else 1, look)  # after the properties of the equation, if any
    return eq


def _clean(s):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", s)


def _shade(el, color):
    shd = OxmlElement("w:shd")
    for k, v in (("val", "clear"), ("color", "auto"), ("fill", color.lstrip("#"))):
        shd.set(qn("w:" + k), v)
    el.append(shd)


def _zoom(page):
    """Word does not accept sheets larger than 22 inches."""
    return min(1.0, 1580 * page["dpi"] / 72 / max(page["w"], page["h"]))


def _run(p, text, size, bold=False, italic=False, color=None, font=None, underline=False):
    r = p.add_run(_clean(text))
    if font:
        r.font.name = font
    r.font.size, r.bold, r.italic, r.underline = Pt(size), bold, italic, underline or None
    if color:
        r.font.color.rgb = RGBColor.from_string(color.lstrip("#").upper())
    return r


def _fmt(p, before=0, after=0, leading=None, indent=None):
    f = p.paragraph_format
    f.space_before, f.space_after = Pt(before), Pt(after)
    if leading:
        f.line_spacing_rule, f.line_spacing = WD_LINE_SPACING.EXACTLY, Pt(leading)
    else:
        f.line_spacing = 1.0
    if indent:
        f.left_indent = Pt(indent)
    return p


def _columns(section, cols, k):
    c = section._sectPr.find(qn("w:cols"))
    if c is None:
        c = OxmlElement("w:cols")
        section._sectPr.append(c)
    for x in list(c):
        c.remove(x)
    c.set(qn("w:num"), str(max(1, len(cols))))
    if len(cols) > 1:
        c.set(qn("w:equalWidth"), "0")
        for i, col in enumerate(cols):
            e = OxmlElement("w:col")
            e.set(qn("w:w"), str(int((col["x2"] - col["x1"]) * k * 20)))
            if i + 1 < len(cols):
                e.set(qn("w:space"), str(int(max(4, (cols[i + 1]["x1"] - col["x2"]) * k) * 20)))
            c.append(e)


def _spacer(box, height):
    return _fmt(box.add_paragraph(), 0, 0, height)


def _grid(doc, cols, k, left):
    """Table without borders or margins: one cell per column, starting where the first one does."""
    tb = doc.add_table(rows=1, cols=len(cols))
    tb.autofit = False
    mar = OxmlElement("w:tblCellMar")
    for side in ("left", "right"):
        e = OxmlElement("w:" + side)
        e.set(qn("w:w"), "0")
        e.set(qn("w:type"), "dxa")
        mar.append(e)
    ind = OxmlElement("w:tblInd")
    ind.set(qn("w:w"), str(round(max(0, cols[0]["x1"] - left) * k * 20)))
    ind.set(qn("w:type"), "dxa")
    pr = tb._tbl.tblPr  # Word wants these elements in a fixed order
    pr.find(qn("w:tblW")).addnext(ind)
    look = pr.find(qn("w:tblLook"))
    look.addprevious(mar) if look is not None else pr.append(mar)
    for i, c in enumerate(cols):
        end = cols[i + 1]["x1"] if i + 1 < len(cols) else c["x2"]
        tb.columns[i].width = tb.cell(0, i).width = Pt((end - c["x1"]) * k)
        _fmt(tb.cell(0, i).paragraphs[0], 0, 0, 1)
    return tb.rows[0].cells


def _table(doc, t, width, size, row_h=None, font=None, indent=0):
    n = textfmt.table_width(t)
    tb = doc.add_table(rows=len(t), cols=n)
    tb.style, tb.autofit = tb.part.document.styles["Table Grid"], False
    # Word aligns the text of the first column, not the border, which would be out by the margin of a cell: 5.4 points.
    tb._tbl.tblPr.find(qn("w:tblW")).addnext(parse_xml(f'<w:tblInd {nsdecls("w")} w:w="{round(20 * (indent + 5.4))}" w:type="dxa"/>'))
    need = [3.0] * n
    for r in t:
        for c in r:
            if c["cs"] == 1:
                need[c["x"]] = max(need[c["x"]], min(60, max(map(len, c["text"].split("\n")), default=0)))
    widths = [width * v / sum(need) for v in need]
    for y, r in enumerate(t):
        if row_h:
            tb.rows[y].height = Pt(row_h)
        for c in r:
            cell = tb.cell(y, c["x"])
            if c["rs"] > 1 or c["cs"] > 1:
                try:
                    cell = cell.merge(tb.cell(y + c["rs"] - 1, c["x"] + c["cs"] - 1))
                except Exception:  # overlapping merges declared by the model
                    pass
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            p = cell.paragraphs[0]
            _fmt(p, 1, 1)
            for kind, s in textfmt.inline(c["text"]):
                _run(p, s, size, bold=c["head"] or kind == "bold", font=font)
    for x, w in enumerate(widths):
        tb.columns[x].width = Pt(w)
        for cell in tb.columns[x].cells:
            cell.width = Pt(w) if cell._tc.grid_span == 1 else cell.width
    return tb


class _Lists:
    """Native Word lists: numbers are fields, so adding an item in Word renumbers the others."""

    def __init__(self, doc):
        self.root, self.ids, self.last = doc.part.numbering_part.element, 1000, {}

    def apply(self, pr, q, size, font, color):
        """Links the paragraph to its list, or to a new one if the number would not be the one on the sheet."""
        num, value = self.last.get(q["list"], (None, 0))
        if num is None or q["format"] == "bullet" and q["pattern"] or q["format"] != "bullet" and q["value"] != value + 1:
            num = self._new(q, size, font, color)
        self.last[q["list"]] = num, q["value"]
        e = pr.get_or_add_numPr()
        e.get_or_add_ilvl().val, e.get_or_add_numId().val = min(8, q["level"]), num

    def _new(self, q, size, font, color):
        self.ids += 1
        el = lambda parent, tag, **attrs: _child(parent, tag, attrs)
        abstract = OxmlElement("w:abstractNum")
        abstract.set(qn("w:abstractNumId"), str(self.ids))
        el(abstract, "multiLevelType", val="hybridMultilevel")
        for i in range(9):  # every level has the same look: it also holds if the item is moved in Word
            lvl = el(abstract, "lvl", ilvl=i)
            el(lvl, "start", val=q["value"] or 1)
            el(lvl, "numFmt", val=q["format"])
            el(lvl, "lvlText", val=q["marker"] if q["format"] == "bullet" else q["pattern"].replace("%", f"%{i + 1}"))
            el(lvl, "lvlJc", val="left")
            r = el(lvl, "rPr")
            el(r, "rFonts", ascii=font, hAnsi=font, cs=font, hint="default")
            for k in q.get("mark_style", ""):
                el(r, k, **({"val": "single"} if k == "u" else {}))
            if color:
                el(r, "color", val=color.lstrip("#").upper())
            el(r, "sz", val=round(size * 2))
        first = self.root.find(qn("w:num"))
        self.root.append(abstract) if first is None else first.addprevious(abstract)
        num = el(self.root, "num", numId=self.ids)
        el(num, "abstractNumId", val=self.ids)
        return self.ids


def _child(parent, tag, attrs):
    e = OxmlElement("w:" + tag)
    for k, v in attrs.items():
        e.set(qn("w:" + k), str(v))
    parent.append(e)
    return e


def _bookmark(box, start, name):
    """Bookmark on the first content added after `start`: in the PDF it tells where the block ended up."""
    for e in list(box)[start:]:
        for p in e.iter(qn("w:p")):
            first = next((x for x in p if x.tag != qn("w:pPr")), None)
            if first is None:
                continue
            for tag, at in (("w:bookmarkStart", p.index(first)), ("w:bookmarkEnd", len(p) + 1)):
                m = OxmlElement(tag)
                m.set(qn("w:id"), str(abs(hash(name)) % 10**8))
                if tag == "w:bookmarkStart":
                    m.set(qn("w:name"), name)
                p.insert(at, m)
            return


def docx(run, rdir, bookmarks=False):
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = FONT
    st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    lang = config.LANGUAGES.get(run.get("options", {}).get("language"), "it-IT")
    for tag in st.element.getroottree().iter(qn("w:lang")):  # spell checker language
        tag.set(qn("w:val"), lang)
    formulas = []
    for p in run["pages"]:
        for b in p["blocks"]:
            if b["type"] == "formula":
                formulas.append(b["text"])
            elif b["text"]:
                formulas += [c for k, c in textfmt.inline(b["text"]) if k == "math"]
    eqs, lists = equations(formulas), _Lists(doc)
    first = True
    for page in run["pages"]:
        lists.last = {}  # list ids start again on every page
        img = cv2.imread(str(rdir / f"page-{page['n']}.png"))
        k = 72 / page["dpi"]
        W, H = page["w"] * k, page["h"] * k
        zoom = _zoom(page)
        k, W, H = k * zoom, W * zoom, H * zoom
        blocks = page["blocks"]
        x1 = min((b["bbox"][0] for b in blocks), default=0) * k
        x2 = max((b["bbox"][2] for b in blocks), default=page["w"]) * k
        y1 = min((b["bbox"][1] for b in blocks), default=0) * k
        y2 = max((b["bbox"][3] for b in blocks), default=page["h"]) * k
        serif = SERIF if any((b.get("style") or {}).get("serif") for b in blocks) else FONT
        prev = kind = None
        # Height added by descriptions, recovered from the blank spaces that follow.
        # It starts with a small advance if the content almost reaches the bottom of the sheet.
        debt = max(0, 30 - (H - y2))
        flow = recon.bands(blocks, page["w"], page["h"]) or [{"cols": [], "y1": 0, "y2": 0}]
        for f in flow:
            cols = recon.widen(f, x2 / k, page["w"])
            # Real Word columns for text only. With figures and descriptions, which make the band longer,
            # a borderless table keeps the contents side by side even across two pages.
            side = len(cols) > 1 and any(b["type"] in config.DESCRIBED for c in cols for b in c["blocks"])
            real = len(cols) > 1 and not side
            if prev is None or real or kind == "columns":
                if first:
                    sec = doc.sections[0]
                else:
                    sec = doc.add_section(WD_SECTION.NEW_PAGE if prev is None else WD_SECTION.CONTINUOUS)
                    if not doc.paragraphs[-1].text and len(doc.paragraphs[-1]._p) <= 1:
                        _fmt(doc.paragraphs[-1], 0, 0, 1)
                first = False
                sec.page_width, sec.page_height = Pt(W), Pt(H)
                sec.left_margin, sec.right_margin = Pt(max(8, x1)), Pt(max(8, W - x2 - 2))
                sec.top_margin, sec.bottom_margin = Pt(max(8, y1)), Pt(max(8, min(18, (H - y2) / 2)))
                sec.header_distance = sec.footer_distance = Pt(0)
                _columns(sec, cols if real else cols[:1], k)
            gap = 0 if prev is None else min(H * 0.5, max(0, f["y1"] - prev) * k)
            if f is flow[-1]:  # there is no space after the last band: recover earlier
                debt += max((sum(_extra(b, (c["x2"] - c["x1"]) * k) for b in c["blocks"]) for c in cols), default=0)
            gap, debt = _absorb(gap, debt)
            kind, ends = "columns" if real else "flow", [f["y2"]]
            left = []
            cells = None
            if side:
                _spacer(doc, max(1, gap))
                cells = _grid(doc, cols, k, x1 / k)
            for i, c in enumerate(cols):
                y, box, due = f["y1"], cells[i] if side else doc, debt
                span = (x1 / k, x2 / k) if len(cols) == 1 else (c["x1"], c["x2"])
                if not side and gap >= 1:
                    _spacer(doc, gap)
                for b in c["blocks"]:
                    space, due = _absorb(min(max(0, b["bbox"][1] - y) * k, H * 0.5), due)
                    body = box._element if side else doc.element.body
                    start = len(body) - (0 if side else 1)  # the last element of the body is the section
                    _block(box, b, img, k, zoom, space, span, eqs, serif, lists)
                    if bookmarks:
                        _bookmark(body, start, b["id"])
                    due += _extra(b, (span[1] - span[0]) * k)
                    y = b["bbox"][3] + _overflow(b, k, zoom)
                    ends.append(y)
                left.append(due - max(0, f["y2"] - y) * k)
                if real and i + 1 < len(cols):  # smallest paragraph: does not move the start of the next column
                    _spacer(doc, 1).add_run().add_break(WD_BREAK.COLUMN)
            debt, prev = max(0, max(left, default=0)), max(ends)
            if side:
                _spacer(doc, 1)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _absorb(gap, debt):
    """Shrinks a blank space (never below 3 points) to make up for the content added earlier."""
    used = min(debt, max(0, gap - 3))
    return gap - used, debt - used


def _overflow(b, k, zoom):
    """Pixels by which the lines of a text are taller than its box, which some layout models draw tight."""
    st = b.get("style") or {}
    if not st.get("lines"):
        return 0
    return max(0, st["lines"] * (st.get("leading") or 1.15 * st["size"]) * zoom / k - (b["bbox"][3] - b["bbox"][1]))


def _extra(b, width):
    """Estimated height, in points, that a block adds compared to the original."""
    h = 0
    if render.needs_crop(b):
        h += 2
    if b.get("description"):
        h += 7 + 10 * (1 + len(b["description"]) * 4 // max(40, int(width)))
    return h


def _block(doc, b, img, k, zoom, gap, span, eqs, serif, lists):
    x1, y1, x2, y2 = b["bbox"]
    width, st = (span[1] - span[0]) * k, b.get("style") or {}
    kind = b["type"]
    if render.needs_crop(b):
        p = _fmt(doc.add_paragraph(), gap, 2, indent=max(0, x1 - span[0]) * k)
        pad = 0 if kind in ("image", "chart") else 6
        pic = p.add_run().add_picture(imaging.pil_png(imaging.crop(img, b["bbox"], pad)), width=Pt(min(width, (x2 - x1) * k)))
        for side in "TBLR":  # without these LibreOffice adds 9 points of margin
            pic._inline.set("dist" + side, "0")
    elif kind == "table":
        if gap > 1:
            _spacer(doc, gap)
        _table(doc, b["table"], (x2 - x1) * k, max(4, st.get("size", 10) * zoom), (y2 - y1) * k / len(b["table"]), serif, max(0, x1 - span[0]) * k)
        if not b.get("description"):
            _spacer(doc, 1)  # keeps two adjacent tables from merging
    elif kind == "formula":
        p = _fmt(doc.add_paragraph(), gap, 2)
        p.alignment = AL.CENTER
        eq = eqs.get(b["text"])
        if eq is not None:
            box = OxmlElement("m:oMathPara")
            box.append(_sized(eq, st.get("size", 11) * zoom))
            p._p.append(box)
        else:
            _run(p, b["text"], 11)
    elif b["text"]:
        for i, q in enumerate(formatting.paragraphs(b)):
            size = max(4, (q.get("size") or st.get("size", 10)) * zoom)
            p = _fmt(doc.add_paragraph(), gap if i == 0 else q["before"] * k, 0, st["leading"] * zoom if st.get("leading") else None)
            p.alignment = ALIGN[q["align"]]
            pr = p._p.get_or_add_pPr()
            f = p.paragraph_format
            if q["x"] is None:
                f.left_indent = Pt(st["indent"]) if st.get("indent") else None
            elif q["align"] in ("left", "justify"):
                f.left_indent = Pt(max(0, q["x"] - span[0]) * k)
                f.right_indent = Pt(q["pad"] * k) if q["pad"] else None
                if q["marker"]:
                    room = recon.text_width(q["marker"], size, serif == SERIF) + 0.2 * size
                    f.first_line_indent = Pt(-max(room, (q["x"] - q["mx"]) * k))
                    lists.apply(pr, q, size, serif, st.get("color"))
                elif q["first"]:
                    f.first_line_indent = Pt(q["first"] * k)
            if kind in ("title", "heading"):  # outline level for the table of contents, without Word's visual style
                lvl = OxmlElement("w:outlineLvl")
                lvl.set(qn("w:val"), "0" if kind == "title" else "1")
                pr.append(lvl)
            if st.get("bg"):
                _shade(pr, st["bg"])
            for t, style in q["runs"]:
                for what, c in textfmt.inline(t):
                    if what == "math" and c in eqs:
                        p._p.append(_sized(eqs[c], size))
                    else:
                        _run(p, c, size, "b" in style, "i" in style, st.get("color"), serif, "u" in style)
    if b.get("description"):
        p = _fmt(doc.add_paragraph(), 3, 4)
        _shade(p._p.get_or_add_pPr(), "#f1f3f5")
        _run(p, b["description"], 8, color="#444444")


# LibreOffice ignores the size of the equations in a DOCX: it only has one for the whole document, in its settings.
MATH_SIZE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry"><item oor:path="/org.openoffice.Office.Math/StandardFormat">
<prop oor:name="BaseSize" oor:op="fuse"><value>%d</value></prop></item></oor:items>"""


def office(data, fmt, pages):
    """Converts the DOCX made from the pages with LibreOffice, using a temporary profile, one conversion at a time."""
    flt = {"pdf": 'pdf:writer_pdf_Export:{"ExportBookmarksToPDFDestination":{"type":"boolean","value":"true"}}', "doc": "doc:MS Word 97"}[fmt]
    with _office, tempfile.TemporaryDirectory() as d:
        (Path(d) / "document.docx").write_bytes(data)
        (Path(d) / "profile/user").mkdir(parents=True)
        size = statistics.median([recon.body_size(p["blocks"]) * _zoom(p) for p in pages] or [11])
        (Path(d) / "profile/user/registrymodifications.xcu").write_text(MATH_SIZE % max(4, round(size)), "utf-8")
        try:
            p = subprocess.run(["soffice", f"-env:UserInstallation=file://{d}/profile", "--headless", "--convert-to", flt,
                                "--outdir", d, f"{d}/document.docx"], capture_output=True, timeout=240)
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            raise ExportError("export_failed", format=fmt.upper(), detail=str(e)) from e
        out = Path(d) / f"document.{fmt}"
        if not out.exists():
            raise ExportError("export_failed", format=fmt.upper(), detail=p.stderr.decode()[-300:])
        return out.read_bytes()


def markdown_zip(run, rdir):
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
        f.writestr("document.md", render.markdown(run))
        for p in run["pages"]:
            img = None
            for b in p["blocks"]:
                if render.needs_crop(b):
                    img = cv2.imread(str(rdir / f"page-{p['n']}.png")) if img is None else img
                    f.writestr(f"images/{b['id']}.png", imaging.png(imaging.crop(img, b["bbox"], 4)))
    return z.getvalue()

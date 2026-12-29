"""Markdown and formatted HTML outputs."""
import html
import json

from . import config, content, formatting, recon, textfmt
from .messages import text

esc = html.escape


def label(b):
    return text(f"types.{b['type']}")


def markdown(run, images="images/"):
    return "\n\n---\n\n".join(markdown_pages(run, images)) + "\n"


def markdown_pages(run, images="images/"):
    pages = []
    for p in run["pages"]:
        if "markdown" in p:
            pages.append(content.compose(p))
            continue
        out, listed = [], False
        for b in p["blocks"]:
            t = b["text"].strip()
            if b["type"] in config.VISUAL or recon.unread(b):
                out.append(f"![{label(b)}]({images}{b['id']}.png)")
            elif b["type"] == "table":
                out.append(textfmt.table_md(b["table"]) if b.get("table") else f"![{label(b)}]({images}{b['id']}.png)")
            elif b["type"] == "formula":
                out.append(f"$$\n{t}\n$$" if t else f"![{label(b)}]({images}{b['id']}.png)")
            elif t:
                paras = formatting.paragraphs(b)
                head = {"title": "# ", "heading": "## "}.get(b["type"])
                if head:  # already bold
                    out.append(head + " ".join(_md_runs([[t, s.replace("b", "")] for t, s in q["runs"]]) for q in paras))
                else:
                    text_ = _md_paragraphs(paras)
                    # Items of the same list can be in different boxes: a blank line would split it.
                    if out and listed and paras[0]["marker"]:
                        out[-1] += "\n" + text_
                    else:
                        out.append(text_)
                listed = bool(not head and paras[-1]["marker"] and not b.get("description"))
                continue
            listed = False
            if b.get("description"):
                out.append(f"> {b['description']}")
            elif b.get("desc_pending"):
                out.append(f"> *{text('document.description_pending')}*")
        pages.append("\n\n".join(out))
    return pages


def _md_runs(runs):
    out = ""
    for t, style in runs:
        core = t.strip()
        mark = ("**" if "b" in style else "") + ("*" if "i" in style else "")
        under = ("<u>", "</u>") if "u" in style else ("", "")  # Markdown has no underline of its own
        out += t.replace(core, f"{mark}{under[0]}{core}{under[1]}{mark}", 1) if core and style else t
    return out


def _md_paragraphs(paras):
    out = ""
    for prev, q in zip([None, *paras], paras):
        line = _md_runs(q["runs"])
        if q["marker"]:
            # Markdown only knows bullets and numbers: other markers stay visible after a bullet.
            mark = q["marker"] if q["format"] == "decimal" and q["pattern"] in ("%.", "%)") else "-"
            own = q["format"] == "bullet" and not q["pattern"]
            line = "    " * q["level"] + f"{mark} " + ("" if own or mark != "-" else q["marker"] + " ") + line
            out += ("" if prev is None else "\n" if prev["marker"] else "\n\n") + line
        else:
            out += ("" if prev is None else "\n\n" if prev["marker"] or q["before"] or q["align"] == "justify" else "  \n") + line
    return out


def needs_crop(b):
    """What stays in the document as a picture."""
    return b["type"] in config.VISUAL or recon.unread(b) or (b["type"] == "table" and not b.get("table")) \
        or (b["type"] == "formula" and not b["text"])


def _inline(runs):
    out = []
    for t, style in runs:
        s = "".join(f'<span class="tex">{esc(c)}</span>' if kind == "math" else esc(c) for kind, c in textfmt.inline(t))
        for tag in style:
            s = f"<{tag}>{s}</{tag}>"
        out.append(s)
    return "".join(out)


def _own_size(q, size):
    return f'font-size:{q["size"] / size:.2f}em;' if q.get("size") else ""


def _paragraph_html(q, left, cq, size):
    """A paragraph with its indents; the marker of a list item hangs on the left of the text."""
    css = _own_size(q, size) + f'text-align:{q["align"]};'
    if q["x"] is not None and q["align"] in ("left", "justify") and q["x"] - left > 1:
        css += f'margin-left:{cq(q["x"] - left)};'
    if q["before"]:
        css += f'margin-top:{cq(q["before"])};'
    if q["pad"]:
        css += f'margin-right:{cq(q["pad"])};'
    mark = ""
    if q["marker"]:
        hang = cq(max(1, q["x"] - q["mx"]))
        css += f"text-indent:-{hang};"
        mark = f'<span class="marker" style="min-width:{hang}">{_inline([[q["marker"], q.get("mark_style", "")]])}</span>'
    elif q["first"]:
        css += f'text-indent:{cq(q["first"])};'
    return f'<p style="{css}">{mark}{_inline(q["runs"])}</p>'


def page_html(page, crop_url):
    """Page with the proportions of the original: font sizes and columns scale with the sheet.

    data-y and data-h are the position and height in the original, as a percentage of the width:
    the interface uses them to keep every block at its height. data-added lists the words that the original does not seem to have."""
    W, H, wpt = page["w"], page["h"], page["w"] / page["dpi"] * 72
    if not page["blocks"]:
        return f'<p class="empty">{esc(text("document.empty_page"))}</p>'
    left = min(b["bbox"][0] for b in page["blocks"])
    right = max(b["bbox"][2] for b in page["blocks"])
    cq = lambda px: f"{100 * px / W:.2f}cqw"
    out = [f'<div class="page-body" style="padding:{cq(min(b["bbox"][1] for b in page["blocks"]))} '
           f'{cq(max(0, W - right))} {cq(W * 0.01)} {cq(left)};min-height:{cq(H)}">']
    prev, added = None, {m["block"]: m["added"] for m in (page.get("compare") or {}).get("missing", []) if m.get("added")}
    for f in recon.bands(page["blocks"], W, H):
        gap = max(0, f["y1"] - prev) if prev is not None else 0
        prev, cols = f["y2"], recon.widen(f, right, W)
        if len(cols) == 1:
            grid, gutter, sides = "100%", 0, (0, 0)
        else:
            grid = " ".join(f"{max(1, round(c['x2'] - c['x1']))}fr" for c in cols)
            gutter = max(0, min(b["x1"] - a["x2"] for a, b in zip(cols, cols[1:])))
            sides = max(0, cols[0]["x1"] - left), max(0, right - cols[-1]["x2"])
        out.append(f'<div class="band" style="grid-template-columns:{grid};column-gap:{cq(gutter)};margin:{cq(gap)} {cq(sides[1])} 0 {cq(sides[0])}">')
        for c in cols:
            out.append("<div>")
            y = f["y1"]
            for b in c["blocks"]:
                out.append(_block_html(b, max(0, b["bbox"][1] - y), W, wpt, cq, crop_url,
                                       (left, right) if len(cols) == 1 else (c["x1"], c["x2"]), added.get(b["id"])))
                y = b["bbox"][3]
            out.append("</div>")
        out.append("</div>")
    return "".join(out) + "</div>"


def _block_html(b, gap, W, wpt, cq, crop_url, col, added):
    top, st = f"margin-top:{cq(gap)};", b.get("style") or {}
    x1, y1, x2, y2 = b["bbox"]
    font = f'font-size:{100 * st.get("size", 10) / wpt:.2f}cqw;' + ("font-family:'Liberation Serif','Times New Roman',serif;" if st.get("serif") else "")
    writing = b.get("waiting") == "writing"
    if b.get("waiting") and not writing and b["type"] not in config.VISUAL:  # not read yet
        body = f'<div class="{b["waiting"]}" style="width:{cq(x2 - x1)};height:{cq(y2 - y1)};margin-left:{cq(x1 - col[0])}"></div>'
    elif needs_crop(b):
        body = f'<img src="{crop_url}{b["id"]}.png" alt="{esc(label(b))}" style="width:{cq(x2 - x1)};aspect-ratio:{x2 - x1:.0f}/{y2 - y1:.0f};margin-left:{cq(x1 - col[0])}">'
    elif b["type"] == "table":
        body = f'<div style="{font}--row:{cq((y2 - y1) / len(b["table"]))}">{textfmt.table_html(b["table"])}</div>'
    elif b["type"] == "formula":
        body = f'<div class="tex display" style="{font}">{esc(b["text"])}</div>'
    else:
        css = font
        css += f'line-height:{100 * st["leading"] / wpt:.2f}cqw;' if st.get("leading") else "line-height:1.15;"
        if st.get("color"):
            css += f'color:{st["color"]};'
        if st.get("bg"):
            css += f'background:{st["bg"]};'
        paras, tag = formatting.paragraphs(b), {"title": "h1", "heading": "h2"}.get(b["type"])
        if tag:
            css += f'text-align:{paras[0]["align"]};'
            if (at := paras[0]["x"]) is not None and paras[0]["align"] == "left" and at - col[0] > 1:
                css += f"margin-left:{cq(at - col[0])};"
            lines = [_inline(q["runs"]) for q in paras]
            lines = [f'<span style="{own}">{t}</span>' if (own := _own_size(q, st["size"])) else t for q, t in zip(paras, lines)]
            body = f'<{tag} style="{css}">{"<br>".join(lines)}</{tag}>'
        else:
            if not b.get("paras") and st.get("indent"):
                css += f'margin-left:{100 * st["indent"] / wpt:.2f}cqw;'
            body = f'<div style="{css}">{"".join(_paragraph_html(q, col[0], cq, st.get("size", 10)) for q in paras)}</div>'
    if b.get("description"):
        body += f'<p class="description">{esc(b["description"])}</p>'
    elif b.get("desc_pending"):
        body += f'<p class="description pending"><i class="spinner"></i>{esc(text("document.description_pending"))}</p>'
    data = f' data-added="{esc(json.dumps(added))}"' if added else ""
    return f'<div class="doc-block{" writing" * writing}" data-id="{b["id"]}"{data} data-y="{100 * y1 / W:.2f}" data-h="{100 * (y2 - y1) / W:.2f}" style="{top}">{body}</div>'

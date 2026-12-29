"""Content only: the model reads the whole page in one request and the result is its Markdown.

It is for those who need what is written, such as a language model, and not how the page looks. The boxes of the page, found before, are not
read one by one: they only tell where the pictures to describe are and which lines are headers and footers.
"""
import html
import re

from markdown_it import MarkdownIt
from rapidfuzz import fuzz

from . import config, textfmt
from .additions import bare
from .messages import text

TABLE = re.compile(r"(?:<(?:fcel|ecel|lcel|ucel|xcel|nl)>[^<\n]*\s*)+|<table\b.*?</table>", re.S | re.I)
DISPLAY = re.compile(r"\\\[(.+?)\\\]|\$\$(.+?)\$\$", re.S)
INLINE = re.compile(r"\\\((.+?)\\\)", re.S)
DOLLARS = re.compile(r"(?<![\\$\w])\$(?=\S)([^$\n]*?[\\^_={}][^$\n]*?)(?<=\S)\$(?![\w$])")  # not the prices in a text
HTML = MarkdownIt("commonmark", {"html": False}).enable("table")
MARGINS = {"header", "footer", "page_number"}
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
LEAST = 4  # characters: shorter lines and words are too easy to find, or to miss


def prepare(page):
    """Keeps of the boxes of a page only what is needed here: pictures, places of captions and formulas, and the lines of the text."""
    blocks = page["blocks"]
    figures = [b for b in blocks if b["type"] in config.VISUAL]
    skipped = figures + [b for b in blocks if b["type"] in MARGINS]
    inside = lambda l, b: b["bbox"][0] <= (l["bbox"][0] + l["bbox"][2]) / 2 <= b["bbox"][2] and b["bbox"][1] <= (l["bbox"][1] + l["bbox"][3]) / 2 <= b["bbox"][3]
    numbers = lambda b: NUMBER.findall(" ".join(l["text"] for l in page["lines"] if inside(l, b)))
    page.update(markdown="", figures=[{"id": b["id"], "type": b["type"], "bbox": b["bbox"], "description": "", "numbers": numbers(b)} for b in figures],
                captions=[b["bbox"] for b in blocks if b["type"] == "caption"], formulas=[b["bbox"] for b in blocks if b["type"] == "formula"],
                lines=[l for l in page["lines"] if l["score"] > 0.8 and not any(inside(l, b) for b in skipped)], blocks=[], columns=[])


# ---- Markdown ----
def markdown(answer):
    """Answer of a model as plain Markdown: every model writes tables and formulas in its own way."""
    s = re.sub(r"^```\w*\s*\n|\n\s*```$", "", answer.strip())
    s = DISPLAY.sub(lambda m: f"\n\n$$\n{textfmt.clean_formula(m[1] or m[2])}\n$$\n\n", s)
    s = INLINE.sub(lambda m: f"${m[1].strip()}$", s)
    s = TABLE.sub(_table, s)
    s = re.sub(r"^o (?=[^\W\d_a-z])", "  - ", s, flags=re.M)  # a hollow bullet taken for a letter: no sentence starts with a small one
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", s)).strip()


def _table(m):
    t = textfmt.parse_table(m[0])
    return f"\n\n{textfmt.table_md(t)}\n\n" if t else m[0]


def chart(answer, numbers=()):
    """Table with the data of a chart, "" if there are none. Some models write it on one line, with & between the rows.

    If most values are not among the numbers printed on the chart, the model has estimated them from bars and lines: a note says so."""
    s = re.sub(r"</?otsl>", "", answer.strip())
    if "\n" not in s and " & " in s:
        s = s.replace(" & ", "\n")
    t = textfmt.parse_table(s)
    if not t or textfmt.table_width(t) < 2:
        return ""
    for row in t:
        for c in row:
            c["text"] = re.sub(r"^(\d+)\.0$", r"\1", c["text"])
    if t[0][0]["text"] == "Characteristic":  # written by the models when the axis has no name
        t[0][0]["text"] = ""
    if t[0][-1]["text"] == "Value":  # the same, for the only series
        t[0][-1]["text"] = text("document.chart_value")
    digits = lambda s: re.sub(r"\D", "", s)
    values, printed = [digits(c["text"]) for row in t[1:] for c in row[1:] if digits(c["text"])], {digits(n) for n in numbers}
    guessed = sum(v not in printed for v in values) > len(values) / 2
    return textfmt.table_md(t) + (f"\n\n{text('document.chart_estimated')}" if guessed else "")


def _quote(figure):
    said = figure["description"] or (f"*{text('document.description_pending')}*" if figure.get("desc_pending") else "")
    return "\n".join(f"> {l}".rstrip() for l in said.split("\n")) if said else ""


def compose(page, quote=_quote):
    """Markdown of a page with the descriptions, each one as a quote after the caption of its picture or where the picture is."""
    parts = [p for p in re.split(r"\n{2,}", page["markdown"]) if p.strip()]
    keys, added = [bare(p) for p in parts], {}
    for f in sorted(page.get("figures", []), key=lambda f: f["bbox"][1]):
        if said := quote(f):
            added.setdefault(_place(f, page, parts, keys), []).append(said)
    out = added.get(-1, [])
    for i, p in enumerate(parts):
        out += [p, *added.get(i, [])]
    return "\n\n".join(out)


def _place(figure, page, parts, keys):
    """Index of the paragraph that a picture follows, -1 if it comes before all of them."""
    x1, y1, x2, y2 = figure["bbox"]
    beside = [l for l in page["lines"] if min(x2, l["bbox"][2]) - max(x1, l["bbox"][0]) > 0]
    middle = lambda l: (l["bbox"][1] + l["bbox"][3]) / 2
    captions = [l for l in beside if any(c[1] <= middle(l) <= c[3] and c[0] < l["bbox"][2] and c[2] > l["bbox"][0] for c in page["captions"])
                and max(l["bbox"][1] - y2, y1 - l["bbox"][3]) < 0.05 * page["h"]]
    above = sorted((l for l in beside if middle(l) < y1), key=lambda l: -middle(l))
    below = sorted((l for l in beside if middle(l) > y2), key=middle)
    if found := [i for l in captions if (i := _find(l["text"], keys)) is not None]:
        return max(found)  # a picture can have a title above and a caption below
    for l in above:
        if (i := _find(l["text"], keys)) is not None:
            for f in page["formulas"]:  # the quick reading cannot read them, so they are not among the lines
                if middle(l) < f[3] <= y1 and parts[i + 1:] and parts[i + 1].startswith("$$"):
                    i += 1
            return i
    for l in below:
        if (i := _find(l["text"], keys)) is not None:
            return i - 1
    return len(keys) - 1


def _find(line, keys):
    k = bare(line)
    if len(k) < LEAST:
        return None
    score, i = max(((fuzz.partial_ratio(k, p) if len(p) >= len(k) else 0, -i) for i, p in enumerate(keys)), default=(0, 0))
    return -i if score >= 85 else None


# ---- Check ----
def check(page):
    """(share of the text that the Markdown lacks, share that only the Markdown has), against the quick reading made to find the boxes.

    The quick reading can be wrong on a word, so these are only used to warn about a page with large differences."""
    whole = bare(textfmt.plain(re.sub(r"<[^>]+>", " ", page["markdown"])))
    lines = [k for l in page["lines"] if len(k := bare(l["text"])) >= LEAST]
    lost = sum(len(k) for k in lines if k not in whole and (len(whole) < len(k) or fuzz.partial_ratio(k, whole) < 75))
    seen = "".join(bare(l["text"]) for l in page["lines"])
    words = [k for w in re.sub(r"<[^>]+>|\$[^$]*\$", " ", page["markdown"]).split() if len(k := bare(w)) >= LEAST]
    odd = sum(len(k) for k in words if k not in seen)
    return lost / max(1, sum(map(len, lines))), odd / max(1, sum(map(len, words)))


# ---- HTML ----
def page_html(page):
    """The Markdown of a page as HTML. Nothing written by a model is taken as HTML, except the cells of the tables, which are written again."""
    kept, clean = [], lambda s: re.sub("[\ue000\ue001]", "", s)

    def keep(code):
        kept.append(code)
        return f"\ue000{len(kept) - 1}\ue001"

    def table(m):
        t = textfmt.parse_table(m[0])
        return f"\n\n{keep(textfmt.table_html(t))}\n\n" if t else m[0]

    def quote(f):
        if f["description"]:
            return keep(f'<blockquote data-id="{html.escape(f["id"])}">{HTML.render(clean(f["description"]))}</blockquote>')
        return keep(f'<p class="description pending" data-id="{html.escape(f["id"])}"><i class="spinner"></i>{html.escape(text("document.description_pending"))}</p>') if f.get("desc_pending") else ""

    s = TABLE.sub(table, compose({**page, "markdown": clean(page["markdown"])}, quote))
    s = DISPLAY.sub(lambda m: f"""\n\n{keep(f'<div class="tex display">{html.escape((m[1] or m[2]).strip())}</div>')}\n\n""", s)
    s = DOLLARS.sub(lambda m: keep(f'<span class="tex">{html.escape(m[1])}</span>'), s)
    put = lambda m: kept[int(m[1])]
    out = re.sub(r"\ue000(\d+)\ue001", put, re.sub(r"<p>\ue000(\d+)\ue001</p>", put, HTML.render(s)))
    if page.get("reading"):  # more is on its way
        out += f'<p class="pending"><i class="spinner"></i>{html.escape(text("document.reading_page"))}</p>'
    return f'<div class="written">{out or html.escape(text("document.empty_page"))}</div>'

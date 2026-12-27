"""Text conversions: tables (HTML, OTSL, Markdown), paragraphs, formulas."""
import html
import re
from collections import Counter

from lxml import html as LH

OTSL = re.compile(r"<(fcel|ecel|lcel|ucel|xcel|nl)>")


def cell_text(s):
    return re.sub(r"[ \t]+", " ", s).strip()


def parse_otsl(s):
    """OTSL -> rows of cells {text, rs, cs, head}. lcel extends to the left, ucel upwards."""
    rows, row = [], []
    parts = OTSL.split(s)
    for tag, content in zip(parts[1::2], parts[2::2]):
        if tag == "nl":
            rows.append(row)
            row = []
        else:
            row.append((tag, cell_text(content)))
    if row:
        rows.append(row)
    rows = [r for r in rows if r]
    if not rows:
        return None
    n = max(map(len, rows))
    rows = [r + [("ecel", "")] * (n - len(r)) for r in rows]
    out = []
    for y, r in enumerate(rows):
        line = []
        for x, (tag, txt) in enumerate(r):
            if tag not in ("fcel", "ecel"):
                continue
            cs = rs = 1
            while x + cs < n and r[x + cs][0] == "lcel":
                cs += 1
            while y + rs < len(rows) and rows[y + rs][x][0] == "ucel":
                rs += 1
            line.append({"text": txt, "rs": rs, "cs": cs, "head": y == 0, "x": x})
        out.append(line)
    return out


def parse_html(s):
    try:
        root = LH.fromstring("<div>" + s + "</div>")
    except Exception:
        return None
    out, taken = [], set()
    for y, tr in enumerate(root.iter("tr")):
        line, x = [], 0
        for td in tr:
            if td.tag not in ("td", "th"):
                continue
            while (y, x) in taken:
                x += 1

            def span(k):
                v = td.get(k, "1")
                return min(100, max(1, int(v))) if v.isdigit() else 1
            cs, rs = span("colspan"), span("rowspan")
            for br in td.iter("br"):
                br.tail = "\n" + (br.tail or "")
            line.append({"text": "\n".join(cell_text(t) for t in td.text_content().split("\n")).strip(),
                         "rs": rs, "cs": cs, "head": td.tag == "th" or y == 0, "x": x})
            taken |= {(y + i, x + j) for i in range(rs) for j in range(cs)}
            x += cs
        out.append(line)
    return out if any(out) else None


def parse_pipes(s):
    lines = [l.strip() for l in s.strip().splitlines() if "|" in l]
    lines = [l for l in lines if not re.fullmatch(r"[\s|:\-]+", l)]
    if len(lines) < 2:
        return None
    rows = [[cell_text(c) for c in l.strip("|").split("|")] for l in lines]
    n = max(map(len, rows))
    return [[{"text": c, "rs": 1, "cs": 1, "head": y == 0, "x": x} for x, c in enumerate(r + [""] * (n - len(r)))]
            for y, r in enumerate(rows)]


def parse_table(s):
    s = re.sub(r"^```\w*\s*|\s*```$", "", s.strip())
    if OTSL.search(s):
        t = parse_otsl(s)
    elif re.search(r"<t[rdh][\s>]", s, re.I):
        t = parse_html(s)
    else:
        t = parse_pipes(s)
    if not t:
        return None
    rows, n = len(t), table_width(t)
    for y, r in enumerate(t):  # merged cells cannot exceed the grid
        for c in r:
            c["rs"], c["cs"] = min(c["rs"], rows - y), min(c["cs"], n - c["x"])
    return t if n <= 200 and rows <= 1000 else None


def table_width(t):
    return max((c["x"] + c["cs"] for r in t for c in r), default=0)


def table_html(t):
    out = ["<table>"]
    for r in t:
        out.append("<tr>")
        for c in r:
            tag = "th" if c["head"] else "td"
            a = "".join(f' {k}="{v}"' for k, v in (("colspan", c["cs"]), ("rowspan", c["rs"])) if v > 1)
            out.append(f"<{tag}{a}>" + html.escape(c["text"]).replace("\n", "<br>") + f"</{tag}>")
        out.append("</tr>")
    return "".join(out) + "</table>"


def table_md(t):
    if any(c["rs"] > 1 or c["cs"] > 1 for r in t for c in r):
        return table_html(t)  # Markdown has no merged cells
    n = table_width(t)
    rows = [["" for _ in range(n)] for _ in t]
    for y, r in enumerate(t):
        for c in r:
            rows[y][c["x"]] = c["text"].replace("|", "\\|").replace("\n", "<br>")
    line = lambda r: "| " + " | ".join(r) + " |"
    return "\n".join([line(rows[0]), "|" + " --- |" * n, *map(line, rows[1:])])


def clean_formula(s):
    s = re.sub(r"^```\w*\s*|\s*```$", "", s.strip()).strip()
    for a, b in (("$$", "$$"), ("\\[", "\\]"), ("\\(", "\\)"), ("$", "$")):
        if s.startswith(a) and s.endswith(b) and len(s) > len(a) + len(b):
            s = s[len(a):-len(b)].strip()
            break
    return re.sub(r"(?<=\d) (?=\d)", "", s)  # models split digits: {1 2} -> {12}


def complete_formula(s):
    """False if braces, \\left/\\right or environments are left open, as in an answer that stopped halfway."""
    bare = re.sub(r"\\[{}\\]", "", s)
    count = lambda pattern: len(re.findall(pattern, bare))
    return (bare.count("{") == bare.count("}") and count(r"\\left(?![a-zA-Z])") == count(r"\\right(?![a-zA-Z])")
            and count(r"\\begin\b") == count(r"\\end\b"))


BULLET = re.compile(r"^\s*(?:[-•–*▪◦]|\d{1,3}[.)]|[a-z][.)])\s+", re.I)


def reflow(s):
    """Rebuilds paragraphs: joins layout line breaks, keeps lists and short lines."""
    s = re.sub(r"^```\w*\s*|\s*```$", "", s.strip())
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</?(?:div|p|center|span|b|i|u|strong|em)\b[^>]*>", "", s, flags=re.I)
    lines = [l.strip() for l in s.splitlines() if l.strip()]
    if not lines:
        return ""
    longest = max(map(len, lines))
    out = [lines[0]]
    for prev, cur in zip(lines, lines[1:]):
        if BULLET.match(cur) or len(prev) < 0.72 * longest:
            out.append(cur)
        elif out[-1].endswith("-") and out[-1][-2:-1].islower() and cur[0].islower():
            out[-1] = out[-1][:-1] + cur
        else:
            out[-1] += " " + cur
    return "\n".join(out)


INLINE = re.compile(r"(\$\$?.+?\$\$?|\\\(.+?\\\)|\*\*.+?\*\*)", re.S)


def inline(s, source=False):
    """Splits the text into [(kind, content)], where kind is text, bold or math. source: formulas keep their delimiters."""
    out = []
    for i, p in enumerate(INLINE.split(s)):
        if not p:
            continue
        if i % 2 and p.startswith("**"):
            out.append(("bold", p[2:-2]))
        elif i % 2 and (p.startswith("\\(") or re.search(r"[\\^_={}]|^\$+\s*\w\s*\$+$", p)):
            out.append(("math", p if source else clean_formula(p)))
        else:
            out.append(("text", p))
    return out


def plain(s):
    return "".join(c for _, c in inline(s))


def words(s):
    s = re.sub(r"<[^>]+>|\$\$.*?\$\$", " ", s, flags=re.S)
    return re.findall(r"[^\W_]+", s.lower())


def word_f1(a, b):
    """Word F1 (with repetitions) between two texts."""
    a, b = Counter(words(a)), Counter(words(b))
    if not a or not b:
        return None
    common = sum((a & b).values())
    return 2 * common / (sum(a.values()) + sum(b.values()))
